"""Errors that nobody catches go to jarvis.log. Windows starts Jarvis without a console, so they used to leave no trace.

`__main__` loads this before anything else, because a half-updated library fails while the rest is still being loaded.
Crashes outside Python are not handled here: Windows and macOS keep their own reports of those.
"""

from __future__ import annotations

import sys
import threading
import time
import traceback
from typing import Any

from .config import LOG_PATH


def write(level: str, text: str, more: str = "") -> None:
    """One entry in jarvis.log, in its usual form, without the logging that may not be set up yet."""
    try:
        from .secrets import redact

        more = redact(more)
    except ImportError:
        pass  # Jarvis can't have read a secret yet
    at = time.time()
    stamp = f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(at))},{int(at % 1 * 1000):03d}"
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as log:
            log.write(f'{{"ts":"{stamp}","level":"{level}","logger":"jarvis.crash","msg":{text!r}}}\n{more}')
    except OSError:
        pass  # nowhere to write to


def _at_the_end(kind: type[BaseException], error: BaseException, trace: Any) -> None:
    if not issubclass(kind, KeyboardInterrupt):
        write("CRITICAL", "Jarvis stopped because of an error", "".join(traceback.format_exception(kind, error, trace)))
    sys.__excepthook__(kind, error, trace)


def _in_a_thread(args: threading.ExceptHookArgs) -> None:
    if args.exc_type is not SystemExit:
        write("ERROR", f"the thread {args.thread.name if args.thread else '?'} ended because of an error",
              "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
    threading.__excepthook__(args)


sys.excepthook, threading.excepthook = _at_the_end, _in_a_thread
