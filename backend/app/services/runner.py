"""Local runner: start one or all simulated services as child processes.

Usage (from backend/):
    ..\\.venv\\Scripts\\python.exe -m app.services.runner               # all five
    ..\\.venv\\Scripts\\python.exe -m app.services.runner --service query

If a port is already in use the runner reports it and exits; it never kills
other processes. It only terminates the children it started.
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Sequence

from .control import validate_control_secret
from .profiles import CANONICAL_SERVICE_KEYS, ServiceProfile, load_all_service_profiles

BACKEND_DIR = Path(__file__).resolve().parents[2]


def port_in_use(host: str, port: int, timeout: float = 0.5) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def build_service_command(profile: ServiceProfile) -> List[str]:
    return [
        sys.executable,
        "-m",
        "uvicorn",
        f"app.services.instances:{profile.key}_app",
        "--app-dir",
        str(BACKEND_DIR),
        "--host",
        profile.host,
        "--port",
        str(profile.port),
        "--log-level",
        "warning",
    ]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.services.runner")
    parser.add_argument(
        "--service",
        choices=[*CANONICAL_SERVICE_KEYS, "all"],
        default="all",
        help="service to start (default: all five)",
    )
    args = parser.parse_args(argv)

    profiles = load_all_service_profiles()
    try:
        validate_control_secret(os.environ.get("SENTINELFLOW_INTERNAL_CONTROL_SECRET"))
    except ValueError as exc:
        print(
            f"[runner] {exc} Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(32))"',
            file=sys.stderr,
        )
        return 1

    keys = list(CANONICAL_SERVICE_KEYS) if args.service == "all" else [args.service]

    busy = []
    for k in keys:
        prof = profiles[k]
        if port_in_use(prof.host, prof.port):
            busy.append((k, prof.port, "HTTP"))
        if prof.control_port is None:
            raise ValueError(f"Service '{k}' is missing control_port configuration.")
        if port_in_use(prof.control_host, prof.control_port):
            busy.append((k, prof.control_port, "internal control"))
    if busy:
        for key, port, kind in busy:
            print(f"[runner] {kind} port {port} for '{key}' is already in use; not starting.", file=sys.stderr)
        return 1

    procs = []
    try:
        for key in keys:
            proc = subprocess.Popen(build_service_command(profiles[key]))
            procs.append((key, proc))
            print(
                f"[runner] started {key} on {profiles[key].host}:{profiles[key].port} "
                f"(control {profiles[key].control_host}:{profiles[key].control_port}, pid {proc.pid})"
            )
        print("[runner] press Ctrl+C to stop")
        while True:
            time.sleep(1.0)
            for key, proc in procs:
                code = proc.poll()
                if code is not None:
                    print(f"[runner] '{key}' exited with code {code}; stopping the others.", file=sys.stderr)
                    return code or 1
    except KeyboardInterrupt:
        print("[runner] stopping...")
        return 0
    finally:
        for _, proc in procs:
            if proc.poll() is None:
                proc.terminate()
        for _, proc in procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())