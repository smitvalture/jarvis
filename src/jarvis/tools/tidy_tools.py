"""Sorting and renaming many files at once: one card that lists every file, and a way back.

Moves never overwrite, never leave the disk, and are written down before they happen, so they can be undone even
after a restart.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from .. import config
from ..policy import Tier, canonical, is_own_path, is_sensitive_path, is_system_path
from .registry import Args, ToolError, tool

MAX_FILES = 300
SHOWN = 40
KINDS = {
    "Pictures": "jpg jpeg png gif webp heic svg bmp tiff avif", "Videos": "mp4 mov mkv avi webm m4v",
    "Music": "mp3 wav flac m4a aac ogg", "Documents": "pdf doc docx txt md rtf odt pages xls xlsx csv numbers ppt pptx key",
    "Archives": "zip rar 7z tar gz tgz", "Installers": "exe msi dmg pkg apk aab ipa",
    "Code": "js jsx ts tsx json html css py java kt swift sql yml yaml xml sh ps1",
}
_KIND_OF = {ext: kind for kind, exts in KINDS.items() for ext in exts.split()}

Moves = list[tuple[Path, Path]]


def _folder(raw: str) -> Path:
    path = canonical(raw)
    if is_sensitive_path(path) or is_system_path(path):
        raise ToolError("That folder is off limits to Jarvis.")
    if not path.is_dir():
        raise ToolError(f"{path} is not a folder.")
    if (path / ".git").exists() or (path / "package.json").exists():
        raise ToolError(f"{path.name} is a software project; sorting its files would break it.")
    return path


def _files(folder: Path, pattern: str) -> list[Path]:
    found = [f for f in sorted(folder.glob(pattern or "*")) if f.parent == folder and f.is_file() and not f.is_symlink()
             and not f.name.startswith(".") and f.name.lower() not in {"desktop.ini", "thumbs.db"} and not is_sensitive_path(f)]
    if not found:
        raise ToolError(f"There are no files like that in {folder}.")
    if len(found) > MAX_FILES:
        raise ToolError(f"That would be {len(found)} files; {MAX_FILES} at once is the most. Narrow it down with a pattern.")
    return found


def _checked(moves: Moves) -> Moves:
    moves = [(a, b) for a, b in moves if a != b]
    if not moves:
        raise ToolError("There is nothing to change.")
    targets: set[str] = set()
    for source, target in moves:
        real = target.parent.resolve() / target.name  # a subfolder can be a link to somewhere else
        if is_own_path(source) or is_own_path(real) or is_sensitive_path(real) or is_system_path(real):
            raise ToolError(f"{target} is off limits to Jarvis. Nothing was changed.")
        key = os.path.normcase(str(target))
        only_case = os.path.normcase(str(source)) == key
        if key in targets or (target.exists() and not only_case):
            raise ToolError(f"{target.name} is already there. Nothing was changed.")
        targets.add(key)
    return moves


def _card(moves: Moves, folder: Path) -> str:
    def short(p: Path) -> str:
        return str(p.relative_to(folder)) if p.is_relative_to(folder) else str(p)

    rows = [f"{short(a)} → {short(b)}" for a, b in moves[:SHOWN]]
    more = [f"and {len(moves) - SHOWN} more"] if len(moves) > SHOWN else []
    return "\n".join([f"{len(moves)} files in {folder}. It can be undone.", *rows, *more])


def _log_path() -> Path:
    return config.DATA_DIR / "file_moves.json"


def _log() -> list[dict[str, Any]]:
    try:
        data = json.loads(_log_path().read_text("utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_log(entries: list[dict[str, Any]]) -> None:
    path = _log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(json.dumps(entries[-30:], ensure_ascii=False, indent=1), "utf-8")
    os.replace(part, path)


def _apply(moves: Moves, title: str) -> dict:
    moves = _checked(moves)
    entry = {"at": time.time(), "title": title, "undone": False, "moves": [[str(a), str(b)] for a, b in moves], "made": []}
    entries = _log()
    for target in {b.parent for _, b in moves}:
        if not target.exists():
            target.mkdir(parents=True)
            entry["made"].append(str(target))
    _write_log([*entries, entry])
    done = 0
    try:
        for source, target in moves:
            os.rename(source, target)
            done += 1
    except OSError as exc:
        entry["moves"] = entry["moves"][:done]
        _write_log([*entries, entry])
        raise ToolError(f"Stopped after {done} of {len(moves)} files: {exc.strerror or exc}. What was moved can be undone.") from exc
    return {"moved": done, "undo": "files_undo_moves"}


class SortArgs(Args):
    folder: str = Field(..., min_length=1, max_length=400, description="Folder to sort, e.g. ~/Downloads")
    by: Literal["kind", "month"] = Field("kind", description="kind: Pictures, Documents, … month: 2026-12, …")
    pattern: str = Field("*", max_length=80, description="Only files like this, e.g. *.png")


def _sort_plan(a: SortArgs) -> tuple[Path, Moves]:
    folder = _folder(a.folder)
    moves: Moves = []
    for f in _files(folder, a.pattern):
        name = (_KIND_OF.get(f.suffix.lower().lstrip("."), "Other") if a.by == "kind"
                else datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m"))
        moves.append((f, folder / name / f.name))
    return folder, _checked(moves)


def _classify_sort(a: SortArgs) -> tuple[Tier, str]:
    folder, moves = _sort_plan(a)
    return Tier.T3, _card(moves, folder)


@tool("files_sort", "Tidy up or sort a folder such as Downloads into subfolders by kind or month. Call it directly: the user sees every file on a card before anything moves.", SortArgs, Tier.T3,
      classify=_classify_sort, sensitive=True, summary=lambda a: f"Sort {a.folder} by {a.by}")
async def files_sort(a: SortArgs) -> dict:
    return await asyncio.to_thread(lambda: _apply(_sort_plan(a)[1], f"Sort {a.folder} by {a.by}"))


class RenameArgs(Args):
    folder: str = Field(..., min_length=1, max_length=400)
    pattern: str = Field("*", max_length=80, description="Which files, e.g. IMG_*.jpg")
    name: str = Field(..., min_length=1, max_length=120, description="New name. {n} is a number, {date} the file's date, "
                      "{name} its old name. Example: 'Goa trip {n}'. The ending stays.")


_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _rename_plan(a: RenameArgs) -> tuple[Path, Moves]:
    folder = _folder(a.folder)
    files = _files(folder, a.pattern)
    if _BAD_NAME.search(a.name):
        raise ToolError("A file name can't have these signs: < > : \" / \\ | ? *")
    if len(files) > 1 and "{n}" not in a.name and "{name}" not in a.name:
        a.name += " {n}"
    digits = max(2, len(str(len(files))))
    moves: Moves = []
    for i, f in enumerate(files, 1):
        new = (a.name.replace("{n}", str(i).zfill(digits)).replace("{name}", f.stem)
               .replace("{date}", datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d"))).strip(" .")
        if not new:
            raise ToolError("That name is empty.")
        moves.append((f, folder / (new + f.suffix)))
    return folder, _checked(moves)


def _classify_rename(a: RenameArgs) -> tuple[Tier, str]:
    folder, moves = _rename_plan(a)
    return Tier.T3, _card(moves, folder)


@tool("files_rename_many", "Rename many files in a folder with one pattern, e.g. photos to 'Goa trip 01'.", RenameArgs, Tier.T3,
      classify=_classify_rename, sensitive=True, summary=lambda a: f"Rename {a.pattern} in {a.folder}")
async def files_rename_many(a: RenameArgs) -> dict:
    return await asyncio.to_thread(lambda: _apply(_rename_plan(a)[1], f"Rename {a.pattern} in {a.folder}"))


class UndoArgs(Args):
    pass


def _last() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    entries = _log()
    for entry in reversed(entries):
        if not entry.get("undone") and entry.get("moves"):
            return entries, entry
    raise ToolError("There are no moved files to put back.")


def _classify_undo(a: UndoArgs) -> tuple[Tier, str]:
    _, entry = _last()
    return Tier.T2, f"Puts {len(entry['moves'])} files back where they were: {entry['title']}."


def _undo(a: UndoArgs) -> dict:
    entries, entry = _last()
    back, left = 0, []
    for old, new in reversed(entry["moves"]):
        source, target = Path(new), Path(old)
        same = os.path.normcase(old) == os.path.normcase(new)
        if not source.exists() or (target.exists() and not same) or not target.parent.is_dir():
            left.append(source.name)
            continue
        os.rename(source, target)
        back += 1
    for made in entry.get("made", []):
        try:
            os.rmdir(made)  # only when it is empty again
        except OSError:
            pass
    entry["undone"] = True
    _write_log(entries)
    return {"put_back": back, "left_where_they_are": left[:20]}


@tool("files_undo_moves", "Put the files of the last sorting or renaming back where they were.", UndoArgs, Tier.T2,
      classify=_classify_undo, summary=lambda a: "Put moved files back")
async def files_undo_moves(a: UndoArgs) -> dict:
    return await asyncio.to_thread(_undo, a)
