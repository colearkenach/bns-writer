"""What scenes set and ask for, and how a path's scenes follow each other (Dec 2026).

For the Scenes tab's Story panel: the scenes the player has been through before this one (the path's prerequisites, and
theirs) with the flags each of their options set, so a scene can answer them with <<if flag("X")>>; the scenes that
follow; and where the flags this scene sets are asked for (scenes, events, paths, decisions). A saved scene draft counts
in place of the project's version, since that is what will be there.

Also the lists the page's autocomplete and Insert button pick from (kit()).
"""
from __future__ import annotations

import re
from pathlib import Path

import filecache as fc
import yarn_commands as YC
from project_index import split_nodes, turn_to_date

_CMD = re.compile(r"^\s*<<\s*(\w+)\s*(.*?)\s*>>")
_ARGS = re.compile(r'"[^"]*"|\S+')
_SAYS = re.compile(r'^([^:"<>#\[\]{}]{1,60}?):(?:\s|$)')
_READ = re.compile(r'\b(flag|counter)\s*\(\s*"([^"]+)"')
_COND_FLAG = re.compile(r"\bflag (\w+)")
_COND_COUNTER = re.compile(r"\b(\w+) (?:==|!=|>=|<=|>|<) -?\d")
_FILES = fc.FileCache()


def scan_node(body: list[str]) -> dict:
    """{"sets": [[key, on, option]], "counts": [[key, amount, option]], "reads": [keys], "used": [[command, args]],
    "says": {speaker: lines}}"""
    sets, counts, reads, used, says = [], [], set(), [], {}
    stack: list[tuple[int, str]] = []            # the options a line sits under
    for raw in body:
        s = raw.strip()
        if not s or s.startswith("//"):
            continue
        exp = raw.expandtabs(4)
        indent = len(exp) - len(exp.lstrip())
        while stack and indent <= stack[-1][0]:
            stack.pop()
        for _fn, key in _READ.findall(s):
            reads.add(key)
        if s.startswith("->"):
            stack.append((indent, re.sub(r"\s*(<<.*|#line:\w+.*)$", "", s[2:].strip())))
            continue
        m = _CMD.match(raw)
        who = None if m else _SAYS.match(s)
        if who and who.group(1).lower() != "dev note":
            says[who.group(1)] = says.get(who.group(1), 0) + 1
        if not m or m.group(1) in ("if", "elseif", "else", "endif"):
            continue
        cmd, args = m.group(1), [a.strip('"') for a in _ARGS.findall(m.group(2))]
        used.append([cmd, args])
        option = stack[-1][1] if stack else ""
        if cmd == "set_flag" and args:
            sets.append([args[0], not (len(args) > 1 and args[1].lower() == "false"), option])
        elif cmd == "clear_flag" and args:
            sets.append([args[0], False, option])
        elif cmd in ("add_counter", "set_counter") and len(args) > 1:
            counts.append([args[0], ("=" if cmd == "set_counter" else "") + args[1], option])
    return {"sets": sets, "counts": counts, "reads": sorted(reads), "used": used, "says": says}


def _scan_file(path: str) -> dict:
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    return {n["title"]: scan_node(n["body"]) for n in split_nodes(text)}


_LAST: dict = {}


def links(ws) -> dict:
    """{"nodes": {title: scan_node()}, "readers": {key: [{"kind", "id", "name"}]}, "used": {command: [{value: times}...]}}"""
    ix = ws.ix
    drafts = {t: ws.scene_path(t) for t in ws.scene_drafts() if t in ix.nodes}
    stamp = (id(ix), ix.signature, tuple(sorted((t, p.stat().st_mtime_ns) for t, p in drafts.items() if p.exists())))
    if _LAST.get("stamp") == stamp:
        return _LAST["out"]
    nodes: dict[str, dict] = {}
    for yf in ix.yarn_files:
        p = str(ix.dialogue / yf["file"])
        try:
            nodes.update(_FILES.get(p, ix._stats.get(p), _scan_file))
        except OSError:
            continue
    for t, p in drafts.items():
        try:
            found = _scan_file(str(p))
        except OSError:
            continue
        if t in found:
            nodes[t] = found[t]
    readers: dict[str, list] = {}

    def reads(keys, kind: str, id_: str, name: str):
        for k in sorted(set(keys)):
            readers.setdefault(k, []).append({"kind": kind, "id": id_, "name": name})

    def cond_keys(conds) -> list:
        text = " ; ".join(conds)
        return _COND_FLAG.findall(text) + _COND_COUNTER.findall(text)
    for t, n in nodes.items():
        path = ix.paths.get(t)
        reads(n["reads"], "scene", t, path["name"] if path else "")
    for p in ix.paths.values():
        reads(cond_keys(p["conditions"]), "path", p["id"], p["name"])
    for e in ix.events.values():
        reads(cond_keys(e["conditions"] + [c for o in e["options"] for c in o["show_if"]]), "event", e["id"], e["title"])
    for d in ix.decisions.values():
        reads(cond_keys(d["conditions"] + [c for a in d["approaches"] for c in a["conditions"] + a["fail_if"]]), "decision", d["id"], d["title"])
    # What the free-form arguments are given elsewhere (a bill's id, a music track...), for suggestions
    used: dict[str, list] = {}
    free = {n: [i for i, a in enumerate(c["args"]) if a["kind"] == "any"] for n, c in YC.load(ix.assets)["commands"].items()}
    for n in nodes.values():
        for cmd, args in n["used"]:
            for i in free.get(cmd) or []:
                if i < len(args):
                    cols = used.setdefault(cmd, [])
                    while len(cols) <= i:
                        cols.append({})
                    cols[i][args[i]] = cols[i].get(args[i], 0) + 1
    says: dict[str, int] = {}
    for n in nodes.values():
        for who, times in n["says"].items():
            says[who] = says.get(who, 0) + times
    out = {"nodes": nodes, "readers": readers, "used": used, "says": says}
    _LAST.update(stamp=stamp, out=out)
    return out


