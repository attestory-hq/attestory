import hashlib
import ipaddress
import json
import os
import sys
import tempfile
import time
import zipfile
from enum import Enum
from html import escape
from importlib.resources import files
from pathlib import Path

import duckdb
import typer
from openpyxl.utils.exceptions import InvalidFileException
from rich.console import Console
from rich.markup import escape as escape_markup
from rich.panel import Panel
from rich.table import Table

from attestory.api import AuditResult, verify
from attestory.engine import (
    ATTESTORY_DIR,
    approve_baseline,
    artifact_key,
    audited_baseline,
    commit_file,
    commits_for_artifact,
    diff_file_snapshots,
    init_workspace,
    is_baseline_eligible,
    sha256_file,
    snapshot_before,
    workspace_status,
)
from attestory.hooks import register_tool_use_hooks
from attestory.signing import (
    generate_signing_keypair,
    load_public_key,
    verify_audit,
)

app = typer.Typer(
    help="Attestory — Local audit history & deterministic formula checks for analytics."
)
console = Console()

# Errors that mean "this file could not be audited", shown without a traceback.
AUDIT_ERRORS = (
    OSError,
    RuntimeError,
    ValueError,
    KeyError,
    EOFError,
    zipfile.BadZipFile,
    InvalidFileException,
    duckdb.Error,
)
MAX_RECEIPT_ROWS = 500


def machine_output(
    *,
    hardcoded_regressions: list[dict] | None = None,
    formula_changes: list[dict] | None = None,
    formula_to_blanks: list[dict] | None = None,
    missing_formula_cells: list[dict] | None = None,
    formula_errors: list[dict] | None = None,
    rule_violations: list[dict] | None = None,
    incomplete_findings: list[dict] | None = None,
    summary_stats: dict | None = None,
) -> dict:
    """Build the stable JSON shape shared by machine-readable commands."""
    return AuditResult.from_findings(
        hardcoded_regressions=hardcoded_regressions,
        formula_changes=formula_changes,
        formula_to_blanks=formula_to_blanks,
        missing_formula_cells=missing_formula_cells,
        formula_errors=formula_errors,
        rule_violations=rule_violations,
        incomplete_findings=incomplete_findings,
        summary_stats=summary_stats,
    ).to_dict()


def print_machine_output(output: dict) -> None:
    typer.echo(json.dumps(output, sort_keys=True, separators=(",", ":")))


def formula_cache_warnings(stats: dict) -> list[dict]:
    return stats.get("formula_cache_warnings", [])


class SkillTarget(str, Enum):
    COWORK = "cowork"
    CLAUDE_CODE = "claude-code"
    ALL = "all"


@app.command()
def init():
    """Initialize a local .attestory/ audit folder in the current directory."""
    meta_dir = init_workspace(Path.cwd())
    console.print(
        Panel.fit(
            f"[bold green]Initialized Attestory workspace[/bold green] at [cyan]{meta_dir}[/cyan]\n"
            "Created [bold]rules.yaml[/bold], [bold]changelog.md[/bold], and [bold]snapshots/[/bold].",
            title="Attestory",
        )
    )


@app.command("keygen")
def keygen():
    """Generate or report the workspace Ed25519 signing keypair."""
    private_path, public_path, key_id = generate_signing_keypair(
        Path.cwd() / ATTESTORY_DIR
    )
    console.print(
        f"[bold green]Signing key ready[/bold green]\n"
        f"Key ID: [cyan]{key_id}[/cyan]\n"
        f"Private: [cyan]{private_path}[/cyan]\n"
        f"Public: [cyan]{public_path}[/cyan]"
    )


@app.command("verify-manifest")
def verify_manifest(
    manifest_file: Path = typer.Argument(
        ..., exists=True, help="History JSON, audit record JSON, or signed manifest JSON."
    ),
    workbook: Path = typer.Argument(
        ..., exists=True, help="Workbook whose hash is compared with the manifest."
    ),
    public_key: Path = typer.Option(
        ..., "--public-key", "-k", exists=True, help="Trusted Ed25519 PEM public key."
    ),
    audit_id: str | None = typer.Option(
        None, "--audit-id", help="Select an audit ID from a history JSON file."
    ),
    version: int | None = typer.Option(
        None, "--version", "-v", help="Select a version from a history JSON file."
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Output strict machine-readable JSON."
    ),
):
    """Offline verification of an audit signature, key, and workbook hash."""
    payload = json.loads(manifest_file.read_text(encoding="utf-8"))
    record = payload
    if isinstance(payload, dict) and "commits" in payload:
        commits = payload["commits"]
        if audit_id:
            matches = [item for item in commits if item.get("audit_id") == audit_id]
        elif version is not None:
            matches = [item for item in commits if item.get("version") == version]
        else:
            matches = commits
        if len(matches) != 1:
            raise typer.BadParameter(
                "History JSON requires exactly one selected audit via --audit-id or --version."
            )
        record = matches[0]

    result = verify_audit(record, load_public_key(public_key), workbook)
    if json_output:
        print_machine_output(result)
    else:
        signature_status = "VALID" if result["signature_valid"] else "INVALID"
        workbook_status = "MATCH" if result["workbook_match"] else "MISMATCH"
        console.print(
            f"Signature: {signature_status} ({result['key_status']})\n"
            f"Workbook: {workbook_status}\n"
            f"Recorded audit outcome: {result['audit_outcome'] or 'UNKNOWN'}"
        )
    if not result["signature_valid"] or result["workbook_match"] is not True:
        raise typer.Exit(1)


_DEPRECATED_INTEGRATIONS = (
    "Deprecated: the Claude Cowork plugin, the ChatGPT Action with its local bridge, "
    "and the Claude Code hooks will be removed in a future release. Check saved "
    "workbooks with `attestory commit`, `attestory watch` or the browser checker "
    "instead; see docs/AI_TOOLS.md."
)


@app.command(deprecated=True)
def install_skill(
    target: SkillTarget = typer.Option(
        SkillTarget.COWORK,
        "--target",
        "-t",
        help="Install for Cowork, Claude Code, or both.",
    ),
    force: bool = typer.Option(
        False, "--force", "-f", help="Overwrite an existing skill file."
    ),
    hook: bool = typer.Option(
        False,
        "--hook",
        "--register-hook",
        help="Register Claude Code pre-edit snapshot and post-edit audit hooks.",
    ),
):
    """Install the Attestory skill into the current workspace."""
    console.print(f"[yellow]{_DEPRECATED_INTEGRATIONS}[/yellow]")
    root = Path.cwd()
    if hook and target == SkillTarget.COWORK:
        raise typer.BadParameter(
            "--hook requires --target claude-code or --target all."
        )

    destinations = {
        SkillTarget.COWORK: [root / "SKILL.md"],
        SkillTarget.CLAUDE_CODE: [
            root / ".claude" / "skills" / "attestory" / "SKILL.md"
        ],
        SkillTarget.ALL: [
            root / "SKILL.md",
            root / ".claude" / "skills" / "attestory" / "SKILL.md",
        ],
    }[target]

    skill_already_exists = not force and any(
        destination.exists() for destination in destinations
    )
    installed_paths = []
    if skill_already_exists:
        console.print(
            "[yellow]SKILL.md already exists. Use --force to overwrite.[/yellow]"
        )
    else:
        skill_text = (
            files("attestory.templates")
            .joinpath("SKILL.md")
            .read_text(encoding="utf-8")
        )
        for destination in destinations:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(skill_text, encoding="utf-8")
            installed_paths.append(str(destination.relative_to(root)))

    hook_status = {}
    if hook:
        hook_status = register_tool_use_hooks(root)

    if installed_paths or hook:
        message = "[bold green]Attestory skill installed[/bold green]"
        if installed_paths:
            message += "\n" + "\n".join(
                f"[cyan]{path}[/cyan]" for path in installed_paths
            )
        if hook:
            for event, label in (
                ("PreToolUse", "pre-edit snapshot"),
                ("PostToolUse", "post-edit audit"),
            ):
                message += (
                    f"\n[bold green]Claude Code {label} hook "
                    + ("registered" if hook_status[event] else "already registered")
                    + "[/bold green]"
                )
        message += "\n\nVerify with: [bold]attestory commit <file.xlsx>[/bold]"
        console.print(Panel.fit(message, title="Attestory"))


