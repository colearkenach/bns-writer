"""Blood and Soil writer: drafts scenes, paths, events and decisions with the local model (KoboldCpp),
checks them against the Unity project, and exports them into the project's content pipeline.

  python bns_writer.py --serve                          the helper behind the page (Start BnS Writer.bat)
  python bns_writer.py --scene TR_Inonu_Opposition --brief "..."
  python bns_writer.py --paths TR/TR_Inonu --count 3 --brief "a railway branch"
  python bns_writer.py --events TR --count 2 --brief "..."
  python bns_writer.py --decisions TR --leader TR/TR_Inonu --brief "..."
  python bns_writer.py --check "C:/.../WriterDrafts/Content/TR events.txt"
  python bns_writer.py --export [--overwrite-scenes] [--no-compile]
  python bns_writer.py --publish [--overwrite-scenes] [--no-compile]   (export, then Build Country Content in Unity)
  python bns_writer.py --build-lorebook                 SillyTavern lorebook from Docs/
  python bns_writer.py --install                        SillyTavern extension, plugin, lorebook, co-writer card

Drafts live in <repo>/WriterDrafts (outside Assets, so Unity never imports a draft):
  Content/*.txt          paths, events and decisions (the ## PATH / ## EVENT / ## DECISION format)
  Scenes/<file>/<node>.yarn   rewritten scenes
  .history/              every earlier version of a draft, and every project file before the writer changed it
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import draft_age as DA  # noqa: E402
import drafts as D  # noqa: E402
import exporter as X  # noqa: E402
import guide as G  # noqa: E402
import prompts  # noqa: E402
import scene_narration as NA  # noqa: E402
import scene_prompts as SP  # noqa: E402
import unity_bridge as UB  # noqa: E402
from llm_client import Cancelled, KoboldClient, KoboldError  # noqa: E402
from project_index import ProjectIndex, split_nodes  # noqa: E402
from yarn_check import check_node  # noqa: E402
import scene_writer as SW_  # noqa: E402
import yarn_colons  # noqa: E402

SKIP_MARK = "// export: no"
BRIDGE_REL = "Assets/Editor/WriterBridge.cs"     # where Publish installs the Unity bridge


def load_config() -> dict:
    cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
    local = HERE / "config.local.json"
    if local.exists():
        cfg.update(json.loads(local.read_text(encoding="utf-8")))
    return cfg


class Workspace:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or load_config()
        self.repo = Path(self.cfg["repo"])
        self.drafts_dir = self.repo / self.cfg.get("drafts_dir", "WriterDrafts")
        self.content_dir = self.drafts_dir / "Content"
        self.scenes_dir = self.drafts_dir / "Scenes"
        self.history_dir = self.drafts_dir / ".history"
        self.ix: ProjectIndex | None = None
        self.reload()

    def reload(self) -> None:
        """Brings the index up to date: kept as it is when no file it reads changed (it used to be read again from
        cache/ every time, Dec 2026), else rebuilt, parsing only the files that changed."""
        if self.ix is None:
            self.ix = ProjectIndex(self.repo)
            return
        walked = self.ix.check()
        if walked:
            self.ix = ProjectIndex(self.repo, walked)

    # ---- content drafts ----------------------------------------------------------------
    @staticmethod
    def clean_name(name: str) -> str:
        name = (name or "").replace("\\", "/").split("/")[-1].strip()
        name = re.sub(r'[<>:"|?*\x00-\x1f]', "", name)
        if not name:
            raise ValueError("empty draft name")
        if not name.lower().endswith(".txt"):
            name += ".txt"
        return name

    def content_path(self, name: str) -> Path:
        return self.content_dir / self.clean_name(name)

    def content_drafts(self) -> list[dict]:
        out = []
        if self.content_dir.exists():
            for f in sorted(self.content_dir.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True):
                text = f.read_text(encoding="utf-8-sig", errors="replace")
                kinds = {}
                for m in re.finditer(r"(?mi)^\s*#{1,4}\s*(EDIT\s+)?(PATH|EVENT|DECISION)\b", text):
                    k = ("EDIT " if m.group(1) else "") + m.group(2).upper()
                    kinds[k] = kinds.get(k, 0) + 1
                out.append({"name": f.name, "kinds": kinds, "export": SKIP_MARK not in text,
                            "modified": _dt.datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M")})
        return out

    def new_draft_name(self, iso: str, kind: str, brief: str) -> str:
        words = re.findall(r"[A-Za-z0-9]+", brief)[:5]
        stem = f"{iso} {kind}" + (" - " + " ".join(words) if words else "")
        name = self.clean_name(stem[:70])
        k = 2
        while self.content_path(name).exists():
            name = self.clean_name(f"{stem[:66]} {k}")
            k += 1
        return name

    def save_text(self, path: Path, text: str, *, crlf: bool = False) -> Path | None:
        """Saves a draft; an existing version goes to .history first. Returns the backup path."""
        body = text.replace("\r\n", "\n")
        if crlf:
            body = body.replace("\n", "\r\n")
        data = body.encode("utf-8")
        backup = None
        if path.exists():
            old = path.read_bytes()
            if old == data:
                return None
            stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            rel = path.relative_to(self.drafts_dir)
            backup = self.history_dir / rel.parent / f"{rel.stem}.{stamp}{rel.suffix}"
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(old)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return backup

    def draft_context(self, exclude: str | None = None) -> D.DraftContext:
        ctx = D.DraftContext()
        for f in sorted(self.content_dir.glob("*.txt")) if self.content_dir.exists() else []:
            if exclude and f.name == exclude:
                continue
            text = f.read_text(encoding="utf-8-sig", errors="replace")
            if SKIP_MARK in text:
                continue
            blocks, _p = D.parse(text)
            ctx.add(blocks, f.name)
        return ctx

    def edit_iso(self, id_: str) -> str:
        ix = self.ix
        if id_ in ix.paths:
            return ix.iso_of_leader(ix.path_leader.get(id_, "")).split("_")[0] or id_.split("_")[0]
        if id_ in ix.events:
            return D.event_country(ix.events[id_]) or id_.split("_")[0]
        if id_ in ix.decisions:
            return ix.decisions[id_]["iso"] or id_.split("_")[0]
        return id_.split("_")[0]

    def edit_draft_of(self, id_: str) -> str | None:
        """The content draft that already has an '## EDIT ... id' block for this item, if any."""
        if not self.content_dir.exists():
            return None
        for f in sorted(self.content_dir.glob("*.txt")):
            text = f.read_text(encoding="utf-8-sig", errors="replace")
            if id_ not in text:
                continue
            blocks, _p = D.parse(text)
            if any(b.edit and b.id == id_ for b in blocks):
                return f.name
        return None

    def add_edits(self, ids: list[str], draft: str | None = None) -> dict:
        """Copies existing paths, events or decisions into an edit draft (default '<ISO> edits.txt').
        Items already being edited in some draft are left where they are."""
        import edits as E
        ids = [i for i in dict.fromkeys(ids) if i]
        if not ids:
            raise ValueError("nothing to edit")
        already: dict[str, str] = {}
        if self.content_dir.exists():
            for f in self.content_dir.glob("*.txt"):
                blocks, _p = D.parse(f.read_text(encoding="utf-8-sig", errors="replace"))
                for b in blocks:
                    if b.edit and b.id in ids:
                        already[b.id] = f.name
        todo = [i for i in ids if i not in already]
        name = self.clean_name(draft or f"{self.edit_iso(ids[0])} edits")
        path = self.content_path(name)
        text, done = E.edit_blocks_text(self.ix, todo)
        missing = [i for i in todo if i not in done]
        if done:
            old = path.read_text(encoding="utf-8-sig") if path.exists() else (
                f"// Edits to existing content. Change any field; Check lists what each block will change.\n"
                f"// Export turns the changes into fixes that Build Country Content applies to the assets.\n")
            self.save_text(path, old.rstrip("\n") + "\n\n" + text + "\n")
        open_name = name if done or not already else already[ids[0]]
        return {"name": open_name, "added": done, "already": already, "missing": missing}

    def check_content(self, text: str, name: str | None = None) -> tuple[list[D.Block], list]:
        name = self.clean_name(name) if name else ""
        return D.check(text, self.ix, self.draft_context(exclude=name), source=name)

    # ---- scene drafts ---------------------------------------------------------------------
    def scene_path(self, title: str) -> Path:
        meta = self.ix.nodes.get(title)
        if not meta:
            raise ValueError(f"no node {title} in the project")
        rel = Path(meta["file"]).with_suffix("")
        return self.scenes_dir / rel / f"{title}.yarn"

    def scene_drafts(self) -> set[str]:
        if not self.scenes_dir.exists():
            return set()
        return {f.stem for f in self.scenes_dir.rglob("*.yarn")}

    def check_scene(self, title: str, text: str) -> list:
        original = self.ix.node_text(title)
        return check_node(text, self.ix, expect_title=title, original=original)

    def scene_catalog(self) -> list[dict]:
        """Countries -> files -> nodes, with whether each node is still developer notes."""
        drafts, old = self.scene_drafts(), DA.behind(self)
        by_tag: dict[str, list] = {}
        for yf in self.ix.yarn_files:
            nodes = []
            for t in yf["nodes"]:
                n = self.ix.nodes.get(t, {})
                state = "notes" if n.get("dev_notes") and n.get("prose", 0) <= 2 else ("written" if n.get("prose") else "empty")
                path = self.ix.paths.get(t)
                nodes.append({"title": t, "state": state, "draft": t in drafts, "old": old.get(t, ""),
                              "name": path["name"] if path else ""})
            by_tag.setdefault(yf["tag"], []).append({"file": yf["file"], "nodes": nodes})
        out = []
        for tag, files in sorted(by_tag.items()):
            iso = self.ix.tag_to_iso.get(tag, tag)
            name = self.ix.countries.get(iso, {}).get("name", tag)
            out.append({"tag": tag, "iso": iso, "name": name, "files": files})
        return out

    # ---- export --------------------------------------------------------------------------
    def export(self, *, overwrite_scenes: bool = False, compile_check: bool = True, log=print) -> dict:
        self.reload()
        items, skipped, problems = [], [], []
        ctx_all = self.draft_context()
        for f in sorted(self.content_dir.glob("*.txt")) if self.content_dir.exists() else []:
            text = f.read_text(encoding="utf-8-sig", errors="replace")
            if SKIP_MARK in text:
                skipped.append({"draft": f.name, "reason": "marked 'export: no'"})
                continue
            others = D.DraftContext()
            for name, (kind, src) in ctx_all.ids.items():
                if src != f.name:
                    others.ids[name] = (kind, src)
            others.flags_set = ctx_all.flags_set
            others.nodes = ctx_all.nodes
            blocks, probs = D.check(text, self.ix, others, source=f.name)
            bad = {p.block for p in probs if p.severity == "error"}
            if any(p.severity == "error" and not p.block for p in probs):
                bad |= {b.id for b in blocks}
            for b in blocks:
                if b.id in bad:
                    skipped.append({"draft": f.name, "id": b.id, "reason": "; ".join(
                        p.message for p in probs if p.block == b.id and p.severity == "error")[:300]})
                else:
                    items.append((b, f.name))
            problems += [{**p.to_dict(), "draft": f.name} for p in probs if p.severity == "error"]
        ex = X.Exporter(self.ix, self.drafts_dir)
        story = self.ix.assets / "Editor" / "Story"
        before = {n: (story / n).read_bytes() if (story / n).exists() else None for n in (X.LEADER_FILE, X.WORLD_FILE)}
        result = ex.export(items, overwrite_scenes=overwrite_scenes)
        result["skipped"] = skipped
        result["compile"] = None
        if compile_check and any((story / n).exists() for n in before):
            ok, msg = X.compile_check(self.repo, log=log)
            result["compile"] = {"ok": ok, "message": msg}
            if not ok:
                # Put the previous generated files back so Unity still compiles.
                for n, old in before.items():
                    if old is None:
                        (story / n).unlink(missing_ok=True)
                    else:
                        (story / n).write_bytes(old)
                result["log"].append("the exported C# did not compile, so the previous Writer files were put back "
                                     "(the scenes written above stay)")
        result["next"] = ("Open Unity and run BloodandSoil > Build Country Content. It creates the new paths, decisions "
                          "and events (only ones that don't exist yet) and writes Logs/country_content_report.txt.")
        return result

    # ---- publish to Unity ------------------------------------------------------------------
    def unity_state(self) -> dict:
        return UB.state(self.repo, BRIDGE_REL)

    def publish(self, *, overwrite_scenes: bool = False, compile_check: bool = True, log=print, cancel=None) -> dict:
        """Export, then have Unity import it and run Build Country Content: in the open editor through the bridge, or
        in a hidden batch-mode Unity when the project is closed."""
        result = self.export(overwrite_scenes=overwrite_scenes, compile_check=compile_check, log=log)
        if result.get("compile") and not result["compile"]["ok"]:
            result["unity"] = {"ok": False, "message": "Not sent to Unity: the exported C# doesn't compile.", "log": []}
            return result
        line = UB.install(self.repo, BRIDGE_REL)
        if line:
            result["log"].append(line)
            log(line)
        if UB.unity_running(self.repo):
            log("Unity is open: asking it to import and run Build Country Content...")
            yarn = [self._asset(self.ix.dialogue / s["file"]) for s in result.get("scenes", [])
                    if s["status"] in ("added", "replaced")]
            unity = UB.request(self.repo, build=True, check_yarn=True, files=sorted(set(yarn)), emit=log, cancel=cancel)
            if unity.get("cancelled"):
                raise Cancelled()
            unity["mode"] = "editor"
        else:
            log("Unity is closed: running Build Country Content in a hidden batch-mode Unity (about 3 minutes; "
                "don't open the project until it finishes)...")
            report = self.repo / "Logs" / "country_content_report.txt"
            started = _dt.datetime.now().timestamp()
            code, logf = UB.batch(self.repo, "CountryContent.RunBatch", emit=log)
            lines = []
            if report.exists() and report.stat().st_mtime >= started - 1:
                lines = report.read_text(encoding="utf-8-sig", errors="replace").splitlines()
            unity = {"ok": code == 0 and bool(lines), "built": bool(lines), "mode": "batch", "log": lines,
                     "message": "Built in batch mode." if code == 0 and lines else
                     f"Unity's batch build failed (exit code {code}); its log is {logf}"}
            if not lines:
                text = logf.read_text(encoding="utf-8", errors="replace") if logf.exists() else ""
                unity["log"] = [l for l in text.splitlines() if "error CS" in l or "Exception" in l][:40]
        errors = [l for l in unity.get("log", []) if l.startswith(("ERROR ", "YARN ERROR "))]
        unity["errors"] = errors
        if unity.get("ok") and errors:
            unity["message"] += f" The report lists {len(errors)} error(s)."
        result["unity"] = unity
        result["next"] = ("Unity has built the content. The full report is Logs/country_content_report.txt."
                          if unity.get("built") else "Unity didn't build anything; see the message above.")
        return result

    def _asset(self, f: Path) -> str:
        return Path(f).resolve().relative_to(self.repo.resolve()).as_posix()

    def notify_unity(self, files: list, log=print) -> dict | None:
        """After a scene is written into Assets: if the editor's bridge is running, has it import the file and report
        Yarn compile errors (a few seconds). None if Unity is closed or has no bridge yet."""
        UB.install(self.repo, BRIDGE_REL)
        st = UB.state(self.repo, BRIDGE_REL)
        if not st["bridge"] or st["playing"]:
            return None
        r = UB.request(self.repo, check_yarn=True, files=[self._asset(f) for f in files], emit=log, timeout=120)
        r["errors"] = [l for l in r.get("log", []) if l.startswith("YARN ERROR ")]
        return r


# ---- cleaning model output ---------------------------------------------------------------------
def _strip_common(text: str) -> str:
    t = text.replace("\r\n", "\n")
    t = re.sub(r"<think>.*?</think>\s*", "", t, flags=re.S)
    t = re.sub(r"^```[a-zA-Z]*\s*$", "", t, flags=re.M)
    return t


_FUNCS = r"(flag|counter|path_completed|event_fired|war_active|war_ended|at_war)"


def fix_yarn_conditions(text: str, fixes: list[str]) -> str:
    """<<if flag KEY>> -> <<if flag("KEY")>>, <<if not counter KEY >= 3>> -> <<if not counter("KEY") >= 3>>: a mistake
    models make often."""
    def fix_cond(m):
        cond = m.group(2)
        new = re.sub(_FUNCS + r"\s+(?!\()([A-Za-z]\w*)", lambda f: f'{f.group(1)}("{f.group(2)}")', cond)
        new = re.sub(_FUNCS + r"\(\s*([A-Za-z]\w*)\s*\)", lambda f: f'{f.group(1)}("{f.group(2)}")', new)
        if new != cond:
            fixes.append(f"wrote a condition as Yarn expects: <<{m.group(1)} {new}>>")
        return f"<<{m.group(1)} {new}>>"
    return re.sub(r"<<\s*(if|elseif)\s+(.*?)\s*>>", fix_cond, text)


def fix_colons(text: str, fixes: list[str], ix=None) -> str:
    """Colons Yarn would read as a speaker's name ("It's 5:30" -> speaker "It's 5"), in lines and options: see
    yarn_colons.py."""
    text, notes = yarn_colons.fix_yarn(text, SW_.speaker_test(ix))
    if notes:
        fixes.append(f"rewrote the colons in {len(notes)} line(s) that Yarn would have read as a speaker's name: "
                     + "; ".join(notes[:4]) + (" ..." if len(notes) > 4 else ""))
    return text


def finalize_content(text: str, prefill: str) -> tuple[str, list[str]]:
    fixes = []
    t = _strip_common(text)
    first = re.search(r"(?m)^\s*#{1,4}\s*(PATH|EVENT|DECISION)\b", t)
    if first and first.start() > 0:
        t = t[first.start():]
        fixes.append("dropped text before the first block")
    t = re.sub(r"(?m)^\s*#{1,4}\s*(PATH|EVENT|DECISION)\s*[:\-]?\s*", lambda m: f"## {m.group(1).upper()} ", t)
    t = re.sub(r"(?m)^\*\*([A-Za-z ]+):\*\*", r"\1:", t)          # **Name:** -> Name:
    t = re.sub(r"(?m)^\s*[-*]\s+((?:Leader|Name|Position|Available|Needs|Excludes|If|Description|Note|Scene|Country|"
               r"Super|Fires|From|Until|Chance|Requires|Title|Text|Quote|Quote by|Option|Category|Repeat|Approach):)", r"\1", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    t = fix_yarn_conditions(t, fixes)
    # A scene's last line followed directly by the next block: keep a blank line between blocks.
    t = re.sub(r"(?m)([^\n])\n(## (?:PATH|EVENT|DECISION) )", r"\1\n\n\2", t)
    return t.strip("\n") + "\n", fixes


def content_complete(text: str, kind: str, count: int) -> bool:
    n = len(re.findall(rf"(?mi)^\s*#{{1,4}}\s*{kind}\b", text))
    return n >= count


# ---- generation --------------------------------------------------------------------------
def make_plan(ws: Workspace, job: dict) -> prompts.Plan:
    kind = job["kind"]
    if kind == "scene":
        return SP.build_scene(ws.ix, ws.cfg, job["title"], job.get("brief", ""), job.get("lines") or "30-50",
                              allow_new=bool(job.get("allow_new")), manner=job.get("style") or "")
    if kind == "paths":
        return prompts.build_paths(ws.ix, ws.cfg, job["leader"], job.get("brief", ""), int(job.get("count") or 3))
    if kind == "events":
        return prompts.build_events(ws.ix, ws.cfg, job["iso"], job.get("brief", ""), int(job.get("count") or 2))
    if kind == "decisions":
        leader = job.get("leader") or None
        if leader in ("any", ""):
            leader = None
        return prompts.build_decisions(ws.ix, ws.cfg, job["iso"], leader, job.get("brief", ""), int(job.get("count") or 1))
    if kind == "rewrite":
        f = ws.content_path(job.get("draft") or "")
        if not f.exists():
            raise ValueError("open a draft with edits (## EDIT blocks) first, and save it")
        text = f.read_text(encoding="utf-8-sig")
        blocks = [b for b in D.parse(text)[0] if b.edit]
        if not blocks:
            raise ValueError(f"{f.name} has no ## EDIT blocks to rewrite (use Edit in a draft on an existing item first)")
        job["count"] = len(blocks)
        return prompts.build_rewrite(ws.ix, ws.cfg, blocks, job.get("brief", ""))
    raise ValueError(f"unknown kind {kind}")


def generate(ws: Workspace, job: dict, *, on_event=None, cancel: threading.Event | None = None, save: bool = True) -> dict:
    """job: {'kind': 'scene'|'paths'|'events'|'decisions', ...}. on_event receives status/token/prompt events."""
    emit = on_event or (lambda e: None)
    cfg = ws.cfg
    ws.reload()
    client = KoboldClient(cfg["kobold_url"], cfg.get("retry_seconds", 180), log=lambda m: emit({"type": "status", "message": m}))
    st = client.wait_until_up(cancel)
    client.model_name = st["model"]                   # scene_event.py: which form the model needs
    max_new = int(cfg.get("max_new_tokens", 3000))
    # Scenes: the model thinks before each part when it can (KoboldCpp started with --jinjathink false) and the page didn't say no.
    client.think = int(cfg.get("scene_think", 700)) if job.get("kind") == "scene" and st.get("thinks") and job.get("think", True) else 0
    if job.get("kind") == "scene" and job.get("style") == NA.NAME:
        client.think_ask = NA.THINK_ASK
    if client.think:
        st = {**st, "ctx": (st["ctx"] or 16384) - client.think - 100}         # room for the thoughts
    if job.get("kind") == "voice":
        return _write_voice(ws, job, client, st, emit, cancel)
    if job.get("kind") == "scene_event":             # written the way real events are (Dec 2026)
        import scene_event
        return scene_event.run(ws, job, client, st, emit, cancel)
    if job.get("kind") == "scene_build":             # the designer's own draft, strengthened (Dec 2026)
        import scene_build
        return scene_build.run(ws, job, client, st, emit, cancel)
    scene_base = DA.mark(DA.project_text(ws, job["title"])) if job.get("kind") == "scene" else None    # what the draft is made from
    plan = make_plan(ws, job)
    plan.scene_base = scene_base
    budget = (st["ctx"] or 16384) - max_new - 600
    plan.fit(budget, client.count_tokens)
    prompt_tokens = client.count_tokens(plan.system + plan.user + plan.prefill)
    emit({"type": "prompt", "model": st["model"], "ctx": st["ctx"], "prompt_tokens": prompt_tokens, "used": plan.used,
          "trimmed": plan.trimmed, "examples": plan.examples, "kind": plan.kind, "scene_base": scene_base})
    plan_notes: list[str] = []
    if plan.kind == "scene":
        plan_notes = _plan_new_options(ws, plan, job, client, st, emit, cancel)
        plan.node_options += [o.text for opts in plan.new_options.values() for o in opts] if plan.tree else []
        plan_notes += _plan_scene(ws, plan, job, client, st, emit, cancel)
        if job.get("plan_only"):
            return {"kind": "plan", "title": plan.title, "plan": plan.plan_text, "model": st["model"], "used": plan.used,
                    "trimmed": plan.trimmed, "examples": plan.examples, "fixes": plan_notes, "problems": []}
    if plan.kind == "scene":
        res = _scene_by_parts(ws, plan, job, client, st, emit, cancel, max_new, save)
        res["fixes"] = plan_notes + res["fixes"]
        if save:
            _log_scene(ws, plan, job, res)
        return res
    text = plan.prefill
    emit({"type": "token", "text": text})
    base = plan.messages()[:2]
    temp = float(job.get("temperature") or cfg.get("temperature", 0.8))
    kind_word = {"paths": "PATH", "events": "EVENT", "decisions": "DECISION"}.get(plan.kind)
    count = int(job.get("count") or 1)
    header_re = re.compile(rf"(?mi)^\s*#{{1,4}}\s*{kind_word}\b") if kind_word else None
    if plan.kind == "rewrite":
        header_re = re.compile(r"(?mi)^\s*#{1,4}\s*EDIT\s+(?:PATH|EVENT|DECISION)\b")
        kind_word = "EDIT"
    enough = {"hit": False}

    def on_token(piece: str, so_far: list):
        so_far.append(piece)
        emit({"type": "token", "text": piece})
        # Stop as soon as the model starts one block more than asked for.
        if header_re and not enough["hit"] and len(header_re.findall(text + "".join(so_far))) > count:
            enough["hit"] = True
            client.abort()

    for attempt in range(1 + int(cfg.get("max_continuations", 4))):
        if attempt:
            emit({"type": "status", "message": f"Not finished yet; continuing (pass {attempt + 1})..."})
        so_far: list[str] = []
        chunk, finish = client.stream_chat(base + [{"role": "assistant", "content": text}], max_new, temp,
                                           on_token=lambda p: on_token(p, so_far), cancel=cancel)
        if attempt:
            chunk = _merge_continuation(text, chunk)
        text += chunk
        if enough["hit"]:
            emit({"type": "status", "message": f"Stopped after {count} block(s), as asked."})
            break
        if len(header_re.findall(text)) >= count and finish not in ("length", "dropped"):
            break
        if finish not in ("length", "dropped"):
            break
    if header_re:
        starts = [m.start() for m in header_re.finditer(text)]
        if len(starts) > count:
            text = text[:starts[count]]
    result = {"kind": plan.kind, "model": st["model"], "used": plan.used, "trimmed": plan.trimmed,
              "examples": plan.examples}
    if plan.kind == "rewrite":
        import edits as E
        path = ws.content_path(job["draft"])
        original = path.read_text(encoding="utf-8-sig")
        model_text, fixes = finalize_content(text, plan.prefill)
        final, notes, changed = E.merge_texts(original, model_text)
        fixes += notes
        fixes.append(f"took the new wording for {changed} of {count} block(s); everything else is as it was")
        result.update({"text": final, "fixes": fixes, "draft": path.name})
        if save:
            backup = ws.save_text(path, final)
            result.update({"saved_to": str(path), "backup": str(backup) if backup else None})
        _b, probs = ws.check_content(final, path.name)
        result["problems"] = [p.to_dict() for p in probs]
    else:
        final, fixes = finalize_content(text, plan.prefill)
        iso = job.get("iso") or ws.ix.iso_of_leader(job.get("leader", ""))
        name = job.get("draft") or ws.new_draft_name(iso, plan.kind, job.get("brief", ""))
        header = f"// {plan.kind.title()} drafted {_dt.datetime.now():%Y-%m-%d %H:%M} with {st['model']}. Brief: " + \
                 re.sub(r"\s+", " ", job.get("brief", "")).strip()[:300] + "\n\n"
        final = header + final
        result.update({"text": final, "fixes": fixes, "draft": ws.clean_name(name)})
        if save:
            path = ws.content_path(name)
            backup = ws.save_text(path, final)
            result.update({"saved_to": str(path), "backup": str(backup) if backup else None})
        _b, probs = ws.check_content(final, name)
        result["problems"] = [p.to_dict() for p in probs]
    return result


def _write_voice(ws: Workspace, job: dict, client, st: dict, emit, cancel) -> dict:
    """A first voice sheet for a character without one, from what the game says about them. It isn't saved: the page
    shows it to the designer, who changes and saves it."""
    plan = SP.build_voice(ws.ix, str(job.get("asset") or ""), str(job.get("title") or ""))
    plan.fit((st["ctx"] or 16384) - 1200 - 600, client.count_tokens)
    emit({"type": "prompt", "model": st["model"], "ctx": st["ctx"], "used": plan.used, "trimmed": plan.trimmed, "examples": plan.examples,
          "prompt_tokens": client.count_tokens(plan.system + plan.user + plan.prefill), "kind": "voice", "scene_base": None})
    emit({"type": "text", "text": plan.prefill})
    chunk, _f = client.stream_chat(plan.messages(), 1200, 0.8, on_token=lambda p: emit({"type": "token", "text": p}), cancel=cancel,
                                   stop=["\nEND", "\n\n\n"], extra=scene_samplers(ws.cfg, st["model"]))
    text = (plan.prefill + chunk).strip() + "\n"
    return {"kind": "voice", "asset": job.get("asset"), "text": text, "model": st["model"], "used": plan.used, "trimmed": plan.trimmed,
            "examples": plan.examples, "fixes": G.problems(f"voices/{job.get('asset')}.txt", text), "problems": []}


def _plan_scene(ws: Workspace, plan, job: dict, client, st: dict, emit, cancel) -> list[str]:
    """A short plan before the prose (whose head the narration sits in, what each person wants, what happens after each
    answer): the designer's own when the job carries one, or the model's. Without it the model fills a scene with people
    restating their positions. Sets plan.beats, plan.pov and plan.plan_text, and adds the voices of whoever it brings in."""
    plan.names = {a: SP.name_of(ws.ix, a) for a in plan.cast}
    import scene_tree as ST
    for a in {d for c in ST.cases(plan.tree or []) for d in c["dead"]} - set(plan.names):
        plan.names[a] = SP.name_of(ws.ix, a)
    text = (job.get("plan") or "").strip()
    notes = []
    if text:
        notes.append("written from your plan")
        if NA.on(plan) and re.search(r"(?m)^\s*POV\s*:", text):
            notes.append("that plan was made for the visual novel style; for one that fits narration, press Clear (or Plan first) and Generate again")
    elif ws.cfg.get("scene_plan", True):
        emit({"type": "status", "message": ("Planning the text: what the player has to know, and what comes of each answer..." if NA.on(plan) else
                                            "Planning the scene: who wants what, and what happens...") +
              (" (thinking before each part: about twice as slow)" if client.think else "")})
        emit({"type": "text", "text": "// The plan\n"})
        task, prefill = plan.task, plan.prefill
        SP.set_scene_plan(plan)
        plan.fit((st["ctx"] or 16384) - 1000 - 600, client.count_tokens)
        chunk, _f = client.stream_chat(plan.messages(), 1000, min(0.7, float(job.get("temperature") or ws.cfg.get("temperature", 0.8))),
                                       on_token=lambda p: emit({"type": "token", "text": p}), cancel=cancel, stop=["\nEND"],
                                       extra=scene_samplers(ws.cfg, st["model"]), think=client.think)
        text = (plan.prefill + chunk).strip()
        plan.task, plan.prefill = task, prefill
    got = SP.read_plan(text, ws.ix, plan)
    plan.plan_text = "\n".join(f"{k}: {v}" for k, v in got["beats"])
    if text and not got["beats"]:
        notes.append("the plan couldn't be read, so the scene was written without one")
    if plan.parts:
        SP.set_scene_part(plan, 0, [], allow_new=bool(job.get("allow_new")))
    return notes


def _plan_new_options(ws: Workspace, plan, job: dict, client, st: dict, emit, cancel) -> list[str]:
    """When the brief asks for new options (or 'Add the new options my brief asks for' is ticked), plans them in a short call of
    their own before the scene is written: the model only rewrites a scene's existing options when left to it. Sets
    plan.new_options ({part index: [Option]}) and returns notes for the result."""
    import scene_writer as SW
    brief = (job.get("brief") or "").strip()
    asks = SW.brief_asks_for_options(brief)
    plan.new_options = {}
    plan.plan_raw = []
    if not brief or not (job.get("allow_new") or asks):
        return []
    np = SW.node_parts(ws.ix.node_text(plan.title) or "")
    parts = getattr(plan, "parts", None) or (np[1] if np else [])
    questions = [k for k, p in enumerate(parts) if p.options]
    if not questions:
        return []
    notes = [] if job.get("allow_new") else ["the brief asks for new options, so they were added (as if 'Add the new "
                                             "options my brief asks for' were ticked)"]
    emit({"type": "status", "message": "Planning the new options your brief asks for..."})
    emit({"type": "text", "text": "// Planning the new options your brief asks for\n"})
    counters = [v["key"] for v in ws.ix.country_variables(plan.iso.split("_")[0]) if v["type"] == "counter"]
    taken = SW.node_flags(parts)
    temp = min(0.7, float(job.get("temperature") or ws.cfg.get("temperature", 0.8)))
    budget = (st["ctx"] or 16384) - 400 - 600
    planned: dict = {}
    plan_raw: list[str] = []
    plan.plan_raw = plan_raw
    scene_task, scene_prefill = plan.task, plan.prefill
    for force in (False, True):
        if force and not asks:
            break
        prompts.set_option_planner(plan, parts, counters, force=force, wanted=SW.options_wanted(brief) if asks else None)
        plan.fit(budget, client.count_tokens)
        chunk, _f = client.stream_chat(plan.messages(), 400, temp, on_token=lambda p: emit({"type": "token", "text": p}),
                                       cancel=cancel, stop=["\nEND", "\n\n\n"])
        planned, n = SW.plan_options(plan.prefill + chunk, parts, ws.ix, plan.iso, plan.prefix, taken,
                                     wanted=SW.options_wanted(brief) if asks else None, brief=brief)
        notes += n
        plan_raw.append((plan.prefill + chunk).strip())
        if planned:
            break
        if asks and not force:
            emit({"type": "status", "message": "No usable option came back; asking again..."})
    plan.task, plan.prefill = scene_task, scene_prefill
    plan.new_options = planned
    plan.taken_flags = taken
    for k, opts in planned.items():
        q = questions.index(k) + 1
        for o in opts:
            where = f"question {q}" if len(questions) > 1 else "the question"
            notes.append(f"new option for {where}: '{o.text}' ({SW.option_summary(o)})")
            emit({"type": "status", "message": f"New option for {where}: {o.text}"})
    if not planned:
        notes.append("no new option was added: the planner found none in the brief" if not asks else
                     "the brief asks for new options, but the model's plan for them couldn't be used; none were added")
    plan.option_parts = questions
    return notes


def _log_scene(ws: Workspace, plan, job: dict, res: dict) -> None:
    """WriterDrafts/.history/logs/<node>.<time>.txt: the brief, the options planned from it, and every note, so a run
    that didn't do what was asked can be looked into afterwards."""
    try:
        d = ws.history_dir / "logs"
        d.mkdir(parents=True, exist_ok=True)
        now = _dt.datetime.now()
        lines = [f"Scene: {plan.title}", f"When: {now:%Y-%m-%d %H:%M:%S}", f"Model: {res.get('model', '')}",
                 f"Brief: {(job.get('brief') or '').strip() or '(none)'}",
                 f"'Add the new options my brief asks for' ticked: {'yes' if job.get('allow_new') else 'no'}",
                 f"What follows each option: {job.get('branches') or ws.cfg.get('branches', 'full')}",
                 f"Writing style: {'narration' if NA.on(plan) else 'event' if plan.manner == 'event' else 'visual novel'}", ""]
        raw = getattr(plan, "plan_raw", None) or []
        lines.append("Options the model planned from the brief:" if raw else "No options were planned from the brief.")
        lines += [f"  {r}" for r in raw]
        kept = [o.text for opts in (getattr(plan, "new_options", None) or {}).values() for o in opts]
        if raw:
            lines.append("Kept: " + (" | ".join(kept) if kept else "none"))
        lines += ["", "Notes:"] + [f"- {f}" for f in res.get("fixes") or []]
        probs = res.get("problems") or []
        if probs:
            lines += ["", "Checker:"] + [f"- {p.get('severity')} line {p.get('line')}: {p.get('message')}" for p in probs]
        lines += ["", f"Saved to: {res.get('saved_to', '(not saved)')}"]
        (d / f"{plan.title}.{now:%Y%m%d-%H%M%S}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


class LoopGuard:
    """Watches a reply as it streams and trips when the model starts going round in circles: a line (20+ characters)
    for the third time, or a block of three lines it already wrote. cut is where the repeating began (in characters),
    so the caller keeps only what came before."""

    def __init__(self):
        self.text = ""
        self.cut: int | None = None

    @staticmethod
    def _norm(line: str) -> str:
        return re.sub(r"[^a-z0-9 ]+", "", re.sub(r"^\s*\d{1,2}\s*\|", "", line.lower())).strip()

    def feed(self, piece: str) -> bool:
        """True once, when it trips."""
        if self.cut is not None:
            return False
        self.text += piece
        if "\n" not in piece:
            return False
        lines = self.text.split("\n")[:-1]
        starts, pos = [], 0
        for line in lines:
            starts.append(pos)
            pos += len(line) + 1
        norm = [self._norm(l) for l in lines]
        last = norm[-1]
        if len(last) >= 20:
            seen = [i for i, n in enumerate(norm) if n == last]
            if len(seen) >= 3:
                self.cut = starts[seen[1]]
                return True
        if len(norm) >= 6 and all(len(n) >= 8 for n in norm[-3:]):
            tail = norm[-3:]
            for i in range(len(norm) - 5):
                if norm[i:i + 3] == tail:
                    self.cut = starts[len(norm) - 3]
                    return True
        return False


# What a model's own makers recommend for its sampling, by a part of its file name (the temperature stays the page's). Scenes
# written with these were the ones compared in Dec 2026.
MODEL_SAMPLING = {"qwen4": {"min_p": 0.0, "top_p": 0.95, "top_k": 20}, "hemmingway": {"min_p": 0.1, "top_p": 1.0}}


def scene_samplers(cfg: dict, model: str = "") -> dict:
    """KoboldCpp's DRY sampler against repeated phrases (tested Dec 2026: Artemis asked to repeat a line 12 times did so
    without it, and couldn't with it). Kept gentle: at 0.8 it broke set phrases ("a conference press") and made people
    recite numbers; the code catches repeated lines by itself. allowed_length lets names and set phrases repeat;
    newlines, colons and quotes break sequences. repetition_penalty stays off by default (>1 pushed Artemis into
    other languages)."""
    extra = {}
    dry = float(cfg.get("scene_dry", 0.2))
    if dry > 0:
        extra.update({"dry_multiplier": dry, "dry_base": 1.75, "dry_allowed_length": int(cfg.get("scene_dry_allowed", 8)),
                      "dry_sequence_breakers": ["\n", ":", "\"", "*"]})
    rp = float(cfg.get("scene_repetition_penalty", 1.0))
    if rp > 1.0:
        extra["repetition_penalty"] = rp
    for part, own in MODEL_SAMPLING.items():
        if part in model.lower():
            extra.update(own)
    return extra


def _scene_by_parts(ws: Workspace, plan, job: dict, client, st: dict, emit, cancel, max_new: int, save: bool) -> dict:
    """Writes a scene one question at a time (see scene_writer.py) and assembles it from the original's mechanics."""
    import scene_writer as SW
    cfg = ws.cfg
    temp = float(job.get("temperature") or cfg.get("temperature", 0.8))
    allow_new = bool(job.get("allow_new"))
    parts = plan.parts or []
    shown = re.findall(r"<<show_portrait\s+\w+\s+(\w+)>>", ws.ix.node_text(plan.title) or "")
    exact, cands = SW.speaker_map(ws.ix, shown, plan.iso.split("_")[0])
    # Everyone the plan brings in by name, so "Colson" becomes "Charles Colson" too.
    for name in [re.sub(r"\s*\(.*$", "", k[6:]).strip() for k, _v in getattr(plan, "beats", None) or [] if k.startswith("WANTS ")] + [SP.name_of(ws.ix, a) for a in plan.cast]:
        if name.lower() not in exact and len(name.split()) > 1:
            exact[name.lower()] = name
            cands.append((name, set(re.findall(r"[\w'\u2019-]+", name.lower())) - {"f", "j", "the"}, True))
    # A surname only one of the scene's people has is enough ("Johnson:"), whoever else in the game is called that.
    here = list(dict.fromkeys([re.sub(r"\s*\(.*$", "", k[6:]).strip() for k, _v in getattr(plan, "beats", None) or [] if k.startswith("WANTS ")]
                              + [SP.name_of(ws.ix, a) for a in plan.cast]))
    for name in here:
        last = name.split()[-1].lower()
        if len({n for n in here if n.split()[-1].lower() == last}) == 1 and last not in exact:
            exact[last] = exact.get(name.lower(), name)
    extra = scene_samplers(cfg, st["model"])
    written: list[str] = []          # the scene as it will be saved
    seen: list[str] = []             # the scene as the model sees it later on: leads and option texts, no branches
    fixes: list[str] = []
    raw_parts: list[str] = []
    budget = (st["ctx"] or 16384) - min(max_new, 1600) - 600
    stops = ["\nEND", "\n===", "\ntitle:"]
    mode = job.get("branches") or cfg.get("branches", "full")
    taken_flags = getattr(plan, "taken_flags", None) or SW.node_flags(parts)   # new options get flags of their own
    if plan.tree:
        _add_new_options(plan)
    plain = NA.on(plan)
    box = NA.BOX_CHARS if plain else 240
    branch_lines = NA.BRANCH.get(mode, NA.BRANCH["full"]) if plain else {"full": "6-12", "long": "10-18"}.get(mode)

    def has_prose(lines):
        return any(l.strip() and not SW.CMD_LINE.match(l) and not l.strip().startswith(("Dev Note:", "//")) for l in lines)

    def show(extra_lines=()):
        emit({"type": "text", "text": f"title: {plan.title}\n---\n" + "\n".join(written + list(extra_lines)) + "\n"})

    def write(max_tokens: int, temperature: float, stop: list, what: str, retry_if_short: bool = True):
        """One reply, with the loop guard: when the model starts repeating itself it is stopped, the repeats are cut
        off, and (when little is left) the part is asked for once more, a little warmer."""
        for attempt in (0, 1):
            guard = LoopGuard()

            def on_token(p):
                emit({"type": "token", "text": p})
                if guard.feed(p):
                    client.abort()
            chunk, finish = client.stream_chat(plan.messages(), max_tokens, temperature if not attempt else
                                               min(1.2, temperature + 0.15), on_token=on_token, cancel=cancel,
                                               stop=stop, extra=extra, think=client.think)
            if guard.cut is None:
                return chunk, finish
            kept = chunk[:guard.cut].rstrip()
            prose = [l for l in kept.split("\n") if l.strip() and not l.strip().startswith(("<<", "//", "->"))]
            fixes.append(f"{what}: the model started repeating itself; the repeats were cut off")
            emit({"type": "status", "message": f"{what}: the model started repeating itself; cut it off" +
                                               ("" if attempt or not retry_if_short or len(prose) >= 4 else
                                                ", asking again...")})
            if attempt or not retry_if_short or len(prose) >= 4:
                return kept, "stop"
            show()
        return kept, "stop"

    def talk(view, notes_here, options, case, size, start) -> list[str]:
        """One place of a scene with <<if>> blocks: the talk there, a few lines at a time."""
        out: list[str] = []
        n = 2 if options and not plain else 1
        for j in range(n):
            emit({"type": "status", "message": f"Writing {'the talk before a decision' if options else 'the scene'}"
                                               + (f" ({case['cond'][:60]})" if case else "") + "..."})
            away, wrong, best = SP.absent(plan, case), [], None
            for attempt in (0, 1):
                SP.set_scene_place(plan, view + out, notes_here, options, case, j, n, start, wrong)
                plan.fit(budget, client.count_tokens)
                show(view + out)
                chunk, _f = write(900, temp, stops + ["\n->", "\n//", "\n<<", f"\n{plan.count + 1}|"], "The scene")
                raw_parts.append(chunk)
                chunk = SW.counted(chunk, plan.count)
                more, notes = SW.tidy_prose([l for l in SW.parse_model_part(chunk).lead if not SW.CMD_LINE.match(l)], "", exact, cands, box)
                wrong = [l for l in more if away and SP.slips(plan, l, case)]
                again = [l for l in more if G.same_again(l, view + out)]
                if plain and NA.too_much_talk(more) and not attempt:
                    emit({"type": "status", "message": "That came back as a conversation; asking for narration..."})
                    best, wrong = (more, wrong, notes), [l for l in more if SW.SPEAKER.match(l)]
                    continue
                if not wrong and more and len(again) * 2 >= len(more) and not attempt:       # it told the opening once more
                    emit({"type": "status", "message": "That repeated what was already said; writing it again..."})
                    best, wrong = (more, wrong, notes), again
                    continue
                if best is None or len(wrong) <= len(best[1]):
                    best = (more, wrong, notes)
                if not wrong:
                    break
                emit({"type": "status", "message": f"{', '.join(away)} can't be there {case['cond'] if case else 'yet'}; "
                                                   + ("writing it again..." if not attempt else "leaving those lines out")})
            more, wrong, notes = best
            if wrong:
                notes = notes + [f"left out {len(wrong)} line{'s' if len(wrong) > 1 else ''} with {', '.join(away)}, who can't be there "
                                 + (case["cond"] if case else "in lines that are played in every case")]
            out += [l for l in more if l not in wrong]
            fixes.extend(notes)
        return out or [l for l in notes_here if l.startswith("Dev Note:")]

    def branch(view, options, i, cmds, openings, case=None) -> list[str]:
        emit({"type": "status", "message": f"Writing what follows '{options[i]['text'][:50]}'..."})
        wrong: list[str] = []
        for attempt in (0, 1):
            SP.set_scene_branch(plan, view, options, i, SW.effects_hint(cmds, ws.ix), branch_lines or "1-3", openings, wrong)
            plan.fit(budget, client.count_tokens)
            show(view)
            chunk, _f = write(900, temp, stops + ["\n->", f"\n{plan.count + 1}|"], f"After '{options[i]['text'][:40]}'")
            raw_parts.append(chunk)
            chunk = SW.counted(chunk, plan.count)
            lines, notes = SW.tidy_prose([l for l in SW.parse_model_part(chunk).lead if not SW.CMD_LINE.match(l)], "", exact, cands, box)
            wrong = [NA.too_much_talk(lines)] if plain and NA.too_much_talk(lines) else []
            if not wrong:
                break
        fixes.extend(notes)
        away = SP.absent(plan, case)
        lines = [l for l in lines if not SP.slips(plan, l, case)] if case and away else lines
        return lines[1:] if len(lines) > 2 and openings and G.same_again(lines[0], openings) else lines

    def narrate(k: int, label: str) -> list[str]:
        """The narration style: everything before decision k (or a whole text without one) in one go, and once more when it came back
        as a conversation."""
        best, wrong = None, []
        for attempt in (0, 1):
            NA.set_part(plan, k, seen, wrong)
            plan.fit(budget, client.count_tokens)
            show()
            chunk, _f = write(1600, temp, stops + ["\n->", "\n//", "\n<<", f"\n{plan.count + 1}|"], label.capitalize())
            raw_parts.append(chunk)
            got, notes = SW.tidy_prose([l for l in SW.parse_model_part(SW.counted(chunk, plan.count)).lead if not SW.CMD_LINE.match(l)],
                                       "", exact, cands, box)
            if best is None or (got and (NA.spoken(got), -len(got)) < (NA.spoken(best[0]), -len(best[0]))):
                best = (got, notes)
            wrong = [NA.too_much_talk(got) if got else "Nothing came back."]
            if not wrong[0]:
                break
            if not attempt:
                emit({"type": "status", "message": "That came back as a conversation; asking for narration..." if got else
                                                   "Nothing came back; asking again..."})
        fixes.extend(best[1])
        return best[0]

    if plan.tree:
        import scene_tree as ST
        written = ST.write(plan.tree, talk, branch)
    for k, part in enumerate(parts):
        label = f"question {sum(1 for p in parts[:k + 1] if p.options)}" if part.options else f"part {k + 1}"
        if len(parts) > 1:
            emit({"type": "status", "message": f"Writing part {k + 1} of {len(parts)}..."})
        leadin: list[str] = []
        steps = SP.steps_for(plan, k)
        planned = (getattr(plan, "new_options", None) or {}).get(k)
        if plain:
            leadin = narrate(k, label)
        elif len(steps) > 1:
            # A dozen lines at a time, each with its own step of the plan: in one go the model loses the thread.
            for j in range(len(steps)):
                emit({"type": "status", "message": f"{label.capitalize()}: writing step {j + 1} of {len(steps)} before the decision..."})
                SP.set_scene_step(plan, k, seen + leadin, j, steps)
                plan.fit(budget, client.count_tokens)
                show(leadin)
                chunk, _f = write(900, temp, stops + ["\n->", "\n//", "\nSTEP", f"\n{plan.count + 1}|"], f"{label.capitalize()}, step {j + 1}")
                raw_parts.append(chunk)
                chunk = SW.counted(chunk, plan.count)
                got = SW.parse_model_part(chunk)
                more, notes = SW.tidy_prose([l for l in got.lead if not SW.CMD_LINE.match(l)], "", exact, cands)
                leadin += more
                fixes += notes
        elif k > 0 and part.options:
            # The transition on its own: with options in view the model skips straight to them.
            SP.set_scene_leadin(plan, k, seen)
            plan.fit(budget, client.count_tokens)
            show()
            chunk, _f = write(900, temp, stops + ["\n->"], f"{label.capitalize()}, lead-in")
            raw_parts.append(chunk)
            lead_part = SW.parse_model_part(chunk)
            leadin, notes = SW.tidy_prose([l for l in lead_part.lead if not SW.CMD_LINE.match(l)], "", exact, cands)
            fixes += notes
        if plain:                        # the options stay as the project has them, so there is nothing left to ask
            model = SW.Part(lead=leadin, options=[SW.Option(text=o.text) for o in list(part.options) + list(planned or [])])
        else:
            SP.set_scene_part(plan, k, seen + leadin, allow_new=allow_new, after_leadin=bool(leadin),
                              options_only=bool(branch_lines))
            plan.fit(budget, client.count_tokens)
            show(leadin)
            chunk, finish = write(min(max_new, 1600), temp, stops, label.capitalize())
            raw_parts.append(chunk)
            model = SW.parse_model_part(chunk)
        if plain:
            pass
        elif leadin:
            model.lead = leadin + [l for l in model.lead if has_prose([l])]
        elif part.options and not has_prose(model.lead):
            emit({"type": "status", "message": f"Part {k + 1}: the model went straight to the options; asking again for "
                                               "the lead-in..."})
            SP.set_scene_part(plan, k, seen, allow_new=allow_new, retry=True, options_only=bool(branch_lines))
            show()
            chunk, finish = write(min(max_new, 1600), min(1.2, temp + 0.1), stops, label.capitalize(),
                                  retry_if_short=False)
            raw_parts.append(chunk)
            again = SW.parse_model_part(chunk)
            if has_prose(again.lead):
                model = again
        built, notes = SW.build_part(model, part, first=(k == 0), allow_new=allow_new, exact=exact, cands=cands,
                                     label=label, prefix=plan.prefix, taken=taken_flags, planned=planned, box=box)
        fixes += notes
        # What follows each option: a short scene of its own, with the others reacting to that choice.
        if branch_lines and built.options:
            emit({"type": "status", "message": f"{label.capitalize()}: writing what follows each of its "
                                               f"{len(built.options)} options..."})
            context = seen + [l for l in built.lead if not SW.CMD_LINE.match(l)]
            openings: list[str] = []
            for i, opt in enumerate(built.options):
                if plain:
                    lines = branch(context, built.options, i, opt["cmds"], openings)
                    opt["prose"] = [opt["indent"] + l for l in lines]
                    openings += [lines[0].strip()[:160]] if lines else []
                    continue
                effects = SW.effects_hint(opt["cmds"], ws.ix)
                SP.set_scene_branch(plan, context, built.options, i, effects, branch_lines, openings)
                plan.fit(budget, client.count_tokens)
                show(SW.render(built))
                chunk, _f = write(900, temp, stops + ["\n->", f"\n{plan.count + 1}|"], f"{label.capitalize()}, after '{opt['text'][:40]}'")
                raw_parts.append(chunk)
                chunk = SW.counted(chunk, plan.count)
                got = SW.parse_model_part(chunk)
                lines, notes = SW.tidy_prose([l for l in got.lead if not SW.CMD_LINE.match(l)], opt["indent"], exact, cands, box)
                fixes += notes
                if len(lines) > 2 and openings and G.same_again(lines[0], openings):
                    lines = lines[1:]                          # it opened with another answer's first line
                if lines:
                    opt["prose"] = lines
                    openings.append(lines[0].strip()[:160])
                else:
                    fixes.append(f"{label}: no branch came back for '{opt['text']}'; kept the short lines")
        written += SW.render(built)
        seen += SW.view(built)
    if cfg.get("scene_fix_lines", True):
        written, notes = _fix_lines(ws, plan, written, client, budget, temp, stops, extra, emit, cancel, show, exact, cands)
        fixes += notes
    final = f"title: {plan.title}\n---\n" + "\n".join(written) + "\n===\n"
    final = fix_yarn_conditions(final, fixes)
    final = fix_colons(final, fixes, ws.ix)
    fixes = list(dict.fromkeys(fixes))
    emit({"type": "text", "text": final})
    result = {"kind": "scene", "model": st["model"], "used": plan.used, "trimmed": plan.trimmed, "examples": plan.examples,
              "title": plan.title, "text": final, "fixes": fixes, "parts": len(parts), "raw_parts": raw_parts, "style": plan.manner,
              "plan": getattr(plan, "plan_text", "")}
    if save:
        path = ws.scene_path(plan.title)
        backup = ws.save_text(path, final)
        DA.record(ws, plan.title, plan.scene_base)
        result.update({"saved_to": str(path), "backup": str(backup) if backup else None, "age": DA.age(ws, plan.title)})
    result["problems"] = [p.to_dict() for p in ws.check_scene(plan.title, final)]
    return result


def _add_new_options(plan) -> None:
    """The options planned from the brief, put after the existing ones of their question (a scene with <<if>> blocks)."""
    import scene_tree as ST
    from scene_writer import _indent
    groups: list[dict] = []

    def walk(items):
        for x in items:
            if x["t"] == "opts":
                groups.append(x)
            elif x["t"] == "if":
                for _c, a in x["arms"]:
                    walk(a)
    walk(plan.tree)
    if not groups or not getattr(plan, "new_options", None):
        return
    least = min(_indent(g["opts"][0]["line"]) for g in groups)
    groups = [g for g in groups if _indent(g["opts"][0]["line"]) == least]
    for n, k in enumerate(sorted(plan.option_parts if getattr(plan, "option_parts", None) else plan.new_options)):
        for o in plan.new_options.get(k, []):
            if n < len(groups):
                g = groups[n]
                ind = g["opts"][-1]["ind"]
                g["opts"].append({"line": f"{g['ind']}-> {o.text}", "text": o.text, "ind": ind,
                                  "items": [{"t": "cmd", "s": ind + c.strip()} for c in o.body if c.strip()]})


def _fix_lines(ws: Workspace, plan, written: list[str], client, budget: int, temp: float, stops: list, extra: dict, emit,
               cancel, show, exact: dict, cands: list) -> tuple[list[str], list[str]]:
    """Has the model write the lines again that slipped into real history or lean on its stock phrases (a jaw tightening,
    "the question is whether"). A new line is only taken when it is cleaner than the old one."""
    import scene_writer as SW

    def prose(l: str) -> bool:
        return bool(l.strip()) and not SW.CMD_LINE.match(l) and not l.strip().startswith(("->", "//", "Dev Note:"))

    def faults(l: str, before: list[str] = ()) -> tuple[list, list]:
        stock = G.stock_hits(l)
        again = G.echo(l, list(before)) if before and SW.SPEAKER.match(l.strip()) else ""
        if again:
            stock = [f'hands back the words "{again}" from the line before: answer with something new'] + stock
        if G.chained(l, bool(SW.SPEAKER.match(l.strip()))):
            stock = stock + ["a chain of and... and... and: say it in two or three plain sentences, and drop what repeats"]
        said = SW.SPEAKER.match(l.strip())
        if said and re.search(r"[.!?]\s+(?:He|She)(?:'d| had) (?:been|looked|turned|picked|set|put|taken|read|said)\b", said.group(3)):
            stock = stock + ["narration inside somebody's speech: keep only what they say"]
        return G.trap_hits(l, plan.turn, plan.iso), stock

    def before(i: int) -> list[str]:
        # What the player has read by then: this stretch, and the talk before the choice or case it stands under; not
        # what follows the other options.
        deep = lambda l: len(l) - len(l.lstrip())  # noqa: E731
        out, level = [], deep(written[i])
        for j in range(i - 1, -1, -1):
            if deep(written[j]) > level:
                continue
            if re.match(r"\s*(?:->|<<\s*(?:if|elseif|else)\b)", written[j]):
                level = min(level, deep(written[j]))
                continue
            if prose(written[j]):
                out.insert(0, written[j])
            if len(out) >= 40:
                break
        return out

    written = [l for l in written if not (prose(l) and SW.self_talk(l))]
    # The same sentence twice in a row (the model running dry): the second one goes.
    twice = [i for i, l in enumerate(written) if prose(l) and (
        G.same_again(l, before(i)) or (i + 1 < len(written) and prose(written[i + 1]) and G.restart(l, written[i + 1])))]
    written = [l for i, l in enumerate(written) if i not in twice]
    # A scene that opens on the light or the weather: it opens on the next line instead.
    first = next((i for i, l in enumerate(written) if prose(l)), None)
    plain = NA.on(plan)
    dull = not plain and first is not None and not SW.SPEAKER.match(written[first].strip()) and G.LIGHT.search(written[first])
    if dull:
        del written[first]
    trimmed = ([f"left out {len(twice)} line{'s' if len(twice) > 1 else ''} that said the same again"] if twice else []) + (
        ["left out an opening line about the light or the weather"] if dull else [])

    idx = [i for i, l in enumerate(written) if prose(l)]
    allowed = max(1, len(idx) // 15)                        # a stock phrase now and then is how people write
    picked, spare = [], 0
    sense = _proofread(plan, written, idx, client, budget, stops, emit, cancel, show) if ws.cfg.get("scene_proofread", True) else {}
    # The last line of a stretch (before the options, or under one): where the narration style must not go out on a flourish.
    closing = {i for i in idx if plain and (i + 1 >= len(written) or not prose(written[i + 1]))}
    for i in idx:
        wrong, stock = faults(written[i], before(i))
        novel = NA.faults(written[i], i in closing) if plain else []
        if i in sense:
            wrong = wrong + [("", sense[i])]
        if novel:
            stock = novel + stock
        elif not wrong and stock:
            spare += 1
            if spare <= allowed and len(stock) < 2 and "hands back" not in stock[0] and "a chain of" not in stock[0]:
                continue
        if wrong or stock:
            picked.append((i, wrong, stock))
    picked.sort(key=lambda p: (not p[1], -len(p[2])))
    picked = sorted(picked[:28])
    if not picked:
        return (NA.said_before(written) if plain else written), trimmed
    emit({"type": "status", "message": f"Going over {len(picked)} line{'s' if len(picked) > 1 else ''} that sounded stock or "
                                       "slipped into real history..."})
    items = []
    for i, wrong, stock in picked:
        near = [j for j in idx if j < i][-1:] + [j for j in idx if j > i][:1]
        prev = next((written[j].strip() for j in near if j < i), "")
        after = next((written[j].strip() for j in near if j > i), "")
        why = "; ".join([f"\"{w}\" isn't true in this world ({t})" if w else f"a reader stops here: {t}" for w, t in wrong]
                        + ([f"{'reads like a novel' if plain else 'stock phrase'} ({', '.join(stock[:3])})"] if stock else []))
        items.append((i, prev, written[i].strip(), after, why))
    SP.set_scene_fixes(plan, items)
    plan.fit(budget, client.count_tokens)
    show()
    chunk, _f = client.stream_chat(plan.messages(), 1800, temp, on_token=lambda p: emit({"type": "token", "text": p}),
                                   cancel=cancel, stop=stops[:1], extra=extra)
    out: list = list(written)
    cut = done = 0
    faulty = {i: (len(w), len(s)) for i, w, s in picked}
    for raw in chunk.split("\n"):
        m = re.match(r"^\s*(?:LINE\s*)?(\d+)\s*\|\s*(.+?)\s*$", raw)
        if not m or int(m.group(1)) not in faulty or out[int(m.group(1))] != written[int(m.group(1))]:
            continue
        i, new = int(m.group(1)), m.group(2)
        old = written[i]
        indent = old[:len(old) - len(old.lstrip())]
        if new.strip().strip(".").upper() == "CUT":
            # Only stage business goes, and never the last line under an option or before a choice.
            alone = not any(prose(l) and l is not None for l in _around(out, i, indent))
            if (not SW.SPEAKER.match(old.strip()) or i in sense) and not alone:
                out[i] = None
                cut += 1
            continue
        lines, _n = SW.tidy_prose([new], indent, exact, cands, NA.BOX_CHARS if plain else 240)
        was, now = SW.SPEAKER.match(old.strip()), SW.SPEAKER.match(lines[0].strip()) if lines else None
        if not lines or bool(was) != bool(now) or (was and now and was.group(2).strip() != now.group(2).strip()):
            continue
        wrong, stock = faults(" ".join(lines), before(i))
        stock = (NA.faults(" ".join(lines), i in closing) if plain else []) + stock
        if (len(wrong), len(stock)) < faulty[i]:
            out[i] = "\n".join(lines)
            done += 1
    final = [l for x in out if x is not None for l in x.split("\n")]
    written = final                                         # a new line may say what a neighbour says already
    for i in range(1, len(written)):
        if prose(written[i]) and prose(written[i - 1]):
            written[i] = SW.stranded(written[i], written[i - 1])
    final = [l for i, l in enumerate(written) if not (prose(l) and (
        G.same_again(l, before(i)) or (i + 1 < len(written) and prose(written[i + 1]) and G.restart(l, written[i + 1]))))]
    notes = []
    if done or cut:
        notes.append(f"wrote {done} line{'s' if done != 1 else ''} again"
                     + (f" and cut {cut}" if cut else "") + " (stock phrases, echoes or real history)")
    if plain:
        final = NA.said_before(final)
    left = [w for l in final if prose(l) for w, _t in G.trap_hits(l, plan.turn, plan.iso)]
    if left:
        notes.append("still from real history, please look: " + ", ".join(dict.fromkeys(left)))
    return final, trimmed + notes


def _proofread(plan, written: list[str], idx: list[int], client, budget: int, stops: list, emit, cancel, show) -> dict[int, str]:
    """Asks the model which lines a reader would stumble over: {index in written: what is wrong}."""
    emit({"type": "status", "message": "Reading the scene through for lines that make no sense..."})
    number = {i: n for n, i in enumerate(idx, 1)}
    SP.set_scene_proof(plan, [f"{number[i]} | {l.strip()}" if i in number else l.strip() for i, l in enumerate(written)
                              if i in number or re.match(r"\s*(?:->|<<\s*(?:if|elseif|else|endif)\b)", l)])
    plan.fit(budget, client.count_tokens)
    show()
    reply, _f = client.stream_chat(plan.messages(), 600, 0.2, on_token=lambda p: emit({"type": "token", "text": p}),
                                   cancel=cancel, stop=stops[:1], extra={})
    out: dict[int, str] = {}
    for m in re.finditer(r"(?m)^\s*(?:line\s*)?(\d{1,3})\s*[|:.)]\s*(.{8,200})$", reply, re.I):
        n = int(m.group(1))
        if 1 <= n <= len(idx) and len(out) < 12:
            out.setdefault(idx[n - 1], m.group(2).strip())
    return out


def _around(lines: list, i: int, indent: str) -> list[str]:
    """The other lines of the same stretch as line i: under the same option, or before the same choice."""
    out = []
    for step in (-1, 1):
        j = i + step
        while 0 <= j < len(lines):
            l = lines[j]
            if l is not None:
                if l.strip().startswith("->") or (l.strip() and l[:len(l) - len(l.lstrip())] != indent):
                    break
                out.append(l)
            j += step
    return out


def _merge_continuation(existing: str, chunk: str) -> str:
    tail = existing[-400:]
    for k in range(min(len(tail), len(chunk)), 20, -1):
        if tail.endswith(chunk[:k]):
            return chunk[k:]
    return chunk


# ---- CLI ------------------------------------------------------------------------------------------
def _print_problems(probs: list, label: str) -> None:
    if not probs:
        print(f"{label}: no problems")
        return
    print(f"{label}:")
    for p in probs:
        d = p if isinstance(p, dict) else p.to_dict()
        print(f"  {d['severity']:<8} line {d['line']:<4} {('[' + d['block'] + '] ') if d.get('block') else ''}{d['message']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Blood and Soil writer (local model via KoboldCpp)")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int)
    ap.add_argument("--scene", metavar="NODE")
    ap.add_argument("--paths", metavar="LEADER")
    ap.add_argument("--events", metavar="ISO")
    ap.add_argument("--decisions", metavar="ISO")
    ap.add_argument("--leader", help="with --decisions: the leader (default any)")
    ap.add_argument("--edit", metavar="ID", nargs="+", help="copy existing paths/events/decisions into an edit draft")
    ap.add_argument("--rewrite", metavar="DRAFT", help="rewrite the wording of a draft's ## EDIT blocks with the model")
    ap.add_argument("--draft", help="with --edit: the draft to add them to (default '<ISO> edits')")
    ap.add_argument("--count", type=int)
    ap.add_argument("--brief", default="")
    ap.add_argument("--lines", default="30-50")
    ap.add_argument("--style", choices=["novel", NA.NAME], default="novel", help="with --scene: a visual novel (mostly dialogue) or plain narration")
    ap.add_argument("--temperature", type=float)
    ap.add_argument("--prompt-only", action="store_true")
    ap.add_argument("--check", metavar="FILE", nargs="+")
    ap.add_argument("--export", action="store_true")
    ap.add_argument("--publish", action="store_true", help="export, then run Build Country Content in Unity")
    ap.add_argument("--unity-state", action="store_true")
    ap.add_argument("--overwrite-scenes", action="store_true")
    ap.add_argument("--no-compile", action="store_true")
    ap.add_argument("--build-lorebook", action="store_true")
    ap.add_argument("--install", action="store_true", help="install the SillyTavern extension, plugin, lorebook and card")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if args.serve:
        from server import serve
        return serve(args.port)
    if args.install or args.build_lorebook:
        import st_setup
        return st_setup.main(load_config(), lorebook_only=args.build_lorebook and not args.install)

    ws = Workspace()
    if args.check:
        worst = 0
        for f in args.check:
            p = Path(f)
            if not p.exists():
                p = ws.content_path(f)
            text = p.read_text(encoding="utf-8-sig")
            if p.suffix == ".yarn":
                nodes = split_nodes(text)
                probs = [x.to_dict() for x in ws.check_scene(nodes[0]["title"], text)] if nodes else []
            else:
                _b, probs = ws.check_content(text, p.name)
                probs = [x.to_dict() for x in probs]
            _print_problems(probs, str(p))
            worst = max(worst, 1 if any(x["severity"] == "error" for x in probs) else 0)
        return worst
    if args.unity_state:
        print(json.dumps(ws.unity_state(), indent=1))
        return 0
    if args.export or args.publish:
        if args.publish:
            res = ws.publish(overwrite_scenes=args.overwrite_scenes, compile_check=not args.no_compile)
        else:
            res = ws.export(overwrite_scenes=args.overwrite_scenes, compile_check=not args.no_compile)
        for line in res["log"]:
            print(line)
        for s in res["scenes"]:
            print(f"scene {s['node']}: {s['status']} ({s['file']})")
        for s in res["skipped"]:
            print(f"skipped {s.get('id', '')} in {s['draft']}: {s['reason']}")
        if res["compile"]:
            print("compile check:", "OK" if res["compile"]["ok"] else "FAILED\n" + res["compile"]["message"])
        print(f"Exported {res['paths']} path(s), {res['events']} event(s), {res['decisions']} decision(s) and "
              f"{res['edits']} edit(s).")
        if res.get("unity"):
            u = res["unity"]
            print(f"Unity ({u.get('mode', 'editor')}): {u['message']}")
            for line in u.get("errors", [])[:60]:
                print("  " + line)
        print(res["next"])
        if res.get("unity") and not res["unity"].get("ok"):
            return 1
        return 0 if not res["compile"] or res["compile"]["ok"] else 1

    if args.edit:
        r = ws.add_edits(args.edit, args.draft)
        print(f"{r['name']}: added {', '.join(r['added']) or 'nothing'}")
        for i, d in r["already"].items():
            print(f"  {i} is already being edited in {d}")
        for i in r["missing"]:
            print(f"  no path, event or decision called {i}")
        return 0
    job = None
    if args.rewrite:
        job = {"kind": "rewrite", "draft": args.rewrite}
    elif args.scene:
        job = {"kind": "scene", "title": args.scene, "lines": args.lines, "style": args.style}
    elif args.paths:
        job = {"kind": "paths", "leader": ws.ix.resolve_leader(args.paths) or args.paths, "count": args.count or 3}
    elif args.events:
        job = {"kind": "events", "iso": args.events, "count": args.count or 2}
    elif args.decisions:
        job = {"kind": "decisions", "iso": args.decisions, "leader": ws.ix.resolve_leader(args.leader or "") or None,
               "count": args.count or 1}
    if not job:
        ap.print_help()
        return 0
    job["brief"] = args.brief
    if args.temperature is not None:
        job["temperature"] = args.temperature
    if args.prompt_only:
        plan = make_plan(ws, job)
        for m in plan.messages():
            print(f"===== {m['role']} =====\n{m['content']}\n")
        print(f"[{len(plan.system + plan.user)} characters]", file=sys.stderr)
        return 0

    def on_event(e):
        if e["type"] == "token":
            print(e["text"], end="", flush=True)
        elif e["type"] == "status":
            print(f"\n[{e['message']}]", file=sys.stderr, flush=True)
        elif e["type"] == "prompt":
            print(f"[model {e['model']}, context {e['ctx']}, prompt {e['prompt_tokens']} tokens"
                  + (f"; trimmed: {'; '.join(e['trimmed'])}" if e["trimmed"] else "") + "]", file=sys.stderr, flush=True)

    try:
        res = generate(ws, job, on_event=on_event)
    except (KoboldError, ValueError) as e:
        print(f"\nerror: {e}", file=sys.stderr)
        return 2
    except (Cancelled, KeyboardInterrupt):
        KoboldClient(ws.cfg["kobold_url"]).abort()
        print("\ncancelled", file=sys.stderr)
        return 130
    print()
    for f in res["fixes"]:
        print(f"  auto-fix: {f}")
    _print_problems(res["problems"], res.get("saved_to", ""))
    return 1 if any(p["severity"] == "error" for p in res["problems"]) else 0


if __name__ == "__main__":
    sys.exit(main())
