"""Whether a scene draft is older than the project's version of the scene (Dec 2026).

A draft starts from the project's text. When that text changes afterwards (edited in the project, or published from
somewhere else), publishing the draft would put the older text back. So the writer keeps, per scene, a mark of the
project's text the draft was made from (its base), and compares it with the project's text as it is now.

The base is a mark (see mark()), or "newer" / "maybe" for a draft that was already behind, or possibly behind, when the
writer first looked at it: such a draft stays marked while it is edited and saved, until the writer's user takes the
project's version, says the draft is fine, or publishes it anyway.

The first time, every draft there is gets a base (first_look): infer() works it out from the file dates and from the
copies in WriterDrafts/.history/project (the .yarn file as it was before each publish). A draft without a base after that
wasn't saved by this writer (it came with a git pull, say): if it differs from the project it is a "maybe".
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

from project_index import split_nodes

FILE_TIMES = True                 # off in the hosted page: the project there is a fresh copy, whose dates say nothing
MAYBE, NEWER = "maybe", "newer"
_LINE_TAG = re.compile(r"[ \t]+#line:\w+")
_STAMP = re.compile(r"\.(\d{8}-\d{6})$")
_lock = threading.RLock()         # the helper answers several requests at once


def norm(text: str | None) -> str:
    """The text without what doesn't matter: line endings, spaces at the end of a line, Unity's #line: tags."""
    text = (text or "").lstrip("\ufeff").replace("\r\n", "\n")
    return "\n".join(_LINE_TAG.sub("", l).rstrip() for l in text.split("\n")).strip()


def mark(text: str | None) -> str:
    return hashlib.sha1(norm(text).encode("utf-8")).hexdigest()[:16]


def _node_in(text: str, title: str) -> str | None:
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    n = {x["title"]: x for x in split_nodes(text)}.get(title)          # of two with the same title the last, as publishing does
    return "\n".join(text.split("\n")[n["start"]:n["end"] + 1]) if n else None


def project_text(ws, title: str) -> str | None:
    """The scene in the project as it is on disk this moment (the index can be a few seconds behind)."""
    meta = ws.ix.nodes.get(title)
    if not meta:
        return None
    f = ws.ix.dialogue / meta["file"]
    return _node_in(f.read_text(encoding="utf-8-sig", errors="replace"), title) if f.exists() else None


# ---- the bases ----------------------------------------------------------------------------------
def _file(ws) -> Path:
    return ws.history_dir / "scene_bases.json"


def _retry(work):
    """Windows refuses a file for a moment while another program (a virus scanner, a backup) has it open."""
    for wait in (0.05, 0.2, 0.5, None):
        try:
            return work()
        except FileNotFoundError:
            raise
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)


def _bases(ws) -> dict:
    with _lock:
        try:
            d = json.loads(_retry(lambda: _file(ws).read_text(encoding="utf-8")))
            if isinstance(d, dict):
                return d
        except (FileNotFoundError, ValueError):
            pass
        return first_look(ws)