@app.command()
def status(
    json_output: bool = typer.Option(
        False, "--json", help="Output strict machine-readable JSON."
    ),
):
    """Show the latest audit status for every tracked file."""
    entries = workspace_status(Path.cwd())
    if json_output:
        root = Path.cwd()
        manifest = root / ATTESTORY_DIR / "history.json"
        commits = (
            json.loads(manifest.read_text(encoding="utf-8"))["commits"]
            if manifest.exists()
            else []
        )
        latest_by_file = {}
        commits_by_file: dict[str, list[dict]] = {}
        for commit in commits:
            identity = commit.get("artifact_key") or f"legacy:{commit['file']}"
            latest_by_file[identity] = commit
            commits_by_file.setdefault(identity, []).append(commit)
        formula_errors = []
        violations = []
        incomplete_findings = []
        hardcodes = []
        formula_changes = []
        formula_to_blanks = []
        missing_formula_cells = []
        identity_warnings = []
        for identity, commit in latest_by_file.items():
            formula_errors.extend(commit.get("stats", {}).get("errors", []))
            violations.extend(commit.get("rule_violations", []))
            incomplete_findings.extend(commit.get("incomplete_findings", []))
            if not commit.get("artifact_key"):
                identity_warnings.append(
                    {
                        "rule": "ambiguous_legacy_identity",
                        "location": commit["file"],
                        "expected": "workspace-relative artifact path",
                        "actual": "basename-only legacy history",
                    }
                )
            previous = audited_baseline(commits_by_file[identity], commit)
            if previous:
                diff = diff_file_snapshots(
                    root / previous["snapshot"],
                    root / commit["snapshot"],
                    commit["file"],
                )
                hardcodes.extend(diff.get("hardcode_overrides", []))
                formula_changes.extend(diff.get("formula_changes", []))
                formula_to_blanks.extend(diff.get("formula_to_blanks", []))
                missing_formula_cells.extend(diff.get("missing_formula_cells", []))
        violations.extend(identity_warnings)
        output = machine_output(
            hardcoded_regressions=hardcodes,
            formula_changes=formula_changes,
            formula_to_blanks=formula_to_blanks,
            missing_formula_cells=missing_formula_cells,
            formula_errors=formula_errors,
            rule_violations=violations,
            incomplete_findings=incomplete_findings,
            summary_stats={
                "tracked_files": len(latest_by_file),
                "formula_changes": len(formula_changes),
                "formula_to_blanks": len(formula_to_blanks),
                "missing_formula_cells": len(missing_formula_cells),
                "open_issues": sum(
                    len(commit.get("rule_violations", []))
                    + len(commit.get("stats", {}).get("errors", []))
                    + commit.get("diff_summary", {}).get("formula_to_blanks", 0)
                    + commit.get("diff_summary", {}).get("missing_formula_cells", 0)
                    for commit in latest_by_file.values()
                )
                + len(identity_warnings),
            },
        )
        print_machine_output(output)
        if not output["passed"]:
            raise typer.Exit(1)
        return
    if not entries:
        console.print(
            "[yellow]No tracked files yet. Run 'attestory demo' or "
            "'attestory commit <file>'[/yellow]"
        )
        return

    table = Table(title="Attestory Workspace Status")
    table.add_column("File")
    table.add_column("Latest Version")
    table.add_column("Last Updated (UTC)")
    table.add_column("SHA-256 Prefix")
    table.add_column("Open Errors / Rule Violations", justify="right")
    table.add_column("Status")
    for entry in entries:
        status_style = (
            "green"
            if entry["status"] == "PASS"
            else "yellow"
            if entry["status"] == "INCOMPLETE"
            else "red"
        )
        table.add_row(
            entry["file"],
            f"v{entry['version']}",
            entry["timestamp"],
            entry["sha256"][:12],
            str(entry["open_issues"]),
            f"[{status_style}]{entry['status']}[/{status_style}]",
        )
    Console(width=140).print(table)


HOOK_EXTENSIONS = {".xlsx", ".pptx", ".html", ".csv"}
HOOK_SKIPPED_DIRECTORIES = {
    ".attestory",
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
}


def _read_hook_event() -> tuple[dict, Path]:
    event = json.load(sys.stdin)
    if not isinstance(event, dict):
        raise typer.BadParameter("Hook input must be a JSON object.")
    tool_input = event.get("tool_input", {})
    if not isinstance(tool_input, dict):
        raise typer.BadParameter("Hook input 'tool_input' must be an object.")
    root_value = event.get("cwd", str(Path.cwd()))
    if not isinstance(root_value, str) or not root_value:
        raise typer.BadParameter("Hook input 'cwd' must be a non-empty path.")
    return event, Path(root_value).expanduser().resolve()


def _edited_file(event: dict, root: Path) -> Path | None:
    """The supported file named by a Write/Edit/MultiEdit event, if any."""
    file_path = event.get("tool_input", {}).get("file_path")
    if not isinstance(file_path, str) or not file_path:
        return None
    target = Path(file_path).expanduser()
    if target.suffix.lower() not in HOOK_EXTENSIONS:
        return None
    return target if target.is_absolute() else root / target


def _latest_commits(root: Path) -> dict[str, dict]:
    history_path = root / ATTESTORY_DIR / "history.json"
    if not history_path.is_file():
        return {}
    latest = {}
    for commit in json.loads(history_path.read_text(encoding="utf-8")).get(
        "commits", []
    ):
        if commit.get("artifact_key"):
            latest[commit["artifact_key"]] = commit
    return latest


def _changed_tracked_files(root: Path) -> list[Path]:
    """Tracked files whose bytes differ from their latest recorded audit."""
    changed = []
    for key, commit in sorted(_latest_commits(root).items()):
        path = root / key
        if path.is_file() and sha256_file(path) != commit.get("sha256"):
            changed.append(path)
    return changed


def _supported_files_modified_since(root: Path, since: float) -> list[Path]:
    """Supported files modified at or after ``since``.

    This runs after every Bash command, so skipped directories are pruned
    before descending rather than filtered afterwards.
    """
    found = []
    for directory, subdirectories, filenames in os.walk(root):
        subdirectories[:] = [
            name for name in subdirectories if name not in HOOK_SKIPPED_DIRECTORIES
        ]
        for filename in filenames:
            path = Path(directory) / filename
            if (
                path.suffix.lower() in HOOK_EXTENSIONS
                and not filename.startswith("~$")
                and path.is_file()
                and path.stat().st_mtime >= since
            ):
                found.append(path)
    return sorted(found)


