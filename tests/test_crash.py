"""An error that nobody catches ends up in jarvis.log, also before the log is set up and without a console."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).parents[1] / "src"


def _run(data: Path, *args: str, extra: Path | None = None) -> str:
    path = os.pathsep.join(str(p) for p in (extra, SRC) if p)
    subprocess.run([sys.executable, *args], env={**os.environ, "JARVIS_DATA_DIR": str(data), "PYTHONPATH": path},
                   capture_output=True, timeout=60, check=False)
    log = data / "jarvis.log"
    return log.read_text("utf-8") if log.exists() else ""


def test_an_error_while_jarvis_is_still_loading_is_written_down(tmp_path):
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "uvicorn.py").write_text("raise ImportError('half of it is missing, token=abcdef123456')")
    log = _run(tmp_path / "data", "-m", "jarvis", "--background", extra=broken)
    assert '"level":"CRITICAL"' in log and "ImportError: half of it is missing" in log and "__main__.py" in log
    assert "abcdef123456" not in log


def test_errors_in_a_thread_and_at_the_end_are_written_down_without_a_console(tmp_path):
    code = ("import sys, threading; from jarvis import crash; sys.stderr = None\n"
            "def quiet(): sys.exit(1)\n"
            "def loud(): return 1 / 0\n"
            "for f in (quiet, loud): t = threading.Thread(target=f, name=f.__name__); t.start(); t.join()\n"
            "raise ValueError('the end')")
    log = _run(tmp_path, "-c", code)
    assert log.count('"level":"CRITICAL"') == 1 and "ValueError: the end" in log
    assert log.count('"level":"ERROR"') == 1 and "loud" in log and "ZeroDivisionError" in log and "SystemExit" not in log
