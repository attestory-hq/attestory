//! Edits an AI agent or a script tells the app about (`attestory notify`).
//!
//! No sockets and no network: a request is a JSON file the agent drops into
//! the app's `inbox/` folder (written under a name starting with `.`, then
//! renamed, so the app never reads half of one). The app reads it, checks
//! it, deletes it and claims the edited workbook as [`AgentRequests`]: each
//! save is compared with the version before the edit, which the app copies
//! at once (the agent may delete it), and with the change list if one came.
//! Without a `before`, the workbook is checked on its own. A request that
//! can't be used is moved to `inbox/rejected/` with a `.reason.txt` saying
//! why. While it runs, the app writes `app-running.json` (see [`heartbeat`])
//! so `attestory notify` knows whether anyone will read the inbox.
//!
//! The request format is in docs/JSON.md ("Desktop app request").

use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use notify::event::{AccessKind, AccessMode, ModifyKind};
use notify::{Event, EventKind};
use serde_json::{json, Map, Value};

use crate::sources::{Baseline, Claim, Scope, Signal, WorkbookSource, RECENT_FOR};

/// The request format this app reads.
pub const FORMAT_VERSION: u64 = 1;
/// Requests older than this are not acted on.
pub const MAX_AGE: Duration = Duration::from_secs(10 * 60);
/// A request file larger than this isn't read (the change list is inside).
pub const MAX_REQUEST_BYTES: u64 = 4 * 1024 * 1024;
/// How often the inbox is looked at besides file events.
pub const SCAN_EVERY: Duration = Duration::from_secs(2);
/// Rejected requests kept in `inbox/rejected/`.
pub const KEEP_REJECTED: usize = 50;
/// How often the app writes its heartbeat, and how old one may be for
/// `attestory notify` to count the app as running.
pub const HEARTBEAT_EVERY: Duration = Duration::from_secs(30);

// ------------------------------------------------------------------ time

/// Milliseconds since 1970 now.
pub fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0)
}

fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let doy = (153 * (m + if m > 2 { -3 } else { 9 }) + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (yoe + era * 400 + i64::from(m <= 2), m, d)
}

/// `2026-12-08T10:15:30Z`: UTC, to the second.
pub fn rfc3339(ms: u64) -> String {
    let secs = (ms / 1000) as i64;
    let (y, m, d) = civil_from_days(secs.div_euclid(86_400));
    let s = secs.rem_euclid(86_400);
    format!("{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}Z", s / 3600, s / 60 % 60, s % 60)
}

/// Milliseconds since 1970 from an RFC 3339 time with a zone:
/// `2026-12-08T10:15:30Z`, `2026-12-08T10:15:30.123+01:00`.
pub fn parse_rfc3339(text: &str) -> Option<u64> {
    let b = text.as_bytes();
    let num = |from: usize, len: usize| -> Option<i64> {
        let part = text.get(from..from + len)?;
        part.bytes().all(|c| c.is_ascii_digit()).then(|| part.parse().ok())?
    };
    if b.len() < 20 || b[4] != b'-' || b[7] != b'-' || !matches!(b[10], b'T' | b't' | b' ') || b[13] != b':' || b[16] != b':' {
        return None;
    }
    let (y, mo, d, h, mi, s) = (num(0, 4)?, num(5, 2)?, num(8, 2)?, num(11, 2)?, num(14, 2)?, num(17, 2)?);
    if !(1..=12).contains(&mo) || !(1..=31).contains(&d) || h > 23 || mi > 59 || s > 60 {
        return None;
    }
    let mut at = 19;
    let mut millis = 0i64;
    if b.get(at) == Some(&b'.') {
        let start = at + 1;
        at = start;
        while b.get(at).is_some_and(u8::is_ascii_digit) {
            at += 1;
        }
        if at == start {
            return None;
        }
        let digits = &text[start..at.min(start + 3)];
        millis = digits.parse::<i64>().ok()? * 10i64.pow(3 - digits.len() as u32);
    }
    let offset = match b.get(at)? {
        b'Z' | b'z' if at + 1 == b.len() => 0,
        sign @ (b'+' | b'-') if at + 6 == b.len() && b[at + 3] == b':' => {
            let minutes = num(at + 1, 2)? * 60 + num(at + 4, 2)?;
            if *sign == b'+' { minutes } else { -minutes }
        }
        _ => return None,
    };
    let secs = days_from_civil(y, mo, d) * 86_400 + h * 3600 + mi * 60 + s - offset * 60;
    u64::try_from(secs * 1000 + millis).ok()
}