def _bash_marker(root: Path, event: dict) -> Path:
    """Where the pre-Bash hook records when the command started.

    Stored outside the workspace so a hook never creates files in it.
    """
    identity = "\0".join(
        (str(root), str(event.get("session_id", "")), str(event.get("tool_use_id", "")))
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return Path(tempfile.gettempdir()) / "attestory-hooks" / f"{digest}.json"


def _print_hook_output(
    event_name: str, context: str, *, block_reason: str = ""
) -> None:
    output: dict = {
        "hookSpecificOutput": {
            "hookEventName": event_name,
            "additionalContext": context,
        }
    }
    if block_reason:
        output = {"decision": "block", "reason": block_reason, **output}
    typer.echo(json.dumps(output))


def _describe_audit(label: str, result: AuditResult) -> str:
    details = []
    for item in result.hardcoded_regressions:
        details.append(
            f"{item['cell']}: formula {item['old_formula']} was replaced by the "
            f"value {item['new_hardcoded_value']}"
        )
    for item in result.formula_to_blanks:
        details.append(f"{item['location']}: formula {item['formula']} was cleared")
    for item in result.missing_formula_cells:
        details.append(f"{item['location']}: formula {item['formula']} was removed")
    for item in result.formula_errors:
        details.append(f"{item['cell']}: {item['error_type']}")
    for item in result.rule_violations:
        details.append(
            f"{item['location']}: rule {item['rule_id']} failed "
            f"(expected {item['expected']}, actual {item['actual']})"
        )
    if result.status == "INCOMPLETE":
        for item in result.incomplete_findings or []:
            details.append(f"{item['location']}: {item['reason']}")
    shown = details[:10]
    if len(details) > len(shown):
        shown.append(f"{len(details) - len(shown)} more findings")
    summary = f"Attestory audit of {label}: {result.status}."
    return summary + ("\n- " + "\n- ".join(shown) if shown else "")


@app.command("hook-post-tool-use")
def hook_post_tool_use():
    """Deprecated. Audit supported files changed by a Claude Code tool call.

    Write/Edit/MultiEdit events audit the edited file. Bash events audit
    tracked files whose contents changed and supported files created or
    modified while the command ran. Results are returned to Claude: a FAIL
    is reported with decision "block", other outcomes as additional context.
    """
    event, root = _read_hook_event()
    if event.get("tool_name") == "Bash":
        targets = _changed_tracked_files(root)
        marker = _bash_marker(root, event)
        if marker.is_file():
            try:
                started = json.loads(marker.read_text(encoding="utf-8"))["started"]
            except (OSError, ValueError, KeyError, TypeError):
                started = None
            marker.unlink(missing_ok=True)
            if started is not None:
                latest = _latest_commits(root)
                for path in _supported_files_modified_since(root, started):
                    if path in targets:
                        continue
                    key = path.relative_to(root).as_posix()
                    if key in latest and sha256_file(path) == latest[key].get("sha256"):
                        continue  # unchanged since its last audit
                    targets.append(path)
    else:
        edited = _edited_file(event, root)
        targets = [edited] if edited is not None and edited.is_file() else []
    if not targets:
        return

    summaries = []
    failed = False
    for target in targets:
        label = (
            target.relative_to(root).as_posix()
            if target.is_relative_to(root)
            else str(target)
        )
        try:
            result = verify(target, message="Claude Code PostToolUse hook", root=root)
        except (OSError, ValueError, RuntimeError) as error:
            summaries.append(f"Attestory could not audit {label}: {error}")
            continue
        failed = failed or result.status == "FAIL"
        summaries.append(_describe_audit(label, result))
    context = "\n".join(summaries)
    _print_hook_output("PostToolUse", context, block_reason=context if failed else "")


@app.command("hook-pre-tool-use")
def hook_pre_tool_use():
    """Deprecated. Capture supported files before a Claude Code tool call changes them.

    Write/Edit/MultiEdit events capture the named file. Bash events capture
    tracked files whose contents changed since their last audit, and record
    when the command started so new files can be audited afterwards.
    """
    event, root = _read_hook_event()
    if event.get("tool_name") == "Bash":
        marker = _bash_marker(root, event)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"started": time.time() - 1}), encoding="utf-8")
        targets = _changed_tracked_files(root)
    else:
        edited = _edited_file(event, root)
        if edited is None:
            return
        if not edited.is_file():
            _print_hook_output(
                "PreToolUse",
                f"{edited.name} does not exist before this edit, so Attestory has "
                "no pre-edit baseline for it; its first audit will be INCOMPLETE.",
            )
            return
        targets = [edited]

    for target in targets:
        try:
            snapshot_before(root, target, message="Claude Code PreToolUse baseline")
        except (OSError, ValueError, RuntimeError) as error:
            typer.echo(f"Could not capture pre-edit baseline: {error}", err=True)
            raise typer.Exit(2) from error


@app.command("snapshot-before")
def snapshot_before_command(
    file: Path = typer.Argument(
        ..., exists=True, help="Existing .xlsx, .pptx, .html, or .csv file."
    ),
    message: str = typer.Option(
        "", "-m", "--message", help="Optional note describing this baseline."
    ),
):
    """Capture the current file as a baseline before editing it."""
    try:
        result = snapshot_before(Path.cwd(), file, message=message)
    except (OSError, ValueError, RuntimeError) as error:
        console.print(f"[red]Could not capture baseline: {error}[/red]")
        raise typer.Exit(1) from error
    record = result["record"]
    action = "Captured" if result["captured"] else "Already captured"
    console.print(
        f"[bold green]{action} baseline[/bold green] for [cyan]{record['file']}[/cyan] "
        f"(SHA-256: {record['sha256']})"
    )
    if record.get("audit_status") == "INCOMPLETE":
        console.print(
            "[yellow]The baseline audit is INCOMPLETE until a later comparison.[/yellow]"
        )


def _read_requests(path: Path) -> dict:
    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ValueError(f"{path} isn't valid YAML: {error}") from error
    if not isinstance(data, dict):
        # ValueError, like other bad input, so the command reports it plainly.
        raise ValueError(f"{path} must hold a mapping with a requests list.")  # noqa: TRY004
    return data


