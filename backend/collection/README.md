# SentinelFlow M6 Independent Collection Orchestrator

Standalone local Python orchestrator for executing the approved M6 baseline data collection matrix from `SentinelFlow_M6_Experiment_Design.xlsx` without keeping Antigravity open.

## Prerequisites & Setup

1. Use the existing project virtual environment (`D:\Aun\SentinelFlow\.venv`). No additional packages beyond the backend environment (`httpx` + Python stdlib) are required.
2. Start the five simulated services and the FastAPI Gateway with Supabase `DATABASE_URL` and shared `SENTINELFLOW_INTERNAL_CONTROL_SECRET` in separate PowerShell terminals (see `backend/load_testing/README.md` and commands below).
3. Ensure `SentinelFlow_M6_Experiment_Design.xlsx` is at the repository root (`SentinelFlow/SentinelFlow_M6_Experiment_Design.xlsx`).

## Configuration

Optional environment variables (see `.env.collection.example`):

- `SENTINELFLOW_GATEWAY_URL` (default: `http://127.0.0.1:8000`)

## Usage (from `SentinelFlow\backend`)

- **Dry-run a campaign (validates workbook, makes zero API calls):**
  ```powershell
  D:\Aun\SentinelFlow\.venv\Scripts\python.exe -m collection.orchestrator --campaign qualification --dry-run
  ```
- **Run the qualification campaign:**
  ```powershell
  D:\Aun\SentinelFlow\.venv\Scripts\python.exe -m collection.orchestrator --campaign qualification
  ```
- **Run a limited batch (e.g., 5 runs):**
  ```powershell
  D:\Aun\SentinelFlow\.venv\Scripts\python.exe -m collection.orchestrator --campaign core --batch-size 5
  ```
- **Inspect current manifest status:**
  ```powershell
  D:\Aun\SentinelFlow\.venv\Scripts\python.exe -m collection.orchestrator --status
  ```
- **Resume safely after an interruption (`SIGINT`/`SIGTERM` or batch stop):**
  ```powershell
  D:\Aun\SentinelFlow\.venv\Scripts\python.exe -m collection.orchestrator --campaign qualification --resume
  ```

## Interruption & Resume Rules

- Pressing `Ctrl+C` (`SIGINT`) sends `POST /api/v1/experiments/{id}/stop` for the active experiment, waits up to `30s` for backend confirmation of a terminal state (`cancelled`), records it in `manifest.json` (`verified_complete=false`), and exits without starting another experiment.
- On `--resume`:
  1. The orchestrator reads `manifest.json` and reconciles **every** recorded `experiment_id` against the backend (`GET /api/v1/experiments/{id}`, `/results`, `/metrics`).
  2. Runs confirmed `completed` + `evidenceComplete=true` + valid `restorationStatus` + all 5 services paired are skipped.
  3. Runs confirmed `cancelled`, `failed`, or `incomplete` are **preserved as-is** (never marked successful and never silently retried), and `--resume` continues with the remaining unexecuted `run_id`s.
  4. If any experiment is still `starting`/`running`/`stopping` or marked `ambiguous=true` (e.g., after an unconfirmed HTTP timeout), `--resume` halts and requires manual inspection before continuing.

## Local Host Capacity Check During Qualification

On a resource-constrained laptop (e.g., 4-core i5 / 8 GB RAM), monitor `staleSampleCount` and `max_gap_s` in the qualification runs (especially `burst` at 60–80 users and `sustained_load` at 50–65 users). If `staleSampleCount > 0` or `evidenceComplete == false`, pause before running `core` (310 runs).