/// What the app writes to `app-running.json` every [`HEARTBEAT_EVERY`].
pub fn heartbeat(ms: u64, version: &str) -> String {
    json!({
        "format_version": FORMAT_VERSION,
        "updated_at": rfc3339(ms),
        "version": version,
        "pid": std::process::id(),
    })
    .to_string()
}

// ------------------------------------------------------------------ requests

/// A request, read and checked.
#[derive(Clone, Debug, PartialEq)]
pub struct Request {
    pub after: PathBuf,
    pub before: Option<PathBuf>,
    /// The change list as JSON text, as `attestory compare --change-list` reads it.
    pub change_list: Option<String>,
    /// "claude", "script", "agent"…: shown as "Edited by claude".
    pub source: String,
    pub created_ms: u64,
}

/// A workbook named in a request: absolute, there, a `.xlsx` or `.xlsm`
/// file, not too large.
fn workbook(value: Option<&Value>, field: &str, max_bytes: u64) -> Result<PathBuf, String> {
    let text = value
        .and_then(Value::as_str)
        .filter(|t| !t.trim().is_empty())
        .ok_or_else(|| format!("\"{field}\" must be the workbook's path, as a string."))?;
    let path = PathBuf::from(text);
    if !path.is_absolute() {
        return Err(format!("\"{field}\" must be an absolute path: {text}"));
    }
    if !crate::is_workbook(&path) {
        return Err(format!("\"{field}\" isn't an Excel workbook (.xlsx or .xlsm): {text}"));
    }
    let meta = fs::metadata(&path).map_err(|_| format!("\"{field}\" not found: {text}"))?;
    if !meta.is_file() {
        return Err(format!("\"{field}\" isn't a file: {text}"));
    }
    if meta.len() > max_bytes {
        return Err(format!("\"{field}\" is too large to check: {text}"));
    }
    Ok(path)
}

/// The name a request gives its source, kept short and printable.
fn source_name(value: Option<&Value>) -> Result<String, String> {
    let Some(value) = value else { return Ok("agent".into()) };
    let text = value.as_str().ok_or("\"source\" must be a string, such as \"claude\" or \"script\".")?;
    let clean: String = text.chars().filter(|c| !c.is_control()).take(40).collect::<String>().trim().to_string();
    Ok(if clean.is_empty() { "agent".into() } else { clean })
}

/// Read and check a request. `Err` says why it can't be used, for
/// `rejected/`.
pub fn parse_request(text: &str, now_ms: u64, max_bytes: u64) -> Result<Request, String> {
    let value: Value = serde_json::from_str(text).map_err(|e| format!("Not valid JSON: {e}"))?;
    let map: &Map<String, Value> = value.as_object().ok_or("A request must be a JSON object.")?;
    match map.get("format_version").and_then(Value::as_u64) {
        Some(FORMAT_VERSION) => {}
        Some(other) => return Err(format!("Unsupported \"format_version\" {other}; this app reads {FORMAT_VERSION}.")),
        None => return Err(format!("\"format_version\" must be {FORMAT_VERSION}.")),
    }
    let created_ms = map
        .get("created_at")
        .and_then(Value::as_str)
        .and_then(parse_rfc3339)
        .ok_or("\"created_at\" must be a time such as \"2026-12-08T10:15:30Z\".")?;
    if now_ms.saturating_sub(created_ms) > MAX_AGE.as_millis() as u64 {
        return Err(format!("Older than {} minutes: sent at {}.", MAX_AGE.as_secs() / 60, rfc3339(created_ms)));
    }
    let after = workbook(map.get("after"), "after", max_bytes)?;
    let before = match map.get("before") {
        None | Some(Value::Null) => None,
        given => Some(workbook(given, "before", max_bytes)?),
    };
    let change_list = match map.get("change_list") {
        None | Some(Value::Null) => None,
        Some(list @ Value::Object(_)) => Some(list.to_string()),
        Some(_) => return Err("\"change_list\" must be the change list itself, as a JSON object.".into()),
    };
    if change_list.is_some() && before.is_none() {
        return Err("A \"change_list\" needs \"before\": it's checked by comparing the two versions.".into());
    }
    Ok(Request { after, before, change_list, source: source_name(map.get("source"))?, created_ms })
}

