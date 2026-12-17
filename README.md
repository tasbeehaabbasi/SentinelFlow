# SentinelFlow

Academic prototype for an adaptive API gateway, five simulated microservices, rate limiting, priority queuing, monitoring, and predictive failure-risk control.

## Backend Setup (Python >= 3.10)

The backend requires `Python >= 3.10`, recommends `Python 3.12.4`, and is also verified on `Python 3.14.6` (with `asyncpg 0.32.0`) in a single virtual environment located at `SentinelFlow/.venv`.

### 1. Create the Virtual Environment

From the project root (`SentinelFlow/`):

```powershell
# Using Python 3.12 (adjust path to your Python 3.12 executable if needed)
& "C:\Users\AUN RIZVI\anaconda3\python.exe" -m venv .venv
```

### 2. Install Backend Dependencies

From the project root (`SentinelFlow/`):

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".\backend[dev]"
```

### 3. Run Backend Tests

Run `pytest` from `SentinelFlow/backend/` so `backend/pyproject.toml` (`pythonpath = ["."]`, `testpaths = ["tests"]`) is used:

```powershell
cd backend

# Gateway tests (including Token Bucket & Priority Queue DSA tests)
..\.venv\Scripts\python.exe -m pytest tests/gateway -v

# Simulated microservices tests
..\.venv\Scripts\python.exe -m pytest tests/services -v

# Complete backend test suite
..\.venv\Scripts\python.exe -m pytest -v
```

### 4. Run Services, Gateway, and Locust Load Tests

See [`backend/load_testing/README.md`](backend/load_testing/README.md) for the complete Windows PowerShell startup guide (all five simulated services on `127.0.0.1:8001`–`8005`, the FastAPI Gateway on `127.0.0.1:8000`, and Locust on `http://127.0.0.1:8089`).