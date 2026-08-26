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

## Package TASK-009 through TASK-019

- Why: turn safe URL analysis into a sequential, persistent video/audio processing flow with observable status.
- What: metadata/options, safe internal selectors, job API, atomic FIFO reservation, one worker, real yt-dlp pipelines, progress hooks, and status API. HTTP file delivery and the next UI/storage package remain out of scope.
- How: independently owned slices, deterministic network/download fakes, full integration gates, durable checkpoints, and an independent AAA review.
- Environment note: yt-dlp 2026.08.19 is installed; ffmpeg and ffprobe are not available on this host, so real conversion smoke validation cannot be claimed.
- Budget: at most 12 microtasks, 14 activations, and 3 review rounds.
- AAA rubric: Correctness 25, Completeness 20, Verification 20, Integrated coherence 15, Utility 10, Finish 10.

### Ownership allowlist

| ID | Owner | Allowed paths |
|---|---|---|
| N1 | metadata/format specialist | `app/analyzer.py`, `app/media.py`, `tests/test_analysis.py`, `tests/test_media.py` |
| N2 | persistence/queue specialist | `app/database.py`, `app/jobs.py`, `tests/test_jobs.py`, `tests/test_queue.py` |
| N3 | pipeline/worker specialist | `app/downloader.py`, `app/worker.py`, `tests/test_downloader.py`, `tests/test_worker.py` |
| N4 | jobs API specialist | `app/api.py`, `tests/test_job_api.py` |
| N5 | integration specialist | `app/config.py`, `app/main.py`, `README.md`, `tests/test_app_core.py` |
| N6 | independent AAA reviewer | read-only |

### Package rounds

Entries are appended after each durable checkpoint and verdict.

- Wave 1 checkpoint `995895b` (P1 + P3): isolated UUID storage, safe filenames, playlist summary migration, configurable TTL, cleanup/restart primitives, and responsive vanilla frontend with polling/refresh recovery; 202 tests plus Ruff, format, Mypy, compileall, and JavaScript syntax checks passed; state `partial`; 2 package activations used.
- Interrupted P2 rescue checkpoint `ddef858`: normalized playlist item URLs, strict playlist job contract, storage-backed single/playlist pipelines, ZIP/partial-success behavior, status expansion, and HTTP delivery persisted after a turn interruption; 74 targeted analysis/API/delivery/playlist/downloader/worker tests passed; state `partial`; package activations unchanged because the same owner will resume.
- Wave 2 correction checkpoint `f370a08` (P1 + P2): playlist stays in transfer state across sequential items, enters processing for ZIP, removes rejected archives while preserving completed intermediates, and cleanup failures are isolated per target; 218 tests plus Ruff, format, Mypy, compileall, and JavaScript syntax checks passed; state `partial`; 2 package activations used.
- Integrated checkpoint `df23a9c` (P4): wired shared storage, configured TTL, startup recovery and cleanup ordering, resilient periodic cleanup, static asset delivery, clean thread shutdown, and operational documentation; 224 tests plus Ruff, format, Mypy, compileall, and JavaScript syntax checks passed; state `integrated`; 3 package activations used.
- Frontend contract correction `a8adba4` (P3): aligned playlist status rendering with `playlist_*` API fields and added sanitized partial-failure summary coverage; 225 tests plus Ruff, format, Mypy, and JavaScript syntax checks passed; state `integrated`; 3 package activations used.
- Review round 1 of artifact `d50bf03`: 97.2/100, `AAA`, 0 critical failures, `ACCEPTED`; all criteria scored at least 96. Evidence included 225 deterministic tests, browser QA with inspected mobile screenshot, and real video/audio delivery validated by `ffprobe` (H.264+AAC and MP3); residual refinements are non-blocking. State `AAA`; 4 package activations used.

- Wave 1 checkpoint `b567cf7` (N1-N2): normalized IDs/options, controlled video/audio selectors, reusable guarded yt-dlp context, nullable-progress migration, and atomic FIFO reservation; 109 tests plus Ruff, format, Mypy, and compileall passed; state `partial`; 2 activations used.
- Wave 2 checkpoint `36238c4` (N3-N4): isolated real video/audio pipelines, progress/postprocessor hooks, sequential resilient worker, strict job creation, and path-free status API; 153 tests plus Ruff, format, Mypy, and compileall passed; state `partial`; 4 activations used.
- Integrated checkpoint `103e5b1` (N5): configured one-thread lifespan worker with clean shutdown, repository/pipeline wiring, and operational documentation; 163 tests plus Ruff, format, Mypy, and compileall passed; live Uvicorn health/home, real-DNS job creation, and queued status smoke passed; ffmpeg/ffprobe real-media smoke unavailable on host; state `integrated`; 5 activations used.
- Review round 1 of artifact `103e5b1`: 95.9/100, `AAA`, 0 critical failures, `ACCEPTED`; real ffmpeg/ffprobe media validation remains a declared environment limitation; state `AAA`; 6 activations used.