/// What the app shows for a request, as the claim it makes.
pub fn claim_for(request: &Request, seq: u64) -> Claim {
    let label = format!("Edited by {}", request.source);
    let baseline = match &request.before {
        Some(before) => Baseline::Earlier {
            before: before.clone(),
            when: format!("before the edit, as {} sent it", request.source),
            change_list: request.change_list.clone(),
            request: seq,
        },
        None => Baseline::Alone {
            note: format!("Sent by {} without the version before the edit: checked on its own.", request.source).into(),
        },
    };
    Claim { path: request.after.clone(), label: label.into(), baseline, check_now: true }
}

/// Request files waiting in the inbox: `*.json`, not hidden (a `.`-name is
/// one still being written), oldest name first.
pub fn waiting(inbox: &Path) -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = fs::read_dir(inbox)
        .map(|entries| {
            entries
                .flatten()
                .filter(|e| e.file_type().is_ok_and(|k| k.is_file()))
                .map(|e| e.path())
                .filter(|p| {
                    let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
                    !name.starts_with('.') && name.to_ascii_lowercase().ends_with(".json")
                })
                .collect()
        })
        .unwrap_or_default();
    found.sort();
    found
}

/// Move a request that can't be used to `rejected/`, with the reason next
/// to it, and keep only the newest [`KEEP_REJECTED`].
pub fn reject(inbox: &Path, file: &Path, reason: &str) {
    eprintln!("Attestory: rejected request {}: {reason}", file.display());
    let rejected = inbox.join("rejected");
    let _ = fs::create_dir_all(&rejected);
    let name = file.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_else(|| "request.json".into());
    let target = rejected.join(&name);
    if fs::rename(file, &target).is_err() {
        // Another volume, or locked: keep the reason at least, and don't read it again.
        let _ = fs::copy(file, &target);
        let _ = fs::remove_file(file);
    }
    let _ = fs::write(rejected.join(format!("{name}.reason.txt")), format!("{reason}\n"));
    let Ok(entries) = fs::read_dir(&rejected) else { return };
    let mut requests: Vec<(SystemTime, PathBuf)> = entries
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x == "json"))
        .filter_map(|p| Some((fs::metadata(&p).ok()?.modified().ok()?, p)))
        .collect();
    if requests.len() > KEEP_REJECTED {
        requests.sort();
        for (_, path) in &requests[..requests.len() - KEEP_REJECTED] {
            let _ = fs::remove_file(path);
            let _ = fs::remove_file(PathBuf::from(format!("{}.reason.txt", path.display())));
        }
    }
}

/// What became of one request file.
#[derive(Debug, PartialEq)]
pub enum Taken {
    Accepted(Request),
    Rejected(String),
    /// Couldn't be read now (locked); looked at again next time.
    Later,
}

/// Read one request file: accepted requests are deleted, those that can't
/// be used moved to `rejected/`.
pub fn take(inbox: &Path, file: &Path, now_ms: u64, max_bytes: u64) -> Taken {
    let text = match fs::metadata(file) {
        Ok(meta) if meta.len() > MAX_REQUEST_BYTES => Err("The request file is too large.".to_string()),
        Ok(_) => match fs::read(file) {
            Ok(bytes) => String::from_utf8(bytes).map_err(|_| "The request isn't UTF-8 text.".to_string()),
            Err(_) => return Taken::Later,
        },
        Err(_) => return Taken::Later,
    };
    match text.and_then(|t| parse_request(&t, now_ms, max_bytes)) {
        Ok(request) => {
            if fs::remove_file(file).is_err() && file.exists() {
                return Taken::Later; // read again once it can be deleted, so it's acted on once
            }
            Taken::Accepted(request)
        }
        Err(reason) => {
            reject(inbox, file, &reason);
            Taken::Rejected(reason)
        }
    }
}

