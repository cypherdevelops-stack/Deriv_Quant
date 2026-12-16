"""Windows supervisor: install changed dependencies, migrate, and restart on Git updates."""

from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = Path(sys.executable)
REQUIREMENTS = ROOT / "requirements.txt"
STAMP = ROOT / ".requirements.sha256"
POLL_SECONDS = 3
PORT = os.getenv("PORT", "8000")


def run_checked(args: list[str]) -> None:
    subprocess.run(args, cwd=ROOT, check=True)


def requirements_digest() -> str:
    return hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()


def ensure_dependencies() -> bool:
    digest = requirements_digest()
    previous = STAMP.read_text(encoding="ascii").strip() if STAMP.exists() else ""
    if digest == previous:
        print("Requirements unchanged; skipping pip install.", flush=True)
        return False
    print("Requirements changed (or first run); installing packages...", flush=True)
    run_checked([str(PYTHON), "-m", "pip", "install", "-r", str(REQUIREMENTS)])
    STAMP.write_text(digest, encoding="ascii")
    return True


def apply_migrations() -> None:
    print("Checking and applying database migrations...", flush=True)
    run_checked([str(PYTHON), "-m", "backend.migrations", "upgrade"])


def git_revision() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
            capture_output=True, text=True,
        )
        return result.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def start_server() -> subprocess.Popen:
    return subprocess.Popen(
        [str(PYTHON), "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", PORT],
        cwd=ROOT,
    )


def stop_server(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def supervise() -> int:
    dependencies_changed = ensure_dependencies()
    apply_migrations()
    revision = git_revision()
    process = start_server()
    print(f"Deriv Quant is running at http://127.0.0.1:{PORT}", flush=True)
    try:
        while True:
            time.sleep(POLL_SECONDS)
            if process.poll() is not None:
                print(f"Server exited with code {process.returncode}; restarting...", flush=True)
                process = start_server()
                continue
            current_revision = git_revision()
            current_requirements = requirements_digest()
            if current_revision != revision or current_requirements != (STAMP.read_text(encoding="ascii").strip() if STAMP.exists() else ""):
                print("Application update detected; restarting the server...", flush=True)
                stop_server(process)
                dependencies_changed = ensure_dependencies()
                if dependencies_changed or current_revision != revision:
                    apply_migrations()
                revision = current_revision
                process = start_server()
                print(f"Deriv Quant restarted at http://127.0.0.1:{PORT}", flush=True)
    except KeyboardInterrupt:
        print("Stopping Deriv Quant...", flush=True)
        stop_server(process)
        return 0


if __name__ == "__main__":
    raise SystemExit(supervise())
