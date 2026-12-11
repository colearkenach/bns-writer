"""Local helper for the B&S Writer page (and the SillyTavern extension that opens it).

Listens on 127.0.0.1 only. Reads the Unity project, builds prompts, talks to KoboldCpp, checks drafts,
and writes them to <repo>/WriterDrafts. It changes project files only when you press Apply (one scene)
or Export (paths, events, decisions), and backs up every file first.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import characters as CH  # noqa: E402
import countries as CO  # noqa: E402
import drafts as D  # noqa: E402
import image_gen as IG  # noqa: E402
from bns_writer import SKIP_MARK, Workspace, generate, load_config, make_plan  # noqa: E402
from llm_client import Cancelled, KoboldClient, KoboldError  # noqa: E402
from project_index import turn_to_date  # noqa: E402

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
WEB_FILES = {"index.html": "text/html", "panel.js": "text/javascript", "panel.css": "text/css"}
VERSION = "1.0.0"


class App:
    def __init__(self):
        self.cfg = load_config()
        self.ws = Workspace(self.cfg)
        self.lock = threading.Lock()          # one long job at a time (KoboldCpp runs one request anyway)
        self.cancel: threading.Event | None = None
        self.job: dict | None = None
        self.last_job: dict | None = None
        self.ws_lock = threading.Lock()
        self.images = IG.ImageJobs(self)       # the Images tab: one picture job at a time, apart from the writing jobs

    def kobold(self) -> KoboldClient:
        return KoboldClient(self.cfg["kobold_url"], self.cfg.get("retry_seconds", 180))

    def fresh(self) -> Workspace:
        """The workspace with the project index brought up to date. Checking for changes walks the project
        folders, so it is done at most every few seconds."""
        with self.ws_lock:
            now = time.time()
            if now - getattr(self, "_checked", 0) > 4:
                self.ws.reload()
                self._checked = time.time()
            return self.ws


APP: App | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = f"BnSWriter/{VERSION}"
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):
        pass

    # ---- security / CORS -------------------------------------------------------------
    def _origin(self):
        return self.headers.get("Origin")

    def _origin_ok(self) -> bool:
        origin = self._origin()
        if not origin or origin == "null":
            return origin is None
        return (urllib.parse.urlparse(origin).hostname or "") in LOCAL_HOSTS

    def _host_ok(self) -> bool:
        return (self.headers.get("Host") or "").rsplit(":", 1)[0] in LOCAL_HOSTS

    def _cors(self):
        origin = self._origin()
        if origin and self._origin_ok():
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Private-Network", "true")

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, code: int, msg: str):
        self._json({"error": msg}, code)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 40_000_000:      # reference pictures for the Images tab come as base64
            raise ValueError("request too large")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    # ---- routing ---------------------------------------------------------------------------
    def do_OPTIONS(self):
        self.send_response(204 if self._origin_ok() else 403)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if not self._host_ok():
            return self._error(403, "bad Host header")
        url = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        path = url.path
        try:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/ui/"):
                return self._static(path[4:])
            if not self._origin_ok():
                return self._error(403, "origin not allowed")
            if path == "/api/status":
                return self._json(self._status())
            if path == "/api/catalog":
                return self._json(self._catalog())
            if path == "/api/node":
                return self._node(q.get("title", ""))
            if path == "/api/drafts":
                return self._json({"drafts": APP.fresh().content_drafts()})
            if path == "/api/draft":
                return self._draft(q.get("name", ""))
            if path == "/api/tree":
                return self._tree(q.get("leader", ""), q.get("draft", ""))
            if path == "/api/item":
                return self._item(q.get("id", ""))
            if path == "/api/unity":
                return self._json(APP.ws.unity_state())
            if path == "/api/country":
                return self._country(q.get("iso", ""))
            if path == "/api/job":
                return self._job(int(q.get("since", "0") or 0))
            if path == "/api/characters":
                return self._characters()
            if path == "/api/character":
                ws = APP.fresh()
                return self._json(CH.read(Path(ws.ix.res), q.get("key", ""), APP.images.art.fresh().sprites))
            if path == "/api/countries":
                return self._countries()
            if path == "/api/country/info":
                ws = APP.fresh()
                return self._json(CO.read_country(Path(ws.ix.res), q.get("iso", ""), self._refs()))
            if path == "/api/character/pictures":
                return self._json({"files": CH.pictures(Path(APP.ws.ix.res), q.get("what", "portrait"))})
            if path.startswith("/api/images/"):
                return self._images_get(path[len("/api/images/"):], q)
            return self._error(404, "not found")
        except FileNotFoundError as e:
            return self._error(404, f"not found: {e}")
        except ValueError as e:
            return self._error(400, str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._error(500, f"{type(e).__name__}: {e}")

    def do_POST(self):
        if not self._host_ok():
            return self._error(403, "bad Host header")
        if not self._origin_ok():
            return self._error(403, f"origin {self._origin()} is not allowed (only pages on this PC)")
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self._body()
            if path == "/api/generate":
                return self._generate(body)
            if path == "/api/cancel":
                if APP.cancel:
                    APP.cancel.set()
                    APP.kobold().abort()
                return self._json({"ok": True})
            if path == "/api/check":
                return self._check(body)
            if path == "/api/save":
                return self._save(body)
            if path == "/api/apply-scene":
                return self._apply_scene(body)
            if path == "/api/export":
                return self._export(body)
            if path == "/api/publish":
                return self._publish(body)
            if path == "/api/prompt":
                return self._prompt(body)
            if path == "/api/parse":
                blocks, probs = D.parse(str(body.get("text") or ""))
                return self._json({"blocks": [D.block_to_json(b) for b in blocks], "problems": [p.to_dict() for p in probs]})
            if path == "/api/character/save":
                return self._character_save(body)
            if path == "/api/character/new":
                return self._character_new(body)
            if path == "/api/country/save":
                return self._country_save(body)
            if path == "/api/unified/save":
                return self._unified_save(body)
            if path == "/api/unified/new":
                return self._unified_new(body)
            if path == "/api/edit-draft":
                return self._json(APP.fresh().add_edits(body.get("ids") or [], body.get("draft") or None))
            if path == "/api/draft/rename":
                return self._rename(body)
            if path == "/api/draft/export-flag":
                return self._export_flag(body)
            if path == "/api/draft/delete":
                return self._delete(body)
            if path == "/api/open-folder":
                return self._open_folder(body)
            if path.startswith("/api/images/"):
                return self._images_post(path[len("/api/images/"):], body)
            return self._error(404, "not found")
        except IG.ImageError as e:
            return self._error(409, str(e))
        except CH.CharacterError as e:
            return self._error(400, str(e))
        except FileNotFoundError as e:
            return self._error(404, f"not found: {e}")
        except ValueError as e:
            return self._error(400, str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._error(500, f"{type(e).__name__}: {e}")

    # ---- handlers --------------------------------------------------------------------------
    def _static(self, name: str):
        if name not in WEB_FILES:
            return self._error(404, "not found")
        self._send(200, (HERE / "web" / name).read_bytes(), WEB_FILES[name] + "; charset=utf-8")

    def _status(self) -> dict:
        ws = APP.ws
        k = APP.kobold().status()
        ix = ws.ix
        return {
            "version": VERSION, "repo": str(ws.repo), "drafts_dir": str(ws.drafts_dir),
            "kobold": {**k, "url": APP.cfg["kobold_url"]}, "busy": APP.job is not None,
            "job": {k2: APP.job[k2] for k2 in ("id", "kind", "label")} if APP.job else None,
            "counts": {"paths": len(ix.paths), "events": len(ix.events), "decisions": len(ix.decisions),
                       "nodes": len(ix.nodes), "leaders": len(ix.leaders)},
            "index_problems": ix.problems[:20],
        }

    def _catalog(self) -> dict:
        ws = APP.fresh()
        ix = ws.ix
        countries = []
        for iso, c in sorted(ix.countries.items(), key=lambda kv: kv[1]["name"]):
            leaders = []
            for key in ix.country_leaders(iso):
                ldr = ix.leaders[key]
                leaders.append({"key": key, "name": ldr["name"], "paths": len(ix.leader_paths.get(key, [])),
                                "iso": ix.iso_of_leader(key)})
            countries.append({"iso": iso, "tag": c["tag"], "name": c["name"], "leaders": leaders,
                              "events": len(ix.country_events(iso)), "decisions": len(ix.country_decisions(iso))})
        # Breakaway states (their ISO is a leader asset) for events and decisions
        breakaways = sorted(i for i in ix.isos if "_" in i)
        return {"countries": countries, "breakaways": breakaways, "scenes": ws.scene_catalog()}

    def _node(self, title: str):
        ws = APP.fresh()
        ix = ws.ix
        original = ix.node_text(title)
        if original is None:
            return self._error(404, f"no node {title}")
        meta = ix.nodes[title]
        draft_path = ws.scene_path(title)
        draft = draft_path.read_text(encoding="utf-8-sig") if draft_path.exists() else None
        path = ix.paths.get(title)
        info = None
        if path:
            info = {"id": path["id"], "name": path["name"], "description": path["description"], "notes": path["notes"],
                    "date": turn_to_date(path["turn"]), "leader": ix.path_leader.get(title)}
        out = {"title": title, "file": meta["file"], "original": original, "draft": draft, "draft_file": str(draft_path),
               "path": info}
        if draft:
            out["problems"] = [p.to_dict() for p in ws.check_scene(title, draft)]
        return self._json(out)

    def _draft(self, name: str):
        ws = APP.fresh()
        f = ws.content_path(name)
        if not f.exists():
            return self._json({"name": name, "exists": False, "text": ""})
        text = f.read_text(encoding="utf-8-sig")
        _b, probs = ws.check_content(text, f.name)
        return self._json({"name": f.name, "exists": True, "text": text, "file": str(f),
                           "problems": [p.to_dict() for p in probs]})

    def _tree(self, leader: str, draft_text: str):
        ws = APP.fresh()
        ix = ws.ix
        key = ix.resolve_leader(leader)
        if not key:
            return self._error(404, f"no leader {leader}")
        nodes = [{"id": p["id"], "name": p["name"], "x": p["x"], "y": p["y"], "date": turn_to_date(p["turn"]),
                  "needs": p["needs"], "draft": False} for p in ix.leader_tree(key)]
        # Paths for this leader in the drafts
        for d in ws.content_drafts():
            text = ws.content_path(d["name"]).read_text(encoding="utf-8-sig", errors="replace")
            blocks, _p = D.parse(text)
            for b in blocks:
                if b.kind != "PATH" or ix.resolve_leader(b.get("leader")) != key:
                    continue
                import re
                m = re.match(r"^\(?\s*(-?\d+)\s*[, ]\s*(-?\d+)", b.get("position"))
                if not m:
                    continue
                nodes.append({"id": b.id, "name": b.get("name"), "x": int(m.group(1)), "y": int(m.group(2)),
                              "date": b.get("available"), "needs": [D._path_list(v) for _ln, v in b.all("needs")],
                              "draft": d["name"]})
        return self._json({"leader": key, "name": ix.leaders[key]["name"], "paths": nodes})

    def _item(self, id_: str):
        """An existing item: its text (for the old view), the block the forms use (as an edit) and the draft that
        already edits it, if one does."""
        ws = APP.fresh()
        ix = ws.ix
        if id_ in ix.paths:
            out = {"id": id_, "kind": "path", "text": D.path_to_text(ix.paths[id_], ix, scene=True),
                   "edit_text": D.path_to_text(ix.paths[id_], ix, edit=True), "leader": ix.path_leader.get(id_)}
        elif id_ in ix.events:
            e = ix.events[id_]
            out = {"id": id_, "kind": "event", "text": D.event_to_text(e), "edit_text": D.event_to_text(e, edit=True),
                   "super": e["super"], "country": D.event_country(e)}
        elif id_ in ix.decisions:
            out = {"id": id_, "kind": "decision", "text": D.decision_to_text(ix.decisions[id_]),
                   "edit_text": D.decision_to_text(ix.decisions[id_], edit=True)}
        else:
            return self._error(404, f"nothing called {id_}")
        blocks, _p = D.parse(out["edit_text"])
        out["block"] = D.block_to_json(blocks[0]) if blocks else None
        out["edit_in"] = ws.edit_draft_of(id_)
        out["edit_draft"] = ws.content_path(ws.clean_name(f"{ws.edit_iso(id_)} edits")).name
        return self._json(out)

    # ---- Character Editor
    def _characters(self):
        ws = APP.fresh()
        res = Path(ws.ix.res)
        return self._json({"characters": CH.list_all(res, APP.images.art.fresh().sprites),
                           "ideologies": CH.ideologies(res)})

    def _character_done(self, files: list[str]) -> str:
        APP.images.art.invalidate()
        APP._checked = 0          # the project index (leaders) re-reads on the next request
        return IG._refresh_unity(APP.ws, files, "the change")

    def _character_save(self, body: dict):
        ws = APP.fresh()
        key = str(body.get("key") or "")
        r = CH.save(ws, key, body.get("values") or {})
        if r["changed"]:
            r["unity"] = self._character_done([r["file"]])
        r["character"] = CH.read(Path(ws.ix.res), key, APP.images.art.fresh().sprites)
        return self._json(r)

    def _character_new(self, body: dict):
        ws = APP.fresh()
        r = CH.create(ws, body)
        r["unity"] = self._character_done(r["created"])
        r["character"] = CH.read(Path(ws.ix.res), r["key"], APP.images.art.fresh().sprites)
        return self._json(r)

    # ---- Countries tab (Dec 2026): country assets and Unified Names
    def _refs(self) -> "CO.Refs":
        return CO.Refs(Path(APP.ws.ix.res), APP.images.art.fresh().sprites)

    def _countries(self):
        ws = APP.fresh()
        res = Path(ws.ix.res)
        refs = self._refs()
        return self._json({"countries": CO.list_countries(res, refs), "unified": CO.list_unified(res, refs),
                           "wars": sorted(ws.ix.wars), "ideologies": CH.ideologies(res)})

    def _country_save(self, body: dict):
        ws = APP.fresh()
        iso = str(body.get("iso") or "")
        refs = self._refs()
        r = CO.save_country(ws, iso, body.get("values") or {}, refs)
        if r["changed"]:
            r["unity"] = self._character_done([r["file"]])
        r["country"] = CO.read_country(Path(ws.ix.res), iso, refs)
        return self._json(r)

    def _unified_save(self, body: dict):
        ws = APP.fresh()
        name = str(body.get("id") or "")
        refs = self._refs()
        r = CO.save_unified(ws, name, body.get("values") or {}, refs)
        if r["changed"]:
            r["unity"] = self._character_done([r["file"]])
        r["unified"] = CO.read_unified(Path(ws.ix.res), name, refs)
        return self._json(r)

    def _unified_new(self, body: dict):
        ws = APP.fresh()
        name = str(body.get("id") or "")
        refs = self._refs()
        r = CO.create_unified(ws, name, body.get("values") or {}, refs)
        r["unity"] = self._character_done(r["created"])
        r["unified"] = CO.read_unified(Path(ws.ix.res), name, refs)
        return self._json(r)

    def _country(self, iso: str):
        ix = APP.fresh().ix
        if iso not in ix.isos:
            return self._error(404, f"unknown country {iso}")
        base = iso.split("_")[0]
        events = [{"id": e["id"], "title": e["title"], "super": e["super"],
                   "date": turn_to_date(e["first"]) if e["first"] > 1 else ""} for e in ix.country_events(base)]
        if iso != base:
            events = [e for e in events if e["id"].startswith(iso) or iso in (ix.events[e["id"]]["owner"],)] or events
        decisions = [{"id": d["id"], "title": d["title"], "date": d["leader"].split("/")[-1] if d["leader"] else ""}
                     for d in ix.country_decisions(base)]
        return self._json({"iso": iso, "events": events, "decisions": decisions})

    def _job(self, since: int):
        job = APP.job or APP.last_job
        if not job:
            return self._json({"job": None})
        out = {k: v for k, v in job.items() if k != "text"}
        out["text_len"] = len(job["text"])
        out["text"] = job["text"][since:] if since <= len(job["text"]) else job["text"]
        return self._json({"job": out})

    def _check(self, body: dict):
        ws = APP.fresh()
        if body.get("kind") == "scene":
            probs = ws.check_scene(body["title"], body.get("text", ""))
        else:
            _b, probs = ws.check_content(body.get("text", ""), body.get("name") or None)
        return self._json({"problems": [p.to_dict() for p in probs]})

    def _save(self, body: dict):
        ws = APP.fresh()
        text = body.get("text", "")
        if not text.strip():
            raise ValueError("nothing to save")
        if body.get("kind") == "scene":
            f = ws.scene_path(body["title"])
            backup = ws.save_text(f, text)
            probs = ws.check_scene(body["title"], text)
        else:
            f = ws.content_path(body["name"])
            backup = ws.save_text(f, text)
            _b, probs = ws.check_content(text, f.name)
        return self._json({"saved_to": str(f), "name": f.name, "backup": str(backup) if backup else None,
                           "problems": [p.to_dict() for p in probs]})

    def _apply_scene(self, body: dict):
        ws = APP.fresh()
        title, text = body["title"], body.get("text", "")
        probs = ws.check_scene(title, text)
        errors = [p for p in probs if p.severity == "error"]
        if errors and not body.get("force"):
            return self._json({"applied": False, "problems": [p.to_dict() for p in probs],
                               "message": f"{len(errors)} error(s): fix them first (or apply anyway)"})
        ws.save_text(ws.scene_path(title), text)
        import exporter
        res = exporter.Exporter(ws.ix, ws.drafts_dir).apply_node(title, text)
        try:
            unity = ws.notify_unity([res["file"]], log=lambda m: None)
        except Exception as e:  # noqa: BLE001 - the scene is written either way
            unity = {"ok": False, "message": f"couldn't reach Unity: {e}", "log": [], "errors": []}
        return self._json({"applied": True, **res, "unity": unity, "unity_state": ws.unity_state(),
                           "problems": [p.to_dict() for p in probs]})

    def _prompt(self, body: dict):
        ws = APP.fresh()
        plan = make_plan(ws, body)
        text = "\n\n".join(f"===== {m['role']} =====\n{m['content']}" for m in plan.messages())
        return self._json({"prompt": text, "chars": len(text), "used": plan.used, "examples": plan.examples})

    def _rename(self, body: dict):
        ws = APP.fresh()
        old, new = ws.content_path(body["old"]), ws.content_path(body["new"])
        if not old.exists():
            raise ValueError(f"no draft {body['old']}")
        if new.exists():
            raise ValueError(f"a draft called {new.name} already exists")
        old.rename(new)
        return self._json({"name": new.name})

    def _export_flag(self, body: dict):
        ws = APP.fresh()
        f = ws.content_path(body["name"])
        text = f.read_text(encoding="utf-8-sig")
        lines = [l for l in text.split("\n") if l.strip() != SKIP_MARK]
        if not body.get("export"):
            lines.insert(0, SKIP_MARK)
        ws.save_text(f, "\n".join(lines))
        return self._json({"name": f.name, "export": bool(body.get("export"))})

    def _delete(self, body: dict):
        """Moves a draft into .history (never deletes it)."""
        ws = APP.fresh()
        f = ws.content_path(body["name"])
        if not f.exists():
            raise ValueError(f"no draft {body['name']}")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = ws.history_dir / "Content" / f"{f.stem}.removed-{stamp}{f.suffix}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        f.rename(dest)
        return self._json({"moved_to": str(dest)})

    def _open_folder(self, body: dict):
        ws = APP.ws
        target = {"scenes": ws.scenes_dir, "history": ws.history_dir}.get(body.get("which"), ws.content_dir)
        target.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(target))  # noqa: S606 - opens Explorer on the drafts folder only
        return self._json({"opened": str(target)})

    # ---- pictures (image_gen.py) ------------------------------------------------------------------
    def _png(self, f: Path):
        ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(f.suffix.lower())
        if not ctype:
            return self._error(404, "not a picture")
        return self._send(200, f.read_bytes(), ctype)

    def _images_get(self, what: str, q: dict):
        imgs = APP.images
        kind, target = q.get("kind", ""), q.get("target", "")
        if what == "status":
            return self._json(imgs.status())
        if what == "targets":
            APP.fresh()
            return self._json(IG.targets(APP, kind, q.get("iso", ""), q.get("needs") == "1", q.get("q", ""),
                                         q.get("super", ""), q.get("who", ""), q.get("has_art") == "1"))
        if what == "target":
            APP.fresh()
            return self._json({"info": IG.target_info(APP, kind, target)})
        if what == "job":
            job = imgs.job or imgs.last
            return self._json({"job": imgs._public(job) if job else None})
        if what == "preview":
            data = imgs.preview
            if not data or not imgs.job:
                return self._error(404, "no preview")
            return self._send(200, data, "image/png" if data[:4] == b"\x89PNG" else "image/jpeg")
        if what == "list":
            g = imgs.gallery()
            return self._json({"images": g.list(kind, target), "folder": str(g.folder(kind, target))})
        if what == "file":
            g = imgs.gallery()
            name = q.get("name", "")
            f = g.thumb(kind, target, name) if q.get("thumb") else g.file(kind, target, name, q.get("variant", ""))
            return self._png(f)
        if what == "refs":
            return self._json({"refs": imgs.gallery().list_refs(kind, target)})
        if what == "art-list":
            # The game's pictures in one Art folder (flags by default), for reference pictures.
            folder = q.get("folder", "CountryFlags")
            d = (Path(APP.ws.ix.res) / "Art" / folder).resolve()
            if (Path(APP.ws.ix.res) / "Art").resolve() not in d.parents or not d.is_dir():
                return self._error(404, f"no Art folder {folder}")
            files = sorted(f.name for f in d.iterdir() if f.suffix.lower() in (".png", ".jpg", ".jpeg"))
            return self._json({"folder": f"Art/{folder}", "files": files})
        if what == "ref-file":
            return self._png(imgs.gallery().ref_file(kind, target, q.get("name", "")))
        if what == "current":
            # The picture the game uses now (only files under Assets/Resources/Art).
            rel = q.get("file", "")
            art = (Path(APP.ws.ix.res) / "Art").resolve()
            f = (Path(APP.ws.ix.res) / rel).resolve()
            if art not in f.parents or not f.exists():
                return self._error(404, f"no picture {rel}")
            return self._png(f)
        return self._error(404, "not found")

    def _images_post(self, what: str, body: dict):
        imgs = APP.images
        if what == "prompt":
            APP.fresh()
            return self._json(IG.build_prompt(APP, body))
        if what == "draw":
            return self._json({"job": imgs.start(body)})
        if what == "flag-ok":
            # Marks a leader's flag (shared with the nation, or none) as fine, or undoes it.
            APP.fresh()
            return self._json(IG.mark_flags_ok(APP, [str(body.get("target") or "")], bool(body.get("undo"))))
        if what == "ref":
            # An uploaded reference picture (base64, or a data: URL from the page).
            import base64
            raw = str(body.get("data") or "")
            raw = raw.split(",", 1)[1] if raw.startswith("data:") else raw
            try:
                data = base64.b64decode(raw, validate=True)
            except Exception as e:  # noqa: BLE001
                raise ValueError("the picture didn't arrive whole; try again") from e
            name = imgs.gallery().save_ref(body.get("kind", ""), body.get("target", ""), data, body.get("filename", ""))
            return self._json({"name": name})
        if what == "stop":
            imgs.stop()
            return self._json({"ok": True})
        if what == "delete":
            imgs.gallery().delete(body.get("kind", ""), body.get("target", ""), body.get("name", ""))
            return self._json({"ok": True})
        if what == "use":
            APP.fresh()
            return self._json(IG.put_in_game(APP, body))
        if what == "start-comfy":
            cst = imgs.comfy().status()
            if cst["up"]:
                return self._json({"message": "ComfyUI is already running."})
            if cst.get("stuck"):
                return self._json({"message": "ComfyUI is already open but not answering. Find its window (\"ComfyUI "
                                              "(close to stop)\" on the taskbar), click into it and press Esc."})
            return self._json({"message": IG.start_comfy(imgs.icfg)})
        if what == "free":
            imgs.comfy().free()
            return self._json({"message": "Asked ComfyUI to unload its models and free the GPU."})
        if what in ("unload-chat", "load-chat"):
            # The chat model (KoboldCpp) off while drawing, so ComfyUI has the GPU (kobold_ctl).
            import kobold_ctl
            url = APP.cfg["kobold_url"]
            if what == "unload-chat":
                if APP.job is not None:
                    raise ValueError("The writer is generating with the chat model; wait for it to finish (or stop it).")
                return self._json({"message": kobold_ctl.unload(url)})
            if imgs.job is not None:
                raise ValueError("A picture is being drawn; load the chat model when it has finished.")
            return self._json({"message": kobold_ctl.load(url, imgs.comfy().free)})
        if what == "open-folder":
            g = imgs.gallery()
            target = g.folder(body["kind"], body.get("target", "")) if body.get("kind") else g.root
            if not target.exists():
                target = g.root
            target.mkdir(parents=True, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(str(target))  # noqa: S606 - opens Explorer on the picture folder only
            return self._json({"opened": str(target)})
        return self._error(404, "not found")

    # ---- long jobs (streamed as ndjson) ---------------------------------------------------------
    def _stream_start(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self._cors()
        self.end_headers()

    def _run_job(self, job: dict, work):
        if not APP.lock.acquire(blocking=False):
            return self._error(409, "something is already running; stop it first")
        cancel = threading.Event()
        APP.cancel = cancel
        job.update({"id": int(time.time() * 1000), "text": "", "log": [], "running": True, "result": None})
        APP.job = job
        self._stream_start()
        client = {"gone": False}

        def emit(event: dict):
            if event["type"] == "token":
                job["text"] += event["text"]
            elif event["type"] == "text":
                job["text"] = event["text"]
            elif event["type"] in ("status", "error"):
                job["log"].append(event.get("message", ""))
            elif event["type"] == "prompt":
                job["prompt"] = event
            if client["gone"]:
                return
            try:
                self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                client["gone"] = True   # the page was closed: keep going, the result is saved

        final = None
        try:
            final = {"type": "done", **work(emit, cancel)}
        except Cancelled:
            final = {"type": "cancelled"}
        except (KoboldError, ValueError, RuntimeError) as e:
            final = {"type": "error", "message": str(e)}
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            final = {"type": "error", "message": f"{type(e).__name__}: {e}"}
        finally:
            job["running"] = False
            job["result"] = final
            APP.last_job = job
            APP.job = None
            APP.cancel = None
            APP.lock.release()
        emit(final)

    def _generate(self, body: dict):
        kind = body.get("kind")
        label = body.get("title") or body.get("leader") or body.get("iso") or body.get("draft") or ""
        job = {"kind": kind, "label": f"{kind} {label}".strip(), "request": body}

        def work(emit, cancel):
            return generate(APP.ws, body, on_event=emit, cancel=cancel)
        return self._run_job(job, work)

    def _export(self, body: dict):
        job = {"kind": "export", "label": "export"}

        def work(emit, cancel):
            res = APP.ws.export(overwrite_scenes=bool(body.get("overwrite_scenes")),
                                compile_check=body.get("compile", True) is not False,
                                log=lambda m: emit({"type": "status", "message": m}))
            return {"export": res}
        return self._run_job(job, work)

    def _publish(self, body: dict):
        job = {"kind": "export", "label": "publish to Unity"}

        def work(emit, cancel):
            res = APP.ws.publish(overwrite_scenes=bool(body.get("overwrite_scenes")),
                                 compile_check=body.get("compile", True) is not False,
                                 log=lambda m: emit({"type": "status", "message": m}), cancel=cancel)
            return {"export": res}
        return self._run_job(job, work)


class ExclusiveServer(ThreadingHTTPServer):
    """On Windows, Python's servers set SO_REUSEADDR, which lets a second helper bind the same port silently (and
    answer requests with old code). Bind exclusively instead, so a second copy reports the port is taken."""
    allow_reuse_address = False

    def server_bind(self):
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve(port: int | None = None) -> int:
    global APP
    print("Reading the Blood and Soil project (the first time after a restart can take a minute)...", flush=True)
    APP = App()
    port = port or int(APP.cfg.get("helper_port", 5057))
    try:
        httpd = ExclusiveServer(("127.0.0.1", port), Handler)
    except OSError as e:
        print(f"Could not listen on 127.0.0.1:{port} ({e}). Is the helper already running?", file=sys.stderr)
        return 1

    def warm():
        # Parses the project into the per-file caches (a few seconds, in the background), so the first change after
        # a start re-reads only what changed, and builds the Images tab's picture index before it is first asked for.
        APP.ws.ix.warm()
        APP.images.art.fresh()
    threading.Thread(target=warm, name="warm-caches", daemon=True).start()
    httpd.daemon_threads = True
    k = APP.kobold().status()
    ix = APP.ws.ix
    print(f"B&S Writer helper {VERSION} on http://127.0.0.1:{port}")
    print(f"  project : {APP.ws.repo} ({len(ix.paths)} paths, {len(ix.events)} events, {len(ix.decisions)} decisions, "
          f"{len(ix.nodes)} Yarn nodes)")
    print(f"  drafts  : {APP.ws.drafts_dir}")
    print(f"  KoboldCpp {APP.cfg['kobold_url']}: " + (f"up, {k['model']} ({k['ctx']} ctx)" if k["up"] else "not reachable yet"))
    print("Open SillyTavern > Extensions (magic wand) > B&S Writer, or this address in a browser. Ctrl+C to stop.", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if APP.cancel:
            APP.cancel.set()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(serve(int(sys.argv[1]) if len(sys.argv) > 1 else None))
