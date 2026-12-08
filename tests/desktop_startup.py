"""Verify that a failed managed startup preserves the worker reason and leaves the desktop open."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def main():
    exe = Path(sys.argv[1]).resolve(strict=True)
    runtime = Path(sys.argv[2]).resolve()
    runtime.mkdir(parents=True, exist_ok=False)
    (runtime / "config.json").write_text('{"schema_version": 0}', encoding="utf-8")
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    desktop_log = runtime / "desktop.log"
    with desktop_log.open("wb") as output:
        process = subprocess.Popen([str(exe), "--start-worker", "--runtime", str(runtime)],
                                   env=environment, cwd=runtime, stdout=output, stderr=output)
        try:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"Desktop exited with code {process.returncode}")
                if "Unsupported local configuration" in desktop_log.read_text(encoding="utf-8", errors="replace"):
                    break
                time.sleep(.2)
            else:
                raise RuntimeError("Desktop did not display the worker's actual startup error")
            time.sleep(2.5)  # One more desktop reconnect interval must not start another worker.
            logs = list(runtime.glob("launch-*/stderr.log"))
            assert len(logs) == 1
            assert "Unsupported local configuration" in logs[0].read_text(encoding="utf-8")
            message = desktop_log.read_text(encoding="utf-8")
            assert "Worker log:" in message and str(logs[0]) in message
            assert process.poll() is None
            print(json.dumps({"passed": True, "worker_log": str(logs[0]), "desktop_log": str(desktop_log)}))
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    main()
