"""Words that speech recognition typically gets wrong in this owner's work, put right before the model reads them."""

from __future__ import annotations

import re
from difflib import SequenceMatcher, get_close_matches

from .work import spelled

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
    (r"^((?:what(?:'s| is)|how(?:'s| is)|check) my) (?:thing|think|pink|pin|pain|pig|king)((?: right now| now| today| like)?[.?!]?)$", r"\1 ping\2"),
))

_PHRASE = (r"(?:stop(?: (?:it|that|talking|speaking|listening))?|quiet|enough|silence|shush|hush|shut up|be quiet|never ?mind|"
           r"that's enough|you can stop|go to sleep|that'?s (?:all|it)|that will be all|goodbye|bye)")
_AROUND = r"(?:ok|okay|please|hey|jarvis|just|now|no|oh|uh|um|well|alright|all right|then|for now|thanks|thank you)"
_STOP = re.compile(rf"^(?:(?:{_AROUND}|{_PHRASE}) )*{_PHRASE}(?: (?:{_AROUND}|{_PHRASE}))*$")


def is_stop(text: str) -> bool:
    """"Stop" on its own: end what is being said or done, and the conversation. "Stop the music" is a request like any other."""
    plain = " ".join(re.sub(r"[^a-z0-9']+", " ", text.lower().replace("’", "'")).split())
    return _STOP.match(plain) is not None


def stops_over(text: str, spoken: str) -> bool:
    """"Stop" said into Jarvis's own voice: the loudspeaker is in the same recording ("light rain and the wind stop").
    Not when Jarvis itself just said "stop", or a word that is easily heard as it ("stock", "top")."""
    said = re.findall(r"[a-z]{3,}", spoken.lower())
    return ("stop" in re.findall(r"[a-z]+", text.lower()) and is_echo(text, spoken)
            and not get_close_matches("stop", said, cutoff=0.66))


_AGREE = r"(?:yes|yeah|yep|yup|ok|okay|(?<!m )sure|alright|all right|of course)"  # "I'm sure" is no second yes
_ACT = (r"(?:go ?a ?head|go for it|do (?:it|that)|please do|you (?:can|may)|proceed|i ?a?m sure|click (?:it|that|yes)"
        r"|(?:allow|approved?|confirm(?:ed)?)(?: (?:it|that))?)")
_ALWAYS = r"(?:always(?: (?:allow|today))?)"
_ASIDE = r"(?:please|hey|jarvis|and|then|now|just|with it|today|thanks|thank you)"
_CONSENT = re.compile(rf"(?:(?:{_AGREE}|{_ACT}|{_ALWAYS}|{_ASIDE})(?: |$))+")
_REFUSAL = re.compile(r"(?:no|nope|dont|do not|not now|cancel|stop|deny|never mind)"
                      r"(?: (?:no|dont|do it|do that|it|that|not now|cancel|never mind|thanks|thank you|please|jarvis))*")


def answer(text: str) -> str:
    """What somebody says to a card that is waiting: "no", "yes" (one word, easily overheard in a room), "clearly" ("yes, go
    ahead": nobody says that by chance), "always" ("yes, always"), or "" when it is anything else. Every word has to fit:
    "yes, but only the first one" is no yes."""
    plain = " ".join(re.sub(r"[^a-z]+", " ", re.sub("['’]", "", text.lower())).split())
    if _REFUSAL.fullmatch(plain):
        return "no"
    if not _CONSENT.fullmatch(plain):
        return ""
    agree, act, always = (re.search(rf"\b{p}\b", plain) for p in (_AGREE, _ACT, _ALWAYS))
    if always:
        return "always" if " " in plain else ""
    return "clearly" if agree and act else "yes" if agree or act else ""


_NOTHING = frozenset({"", "you", "thank you", "thanks for watching", "thank you for watching", "hmm", "hm", "mm", "mhm", "uh", "um", "ah", "oh"})


def is_nothing(text: str) -> bool:
    """What speech recognition makes of a cough or a chair, and sounds that ask for nothing."""
    return re.sub(r"[^a-z ]", "", text.lower()).strip() in _NOTHING


def is_echo(text: str, spoken: str, near: bool = False) -> bool:
    """The microphone picked up Jarvis's own voice: at least half of the words are ones it was just saying.
    `near`: or almost, because a scrap of it is easily misheard ("By noon" as "Bye Nick")."""
    said, heard = (re.findall(r"[a-z0-9]+", t.lower().replace("'", "")) for t in (spoken, text))
    own = sum(bool(w in said or near and get_close_matches(w, said, 1, 0.8)) for w in heard)
    return bool(heard) and bool(said) and own * 2 >= len(heard)


_NODS = frozenset({
    "yeah", "yes", "yep", "yup", "ok", "okay", "right", "sure", "i", "see", "uh", "um", "huh", "cool", "nice",
    "great", "good", "wow", "aha", "got", "it", "alright", "all", "oh", "ah", "ha", "haha", "thanks", "thank", "you",
    "really", "interesting",
})


def interrupts(text: str, spoken: str) -> bool:
    """Said while Jarvis was talking: does it want something? Not a cough, an "mhm" or "okay", or Jarvis's own words. Its
    own come in the same order, so "what about Sunday?" counts although it has just said "Sunday"."""
    said, heard = (re.findall(r"[a-z0-9]+", t.lower().replace("'", "")) for t in (spoken, text))
    # A hum is written in many ways: "mhm", "MHN", "hmm".
    if is_nothing(text) or all(w in _NODS or not w.strip("hmn") for w in heard):
        return False
    runs = SequenceMatcher(None, said, heard, autojunk=False).get_matching_blocks()
    return sum(r.size for r in runs if r.size >= min(2, len(heard))) * 2 < len(heard)


def put_right(text: str, projects: list[str] | None = None) -> str:
    for pattern, right in _FIXES:
        text = pattern.sub(right, text)
    if projects:  # "AV" is how Whisper writes a project called Ayvee
        plain = {re.sub(r"[^a-z0-9]", "", p.lower()): p for p in projects}
        text = re.sub(r"\b[A-Z]{2,4}\b", lambda m: plain.get(spelled(m[0]), m[0]), text)
    return text
