# Security policy

## Supported versions

| Version | Supported |
|---|---|
| Latest release on `main` | Yes |
| 0.3.2 | Yes |
| 0.4.0 | Use 0.3.2 or install from GitHub instead: the 0.4.0 package on PyPI was not published through Trusted Publishing and has no provenance attestation. |
| Older releases | No |

## Reporting a vulnerability

Please report vulnerabilities privately. Don't open a public issue.

Email **security@example.com** (placeholder; replace with the project's
security contact) with:

- the affected version, or the commit if you installed from GitHub;
- what an attacker can do, and the steps or a file that shows it;
- whether the problem is already public.

We aim to acknowledge a report within 3 working days and to agree a
disclosure date with you once a fix is ready.

## Verifying a release

Releases are built and uploaded to PyPI by the
[publish workflow](https://github.com/attestory-hq/attestory/blob/main/.github/workflows/publish.yml)
using Trusted Publishing, which attaches provenance linking each file to the
workflow run that built it. The workflow refuses to publish when the release
tag doesn't match `attestory.__version__`. On PyPI, check a file's
"Provenance" section before installing it.
