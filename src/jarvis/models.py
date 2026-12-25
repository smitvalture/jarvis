"""Model files that are fetched once and checked against the fingerprint of the copy that was tested here."""

from __future__ import annotations

import hashlib
import logging
import os
import time
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

HUB = "https://huggingface.co/"
Files = dict[str, tuple[str, str]]  # name on disk -> (path on Hugging Face, sha256)


def ready(folder: Path, files: Files) -> bool:
    return all((folder / name).is_file() for name in files)


def fetch(folder: Path, files: Files) -> None:
    """Download what is missing. A file only gets its real name once it is complete and is the right one."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, (remote, sha) in files.items():
        target = folder / name
        if target.is_file():
            continue
        for old in folder.glob(name + "*.part"):  # left behind when Jarvis was closed in the middle of it
            if time.time() - old.stat().st_mtime > 600:
                old.unlink(missing_ok=True)
        part = target.with_name(f"{name}.{os.getpid()}.part")  # two copies of Jarvis must not write the same file
        try:
            with urllib.request.urlopen(HUB + remote, timeout=60) as r, part.open("wb") as out:
                while chunk := r.read(1 << 20):
                    out.write(chunk)
            with part.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != sha:
                    raise RuntimeError(f"{name} did not arrive as expected")
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
        log.info("fetched %s", name)