@app.command()
def commit(
    file: Path = typer.Argument(
        ..., exists=True, help="Path to an .xlsx, .pptx, .html, or .csv file to audit."
    ),
    message: str = typer.Option(
        "", "-m", "--message", help="Optional note describing this update."
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Output strict machine-readable JSON."
    ),
    recalculate: bool = typer.Option(
        False,
        "--recalculate",
        help="Recalculate an .xlsx workbook with LibreOffice before auditing.",
    ),
    requests: Path | None = typer.Option(
        None,
        "--requests",
        exists=True,
        dir_okay=False,
        help=(
            "A change list in YAML (docs/CHANGE_LIST.md) to check the edit against, "
            "instead of the workbook's own change list sheet."
        ),
    ),
):
    """Audit and snapshot a supported local file."""
    try:
        change_list = _read_requests(requests) if requests is not None else None
        result = commit_file(
            Path.cwd(),
            file.resolve(),
            message=message,
            recalculate=recalculate,
            change_list=change_list,
        )
    except AUDIT_ERRORS as error:
        console.print(f"[red]Could not audit {file}: {error}[/red]")
        raise typer.Exit(1) from error
    rec = result["record"]
    diff = result["diff"]

    if json_output:
        hardcodes = diff.get("hardcode_overrides", []) if diff else []
        formula_changes = diff.get("formula_changes", []) if diff else []
        formula_to_blanks = diff.get("formula_to_blanks", []) if diff else []
        missing_formula_cells = diff.get("missing_formula_cells", []) if diff else []
        formula_errors = (
            rec["stats"].get("errors", []) if file.suffix.lower() == ".xlsx" else []
        )
        violations = rec["rule_violations"]
        output = machine_output(
            hardcoded_regressions=hardcodes,
            formula_changes=formula_changes,
            formula_to_blanks=formula_to_blanks,
            missing_formula_cells=missing_formula_cells,
            formula_errors=formula_errors,
            rule_violations=violations,
            incomplete_findings=rec.get("incomplete_findings", []),
            summary_stats={
                "total_changes": diff["total_changes"] if diff else 0,
                "hardcode_overrides": len(hardcodes),
                "formula_cache_warnings": len(formula_cache_warnings(rec["stats"])),
                "formula_changes": len(formula_changes),
                "formula_to_blanks": len(formula_to_blanks),
                "missing_formula_cells": len(missing_formula_cells),
                "value_changes": len(diff["value_changes"])
                if diff and "value_changes" in diff
                else 0,
                "rule_violations": len(violations),
                "incomplete_findings": len(
                    rec.get("incomplete_findings", [])
                ),
            },
        )
        output["change_list"] = rec.get("change_list")
        print_machine_output(output)
        if not output["passed"]:
            raise typer.Exit(1)
        return

    status_color = "green"
    if rec.get("audit_status") == "INCOMPLETE":
        status_color = "yellow"
    elif rec.get("audit_status") == "FAIL":
        status_color = "red"
    if status_color == "green" and (
        rec["rule_violations"]
        or (
            file.suffix.lower() == ".xlsx"
            and (
                rec["stats"]["errors"]
                or formula_cache_warnings(rec["stats"])
                or (diff and diff.get("hardcode_overrides"))
            )
        )
        or (file.suffix.lower() == ".html" and rec["stats"]["external_references"])
    ):
        status_color = "yellow"

    summary_lines = [
        f"[bold]Audit Status:[/bold] {rec.get('audit_status', 'PASS')}",
        f"[bold]File:[/bold] {rec['file']}  |  [bold]Version:[/bold] v{rec['version']}",
        f"[bold]SHA-256:[/bold] {rec['sha256'][:20]}...",
    ]
    change_list = rec.get("change_list")
    if change_list:
        summary_lines.append(
            "[bold]Change list:[/bold] "
            + escape_markup(change_list.get("summary") or change_list.get("reason") or "")
        )
    if not rec.get("baseline_eligible", True):
        summary_lines.append(
            "[bold]Baseline:[/bold] not advanced; the next audit is compared against "
            + (
                f"v{rec['baseline_version']}"
                if rec.get("baseline_version") is not None
                else "an approved version (none yet; see `attestory approve`)"
            )
        )
    extension = file.suffix.lower()
    if extension == ".xlsx":
        summary_lines.append(
            f"[bold]Populated Cells:[/bold] {rec['stats']['populated_cells']}  |  "
            f"[bold]Formula Errors:[/bold] {len(rec['stats']['errors'])}  |  "
            f"[bold]Uncached/Stale Formulas:[/bold] "
            f"{len(formula_cache_warnings(rec['stats']))}"
        )
        if rec["stats"].get("external_references"):
            summary_lines.append(
                f"[bold]External References:[/bold] {rec['stats']['external_references']} "
                "(values from other workbooks aren't checked)"
            )
        for warning in formula_cache_warnings(rec["stats"]):
            console.print(
                f"[yellow]⚠️ {warning['warning'].upper()} FORMULA CACHE[/yellow] "
                f"at {warning['location']}: {warning['formula']}"
            )
    elif extension == ".pptx":
        summary_lines.append(
            f"[bold]Slides:[/bold] {rec['stats']['slides']}  |  "
            f"[bold]Extracted Elements:[/bold] {rec['stats']['elements']}"
        )
    elif extension == ".html":
        summary_lines.append(
            f"[bold]HTML Elements:[/bold] {rec['stats']['elements']}  |  "
            f"[bold]External References:[/bold] {rec['stats']['external_references']}"
        )
    else:
        summary_lines.append(
            f"[bold]CSV Rows:[/bold] {rec['stats']['rows']}  |  "
            f"[bold]Columns:[/bold] {rec['stats']['columns']}"
        )

    if diff:
        if "hardcode_overrides" in diff:
            summary_lines.append(
                f"[bold]Changes vs v{rec['baseline_version']}:[/bold] {diff['total_changes']} total "
                f"([red]{len(diff['hardcode_overrides'])} hardcode overrides[/red], "
                f"{len(diff['formula_changes'])} formula edits, "
                f"{len(diff['formula_to_blanks'])} formulas cleared, "
                f"{len(diff['missing_formula_cells'])} formula cells removed, "
                f"{len(diff['value_changes'])} value updates)"
            )
        elif extension == ".pptx":
            summary_lines.append(
                f"[bold]Changes vs v{rec['baseline_version']}:[/bold] "
                f"{diff['total_changes']} presentation changes"
            )
        else:
            summary_lines.append(
                f"[bold]Changes vs v{rec['baseline_version']}:[/bold] "
                f"{diff['total_changes']} {extension[1:].upper()} changes"
            )

    console.print(
        Panel(
            "\n".join(summary_lines),
            title="Attestory Receipt",
            border_style=status_color,
        )
    )

    if diff and diff.get("hardcode_overrides"):
        table = Table(title="⚠️ HARDCODE OVERRIDE", style="red")
        table.add_column("Location")
        table.add_column("Previous Formula")
        table.add_column("New Hardcoded Value")
        for item in diff["hardcode_overrides"]:
            table.add_row(
                item["location"], item["old_formula"], item["new_hardcoded_val"]
            )
        console.print(table)
    if diff and (diff.get("formula_to_blanks") or diff.get("missing_formula_cells")):
        table = Table(title="FORMULA DELETIONS", style="bold red")
        table.add_column("Location")
        table.add_column("Previous Formula")
        table.add_column("Deletion")
        for item in diff.get("formula_to_blanks", []):
            table.add_row(item["location"], item["formula"], "Cleared to blank")
        for item in diff.get("missing_formula_cells", []):
            table.add_row(item["location"], item["formula"], "Cell removed")
        console.print(table)
    if rec["rule_violations"]:
        table = Table(title="RULE VIOLATIONS", style="bold red")
        table.add_column("Rule")
        table.add_column("Location")
        table.add_column("Expected")
        table.add_column("Actual")
        for violation in rec["rule_violations"]:
            table.add_row(
                violation["rule"],
                violation["location"],
                str(violation.get("expected", "")),
                str(violation.get("actual", "")),
            )
        console.print(table)
    if rec.get("incomplete_findings"):
        table = Table(title="INCOMPLETE CHECKS", style="yellow")
        table.add_column("Rule")
        table.add_column("Location")
        table.add_column("Reason")
        for finding in rec["incomplete_findings"]:
            table.add_row(
                finding["rule"], finding["location"], finding["reason"]
            )
        console.print(table)


@app.command()
def diff(
    file: Path = typer.Argument(
        ..., help="Workspace-relative artifact path to compare snapshots."
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Output strict machine-readable JSON."
    ),
):
    """Compare the latest snapshot of a tracked file with the baseline it was audited against."""
    root = Path.cwd()
    manifest = root / ATTESTORY_DIR / "history.json"
    if not manifest.exists():
        if json_output:
            print_machine_output(
                machine_output(
                    incomplete_findings=[
                        {
                            "rule": "missing_baseline",
                            "location": file.as_posix(),
                            "reason": "No .attestory/ history exists.",
                        }
                    ],
                    summary_stats={"total_changes": 0, "rule_violations": 0},
                )
            )
            raise typer.Exit(1)
        console.print(
            "[red]No .attestory/ history found. Run `attestory init` first.[/red]"
        )
        raise typer.Exit(1)

    history = json.loads(manifest.read_text(encoding="utf-8"))
    key = artifact_key(root, file)
    commits = commits_for_artifact(history, key)
    baseline = audited_baseline(commits, commits[-1]) if commits else None
    if baseline is None:
        if json_output:
            print_machine_output(
                machine_output(
                    incomplete_findings=[
                        {
                            "rule": "missing_baseline",
                            "location": key,
                            "reason": f"No baseline exists for the latest audit of {key}.",
                        }
                    ],
                    summary_stats={"total_changes": 0, "rule_violations": 0},
                )
            )
            raise typer.Exit(1)
        console.print(
            f"[yellow]The latest audit of {file.name} has no baseline to diff against.[/yellow]"
        )
        raise typer.Exit(0)

    res = diff_file_snapshots(
        root / baseline["snapshot"],
        root / commits[-1]["snapshot"],
        key,
    )
    if json_output:
        latest = commits[-1]
        violations = latest.get("rule_violations", [])
        formula_errors = (
            latest.get("stats", {}).get("errors", [])
            if file.suffix.lower() == ".xlsx"
            else []
        )
        hardcodes = res.get("hardcode_overrides", [])
        formula_changes = res.get("formula_changes", [])
        formula_to_blanks = res.get("formula_to_blanks", [])
        missing_formula_cells = res.get("missing_formula_cells", [])
        output = machine_output(
            hardcoded_regressions=hardcodes,
            formula_changes=formula_changes,
            formula_to_blanks=formula_to_blanks,
            missing_formula_cells=missing_formula_cells,
            formula_errors=formula_errors,
            rule_violations=violations,
            incomplete_findings=latest.get("incomplete_findings", []),
            summary_stats={
                "total_changes": res["total_changes"],
                "hardcode_overrides": len(hardcodes),
                "formula_changes": len(formula_changes),
                "formula_to_blanks": len(formula_to_blanks),
                "missing_formula_cells": len(missing_formula_cells),
                "value_changes": len(res["value_changes"])
                if "value_changes" in res
                else 0,
                "rule_violations": len(violations),
            },
        )
        print_machine_output(output)
        if not output["passed"]:
            raise typer.Exit(1)
        return
    console.print(
        f"[bold]Diff {file.name}: v{baseline['version']} -> v{commits[-1]['version']}[/bold] "
        f"({res['total_changes']} changes)"
    )
    if "hardcode_overrides" in res:
        for item in res["hardcode_overrides"]:
            console.print(
                f"  [red]HARDCODE[/red] {item['location']}: {item['old_formula']} -> {item['new_hardcoded_val']}"
            )
        groups = {group["id"]: group for group in res.get("groups", [])}
        by_location = {item["location"]: item for item in res["formula_changes"]}
        shown = set()
        for item in res["formula_changes"]:
            group = groups.get(item.get("group"))
            if group is None:
                console.print(
                    f"  [yellow]FORMULA[/yellow]  {item['location']}: {item['old_formula']} -> {item['new_formula']}"
                )
            elif group["id"] not in shown:
                # Identical changes side by side are listed once.
                shown.add(group["id"])
                change = f" ({group['change']})" if group.get("change") else ""
                item = by_location.get(group["locations"][0], item)
                console.print(
                    f"  [yellow]FORMULA[/yellow]  {group['location']}: the same change in "
                    f"{group['count']} cells{change}, e.g. {item['old_formula']} -> {item['new_formula']}"
                )
        for item in res.get("partially_applied", []):
            console.print(
                f"  [yellow]PARTLY APPLIED[/yellow] {item['location']}: {item['reason']}"
            )
        for item in res.get("formula_constants_added", []):
            console.print(
                f"  [red]CONSTANT[/red] {item['location']}: {item['reason']}"
            )
        for item in res.get("references_not_updated", []):
            console.print(
                f"  [red]NOT UPDATED[/red] {item['location']}: {item['reason']}"
            )
        for item in res.get("ranges_narrowed", []):
            console.print(
                f"  [red]RANGE NARROWED[/red] {item['location']}: {item['reason']}"
            )
        for item in res.get("references_replaced", []):
            console.print(
                f"  [red]REFERENCE REPLACED[/red] {item['location']}: {item['reason']}"
            )
        for item in res.get("limits_added", []):
            console.print(
                f"  [red]LIMIT ADDED[/red] {item['location']}: {item['reason']}"
            )
        for item in res.get("formulas_inconsistent", []):
            colour = "red" if item.get("blocking") else "yellow"
            console.print(
                f"  [{colour}]INCONSISTENT[/{colour}] {item['location']}: {item['reason']}"
            )
        for item in res.get("names_changed", []):
            colour = "red" if item.get("blocking") else "yellow"
            console.print(
                f"  [{colour}]NAME[/{colour}]     {item['location']}: {item['reason']}"
            )
        for item in res.get("formula_to_blanks", []):
            console.print(
                f"  [red]FORMULA CLEARED[/red] {item['location']}: {item['formula']} -> blank"
            )
        for item in res.get("missing_formula_cells", []):
            console.print(
                f"  [red]FORMULA CELL REMOVED[/red] {item['location']}: {item['formula']}"
            )
        for item in res.get("numbers_stored_as_text", []):
            console.print(
                f"  [red]NUMBER AS TEXT[/red] {item['location']}: {item['old_val']} -> {item['new_val']!r}"
            )
        for item in res.get("structural_changes", []):
            console.print(f"  [blue]LAYOUT[/blue]   {item['location']}: {item['new_val']}")
        for item in res.get("ranges_not_extended", []):
            console.print(
                f"  [yellow]RANGE[/yellow]    {item['location']}: {item['reason']}"
            )
        for item in res["value_changes"][:20]:
            console.print(
                f"  [cyan]VALUE[/cyan]    {item['location']}: {item['old_val']} -> {item['new_val']}"
            )
    elif "changes" in res:
        for item in res["changes"][:50]:
            if "slide_num" in item:
                description = (
                    f"SLIDE {item['slide_num']} {item['element_type'].upper()} "
                    f"{item['label'] or item['element_id']}"
                )
            elif "metric_type" in item:
                description = (
                    f"{item['metric_type'].upper()} {item['column_name']} "
                    f"{item['label']}"
                )
            else:
                description = (
                    f"{item['element_type'].upper()} "
                    f"{item['label'] or item['element_id']}"
                )
            console.print(
                f"  [cyan]{description}[/cyan]: {item['old_val']} -> {item['new_val']}"
            )


