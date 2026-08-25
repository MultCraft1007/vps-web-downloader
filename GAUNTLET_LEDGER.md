# Gauntlet Ledger — VPS Web Downloader

## Contract

- Why: establish a safe, persistent base for URL analysis before media downloads exist.
- What: TASK-001 through TASK-008 only; downloads, workers, queues, conversion, auth, and full UI remain out of scope.
- How: independently owned implementation slices, integrated verification, durable Git checkpoints, and an independent AAA gate.
- Budget: at most 12 microtasks, 14 agent activations, and 3 review rounds.
- AAA rubric: Correctness 25, Completeness 20, Verification 20, Integrated coherence 15, Utility 10, Finish 10.

## Ownership allowlist

| ID | Owner | Allowed paths |
|---|---|---|
| M1 | foundation specialist | `pyproject.toml`, `.gitignore`, `app/config.py`, `app/database.py`, `app/jobs.py`, `app/static/index.html`, `tests/test_app_core.py`, `tests/test_jobs.py` |
| M2 | security specialist | `app/security.py`, `tests/test_security.py` |
| M3 | media-analysis specialist | `app/analyzer.py`, `app/api.py`, `tests/test_analysis.py` |
| M4 | integration specialist | `app/__init__.py`, `app/main.py`, `README.md` |
| M5 | independent AAA reviewer | read-only |

## Rounds

Entries are appended after each durable checkpoint and review verdict.

- Partial checkpoint `296b782` (M1-M3): 13 owned files; 66 targeted tests passed; Ruff check and format check passed; compileall passed; state `partial`; 3 agent activations used.
- Integrated checkpoint `227896a` (M2 correction + M4): 69 full-suite tests passed; Ruff check and format check passed; Mypy passed for 9 source files; compileall passed; live Uvicorn startup plus HTTP 200 for `/health` and `/` passed on port 54321; state `integrated`; 4 agent activations used.
- Review round 1 of artifact `227896a`: 89.15/100, `REJECTED`, 1 critical SSRF gap (validated DNS decision not enforced by yt-dlp transport; redirects/rebinding not revalidated); state `rejected`; 5 agent activations used.
- Correction checkpoint `44434a8` for round 2: guarded and pinned getaddrinfo records on every transport connection, redirect revalidation, urllib-only yt-dlp transport, inherited proxy disabled, deterministic rebinding/redirect tests; 81 tests plus Ruff, format, Mypy, and compileall passed; state `integrated`; 5 activations used (owner follow-ups do not add activations).
- Review round 2 of artifact `44434a8`: 97.10/100, `AAA`, 0 critical failures, `ACCEPTED`; all criteria at least 96; state `AAA`; 5 activations used.
