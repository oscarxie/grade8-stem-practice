"""Start FastAPI and Vite together. Stop both with Ctrl+C."""

import shutil
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
VITE = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"


def main():
    node = shutil.which("node")
    if not node or not VITE.is_file():
        raise SystemExit("Install Node.js and run npm ci in frontend/ before starting the app.")
    if not (ROOT / "data" / "grade8.db").is_file():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_db.py")], cwd=ROOT, check=True)

    services = (
        ("FastAPI", [sys.executable, "-m", "uvicorn", "backend.main:app",
                     "--host", "127.0.0.1", "--port", "8000"], ROOT),
        ("Vite", [node, str(VITE)], FRONTEND),
    )
    processes = []
    try:
        for name, command, directory in services:
            processes.append((name, subprocess.Popen(command, cwd=directory)))
        print("Frontend  http://127.0.0.1:5173", flush=True)
        print("API docs  http://127.0.0.1:8000/docs", flush=True)
        while True:
            for name, process in processes:
                if (status := process.poll()) is not None:
                    print(f"{name} stopped (exit code {status}).", file=sys.stderr)
                    return status or 1
            time.sleep(0.25)
    except KeyboardInterrupt:
        return 0
    finally:
        for _, process in processes:
            if process.poll() is None:
                process.terminate()
        for _, process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
