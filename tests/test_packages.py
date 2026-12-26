"""Everything Jarvis imports comes along with it, and reading and making documents works with what comes along."""

import ast
import importlib.metadata
import re
import sys
from collections import namedtuple
from pathlib import Path

import psutil
import pytest

from jarvis import host
from jarvis.tools import REGISTRY, ToolError, file_processor_tools

ROOT = Path(__file__).resolve().parents[1]
# Used when they happen to be there; the code around them does without.
OPTIONAL = {"pytesseract", "paddleocr", "piper"}
WINDOWS = {"win32gui", "win32con", "win32process", "win32event", "win32com", "win32api", "win32crypt", "win32ui", "win32job",
           "win32clipboard", "pythoncom", "pywintypes", "winerror", "comtypes", "pycaw", "uiautomation", "winsound", "winreg"}


def test_every_package_jarvis_imports_is_installed_with_it():
    used = set()
    for file in (ROOT / "src/jarvis").rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text("utf-8"))):
            if isinstance(node, ast.Import):
                used |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                used.add(node.module.split(".")[0])
    locked = set(re.findall(r'^name = "(.+)"$', (ROOT / "uv.lock").read_text("utf-8"), re.MULTILINE))
    comes_from = importlib.metadata.packages_distributions()
    missing = {name for name in used - sys.stdlib_module_names - OPTIONAL - WINDOWS - {"jarvis"}
               if not {re.sub(r"[-_.]+", "-", d).lower() for d in comes_from.get(name, [])} & locked}
    assert not missing


async def test_documents_can_be_made_and_read(tmp_path):
    import docx
    import openpyxl
    import pptx

    (word := docx.Document()).add_paragraph("Hello from Word")
    word.save(tmp_path / "a.docx")
    (sheet := openpyxl.Workbook()).active.append(["Hello", "Excel"])
    sheet.save(tmp_path / "a.xlsx")
    (show := pptx.Presentation()).slides.add_slide(show.slide_layouts[0]).shapes.title.text = "Hello from PowerPoint"
    show.save(tmp_path / "a.pptx")
    convert = REGISTRY["file_convert"]
    await convert.handler(convert.validate({"path": str(tmp_path / "a.docx"), "to_format": "pdf"}))
    for name, words in (("a.docx", "from Word"), ("a.pdf", "from Word"), ("a.xlsx", "Excel"), ("a.pptx", "from PowerPoint")):
        assert words in file_processor_tools._extract(tmp_path / name)[1]


@pytest.mark.parametrize("hidden", [False, True])
def test_connections_are_listed_also_where_the_system_hides_the_others(monkeypatch, hidden):
    conn = namedtuple("conn", "status pid")

    class Mine:
        pid = 7

        def net_connections(self, kind):
            return [conn("LISTEN", None)]

    class Other(Mine):
        def net_connections(self, kind):
            raise psutil.AccessDenied

    def everything(kind):
        if hidden:
            raise psutil.AccessDenied
        return [conn("LISTEN", 7)]

    monkeypatch.setattr(psutil, "net_connections", everything)
    monkeypatch.setattr(psutil, "process_iter", lambda: [Other(), Mine()])
    monkeypatch.setattr(psutil, "Process", lambda pid: type("P", (), {"name": lambda self: "mine"})())
    found, note = host.connections()
    assert [(c.status, pid, name) for c, pid, name in found] == [("LISTEN", 7, "mine")] and bool(note) is hidden


async def test_a_song_with_a_colon_is_searched_and_a_refusal_is_said_plainly(monkeypatch):
    import yt_dlp

    asked = []

    def info(self, what, download):
        asked.append(what)
        if "gone" in what:
            raise yt_dlp.utils.DownloadError("ERROR: this video is private")
        return {"entries": [{"title": "Beats", "id": "x", "channel": "Someone", "duration": 61}]}

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", info)
    search = REGISTRY["music_search"]
    found = await search.handler(search.validate({"query": "lo-fi: beats"}))
    assert asked[0].startswith("ytsearch") and asked[0].split(":", 1)[1].startswith("lo-fi: beats")
    assert "Someone" in str(found) and "1:01" in str(found)
    with pytest.raises(ToolError, match="private"):
        await search.handler(search.validate({"query": "gone"}))