/// Workbooks an agent or script told the app about through its inbox. Each
/// stays active until [`RECENT_FOR`] after the request or the workbook's
/// last write, whichever is later.
#[derive(Debug)]
pub struct AgentRequests {
    inbox: PathBuf,
    max_bytes: u64,
    keep_for: Duration,
    last_scan: Option<Instant>,
    seq: u64,
    /// Each workbook claimed and when it was last sent or written.
    active: HashMap<PathBuf, Instant>,
}

impl AgentRequests {
    pub fn new(inbox: &Path, max_bytes: u64) -> Self {
        AgentRequests { inbox: inbox.to_path_buf(), max_bytes, keep_for: RECENT_FOR, last_scan: None, seq: 0, active: HashMap::new() }
    }

    pub fn inbox(&self) -> &Path {
        &self.inbox
    }

    /// Read every request waiting.
    fn scan(&mut self, now: Instant) -> Vec<Signal> {
        self.last_scan = Some(now);
        let _ = fs::create_dir_all(&self.inbox);
        let mut out = Vec::new();
        for file in waiting(&self.inbox) {
            if let Taken::Accepted(request) = take(&self.inbox, &file, now_ms(), self.max_bytes) {
                self.seq += 1;
                eprintln!("Attestory: {} sent {}", request.source, request.after.display());
                self.active.insert(request.after.clone(), now);
                out.push(Signal::Claim(claim_for(&request, self.seq)));
            }
        }
        out
    }
}

