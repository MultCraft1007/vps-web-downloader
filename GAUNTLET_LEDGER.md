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
