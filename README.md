# SentinelFlow

Academic prototype for an adaptive API gateway, five simulated microservices, rate limiting, priority queuing, monitoring, and predictive failure-risk control.

## Backend Setup (Python 3.12)

The backend requires `Python >= 3.10` and **recommends Python 3.12** (targeted against Python 3.12.4) in a single virtual environment located at `SentinelFlow/.venv`.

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