"""Style checks from the game's Docs/Style/Style_Guide.md: dramatic closers ("mic drops") and real-world fate notes.

The checks are crude on purpose: they catch the common shapes, and the checker reports them as warnings (path and
event text) or notes (scene lines) so a sentence that carries real information can stay.
"""
from __future__ import annotations

import re

# (pattern on the last sentence, what to call it). Case-insensitive unless the name says "opener".
SHAPES = [
    (r"\b(is|are|was|were|has been|have been|sits?|sat|stands?|stood) (still )?(watching|waiting|listening)\b",
     "someone watching, waiting or listening"),
    (r"\b(nobody|no one)\b.*\b(asked|knows?|knew|has said|had said|says|said|moved|spoke)\b", "nobody asked / knows / said"),
    (r"\b(were|was|have|has|had) (not|never) (been )?asked\b", "nobody asked"),
    (r"\bcalls? (it|him|her|them|this|that)\b|\bcalled (it|him|her|them)\b", "X calls it Y"),
    (r"^Now\b", "the 'now he has to...' reversal (opener)"),
    (r"^There (is|are|was|were) no\b", "There is no X (opener)"),
    (r"\bnothing (left )?to lose\b|\b(has|had) always known\b|\bmeans to have the rest\b", "ominous close"),
    (r"\b(roughly in that order|it turns out)\b|,? for now\W*$|,? yet\W*$", "wry aside"),
    (r"^(So|Nor|Neither) (does|do|did|is|are|was|were|has|have|had|will|would|can|could)\b", "'So does X' echo (opener)"),
    (r"\?\W*$", "rhetorical question"),
    (r"(\.\.\.|…)\W*$", "trailing ellipsis"),
    (r"\s(—|–|-)\s[^—–]{1,40}$", "dash twist"),
]
FATE = re.compile(r"\breal[- ]life\b|\bin (our|real) (history|world|timeline)\b|\bhistorically,|\bin reality\b", re.I)
_ABBR = r"(?<!\bDr)(?<!\bSt)(?<!\bMr)(?<!\bMrs)(?<!\bGen)(?<!\bCol)(?<!\bLt)(?<!\bNo)(?<!\b[A-Z])"


def sentences(text: str) -> list[str]:
    parts = re.split(_ABBR + r"(?<=[.!?])[\"”']?\s+(?=[\"“'(]?[A-Z0-9])", text.strip())
    return [p for p in parts if p.strip()]


def ending_issues(text: str, *, short_closer: bool = True) -> list[str]:
    """What is wrong with the endings of a text (each paragraph's last sentence), as short messages."""
    out = []
    if FATE.search(text or ""):
        out.append("a real-world history note ('real life', 'in our history'): the game has its own history; "
                   "put research in the design note instead")
    for para in (text or "").split("\n"):
        ss = sentences(para)
        if not ss:
            continue
        last = ss[-1].strip()
        for rx, name in SHAPES:
            flags = 0 if "opener" in name else re.I
            if re.search(rx, last, flags):
                out.append(f"ends on a dramatic closer ({name.replace(' (opener)', '')}): \"{last[:90]}\". End when "
                           "the information ends: cut it, or state the fact it hints at plainly")
                break
        else:
            if short_closer and len(ss) >= 2:
                n, prev = len(last.split()), len(ss[-2].split())
                if n <= 5 and prev >= 3 * n:
                    out.append(f"ends on a short closer after a longer sentence: \"{last[:90]}\". Cut it unless "
                               "the player would miss the information")
    return out


def dialogue_text(line: str) -> str | None:
    """The spoken text of a 'Name: text' line, or None for narration."""
    m = re.match(r"^\s*([^:<>#\[\]{}]{1,60}?):\s+(.*)$", line)
    return m.group(2) if m else None