def scene_state(ix, title: str) -> str:
    """"notes" (still developer notes), "written", "empty", or "" when there is no such scene."""
    n = ix.nodes.get(title)
    if not n:
        return ""
    return "notes" if n.get("dev_notes") and n.get("prose", 0) <= 2 else ("written" if n.get("prose") else "empty")


def context(ws, title: str) -> dict:
    """The Story panel of one scene."""
    ix = ws.ix
    ln = links(ws)
    drafts = ws.scene_drafts()
    label = lambda k: (ix.variables.get(k) or {}).get("label", "")          # noqa: E731
    path = ix.paths.get(title) or next((p for p in ix.paths.values() if p["scene"] == title), None)

    def brief(p: dict, **more) -> dict:
        t = p["scene"]
        return {"id": p["id"], "name": p["name"], "scene": t if t in ix.nodes else "", "date": turn_to_date(p["turn"]),
                "state": scene_state(ix, t), "draft": t in drafts, **more}

    def flags_of(t: str) -> list:
        out: dict[str, dict] = {}
        for key, on, option in (ln["nodes"].get(t) or {}).get("sets") or []:
            f = out.setdefault(key, {"key": key, "label": label(key), "options": [], "clears": []})
            (f["options"] if on else f["clears"]).append(option)
        return list(out.values())
    out = {"title": title, "path": None, "before": [], "after": [], "excludes": [], "sets": []}
    if path:
        leader = ix.path_leader.get(path["id"]) or ""
        tree = sorted(ix.leader_tree(leader), key=lambda p: (p["turn"], p["y"], p["x"])) if leader else []
        out["path"] = {**brief(path), "leader": leader, "leader_name": (ix.leaders.get(leader) or {}).get("name", ""),
                       "iso": ix.iso_of_leader(leader) if leader else "",
                       "written": sum(1 for p in tree if scene_state(ix, p["scene"]) == "written"), "total": len(tree)}
        # Prerequisites, and theirs: nearest first. "either": only one of an "A or B" group has to be done.
        seen, front = {path["id"]}, [(path, False)]
        while front and len(out["before"]) < 40:
            nxt = []
            for p, maybe in front:
                for group in p["needs"]:
                    for pid in group:
                        if pid in seen or pid not in ix.paths:
                            continue
                        seen.add(pid)
                        q, either = ix.paths[pid], maybe or len(group) > 1
                        out["before"].append(brief(q, either=either, sets=flags_of(q["scene"])))
                        nxt.append((q, either))
            front = nxt
        out["after"] = [brief(p) for p in ix.paths.values() if any(path["id"] in g for g in p["needs"])]
        out["excludes"] = [brief(ix.paths[p]) for p in path["excludes"] if p in ix.paths]
    for f in flags_of(title):
        f["readers"] = [r for r in ln["readers"].get(f["key"], []) if not (r["kind"] == "scene" and r["id"] == title)][:12]
        out["sets"].append(f)
    return out


def kit(ws) -> dict:
    """Everything the page's autocomplete and Insert button pick from. (The characters come from /api/characters.)"""
    ix = ws.ix
    if not ix.yarn_sets["flag"]:
        ix.scan_yarn_keys()
    spec = YC.load(ix.assets)
    ln = links(ws)
    flags = {k: "" for k in ix.yarn_sets["flag"]}
    counters = {k: {"key": k} for k in ix.yarn_sets["counter"]}
    for v in ix.variables.values():
        if v["type"] == "counter":
            counters[v["key"]] = {"key": v["key"], "label": v["label"], "min": v["min"], "max": v["max"], "shown": v["shown"]}
            flags.pop(v["key"], None)
        else:
            flags[v["key"]] = v["label"]
            counters.pop(v["key"], None)
    return {
        "commands": list(spec["commands"].values()), "functions": list(spec["functions"].values()), "from_code": spec["from_code"],
        "used": {c: [sorted(col, key=lambda v: (-col[v], v))[:80] for col in cols] for c, cols in ln["used"].items()},
        "flags": [[k, flags[k]] for k in sorted(flags)], "counters": [counters[k] for k in sorted(counters)],
        "events": [[e["id"], e["title"]] for e in ix.events.values()],
        "wars": [{"id": w["id"], "name": w["name"], "sides": [s["name"] for s in w["sides"]]} for w in ix.wars.values()],
        "paths": [[p["id"], p["name"]] for p in ix.paths.values()],
        "nodes": [[t, (ix.paths.get(t) or {}).get("name", "")] for t in ix.nodes],
        "countries": [[i, ix.countries.get(i, {}).get("name", "")] for i in sorted(ix.isos) if i],
        "speakers": sorted(([w, n] for w, n in ln["says"].items()), key=lambda x: (-x[1], x[0])),
        "factions": sorted([t, n] for t, n in ix.factions.items()),
    }