## Package TASK-020 through TASK-035

- Why: complete the browser-facing MVP with safe delivery, playlist handling, expiry, cleanup, and restart recovery.
- What: isolated storage, safe filenames, HTTP delivery, vanilla frontend with polling/refresh recovery, individual and full-playlist processing, ZIP/partial success, configurable 60-minute TTL, cleanup, and restart reconciliation. Rate limiting, queue capacity, disk guards, deployment, Cloudflare, authentication, cancellation, and multiple workers remain out of scope.
- How: independently owned slices, deterministic downloader/filesystem tests, browser smoke validation, durable Git checkpoints, and an independent AAA gate.
- Budget: at most 12 microtasks, 14 activations, and 3 review rounds.
- AAA rubric: Correctness 25, Completeness 20, Verification 20, Integrated coherence 15, Utility 10, Finish 10.

### Ownership allowlist

| ID | Owner | Allowed paths |
|---|---|---|
| P1 | lifecycle/storage specialist | `app/config.py`, `app/database.py`, `app/jobs.py`, `app/storage.py`, `app/filenames.py`, `app/cleanup.py`, `tests/test_storage.py`, `tests/test_filenames.py`, `tests/test_cleanup.py`, `tests/test_restart.py` |
| P2 | playlist/pipeline specialist | `app/analyzer.py`, `app/api.py`, `app/downloader.py`, `app/worker.py`, `tests/test_analysis.py`, `tests/test_job_api.py`, `tests/test_downloader.py`, `tests/test_worker.py`, `tests/test_playlist.py`, `tests/test_delivery.py` |
| P3 | frontend specialist | `app/static/index.html`, `app/static/styles.css`, `app/static/app.js`, `tests/test_frontend.py` |
| P4 | integration specialist | `app/main.py`, `README.md`, `tests/test_app_core.py` |
| P5 | independent AAA reviewer | read-only |

### Package rounds

Entries are appended after each durable checkpoint and verdict.

## Package TASK-036 through TASK-047

- Why: harden the public, unauthenticated MVP against abuse and capacity failures, expose current yt-dlp compatibility, and make Linux VPS operation reproducible without weakening the existing safety boundaries.
- What: configurable queue capacity, per-client analyze/job rate limits, free-disk guard, sanitized error taxonomy, supported-sites UI, responsive/accessibility polish, security and pipeline regressions, Linux runtime preflight, systemd and Cloudflare Tunnel configuration, and final E2E evidence. Creating Cloudflare credentials, changing DNS, installing a service on a real VPS, and claiming a public deployment remain outside the authority/environment of this run.
- How: three non-overlapping implementation slices, one integration/E2E slice, deterministic tests, documented environment-only validation gaps, durable Git checkpoints, and an independent AAA gate over a committed artifact.
- Budget: at most 12 microtasks, 14 activations, and 3 review rounds.
- AAA rubric: Correctness 25, Completeness 20, Verification 20, Integrated coherence 15, Utility 10, Finish 10. AAA requires total >=95, every criterion >=90, zero critical failures, and every locally applicable required test passing.

### Ownership allowlist

| ID | Owner | Allowed paths |
|---|---|---|
| Q1 | capacity/security specialist | `app/config.py`, `app/database.py`, `app/jobs.py`, `app/api.py`, `app/worker.py`, `app/capacity.py`, `app/rate_limit.py`, `app/errors.py`, `tests/test_capacity.py`, `tests/test_rate_limit.py`, `tests/test_errors.py`, `tests/test_job_api.py`, `tests/test_jobs.py`, `tests/test_worker.py` |
| Q2 | compatibility/frontend specialist | `app/sites.py`, `app/static/index.html`, `app/static/styles.css`, `app/static/app.js`, `tests/test_sites.py`, `tests/test_frontend.py` |
| Q3 | runtime/deployment specialist | `deploy/systemd/vps-web-downloader.service`, `deploy/systemd/vps-web-downloader.env.example`, `deploy/cloudflare/config.yml.example`, `scripts/preflight.py`, `tests/test_runtime.py`, `README.md` |
| Q4 | integration/E2E specialist | `app/main.py`, `tests/test_app_core.py`, `tests/test_security_regression.py`, `tests/test_pipeline_e2e.py` |
| Q5 | independent AAA reviewer | read-only |

### Package rounds

Entries are appended after each durable checkpoint and verdict.