def _grouped(changes: list[dict], groups: list[dict]) -> list[dict]:
    """Formula changes with each group of identical changes as one row."""
    by_id = {group["id"]: group for group in groups}
    by_location = {change["location"]: change for change in changes}
    rows, shown = [], set()
    for change in changes:
        group = by_id.get(change.get("group"))
        if group is None:
            rows.append(change)
        elif group["id"] not in shown:
            shown.add(group["id"])
            label = f" ({group['change']})" if group.get("change") else ""
            rows.append(
                {
                    **by_location.get(group["locations"][0], change),
                    "location": f"{group['location']} · same change in {group['count']} cells{label}",
                    "old_location": None,
                }
            )
    return rows


_REQUEST_RESULTS = {
    "done": "DONE",
    "done_wrong": "DONE WRONG",
    "not_done": "NOT DONE",
    "unverified": "UNVERIFIED",
}


def _change_list_html(change_list: dict | None) -> str:
    """The receipt's change list section (docs/CHANGE_LIST.md)."""
    if not change_list:
        return ""
    summary = change_list.get("summary") or change_list.get("reason") or ""
    items = []
    for request in change_list.get("requests", []):
        if not request.get("current"):
            continue
        details = " ".join(
            check["detail"]
            for check in request.get("checks", [])
            if check.get("result") != "passed" and check.get("detail")
        )
        claimed = f" The editor says: {request['status']}." if request.get("status") else ""
        items.append(
            f"<li><strong>{escape(_REQUEST_RESULTS.get(request['result'], request['result']))}"
            f"</strong> — {escape(request['id'])}. {escape(request['request'])}"
            f"{(': ' + escape(details)) if details else ''}{escape(claimed)}</li>"
        )
    unrequested = change_list.get("unrequested") or []
    if unrequested:
        shown = ", ".join(unrequested[:20])
        more = f" and {len(unrequested) - 20} more" if len(unrequested) > 20 else ""
        items.append(
            f"<li><strong>EDITED WITHOUT A REQUEST</strong> — {escape(shown + more)}</li>"
        )
    return (
        "<section class='card'><strong>Requested changes</strong>"
        f"<p>{escape(summary)}</p><ul>{''.join(items)}</ul></section>"
    )


