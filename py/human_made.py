"""What in the game people made, and what AI made (Dec 2026).

Pictures (portraits, flags, super event pictures) and writing (scenes, paths' names and descriptions, events) all count as AI until they
are ticked Human Made. Only the ticked ones are kept, in WriterDrafts/human_made.json, the one file there that git doesn't ignore, so
that the hosted page has it too.

A picture is marked by its file under Resources (Art/CountryFlags/Flag_US.png), so everybody who uses it has the mark. Putting a
newly drawn picture in that file's place takes the mark off again (image_gen.put_in_game).
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

KINDS = ("images", "scenes", "paths", "events")
ABOUT = ("What people made. Everything not listed counts as AI: pictures by file under Resources, scenes by Yarn node, paths and "
         "events by id. Set with the Human Made tick in the B&S Writer.")
_ID = re.compile(r"[A-Za-z0-9_\-]{1,120}")
_IMAGE = re.compile(r"Art/[^\\:*?\"<>|]{1,200}\.(png|jpe?g)", re.I)
_LOCK = threading.Lock()


def file(ws) -> Path:
    return Path(ws.drafts_dir) / "human_made.json"


def _read(ws) -> dict[str, set]:
    """The ticked ones by kind. A file that can't be read is an error, not an empty list: writing over it would lose the marks."""
    f = file(ws)
    if not f.exists():
        return {k: set() for k in KINDS}
    try:
        doc = json.loads(f.read_text(encoding="utf-8-sig"))
        return {k: {str(x) for x in doc.get(k) or []} for k in KINDS}
    except (ValueError, AttributeError, TypeError) as e:
        raise ValueError(f"{f.name} can't be read ({e}); fix or remove it") from e


def _sorted(items) -> list[str]:
    return sorted(items, key=lambda s: (s.lower(), s))


def marks(ws) -> dict:
    return {k: _sorted(v) for k, v in _read(ws).items()}


def images(ws) -> set[str]:
    return _read(ws)["images"]


def _known(ws, kind: str, key: str) -> bool:
    if kind == "images":
        return bool(_IMAGE.fullmatch(key)) and ".." not in key and (Path(ws.ix.res) / key).is_file()
    return bool(_ID.fullmatch(key))        # a new path or event is in a draft only: any id will do


def set_mark(ws, kind: str, key: str, human: bool) -> dict:
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind}")
    if human and not _known(ws, kind, key):
        raise ValueError(f"nothing called {key}")
    with _LOCK:
        got = _read(ws)
        if (key in got[kind]) != human:
            (got[kind].add if human else got[kind].discard)(key)
            f = file(ws)
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"about": ABOUT, **{k: _sorted(got[k]) for k in KINDS}}, ensure_ascii=False, indent=1) + "\n",
                           encoding="utf-8", newline="\n")
            os.replace(tmp, f)
        return {k: _sorted(v) for k, v in got.items()}