- Wave 1 checkpoint `f2bffbc` (Q1-Q3): atomic queue capacity, trusted-peer rate limiting, free-disk guard, safe error taxonomy, extractor-derived supported-sites UI, responsive/accessibility polish, Linux preflight, systemd unit, and Cloudflare Tunnel examples; 245 tests plus Ruff, format, Mypy, compileall, and JavaScript syntax checks passed; state `partial`; 3 package activations used.
- Integrated checkpoint `06c4794` (Q4): shared limiter/disk guard wiring, supported-sites router, security regression matrix, and deterministic API-to-pipeline/playlist/lifecycle integration coverage; 265 tests plus Ruff, format, Mypy, compileall, JavaScript syntax, and diff checks passed; state `integrated`; 4 package activations used.
- Manual evidence for `06c4794`: preflight passed Python 3.14.3, yt-dlp 2026.08.19, ffmpeg/ffprobe 9.0, writable data and SQLite; cloudflared 2026.8.2 validated named-ingress syntax and a temporary Quick Tunnel served `/`, `/health`, and `/api/sites` over HTTPS; Playwright desktop/mobile smoke passed analysis, configuration, polling-ready, refresh recovery, playlist UI, focus/Escape, no overflow, and no console errors; real H.264+AAC 720p source, MP3, and Opus outputs were delivered and validated by ffprobe. A real selectable-resolution source and Linux systemd/reboot remain unvalidated environment items.
- Review round 1 of artifact `081953a`: 93.4/100, `AA`, 1 critical failure, `REJECTED`; nested yt-dlp failures lost their semantic category at the pipeline-to-worker boundary and appeared as processing failures; state `rejected`; 5 package activations used.
- Round 1 correction checkpoint `5a578c1` (Q1 substitute): bounded cause/context classification with cycle protection, nested analysis mapping, persisted public error codes, and sanitization tests; 286 tests plus Ruff, format, Mypy, and diff checks passed; state `integrated`; 6 package activations used. The substitute was required because the original owner hit a platform usage limit mid-correction.
- Round 1 reintegration checkpoint `badacfa` (Q4): real DownloadPipeline-to-worker-to-status tests prove authentication, unsupported, unavailable, transfer, and ffmpeg categories remain distinct and sanitized through persistence; 291 tests plus Ruff, format, Mypy, compileall, JavaScript syntax, and diff checks passed; state `integrated`; activations unchanged.
- Review round 2 of artifact `3ed1d8b`: 97.6/100, `AAA`, 0 critical failures, `ACCEPTED`; every criterion scored at least 96 and the reviewer independently confirmed 291 tests and the integrated causal error taxonomy; state `AAA`; 6 package activations used.

## Operational VPS Deployment Package

- Why: prove the already implemented MVP in its real Linux VPS environment without reimplementing or weakening the core.
- What: repository/deployment audit, runtime preflight, systemd installation and persistence, Named Cloudflare Tunnel, public E2E, operational guards, final environment test gates, and an evidence-backed deployment report.
- How: redacted access discovery, read-only deployment audit, external-state changes only when credentials and authorization are available, durable documentation checkpoint, and independent review of claims against collected evidence.
- Environment boundary: this workstation currently has `ssh` and `cloudflared`, but discovery found no SSH host configuration, VPS access variables, Cloudflare certificate, tunnel credentials, or Cloudflare environment variables. VPS- and account-dependent actions remain blocked unless access is supplied or discovered later.
- Budget: at most 8 microtasks, 10 activations, and 3 review rounds.
- AAA rubric: Evidence accuracy 25, Operational completeness 20, Security preservation 20, Verification 15, Report utility 10, Finish 10. Deployment acceptance additionally requires real VPS and public-host evidence; unavailable authority is reported as `BLOQUEADO`, never inferred as pass.

### Ownership allowlist

| ID | Owner | Allowed paths |
|---|---|---|
| D1 | deployment audit specialist | read-only |
| D2 | access and operational evidence specialist | read-only |
| D3 | report integrator | `VPS_DEPLOYMENT_REPORT.md`, `GAUNTLET_LEDGER.md` |
| D4 | independent operational reviewer | read-only |

### Package rounds

Entries are appended after each durable checkpoint and verdict.

- Integrated documentation checkpoint `a453c96`: redacted access discovery, local preflight and
  full test-gate evidence were materialized in `VPS_DEPLOYMENT_REPORT.md`; no core code or external
  infrastructure changed; state `integrated`; 3 package activations used.
- Rubric correction snapshot `f4807bf`: fixed the operational review weights before the gate;
  state `integrated`; activations unchanged.
- Review round 1 of artifact `f4807bf`: 82.9/100, `A`, 1 critical external operational block,
  `REJECTED / BLOQUEADO`. The report was judged accurate, safe, and useful, but the required VPS,
  systemd, reboot, Named Tunnel, and public E2E evidence cannot exist without SSH/Cloudflare access
  and authorization. Three local traceability corrections were requested; state `blocked`;
  4 package activations used.
- Traceability correction checkpoint `75ce33e`: recorded exact report/review snapshots, corrected
  the independently observed formatter count, and placed round 1 under the operational package;
  state `integrated`; activations unchanged.
- Review round 2 of artifact `75ce33e`: 84.3/100, `A`, 1 critical external operational block,
  `REJECTED / BLOQUEADO`. All local report corrections were resolved and no further local changes
  were requested. Deployment acceptance remains blocked exclusively on real VPS, systemd/reboot,
  Named Tunnel, and public E2E evidence; state `blocked`; 4 package activations used.