def generate_report(
    root: Path,
    filename: str,
    *,
    version: int | None = None,
    audit_id: str | None = None,
) -> dict:
    """Create a self-contained HTML receipt for one saved snapshot audit."""
    key = artifact_key(root, Path(filename))
    history_path = root / ATTESTORY_DIR / "history.json"
    if not history_path.exists():
        raise FileNotFoundError(
            "No .attestory/ history found. Run `attestory init` first."
        )

    history = json.loads(history_path.read_text(encoding="utf-8"))
    commits = commits_for_artifact(history, key)
    if not commits:
        raise FileNotFoundError(f"No commits recorded for {key}.")

    if audit_id is not None:
        matches = [commit for commit in commits if commit.get("audit_id") == audit_id]
        if not matches:
            raise FileNotFoundError(f"No audit {audit_id} recorded for {key}.")
        latest = matches[-1]
    elif version is not None:
        matches = [commit for commit in commits if commit.get("version") == version]
        if not matches:
            raise FileNotFoundError(f"No audit version {version} recorded for {key}.")
        latest = matches[-1]
    else:
        latest = commits[-1]
    baseline = audited_baseline(commits, latest)
    manifest = latest.get("audit_manifest")
    if manifest is None:
        manifest = {
            "schema_version": None,
            "audit_id": None,
            "baseline_sha256": None,
            "candidate_sha256": latest.get("sha256"),
            "baseline_snapshot_sha256": None,
            "candidate_snapshot_sha256": latest.get("snapshot_sha256"),
            "evaluated_ruleset_digest": None,
            "engine_version": None,
            "outcome": latest.get("audit_status"),
            "findings": latest.get("findings", []),
        }
    verification = {
        "signature_valid": False,
        "key_status": "unavailable",
        "workbook_match": None,
    }
    public_key_path = root / ATTESTORY_DIR / "signing" / "public_key.pem"
    if latest.get("signature") and public_key_path.is_file():
        try:
            verification = verify_audit(
                latest,
                load_public_key(public_key_path),
                # Only the latest audit can be compared with the file on
                # disk; an older audit describes an earlier version of it.
                root / Path(key) if latest is commits[-1] else None,
            )
        except (OSError, ValueError):
            verification["key_status"] = "invalid"
    diff = (
        diff_file_snapshots(
            root / baseline["snapshot"],
            root / latest["snapshot"],
            key,
        )
        if baseline is not None
        else None
    )
    hardcodes = len(diff.get("hardcode_overrides", [])) if diff else 0
    formulas = len(diff.get("formula_changes", [])) if diff else 0
    formula_to_blanks = len(diff.get("formula_to_blanks", [])) if diff else 0
    missing_formula_cells = len(diff.get("missing_formula_cells", [])) if diff else 0
    formula_errors = latest.get("stats", {}).get("errors", [])
    violations = latest.get("rule_violations", [])
    incomplete_findings = latest.get("incomplete_findings", [])
    required_checks = latest.get("required_checks", [])
    status = latest.get("audit_status")
    if status is None:
        status = (
            "FAIL"
            if latest.get("stats", {}).get("errors")
            or violations
            or hardcodes
            or formula_to_blanks
            or missing_formula_cells
            else "INCOMPLETE"
            if (
                incomplete_findings
                or (
                    key.lower().endswith(".xlsx")
                    and latest.get("version") == 1
                )
            )
            else "PASS"
        )
    total_changes = diff["total_changes"] if diff else 0

    if diff is None:
        rows = []
    elif "changes" in diff:
        rows = []
        for change in diff["changes"]:
            if "slide_num" in change:
                label = (
                    f"Slide {change['slide_num']} · {change['element_type']} · "
                    f"{change['label'] or change['element_id']}"
                )
            elif "metric_type" in change:
                label = (
                    f"{change['metric_type']} · {change['column_name']} · "
                    f"{change['label']}"
                )
            else:
                label = (
                    f"{change['element_type']} · "
                    f"{change['label'] or change['element_id']}"
                )
            rows.append(
                (
                    label,
                    change["old_val"],
                    change["new_val"],
                    change.get("numeric_delta"),
                    change.get("element_type", change.get("metric_type", "change")),
                )
            )
    else:
        rows = []
        for category, entries in (
            ("Hardcode override", diff["hardcode_overrides"]),
            ("Formula edit", _grouped(diff["formula_changes"], diff.get("groups", []))),
            ("Formula cleared", diff.get("formula_to_blanks", [])),
            ("Formula cell removed", diff.get("missing_formula_cells", [])),
            ("Number stored as text", diff.get("numbers_stored_as_text", [])),
            ("Constant added to formula", diff.get("formula_constants_added", [])),
            ("Formula not updated after cells moved", diff.get("references_not_updated", [])),
            ("Range narrowed", diff.get("ranges_narrowed", [])),
            ("Cell reference replaced by a typed number", diff.get("references_replaced", [])),
            ("Limit added to a formula", diff.get("limits_added", [])),
            ("Formula differs from its neighbours", diff.get("formulas_inconsistent", [])),
            ("Change applied to only part of a block", diff.get("partially_applied", [])),
            ("Name redirected, deleted or added", diff.get("names_changed", [])),
            ("Value update", diff["value_changes"]),
            ("Layout change", diff.get("structural_changes", [])),
            ("Range not extended", diff.get("ranges_not_extended", [])),
        ):
            for change in entries:
                location = change["location"]
                if change.get("old_location"):
                    location += f" (was {change['old_location'].split('!', 1)[-1]})"
                rows.append(
                    (
                        location,
                        (
                            change.get("old_formula", "")
                            if category == "Hardcode override"
                            else change.get("old_val", change.get("old_formula", ""))
                        ),
                        change.get(
                            "new_val",
                            "blank"
                            if category == "Formula cleared"
                            else "cell removed"
                            if category == "Formula cell removed"
                            else change.get(
                                "new_hardcoded_val", change.get("new_formula", "")
                            ),
                        ),
                        "",
                        category,
                    )
                )

    def render_diff_row(row):
        label, old, new, delta, category = row
        category_class = {
            "hardcode override": "hardcode",
            "formula edit": "formula",
            "formula cleared": "deletion",
            "formula cell removed": "deletion",
            "value update": "value",
            "text": "text",
            "table": "table",
            "chart": "chart",
        }.get(str(category).lower(), "other")
        return (
            f'<tr class="change-{category_class}">'
            f"<td>{escape(str(label))}</td><td>{escape(str(old or '—'))}</td>"
            f"<td>{escape(str(new or '—'))}</td>"
            f"<td>{escape(str(delta if delta is not None else ''))}</td>"
            f"<td>{escape(str(category))}</td></tr>"
        )

    omitted_rows = max(0, len(rows) - MAX_RECEIPT_ROWS)
    row_html = "".join(render_diff_row(row) for row in rows[:MAX_RECEIPT_ROWS])
    if omitted_rows:
        row_html += (
            f'<tr><td colspan="5" class="empty">{omitted_rows} more changes are not '
            "shown. Run <code>attestory diff --json</code> for the full list."
            "</td></tr>"
        )
    row_html = row_html or (
        '<tr><td colspan="5" class="empty">No changes in this snapshot.</td></tr>'
    )
    violation_html = "".join(
        f"<li><strong>{escape(item['rule'])}</strong> — {escape(item['location'])}: "
        f"{escape(str(item.get('description') or item.get('expected', 'Assertion failed')))}</li>"
        for item in violations
    )
    formula_cache_html = "".join(
        f"<li><strong>{escape(item['warning'].upper())} FORMULA CACHE</strong> — "
        f"{escape(item['location'])}: {escape(item['formula'])}. "
        "Recalculate the workbook in Excel/LibreOffice.</li>"
        for item in formula_cache_warnings(latest.get("stats", {}))
    )
    formula_error_html = "".join(
        f"<li><strong>{escape(item['error'])}</strong> — "
        f"{escape(item['location'])}"
        f"{': ' + escape(item['formula']) if item.get('formula') else ''}</li>"
        for item in formula_errors
    )
    incomplete_html = "".join(
        f"<li><strong>{escape(item['rule'])}</strong> — "
        f"{escape(item['location'])}: {escape(item['reason'])}</li>"
        for item in incomplete_findings
    )
    change_list_html = _change_list_html(latest.get("change_list"))
    required_check_html = "".join(
        "<li><strong>"
        f"{escape(item['check'])}</strong> — {escape(item['status'])}"
        f" at {escape(item['location'])}"
        f"{': ' + escape(item['reason']) if item.get('reason') else ''}</li>"
        for item in required_checks
    )
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Attestory Receipt — {escape(latest["file"])} v{latest["version"]}</title>
<style>
:root{{color-scheme:light dark;--bg:#f4f6fa;--card:#fff;--ink:#172033;--muted:#667085;--line:#dce2eb;--accent:#2563eb;}}
@media(prefers-color-scheme:dark){{:root{{--bg:#111827;--card:#1f2937;--ink:#f3f4f6;--muted:#aab4c4;--line:#374151;--accent:#60a5fa;}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}}
main{{max-width:1100px;margin:40px auto;padding:0 24px}}header,.card,.diff{{background:var(--card);border:1px solid var(--line);border-radius:14px}}
header{{padding:26px;margin-bottom:18px}}h1{{margin:0 0 8px;font-size:25px}}p,.muted{{color:var(--muted)}}.badge{{display:inline-block;padding:6px 12px;border-radius:20px;font-weight:750;background:{"#b42318" if status == "FAIL" else "#ad6b00" if status == "INCOMPLETE" else "#067647"};color:white}}
.meta{{display:flex;flex-wrap:wrap;gap:12px 24px;margin-top:18px}}.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:18px 0}}
.card{{padding:18px}}.card span{{display:block;color:var(--muted);font-size:13px}}.card strong{{font-size:26px}}
.diff{{overflow:hidden}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:12px 14px;text-align:left;border-bottom:1px solid var(--line);overflow-wrap:anywhere}}
th{{background:color-mix(in srgb,var(--accent) 10%,var(--card));color:var(--ink)}}tbody tr:nth-child(even){{background:color-mix(in srgb,var(--accent) 4%,var(--card))}}.change-hardcode td:last-child,.change-deletion td:last-child{{color:#b42318;font-weight:700}}.change-formula td:last-child{{color:#b54708;font-weight:700}}.change-value td:last-child,.change-chart td:last-child{{color:#067647;font-weight:700}}.change-text td:last-child,.change-table td:last-child{{color:var(--accent);font-weight:700}}.empty{{text-align:center;color:var(--muted);padding:30px}}.violations{{color:#b42318}}
@media print{{:root{{color-scheme:light}}body{{background:white}}main{{margin:0 auto}}}}
</style></head><body><main>
<header><span class="badge">{status}</span><h1>Attestory Receipt</h1><div>{escape(latest["file"])} · Version {latest["version"]}</div>
<div class="meta"><span><strong>SHA-256</strong> {escape(latest["sha256"])}</span>
<span><strong>Timestamp</strong> {escape(latest["timestamp"])}</span>
<span><strong>Commit note</strong> {escape(latest["message"])}</span>
<span><strong>Audit ID</strong> {escape(manifest.get("audit_id") or "unavailable (legacy history)")}</span>
<span><strong>Manifest schema</strong> {escape(str(manifest.get("schema_version"))) if manifest.get("schema_version") is not None else "unavailable (legacy history)"}</span>
<span><strong>Engine version</strong> {escape(manifest.get("engine_version") or "unavailable (legacy history)")}</span>
<span><strong>Evaluated ruleset digest</strong> {escape(manifest.get("evaluated_ruleset_digest") or "unavailable")}</span>
<span><strong>Baseline SHA-256</strong> {escape(manifest.get("baseline_sha256") or "not available")}</span>
<span><strong>Compared against</strong> {f"v{baseline['version']}" if baseline is not None else "no baseline"}</span>
<span><strong>Becomes baseline</strong> {"yes" if is_baseline_eligible(latest) else "no"}</span>
<span><strong>Baseline snapshot digest</strong> {escape(manifest.get("baseline_snapshot_sha256") or "not available")}</span>
<span><strong>Signature</strong> {"VALID" if verification["signature_valid"] else "INVALID"} ({escape(verification["key_status"])})</span>
<span><strong>Workbook match</strong> {"MATCH" if verification["workbook_match"] is True else "MISMATCH" if verification["workbook_match"] is False else "NOT CHECKED"}</span>
<span><strong>Recorded audit outcome</strong> {escape(status)}</span></div></header>
<section class="cards"><div class="card"><span>Total Changes</span><strong>{total_changes}</strong></div>
<div class="card"><span>Hardcode Overrides</span><strong>{hardcodes}</strong></div>
<div class="card"><span>Formula Edits</span><strong>{formulas}</strong></div>
<div class="card"><span>Formulas Cleared</span><strong>{formula_to_blanks}</strong></div>
<div class="card"><span>Formula Cells Removed</span><strong>{missing_formula_cells}</strong></div>
<div class="card"><span>Formula Errors</span><strong>{len(formula_errors)}</strong></div>
<div class="card"><span>Rule Violations</span><strong>{len(violations)}</strong></div>
<div class="card"><span>Formula Cache Warnings</span><strong>{len(formula_cache_warnings(latest.get("stats", {})))}</strong></div>
<div class="card"><span>External References</span><strong>{latest.get("stats", {}).get("external_references", 0)}</strong></div></section>
{change_list_html}
{"<section class='card violations'><strong>Rule violations</strong><ul>" + violation_html + "</ul></section>" if violations else ""}
{"<section class='card'><strong>Incomplete checks</strong><ul>" + incomplete_html + "</ul></section>" if incomplete_html else ""}
{"<section class='card'><strong>Required check execution</strong><ul>" + required_check_html + "</ul></section>" if required_check_html else ""}
{"<section class='card violations'><strong>Formula cache warnings</strong><ul>" + formula_cache_html + "</ul></section>" if formula_cache_html else ""}
{"<section class='card violations'><strong>Excel formula errors</strong><ul>" + formula_error_html + "</ul></section>" if formula_error_html else ""}
<section class="diff"><table><thead><tr><th>Element</th><th>Previous</th><th>Current</th><th>Numeric delta</th><th>Change type</th></tr></thead>
<tbody>{row_html}</tbody></table></section>
</main></body></html>"""
    reports_dir = root / ATTESTORY_DIR / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_stem = Path(latest["file"]).stem.replace(" ", "_")
    matching_artifacts = {
        commit.get("artifact_key") or commit["file"]
        for commit in history["commits"]
        if Path(commit.get("artifact_key", commit["file"])).stem
        == Path(latest["file"]).stem
    }
    report_identity = ""
    if "/" in key or len(matching_artifacts) > 1:
        report_identity = f"_{hashlib.sha256(key.encode('utf-8')).hexdigest()}"
    report_path = reports_dir / (
        f"{report_stem}{report_identity}_v{latest['version']}_receipt.html"
    )
    report_path.write_text(html, encoding="utf-8")
    return {
        "path": str(report_path.relative_to(root)),
        "status": status,
        "summary": {
            "file": latest["file"],
            "version": latest["version"],
            "status": status,
            "total_changes": total_changes,
            "hardcode_overrides": hardcodes,
            "formula_changes": formulas,
            "formula_to_blanks": formula_to_blanks,
            "missing_formula_cells": missing_formula_cells,
            "formula_errors": len(formula_errors),
            "rule_violations": len(violations),
            "incomplete_findings": len(incomplete_findings),
            "formula_cache_warnings": len(
                formula_cache_warnings(latest.get("stats", {}))
            ),
            "external_references": latest.get("stats", {}).get(
                "external_references", 0
            ),
            "signature_valid": verification["signature_valid"],
            "signature_key_status": verification["key_status"],
            "workbook_match": verification["workbook_match"],
            "audit_outcome": status,
            "required_checks": required_checks,
            "baseline_version": baseline["version"] if baseline is not None else None,
            "baseline_eligible": is_baseline_eligible(latest),
        },
    }


@app.command()
def report(
    file: Path = typer.Argument(
        ..., help="Tracked .xlsx, .pptx, .html, or .csv file to report on."
    ),
    version: int | None = typer.Option(
        None, "--version", "-v", help="Render a specific saved audit version."
    ),
    audit_id: str | None = typer.Option(
        None, "--audit-id", help="Render a specific saved audit ID."
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Output strict machine-readable JSON."
    ),
):
    """Generate a standalone HTML audit receipt for a saved snapshot."""
    try:
        root = Path.cwd()
        key = artifact_key(root, file)
        result = generate_report(root, key, version=version, audit_id=audit_id)
    except FileNotFoundError as error:
        if json_output:
            print_machine_output(
                machine_output(
                    incomplete_findings=[
                        {
                            "rule": "missing_baseline",
                            "location": file.as_posix(),
                            "reason": str(error),
                        }
                    ],
                    summary_stats={"rule_violations": 0},
                )
            )
            raise typer.Exit(1) from error
        console.print(f"[red]{error}[/red]")
        raise typer.Exit(1) from error
    if json_output:
        root = Path.cwd()
        history = json.loads(
            (root / ATTESTORY_DIR / "history.json").read_text(encoding="utf-8")
        )
        file_commits = commits_for_artifact(history, key)
        if audit_id is not None:
            latest_matches = [
                commit
                for commit in file_commits
                if commit.get("audit_id") == audit_id
            ]
            latest = latest_matches[-1]
        elif version is not None:
            latest_matches = [
                commit
                for commit in file_commits
                if commit.get("version") == version
            ]
            latest = latest_matches[-1]
        else:
            latest = file_commits[-1]
        baseline = audited_baseline(file_commits, latest)
        violations = latest.get("rule_violations", [])
        formula_errors = (
            latest.get("stats", {}).get("errors", [])
            if file.suffix.lower() == ".xlsx"
            else []
        )
        diff = (
            diff_file_snapshots(
                root / baseline["snapshot"],
                root / latest["snapshot"],
                key,
            )
            if baseline is not None
            else None
        )
        hardcodes = diff.get("hardcode_overrides", []) if diff else []
        formula_changes = diff.get("formula_changes", []) if diff else []
        formula_to_blanks = diff.get("formula_to_blanks", []) if diff else []
        missing_formula_cells = diff.get("missing_formula_cells", []) if diff else []
        output = machine_output(
            hardcoded_regressions=hardcodes,
            formula_changes=formula_changes,
            formula_to_blanks=formula_to_blanks,
            missing_formula_cells=missing_formula_cells,
            formula_errors=formula_errors,
            rule_violations=violations,
            incomplete_findings=latest.get("incomplete_findings", []),
            summary_stats=result["summary"],
        )
        print_machine_output(output)
        if not output["passed"]:
            raise typer.Exit(1)
        return
    status_style = (
        "green"
        if result["status"] == "PASS"
        else "yellow"
        if result["status"] == "INCOMPLETE"
        else "red"
    )
    console.print(
        f"[{status_style}]{result['status']} — HTML audit receipt written to "
        f"{result['path']}[/{status_style}]"
    )


@app.command()
def approve(
    file: Path = typer.Argument(
        ..., help="Tracked file whose audit should become the baseline."
    ),
    version: int | None = typer.Option(
        None, "--version", "-v", help="Approve a specific saved audit version."
    ),
    audit_id: str | None = typer.Option(
        None, "--audit-id", help="Approve a specific saved audit ID."
    ),
    force: bool = typer.Option(
        False, "--force", help="Allow approving an audit whose outcome is FAIL."
    ),
    note: str = typer.Option(
        "", "-m", "--message", help="Why this version is approved."
    ),
):
    """Approve a recorded audit as the baseline for later audits.

    Only PASS audits advance the baseline automatically. Use this when a person
    has reviewed a version (for example an intended formula change) and accepts
    it as the new reference.
    """
    try:
        record = approve_baseline(
            Path.cwd(),
            file,
            version=version,
            audit_id=audit_id,
            force=force,
            note=note,
        )
    except (OSError, ValueError, RuntimeError) as error:
        console.print(f"[red]{error}[/red]")
        raise typer.Exit(1) from error
    console.print(
        f"[bold green]Approved[/bold green] {record['file']} v{record['version']} "
        f"({record.get('audit_status', 'UNKNOWN')}) as the baseline for later audits."
    )


@app.command()
def watch(
    recursive: bool = typer.Option(
        False, "--recursive", help="Watch subdirectories recursively."
    ),
    debounce: float = typer.Option(
        2.0, "--debounce", help="Seconds to wait after a save before snapshotting."
    ),
):
    """Automatically snapshot supported files after they are saved."""
    if debounce <= 0:
        raise typer.BadParameter("--debounce must be greater than zero.")

    from attestory.watcher import run_watcher

    console.print(
        f"Watching {Path.cwd()} ({'recursive' if recursive else 'non-recursive'}); "
        f"debounce {debounce:g}s. Press Ctrl+C to stop."
    )

    def on_commit(result):
        record = result["record"]
        console.print(
            f"[green]Auto-snapshot[/green] {record['file']} v{record['version']} "
            f"— SHA-256 {record['sha256'][:12]}"
        )

    def on_error(path, error):
        console.print(f"[red]Could not snapshot {path}: {error}[/red]")

    try:
        run_watcher(
            Path.cwd(),
            recursive=recursive,
            debounce=debounce,
            on_commit=on_commit,
            on_error=on_error,
        )
    except KeyboardInterrupt:
        console.print("\n[yellow]Stopped watching.[/yellow]")


@app.command()
def log(
    file: Path = typer.Argument(
        ..., help="Workspace-relative artifact path to display commit history."
    ),
):
    """Display the Attestory version history for a tracked workbook."""
    root = Path.cwd()
    manifest = root / ATTESTORY_DIR / "history.json"
    if not manifest.exists():
        console.print(
            "[red]No .attestory/ history found. Run `attestory init` first.[/red]"
        )
        raise typer.Exit(1)

    history = json.loads(manifest.read_text(encoding="utf-8"))
    key = artifact_key(root, file)
    commits = commits_for_artifact(history, key)
    if not commits:
        console.print(f"[yellow]No commits recorded yet for {file.name}.[/yellow]")
        raise typer.Exit(0)

    table = Table(title=f"Attestory History — {key}")
    table.add_column("Version")
    table.add_column("Timestamp (UTC)")
    table.add_column("SHA-256")
    table.add_column("Changes")
    table.add_column("Hardcode Overrides")
    table.add_column("Message")

    for c in commits:
        table.add_row(
            f"v{c['version']}",
            c["timestamp"][:19],
            c["sha256"][:12] + "...",
            str(c.get("diff_summary", {}).get("total_changes", "")),
            str(c.get("diff_summary", {}).get("hardcode_overrides", "")),
            c["message"],
        )
    console.print(table)


@app.command()
def demo(
    directory: Path = typer.Option(
        Path("./attestory-demo"),
        "--dir",
        help="Directory to create the self-contained demonstration workspace in.",
    ),
):
    """Create and run a five-second example of Attestory's audit workflow."""
    target = directory.expanduser().resolve()
    if target.exists() and any(target.iterdir()):
        console.print(
            f"[red]Demo directory is not empty: {target}. Choose an empty directory.[/red]"
        )
        raise typer.Exit(1)
    target.mkdir(parents=True, exist_ok=True)
    meta_dir = init_workspace(target)
    rules = {
        "version": 1,
        "must_be_formula": ["Revenue!B4"],
        "assertions": [],
        "business_rules": [],
    }
    import yaml

    (meta_dir / "rules.yaml").write_text(
        yaml.safe_dump(rules, sort_keys=False), encoding="utf-8"
    )

    import openpyxl

    workbook_path = target / "Q4_Forecast.xlsx"

    def save_workbook(hardcoded: bool) -> None:
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "Revenue"
        sheet["A1"] = "Segment"
        sheet["B1"] = "Revenue"
        sheet["A2"] = "Enterprise"
        sheet["B2"] = 250000
        sheet["A3"] = "Mid-Market"
        sheet["B3"] = 162000
        sheet["A4"] = "Total"
        sheet["B4"] = 412000 if hardcoded else "=SUM(B2:B3)"
        workbook.save(workbook_path)

    save_workbook(hardcoded=False)
    commit_file(target, workbook_path, "Clean formula baseline")

    save_workbook(hardcoded=True)
    workbook_result = commit_file(target, workbook_path, "Simulated AI hardcode edit")
    overrides = workbook_result["diff"]["hardcode_overrides"]
    for override in overrides:
        console.print(
            f"[bold yellow]HARDCODE OVERRIDE[/bold yellow] at "
            f"{override['location']}: {override['old_formula']} -> "
            f"{override['new_hardcoded_val']}"
        )
    for violation in workbook_result["record"]["rule_violations"]:
        console.print(
            f"[bold red]RULE VIOLATION[/bold red] "
            f"{violation['description']}: expected {violation['expected']}, "
            f"actual {violation['actual']}"
        )

    report_result = generate_report(target, "Q4_Forecast.xlsx")
    console.print(
        Panel.fit(
            f"[bold green]Demo workspace ready[/bold green] at [cyan]{target}[/cyan]\n"
            "Expected audit result: FAIL — the demo intentionally replaces the "
            "required formula in Revenue!B4.\n"
            f"Inspect the receipt: [bold]{target / report_result['path']}[/bold]\n"
            f"Inspect the audit trail: [bold]{target / ATTESTORY_DIR / 'changelog.md'}[/bold]",
            title="Attestory Demo",
        )
    )


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@app.command(deprecated=True)
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Interface to bind to."),
    port: int = typer.Option(8765, "--port", help="Port to listen on."),
    allow_unauthenticated: bool = typer.Option(
        False,
        "--allow-unauthenticated",
        help=(
            "Listen on a non-loopback interface without ATTESTORY_SERVER_TOKEN. "
            "Only behind a proxy that authenticates every request."
        ),
    ),
):
    """Start the local FastAPI bridge for ChatGPT Actions.

    Set ATTESTORY_SERVER_TOKEN (at least 32 characters) to require
    `Authorization: Bearer <token>` on every route except /health and the
    edit-and-verify download links. It is required to listen beyond loopback.
    """
    console.print(f"[yellow]{_DEPRECATED_INTEGRATIONS}[/yellow]")
    try:
        import uvicorn

        from attestory.server import SERVER_TOKEN_ENV, create_app, validate_server_token
    except ImportError as error:
        console.print(
            '[yellow]Install server extras with: pip install "attestory[server]"[/yellow]'
        )
        raise typer.Exit(1) from error
    try:
        token = validate_server_token(os.environ.get(SERVER_TOKEN_ENV))
    except ValueError as error:
        console.print(f"[red]{error}[/red]")
        raise typer.Exit(1) from error
    if token is None and not _is_loopback(host) and not allow_unauthenticated:
        console.print(
            f"[red]Refusing to listen on {host} without authentication.[/red] "
            f"Set {SERVER_TOKEN_ENV}, or pass --allow-unauthenticated if a proxy "
            "in front of the bridge authenticates every request."
        )
        raise typer.Exit(1)
    if token is None:
        console.print(
            f"[yellow]No {SERVER_TOKEN_ENV} set: every route is open to anything "
            f"that can reach {host}:{port}.[/yellow]"
        )
    uvicorn.run(create_app(Path.cwd(), token=token), host=host, port=port)


if __name__ == "__main__":
    app()