def _write(ws, d: dict) -> None:
    f = _file(ws)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f.name + ".tmp")
    _retry(lambda: tmp.write_text(json.dumps(d, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8"))
    _retry(lambda: os.replace(tmp, f))


def record(ws, title: str, base: str | None = None) -> None:
    """Remembers what the scene's draft is based on (default: the project's text as it is now). The scene itself is already
    saved or published by then, so a file that can't be written only costs the warning."""
    base = base or mark(project_text(ws, title))
    with _lock:
        try:
            d = _bases(ws)
            if d.get(title) != base:
                _write(ws, {**d, title: base})
        except OSError as e:
            print(f"draft_age: couldn't note what the draft of {title} is based on: {e}")


def first_look(ws) -> dict:
    """Gives every draft there is a base, when there is no (readable) scene_bases.json yet."""
    d, copies = {}, {}
    for t in ws.scene_drafts():
        current = project_text(ws, t)
        if current is None:
            continue
        f = ws.scene_path(t)
        now = mark(current)
        same = mark(f.read_text(encoding="utf-8-sig", errors="replace")) == now
        d[t] = now if same else infer(ws, t, f, current, copies) or now
    _write(ws, d)
    return d


# ---- a draft's age ------------------------------------------------------------------------------
def _history(ws, title: str, copies: dict) -> list[tuple[float, str]]:
    """(time, the scene's text) in each copy the writer kept of the scene's file, the oldest first. copies: the ones read
    so far ({file: {title: text}}), as many scenes share a file."""
    f = ws.ix.dialogue / ws.ix.nodes[title]["file"]
    try:
        folder = ws.history_dir / "project" / f.relative_to(ws.repo).parent
    except ValueError:
        return []
    out = []
    for c in sorted(folder.glob(f"{f.stem}.*.yarn")) if folder.exists() else []:
        m = _STAMP.search(c.stem)
        if not m or c.stem[:m.start()] != f.stem:
            continue
        if c not in copies:
            text = c.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
            lines = text.split("\n")
            copies[c] = {n["title"]: norm("\n".join(lines[n["start"]:n["end"] + 1])) for n in split_nodes(text)}
        if title in copies[c]:
            out.append((_dt.datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").timestamp(), copies[c][title]))
    return out


def infer(ws, title: str, draft: Path, current: str, copies: dict) -> str | None:
    """For a draft without a base that differs from the project: NEWER (the project's scene changed after the draft was
    saved), MAYBE (its file did, and nothing shows that this scene didn't) or None (the project didn't change)."""
    if not FILE_TIMES:
        return None
    saved = draft.stat().st_mtime
    changed = (ws.ix.dialogue / ws.ix.nodes[title]["file"]).stat().st_mtime
    if changed <= saved:
        return None
    now, past = norm(current), _history(ws, title, copies)
    before = [x for t, x in past if t < int(saved)]
    after = [x for t, x in past if t >= int(saved)]
    return NEWER if any(x != now for x in after) else None if after and before and before[-1] == now else MAYBE


def age(ws, title: str, bases: dict | None = None) -> dict:
    """{now: the mark of the project's text, base: what the draft is based on, state: "none" (no draft), "same" (as in the
    project), "ok" (changed only by the draft), MAYBE or NEWER, saved: when the draft was saved, changed: when the
    project's file was (both in seconds)}"""
    current = project_text(ws, title)
    now = mark(current)
    f = ws.scene_path(title)
    out = {"now": now, "base": now, "state": "none", "saved": None, "changed": None}
    src = ws.ix.dialogue / ws.ix.nodes[title]["file"]
    if FILE_TIMES and src.exists():
        out["changed"] = src.stat().st_mtime
    if not f.exists() or current is None:
        return out
    if FILE_TIMES:
        out["saved"] = f.stat().st_mtime
    bases = _bases(ws) if bases is None else bases
    if mark(f.read_text(encoding="utf-8-sig", errors="replace")) == now:
        out["state"] = "same"
        if bases.get(title) != now:
            record(ws, title, now)       # whatever it was made from: from here on, any change in the project counts
        return out
    base = bases.get(title) or (MAYBE if FILE_TIMES else now)
    out["base"] = base
    out["state"] = "ok" if base == now else MAYBE if base == MAYBE else NEWER
    return out


def behind(ws) -> dict[str, str]:
    """The scenes whose draft is behind the project's version, or may be: {title: NEWER | MAYBE}"""
    out, bases = {}, _bases(ws)
    for t in ws.scene_drafts():
        if t in ws.ix.nodes:
            s = age(ws, t, bases)["state"]
            if s in (NEWER, MAYBE):
                out[t] = s
    return out


def refuse(ws, title: str, text: str, base: str | None, agreed: str | None) -> dict | None:
    """What publishing `text` should ask first, or None. agreed: the mark of the project's text the user already said yes
    to replacing (so a change made since then asks again)."""
    current = project_text(ws, title)
    if current is None:
        return None                     # not in the project (any more): publishing says so itself
    now = mark(current)
    base = base or age(ws, title)["base"]
    if base == now or agreed == now or mark(text) == now:
        return None
    may = base == MAYBE
    return {"state": MAYBE if may else NEWER, "now": now, "original": current,
            "message": f"The project's version of {title} {'may be' if may else 'is'} newer than this draft"
                       + (" (the scene's file changed after the draft was made, or the draft came from another computer)." if may
                          else ": it changed after the draft was made.")
                       + " Publishing puts the draft's older text in its place (the current file is backed up first)."}
