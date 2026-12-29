"""The B&S Writer helper for the hosted page (GitHub Pages, Dec 2026).

The page runs this in the browser (Pyodide), over a copy of the project's text files that it read from GitHub into
memory (/project). It answers the same /api/... requests as the local helper, with the local helper's own code: a
request goes through server.Handler (its routing, its handlers, its errors), only without a socket. Generation, the
Images tab, Export and Unity are not part of the hosted page; the few calls that would reach Unity are switched off.

Every file the writer's code writes is recorded (touched()), so the page can commit exactly those to the user's branch.
"""
from __future__ import annotations

import builtins
import io
import json
import os
import shutil
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

PROJECT = "/project"
_ROOT = os.path.abspath(PROJECT)
_TOUCHED: set[str] = set()


# ---- recording writes ------------------------------------------------------------------------
def _mark(p) -> None:
    try:
        a = os.path.abspath(os.fspath(p))
    except TypeError:
        return
    rel = os.path.relpath(a, _ROOT)
    rel = rel.replace(os.sep, "/")
    if not rel.startswith("..") and not os.path.isabs(rel) and not rel.startswith("WriterDrafts/.history/"):   # never committed
        _TOUCHED.add(rel)


def _wrap(owner, name, which):
    """owner.name, recording the paths in its arguments that `which` picks."""
    orig = getattr(owner, name)

    def wrapper(*a, **k):
        for p in which(a, k):
            _mark(p)
        return orig(*a, **k)
    wrapper.__wrapped__ = orig
    setattr(owner, name, wrapper)


def _install_tracking() -> None:
    first = lambda a, k: a[:1]                       # noqa: E731
    first_two = lambda a, k: a[:2]                   # noqa: E731
    _wrap(Path, "write_text", first)
    _wrap(Path, "write_bytes", first)
    _wrap(Path, "unlink", first)
    _wrap(Path, "rename", first_two)
    _wrap(Path, "replace", first_two)
    _wrap(os, "remove", first)
    _wrap(os, "unlink", first)
    _wrap(os, "rename", first_two)
    _wrap(os, "replace", first_two)
    _wrap(shutil, "copyfile", lambda a, k: a[1:2])
    _wrap(shutil, "copy", lambda a, k: a[1:2])
    _wrap(shutil, "copy2", lambda a, k: a[1:2])
    _wrap(shutil, "move", first_two)
    orig_open = builtins.open

    def tracked_open(file, mode="r", *a, **k):
        if isinstance(mode, str) and any(c in mode for c in "wax+"):
            _mark(file)
        return orig_open(file, mode, *a, **k)
    tracked_open._bns_tracked = True
    builtins.open = tracked_open


def touched() -> list[str]:
    """The project files written, renamed or removed since the last call (paths from the project root)."""
    out = sorted(_TOUCHED)
    _TOUCHED.clear()
    return out


# ---- the helper, without a socket ---------------------------------------------------------------
APP = None


def setup(repo: str = PROJECT) -> dict:
    """Reads the project (in memory) and makes the helper's App around it. Returns the index's counts."""
    global APP, _ROOT
    _ROOT = os.path.abspath(repo)
    if not getattr(builtins.open, "_bns_tracked", False):
        _install_tracking()
    import draft_age as DA
    import image_gen as IG
    import server as S
    from bns_writer import Workspace

    DA.FILE_TIMES = False        # every file here was just written, whatever its date in the repository
    # Nothing reaches Unity from here: the page commits the files instead.
    IG._refresh_unity = lambda ws, files, what="": "Saved."
    Workspace.notify_unity = lambda self, files, log=print: None
    Workspace.unity_state = lambda self: {"open": False, "hosted": True}

    cfg = {"repo": repo, "drafts_dir": "WriterDrafts", "kobold_url": "", "retry_seconds": 0}
    app = object.__new__(S.App)
    app.cfg = cfg
    app.ws = Workspace(cfg)
    app.lock = threading.Lock()
    app.cancel = None
    app.job = None
    app.last_job = None
    app.ws_lock = threading.Lock()
    app.images = IG.ImageJobs(app)
    S.APP = app
    APP = app
    touched()                    # the index's own cache files are not the project's
    ix = app.ws.ix
    return {"paths": len(ix.paths), "events": len(ix.events), "nodes": len(ix.nodes), "leaders": len(ix.leaders),
            "countries": len(ix.countries), "problems": ix.problems[:20]}


class _Headers(dict):
    def get(self, key, default=None):          # the handler asks for "Content-Length", "Origin", "Host"
        return super().get(key, default)


def handle(method: str, path: str, body: str | None = None) -> str:
    """One request, as the local helper answers it: JSON {"status": code, "body": text}."""
    import server as S
    if path.split("?")[0] == "/api/status":
        ix = APP.ws.ix
        return json.dumps({"status": 200, "body": json.dumps({
            "version": S.VERSION, "hosted": True, "busy": False, "job": None,
            "counts": {"paths": len(ix.paths), "events": len(ix.events), "decisions": len(ix.decisions),
                       "nodes": len(ix.nodes), "leaders": len(ix.leaders)},
            "index_problems": ix.problems[:20]})})
    raw = (body or "").encode("utf-8")
    h = object.__new__(S.Handler)
    h.path = path
    h.headers = _Headers({"Host": "127.0.0.1", "Content-Length": str(len(raw))})
    h.rfile = io.BytesIO(raw)
    out: dict = {}

    def send(code, data, ctype):
        out["status"] = code
        out["body"] = data.decode("utf-8", errors="replace") if isinstance(data, (bytes, bytearray)) else str(data)
    h._send = send
    if method == "GET":
        h.do_GET()
    else:
        h.do_POST()
    if "status" not in out:
        out = {"status": 500, "body": json.dumps({"error": "no answer"})}
    return json.dumps(out)