impl WorkbookSource for AgentRequests {
    fn name(&self) -> &'static str {
        "agent requests"
    }

    fn start(&mut self, _scope: &Scope, now: Instant) -> Vec<Signal> {
        self.scan(now)
    }

    fn on_event(&mut self, event: &Event, now: Instant) -> Vec<Signal> {
        let writes = match event.kind {
            EventKind::Access(AccessKind::Close(AccessMode::Write)) => true,
            EventKind::Access(_) | EventKind::Modify(ModifyKind::Metadata(_)) => false,
            _ => true,
        };
        if !writes {
            return Vec::new();
        }
        for path in &event.paths {
            if let Some(last) = self.active.get_mut(path) {
                *last = now; // the agent wrote it again: keep it longer
            }
        }
        if event.paths.iter().any(|p| p.starts_with(&self.inbox)) {
            return self.scan(now);
        }
        Vec::new()
    }

    fn on_saved(&mut self, path: &Path, now: Instant) -> Vec<Signal> {
        if let Some(last) = self.active.get_mut(path) {
            *last = (*last).max(now);
        }
        Vec::new()
    }

    fn tick(&mut self, now: Instant) -> Vec<Signal> {
        let mut out = if self.last_scan.map_or(true, |t| now.saturating_duration_since(t) >= SCAN_EVERY) {
            self.scan(now)
        } else {
            Vec::new()
        };
        let mut expired: Vec<PathBuf> = self
            .active
            .iter()
            .filter(|(_, t)| now.saturating_duration_since(**t) >= self.keep_for)
            .map(|(p, _)| p.clone())
            .collect();
        expired.sort();
        for path in expired {
            self.active.remove(&path);
            out.push(Signal::Release(path));
        }
        out
    }

    fn forget(&mut self, path: &Path) {
        self.active.remove(path);
    }

    /// An edit sent while Excel still has the workbook is compared with its
    /// `before` once Excel lets go (within the request's five minutes).
    fn waits_its_turn(&self) -> bool {
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sources::{ExcelLockFiles, RecentWrites, Sources, Update};
    use notify::event::{CreateKind, RemoveKind};

    const MAX: u64 = 1 << 20;

    fn temp(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("attestory-requests-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn request_json(after: &Path, before: Option<&Path>, created_ms: u64) -> String {
        let mut value = json!({
            "format_version": 1,
            "after": after,
            "source": "claude",
            "created_at": rfc3339(created_ms),
        });
        if let Some(before) = before {
            value["before"] = json!(before);
        }
        value.to_string()
    }

    #[test]
    fn times_are_read_and_written_as_rfc3339() {
        assert_eq!(rfc3339(0), "1970-01-01T00:00:00Z");
        assert_eq!(rfc3339(1_796_688_000_000), "2026-12-08T00:00:00Z");
        assert_eq!(parse_rfc3339("2026-12-08T00:00:00Z"), Some(1_796_688_000_000));
        assert_eq!(parse_rfc3339("2026-12-08T01:00:00.250+01:00"), Some(1_796_688_000_250));
        assert_eq!(parse_rfc3339("2026-12-07T19:00:00-05:00"), Some(1_796_688_000_000));
        assert_eq!(parse_rfc3339("2024-02-29T12:34:56.789123Z"), Some(1_709_210_096_789));
        for bad in ["", "yesterday", "2026-12-08", "2026-12-08T00:00:00", "2026-13-08T00:00:00Z", "2026-12-08T00:00:00+0100", "2026-12-08T00:00:00Zjunk"] {
            assert_eq!(parse_rfc3339(bad), None, "{bad}");
        }
        let now = now_ms() / 1000 * 1000;
        assert_eq!(parse_rfc3339(&rfc3339(now)), Some(now));
    }

    #[test]
    fn a_request_is_read_and_its_files_checked() {
        let dir = temp("parse");
        let (after, before) = (dir.join("Model.xlsx"), dir.join("Model-before.xlsx"));
        fs::write(&after, b"after").unwrap();
        fs::write(&before, b"before").unwrap();
        let now = now_ms();
        let request = parse_request(&request_json(&after, Some(&before), now - 1000), now, MAX).unwrap();
        assert_eq!(request, Request { after: after.clone(), before: Some(before.clone()), change_list: None, source: "claude".into(), created_ms: now / 1000 * 1000 - 1000 });

        // Without before; source missing or odd; a change list inline.
        let text = json!({"format_version": 1, "after": after, "created_at": rfc3339(now)}).to_string();
        let lone = parse_request(&text, now, MAX).unwrap();
        assert_eq!((lone.before, lone.source.as_str()), (None, "agent"));
        let text = json!({"format_version": 1, "after": after, "before": before, "created_at": rfc3339(now),
            "source": "  my\nscript  ", "change_list": {"requests": [{"id": 1, "request": "Raise growth", "covers": "Inputs!B4"}]}}).to_string();
        let listed = parse_request(&text, now, MAX).unwrap();
        assert_eq!(listed.source, "myscript");
        assert!(listed.change_list.unwrap().contains("Raise growth"));
    }

    #[test]
    fn bad_requests_say_why() {
        let dir = temp("bad");
        let after = dir.join("Model.xlsx");
        fs::write(&after, b"after").unwrap();
        fs::write(dir.join("notes.txt"), b"x").unwrap();
        fs::write(dir.join("Huge.xlsx"), vec![0u8; 64]).unwrap();
        let now = now_ms();
        let at = rfc3339(now);
        let cases = [
            ("not json".to_string(), "Not valid JSON"),
            ("[1, 2]".to_string(), "JSON object"),
            (json!({"after": after, "created_at": at}).to_string(), "\"format_version\" must be 1"),
            (json!({"format_version": 2, "after": after, "created_at": at}).to_string(), "Unsupported"),
            (json!({"format_version": 1, "after": after}).to_string(), "\"created_at\""),
            (json!({"format_version": 1, "after": after, "created_at": "soon"}).to_string(), "\"created_at\""),
            (json!({"format_version": 1, "created_at": at}).to_string(), "\"after\" must be"),
            (json!({"format_version": 1, "after": "Model.xlsx", "created_at": at}).to_string(), "absolute"),
            (json!({"format_version": 1, "after": dir.join("notes.txt"), "created_at": at}).to_string(), "isn't an Excel workbook"),
            (json!({"format_version": 1, "after": dir.join("Gone.xlsx"), "created_at": at}).to_string(), "not found"),
            (json!({"format_version": 1, "after": dir.join("Huge.xlsx"), "created_at": at}).to_string(), "too large"),
            (json!({"format_version": 1, "after": after, "before": dir.join("Gone.xlsx"), "created_at": at}).to_string(), "\"before\" not found"),
            (json!({"format_version": 1, "after": after, "before": after, "change_list": "list.yaml", "created_at": at}).to_string(), "JSON object"),
            (json!({"format_version": 1, "after": after, "change_list": {}, "created_at": at}).to_string(), "needs \"before\""),
            (json!({"format_version": 1, "after": after, "source": 7, "created_at": at}).to_string(), "\"source\""),
            (json!({"format_version": 1, "after": after, "created_at": rfc3339(now - 11 * 60 * 1000)}).to_string(), "Older than 10 minutes"),
        ];
        for (text, expected) in cases {
            let error = parse_request(&text, now, 32).unwrap_err();
            assert!(error.contains(expected), "{text}: {error}");
        }
        // Just under ten minutes old is fine.
        assert!(parse_request(&request_json(&after, None, now - 9 * 60 * 1000), now, MAX).is_ok());
    }

    #[test]
    fn requests_are_taken_once_and_bad_ones_moved_aside() {
        let dir = temp("take");
        let inbox = dir.join("inbox");
        fs::create_dir_all(&inbox).unwrap();
        let after = dir.join("Model.xlsx");
        fs::write(&after, b"after").unwrap();
        let now = now_ms();
        fs::write(inbox.join("a.json"), request_json(&after, None, now)).unwrap();
        fs::write(inbox.join("b.json"), "{oops").unwrap();
        fs::write(inbox.join(".c.json.tmp"), "being written").unwrap();
        fs::write(inbox.join("notes.txt"), "not a request").unwrap();
        assert_eq!(waiting(&inbox), vec![inbox.join("a.json"), inbox.join("b.json")]);

        assert!(matches!(take(&inbox, &inbox.join("a.json"), now, MAX), Taken::Accepted(_)));
        assert!(!inbox.join("a.json").exists(), "deleted once read");
        assert!(matches!(take(&inbox, &inbox.join("b.json"), now, MAX), Taken::Rejected(_)));
        assert!(!inbox.join("b.json").exists());
        assert_eq!(fs::read_to_string(inbox.join("rejected").join("b.json")).unwrap(), "{oops");
        let reason = fs::read_to_string(inbox.join("rejected").join("b.json.reason.txt")).unwrap();
        assert!(reason.starts_with("Not valid JSON"), "{reason}");
        assert_eq!(waiting(&inbox), Vec::<PathBuf>::new());
    }

    #[test]
    fn only_the_newest_rejected_requests_are_kept() {
        let inbox = temp("keep").join("inbox");
        fs::create_dir_all(&inbox).unwrap();
        for i in 0..KEEP_REJECTED + 3 {
            let file = inbox.join(format!("r{i:03}.json"));
            fs::write(&file, "x").unwrap();
            reject(&inbox, &file, "bad");
        }
        let left = fs::read_dir(inbox.join("rejected")).unwrap().count();
        assert_eq!(left, KEEP_REJECTED * 2, "each with its reason");
    }

    #[test]
    fn a_request_claims_the_workbook_to_compare_with_before() {
        let dir = temp("claim");
        let after = dir.join("Model.xlsx");
        let before = dir.join("before.xlsx");
        fs::write(&after, b"a").unwrap();
        fs::write(&before, b"b").unwrap();
        let request = parse_request(&request_json(&after, Some(&before), now_ms()), now_ms(), MAX).unwrap();
        let claim = claim_for(&request, 3);
        assert_eq!(claim.label, "Edited by claude");
        assert!(claim.check_now);
        assert_eq!(
            claim.baseline,
            Baseline::Earlier { before, when: "before the edit, as claude sent it".into(), change_list: None, request: 3 }
        );
        let lone = Request { before: None, change_list: None, ..request };
        assert!(matches!(claim_for(&lone, 4).baseline, Baseline::Alone { note } if note.contains("without the version before")));
    }

    fn standard(inbox: &Path) -> Sources {
        Sources::new(vec![
            Box::new(ExcelLockFiles::new()),
            Box::new(AgentRequests::new(inbox, MAX)),
            Box::new(RecentWrites::new()),
        ])
    }

    #[test]
    fn a_request_upgrades_a_recent_write_and_expires_like_one() {
        let dir = temp("upgrade");
        let (location, inbox) = (dir.join("Desktop"), dir.join("inbox"));
        fs::create_dir_all(&location).unwrap();
        let after = location.join("Agent.xlsx");
        let before = dir.join("before.xlsx");
        fs::write(&after, b"a").unwrap();
        fs::write(&before, b"b").unwrap();
        let mut sources = standard(&inbox);
        let t0 = Instant::now();
        assert!(sources.start(&Scope::of(std::slice::from_ref(&location)), t0).is_empty());

        // A program wrote it: one entry, checked on its own.
        sources.on_event(&Event::new(EventKind::Create(CreateKind::File)).add_path(after.clone()), t0);
        let updates = sources.on_saved(&after, t0);
        assert!(matches!(&updates[..], [Update::Active(c)] if c.label == RecentWrites::LABEL));

        // The agent says what it was before: the same entry, now a comparison.
        let file = inbox.join("r1.json");
        fs::write(&file, request_json(&after, Some(&before), now_ms())).unwrap();
        let updates = sources.on_event(&Event::new(EventKind::Create(CreateKind::File)).add_path(file.clone()), t0);
        assert!(matches!(&updates[..], [Update::Active(c)] if c.label == "Edited by claude" && matches!(c.baseline, Baseline::Earlier { .. })));
        assert_eq!(sources.active().count(), 1);
        assert!(!file.exists());

        // Written again at 3 minutes: kept 5 minutes from then, then forgotten by every source.
        let t3 = t0 + Duration::from_secs(180);
        sources.on_event(&Event::new(EventKind::Modify(ModifyKind::Any)).add_path(after.clone()), t3);
        assert!(sources.tick(t0 + RECENT_FOR).iter().all(|u| !matches!(u, Update::Inactive(_))));
        assert_eq!(sources.tick(t3 + RECENT_FOR), vec![Update::Inactive(after.clone())]);
        assert!(sources.tick(t3 + RECENT_FOR * 3).is_empty(), "the recent write was forgotten too");
    }

    #[test]
    fn requests_are_found_without_events_and_old_ones_rejected() {
        let dir = temp("scan");
        let inbox = dir.join("inbox");
        fs::create_dir_all(&inbox).unwrap();
        let after = dir.join("Script.xlsx");
        fs::write(&after, b"a").unwrap();
        fs::write(inbox.join("old.json"), request_json(&after, None, now_ms() - 20 * 60 * 1000)).unwrap();
        let mut sources = standard(&inbox);
        let t0 = Instant::now();
        assert!(sources.start(&Scope::default(), t0).is_empty(), "the old one is rejected");
        assert!(inbox.join("rejected").join("old.json").exists());

        fs::write(inbox.join("new.json"), request_json(&after, None, now_ms())).unwrap();
        assert!(sources.tick(t0 + Duration::from_millis(500)).is_empty(), "not scanned yet");
        let updates = sources.tick(t0 + SCAN_EVERY);
        assert!(matches!(&updates[..], [Update::Active(c)] if c.path == after && c.check_now));
    }

    #[test]
    fn a_workbook_open_in_excel_stays_excels() {
        let dir = temp("excel");
        let inbox = dir.join("inbox");
        let book = dir.join("Model.xlsx");
        fs::write(&book, b"a").unwrap();
        fs::write(dir.join("~$Model.xlsx"), b"owner").unwrap();
        let mut sources = standard(&inbox);
        let t0 = Instant::now();
        assert_eq!(sources.start(&Scope::of(std::slice::from_ref(&dir)), t0).len(), 1);
        fs::create_dir_all(&inbox).unwrap();
        fs::write(inbox.join("r.json"), request_json(&book, None, now_ms())).unwrap();
        assert!(sources.tick(t0 + SCAN_EVERY).is_empty());
        assert_eq!(sources.holder(&book).unwrap().label, ExcelLockFiles::LABEL);
    }

    #[test]
    fn a_request_sent_while_excel_has_it_takes_over_when_excel_lets_go() {
        // The workbook was just closed in Excel and the agent edited it at
        // once: the app hadn't let go yet. The request waits, then the edit
        // is compared with its `before`.
        let dir = temp("handover");
        let inbox = dir.join("inbox");
        let (book, lock, before) = (dir.join("Model.xlsx"), dir.join("~$Model.xlsx"), dir.join("before.xlsx"));
        fs::write(&book, b"a").unwrap();
        fs::write(&before, b"b").unwrap();
        fs::write(&lock, b"owner").unwrap();
        let mut sources = standard(&inbox);
        let t0 = Instant::now();
        assert_eq!(sources.start(&Scope::of(std::slice::from_ref(&dir)), t0).len(), 1);
        fs::create_dir_all(&inbox).unwrap();
        fs::write(inbox.join("r.json"), request_json(&book, Some(&before), now_ms())).unwrap();
        assert!(sources.tick(t0 + SCAN_EVERY).is_empty(), "Excel still has it");
        assert_eq!(sources.holder(&book).unwrap().label, ExcelLockFiles::LABEL);

        fs::remove_file(&lock).unwrap();
        let t1 = t0 + Duration::from_secs(3);
        let updates = sources.on_event(&Event::new(EventKind::Remove(RemoveKind::File)).add_path(lock.clone()), t1);
        assert!(
            matches!(&updates[..], [Update::Active(c)] if c.path == book && c.label == "Edited by claude"
                && c.check_now && matches!(c.baseline, Baseline::Earlier { .. })),
            "{updates:?}"
        );
        // Then it lasts as any request: five minutes after it was sent.
        assert_eq!(sources.tick(t0 + SCAN_EVERY + RECENT_FOR), vec![Update::Inactive(book.clone())]);
    }

    #[test]
    fn a_request_that_expired_while_excel_had_it_is_forgotten() {
        let dir = temp("expired-wait");
        let inbox = dir.join("inbox");
        let (book, lock) = (dir.join("Model.xlsx"), dir.join("~$Model.xlsx"));
        fs::write(&book, b"a").unwrap();
        fs::write(&lock, b"owner").unwrap();
        let mut sources = standard(&inbox);
        let t0 = Instant::now();
        sources.start(&Scope::of(std::slice::from_ref(&dir)), t0);
        fs::create_dir_all(&inbox).unwrap();
        fs::write(inbox.join("r.json"), request_json(&book, None, now_ms())).unwrap();
        assert!(sources.tick(t0 + SCAN_EVERY).is_empty());
        assert!(sources.tick(t0 + SCAN_EVERY + RECENT_FOR).is_empty(), "Excel still holds it");

        fs::remove_file(&lock).unwrap();
        let later = t0 + RECENT_FOR * 2;
        let updates = sources.on_event(&Event::new(EventKind::Remove(RemoveKind::File)).add_path(lock.clone()), later);
        assert_eq!(updates, vec![Update::Inactive(book.clone())]);
    }

    #[test]
    fn an_agent_edit_opened_in_excel_afterwards_isnt_compared_again_when_closed() {
        // The agent's edit was checked; then the user opened the workbook in
        // Excel and edited it. Closing it doesn't bring the old request back:
        // the user's edits aren't the agent's.
        let dir = temp("agent-then-excel");
        let inbox = dir.join("inbox");
        let (book, lock) = (dir.join("Model.xlsx"), dir.join("~$Model.xlsx"));
        fs::write(&book, b"a").unwrap();
        let mut sources = standard(&inbox);
        let t0 = Instant::now();
        sources.start(&Scope::of(std::slice::from_ref(&dir)), t0);
        fs::create_dir_all(&inbox).unwrap();
        fs::write(inbox.join("r.json"), request_json(&book, None, now_ms())).unwrap();
        assert_eq!(sources.tick(t0 + SCAN_EVERY).len(), 1);

        fs::write(&lock, b"owner").unwrap();
        let t1 = t0 + Duration::from_secs(10);
        let updates = sources.on_event(&Event::new(EventKind::Create(CreateKind::File)).add_path(lock.clone()), t1);
        assert!(matches!(&updates[..], [Update::Active(c)] if c.label == ExcelLockFiles::LABEL));
        fs::remove_file(&lock).unwrap();
        let updates = sources.on_event(&Event::new(EventKind::Remove(RemoveKind::File)).add_path(lock.clone()), t1);
        assert_eq!(updates, vec![Update::Inactive(book.clone())]);
    }

    #[test]
    fn the_heartbeat_says_when_and_which_version() {
        let value: Value = serde_json::from_str(&heartbeat(1_796_688_000_000, "0.1.0")).unwrap();
        assert_eq!(value["format_version"], 1);
        assert_eq!(value["updated_at"], "2026-12-08T00:00:00Z");
        assert_eq!(value["version"], "0.1.0");
        assert!(value["pid"].as_u64().is_some());
    }
}
