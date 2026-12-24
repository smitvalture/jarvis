"""Words that speech recognition typically gets wrong in this owner's work, put right before the model reads them."""

from __future__ import annotations

import re

_FIXES: tuple[tuple[re.Pattern[str], str], ...] = tuple((re.compile(p, re.IGNORECASE), r) for p, r in (
    (r"^((?:please |can you |could you )?(?:open|show)\b.{2,60}?),? (?:and|an|on|with) (?:the )?cursor\b", r"\1 in Cursor"),
    (r"\b(?:cloud|clod|clawed|claud|clot|klaud) code\b", "Claude Code"),
    (r"\b(ask|tell|let|give it to|use) (?:cloud|clod|clawed|claud|clot|klaud)\b", r"\1 Claude"),
    (r"\breact[- ]?(?:made of|negative|natives)\b", "React Native"),
    (r"\b(?:get|kit|git) (?:hub|hap)\b", "GitHub"),
    (r"\b(?:get|kit) (status|push|pull|commit|stash)\b", r"git \1"),
    (r"\b(?:meadow|metre|meter|metro) (bundler|server)\b", r"Metro \1"),
    (r"\bstart (?:the )?(?:meadow|metre|meter)\b", "start Metro"),
    (r"\bvalor(?:ent|and|end)\b", "Valorant"),
))


def put_right(text: str) -> str:
    for pattern, right in _FIXES:
        text = pattern.sub(right, text)
    return text
