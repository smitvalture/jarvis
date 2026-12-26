"""Pictures of the screen, and reading the text in them on this computer."""

from __future__ import annotations

import base64
import io
import logging
import threading
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

_ocr_lock = threading.Lock()


def capture_screen(monitor: int = 0, region: tuple[int, int, int, int] | None = None) -> bytes:
    """Capture a screenshot as PNG bytes. region=(left, top, width, height)."""
    import mss

    with mss.mss() as sct:
        if region:
            mon = {"left": region[0], "top": region[1], "width": region[2], "height": region[3]}
        elif monitor == 0:
            mon = sct.monitors[0]
        else:
            mon = sct.monitors[min(monitor, len(sct.monitors) - 1)]
        img = sct.grab(mon)
        return bytes(mss.tools.to_png(img.rgb, img.size))


@dataclass(frozen=True)
class Picture:
    """What the model gets to see, next to the text of a tool result. Not JSON on purpose: whoever would write it into the
    database, a log or a message to a window gets an error instead."""
    data: str = field(repr=False)  # a JPEG as base64
    to: frozenset[str] = frozenset()  # the providers outside this computer that the user agreed to; nobody else gets it


LONG_EDGE = 1568  # Claude makes anything larger smaller itself


def for_model(image: bytes) -> str:
    from PIL import Image

    with Image.open(io.BytesIO(image)) as opened:
        small = opened.convert("RGB")
    small.thumbnail((LONG_EDGE, LONG_EDGE))
    out = io.BytesIO()
    small.save(out, "JPEG", quality=85)
    return base64.b64encode(out.getvalue()).decode()


def ocr_local(image_bytes: bytes, lang: str = "eng") -> str:
    """Extract text from an image using local OCR (Tesseract or EasyOCR fallback)."""
    with _ocr_lock:
        try:
            from PIL import Image
            import pytesseract
            img = Image.open(io.BytesIO(image_bytes))
            return str(pytesseract.image_to_string(img, lang=lang)).strip()
        except ImportError:
            pass

        try:
            import easyocr
            reader = easyocr.Reader(["en"], gpu=True, verbose=False)
            results = reader.readtext(image_bytes)
            return "\n".join(r[1] for r in results).strip()
        except ImportError:
            pass

        try:
            from paddleocr import PaddleOCR
            ocr = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
            from PIL import Image
            import numpy as np
            img = Image.open(io.BytesIO(image_bytes))
            arr = np.array(img)
            result = ocr.ocr(arr, cls=True)
            lines = []
            for block in (result or []):
                for line in (block or []):
                    if line and len(line) > 1:
                        lines.append(str(line[1][0]))
            return "\n".join(lines).strip()
        except ImportError:
            pass

    return "(no OCR engine available — install pytesseract, easyocr, or paddleocr)"
