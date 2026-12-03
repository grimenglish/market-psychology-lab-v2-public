from __future__ import annotations

import subprocess
import sys
import time
import urllib.request


def main() -> int:
    command = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        "app.py",
        "--server.headless",
        "true",
        "--server.address",
        "127.0.0.1",
        "--server.port",
        "8502",
        "--browser.gatherUsageStats",
        "false",
    ]
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.time() + 20
        last_error = ""
        while time.time() < deadline:
            if process.poll() is not None:
                output = process.stdout.read() if process.stdout else ""
                print("STREAMLIT_EXITED", process.returncode, output[-4000:], flush=True)
                return 1
            try:
                with urllib.request.urlopen("http://127.0.0.1:8502/", timeout=2) as response:
                    body = response.read().decode("utf-8", errors="replace")
                    print(
                        "STREAMLIT_HTTP",
                        response.status,
                        len(body),
                        "<title>" in body,
                        flush=True,
                    )
                    return 0 if response.status == 200 else 1
            except Exception as exc:
                last_error = str(exc)
                time.sleep(0.5)
        print("STREAMLIT_TIMEOUT", last_error, flush=True)
        return 1
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


if __name__ == "__main__":
    raise SystemExit(main())
