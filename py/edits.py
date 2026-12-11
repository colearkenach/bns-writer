"""Edits to paths, events and decisions that already exist ("## EDIT PATH id" blocks).

An edit block is the item written out in the draft format (Edit in a draft on the page does that). On check and
export it is compared field by field with the asset as it is now, and only what differs becomes a change. Export
turns the changes into a fix that Build Country Content applies to the asset (WorldContent.Writer.cs); a fix only
writes when the asset differs, so running the build again changes nothing.

Conditions and effects are compared in parsed form, so wording ("add X +1" / "add X 1") doesn't count as a change.
Lists holding things the draft format can't write (elections, annexations...) can be kept as they are but not
changed here; change those in Unity.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import drafts as D
from project_index import ProjectIndex, date_to_turn


@dataclass
class Change:
    field: str              # e.g. "name", "conditions", "option.2.text", "approach.1.done", "options.count"
    label: str              # for people: "name", "option 2's effects"
    value: object
    line: int


# ---- canonical forms ----------------------------------------------------------------------------
def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _freeze(x):
    if isinstance(x, (list, tuple)):
        return tuple(_freeze(i) for i in x)
    return x


def _canon_cond_tuple(e):
    if not isinstance(e, tuple):
        return e
    if e[0] == "cmp":
        _t, key, op, n = e
        if op == ">":
            return ("cmp", key, ">=", n + 1)
        if op == "<":
            return ("cmp", key, "<=", n - 1)
        return e
    if e[0] in ("or", "and"):
        return (e[0], tuple(_canon_cond_tuple(x) for x in e[1]))
    return e


def canon_condition(text: str, ix: ProjectIndex):
    t = _norm(text)
    try:
        return _canon_cond_tuple(_freeze(D.parse_condition(t, ix)))
    except ValueError:
        return ("raw", D._unwrap(t))


def canon_effect(text: str, ix: ProjectIndex):
    t = _norm(text)
    if t.startswith("random: "):
        r = _parse_random(t, ix)
        return r if r else ("raw", t)
    try:
        return _freeze(D.parse_effect(t, ix))
    except ValueError:
        return ("raw", t)


def _parse_random(desc: str, ix: ProjectIndex):
    outs = []
    for part in desc[len("random: "):].split(" | "):
        m = re.match(r"^(\d+(?:\.\d+)?)%:\s*(.*?)\s*=>\s*(.*)$", part.strip())
        if not m:
            return None
        effs = tuple(canon_effect(x, ix) for x in D.split_effects(m.group(3))) if m.group(3).strip() else ()
        outs.append((float(m.group(1)), _norm(m.group(2)), effs))
    return ("random", tuple(outs))


def conds_from_asset(items: list[str], ix: ProjectIndex) -> tuple:
    return tuple(canon_condition(D._unwrap(c), ix) for c in items)


def conds_from_draft(items: list, ix: ProjectIndex) -> tuple:
    return tuple(canon_condition(v, ix) for _ln, v in items if v.strip())


SEVERAL_RANDOM = (("raw", "several random effects"),)


def effects_from_asset(items: list[str], ix: ProjectIndex) -> tuple:
    effs = [canon_effect(e, ix) for e in items]
    randoms = [e for e in effs if e[0] == "random"]
    if len(randoms) > 1:
        return SEVERAL_RANDOM
    rest = [e for e in effs if e[0] != "random"]
    return tuple(rest + randoms)


def effects_from_draft(lines: list, outcomes: list, ix: ProjectIndex) -> tuple:
    effs = []
    for _ln, v in lines:
        for part in D.split_effects(v):
            effs.append(canon_effect(part, ix))
    if outcomes:
        outs = []
        for _ln, w, msg, txt in outcomes:
            inner = tuple(canon_effect(x, ix) for x in D.split_effects(txt)) if txt.strip() else ()
            outs.append((float(w), _norm(msg), inner))
        effs.append(("random", tuple(outs)))
    return tuple(effs)


def has_raw(x) -> list[str]:
    """The raw (unwritable) items inside a canonical list."""
    out = []
    if isinstance(x, tuple):
        if len(x) == 2 and x[0] == "raw" and isinstance(x[1], str):
            return [x[1]]
        for i in x:
            out += has_raw(i)
    return out


# ---- diffs ------------------------------------------------------------------------------------------
class _Diff:
    def __init__(self, b: D.Block, ix: ProjectIndex):
        self.b, self.ix = b, ix
        self.changes: list[Change] = []
        self.errors: list[tuple[int, str]] = []

    def text(self, key: str, current: str, fld: str, label: str, *, required=False):
        if key not in self.b.fields:
            if required:
                self.errors.append((self.b.line, f"{key.title()}: missing (an edit keeps every field; copy it back)"))
            return
        new = self.b.get(key)
        if _norm(new) != _norm(current):
            self.changes.append(Change(fld, label, new.strip(), self.b.line_of(key)))

    def value(self, new, current, fld: str, label: str, line: int):
        if new != current:
            self.changes.append(Change(fld, label, new, line))

    def cond_list(self, new: tuple, current: tuple, fld: str, label: str, line: int):
        if new == current:
            return
        raw = has_raw(new)
        if raw:
            self.errors.append((line, f"{label}: the writer can't write '{raw[0]}', so this list can only be kept as it "
                                      "is. Undo the change here, or change it in Unity"))
            return
        self.changes.append(Change(fld, label, new, line))

    def eff_list(self, new: tuple, current: tuple, fld: str, label: str, line: int, baseline=None):
        """baseline(): the same list as the draft writes the game's own one. A list with several random groups can't be
        written in a draft (all its 'NN%:' lines read as one group), so it is left alone while it still reads as the
        game's own, and a change to it is refused: the export would have merged the groups (Dec 2026: an edit of
        IT_LuganoAiProtocol's title also rewrote option 1's 40/40/20 and 25/75 rolls as one roll)."""
        if current == SEVERAL_RANDOM:
            if baseline is not None and new == baseline():
                return
            self.errors.append((line, f"{label}: the game's list has several random rolls, which an edit can't write "
                                      "back. Undo the change to it here, or change it in Unity"))
            return
        self.cond_list(new, current, fld, label, line)


def _date_field(b: D.Block, key: str, default: int, errors) -> int:
    v = b.get(key)
    if not v or v.lower() in ("-", "none", "no", "never"):
        return default
    t = date_to_turn(re.split(r"[,(]", v)[0].strip())
    if t is None:
        errors.append((b.line_of(key), f"{key.title()}: '{v}' is not a date (YYYY-MM)"))
        return default
    return t


def diff_path(b: D.Block, p: dict, ix: ProjectIndex) -> _Diff:
    d = _Diff(b, ix)
    leader = ix.path_leader.get(p["id"])
    if b.get("leader") and leader and ix.resolve_leader(b.get("leader")) != leader:
        d.errors.append((b.line_of("leader"), f"this path is in {leader}'s tree; moving it to another leader isn't "
                                              "supported (change the Leader line back)"))
    if b.scene is not None and b.scene.strip():
        d.errors.append((b.scene_line or b.line, "an edit can't change the scene: edit it in the Scenes tab (remove the "
                                                 "Scene section here)"))
    d.text("name", p["name"], "name", "name", required=True)
    d.text("description", p["description"], "description", "description", required=True)
    d.text("note", p["notes"], "notes", "design note")
    pos = b.get("position")
    if pos:
        m = re.match(r"^\(?\s*(-?\d+)\s*[, ]\s*(-?\d+)\s*\)?$", pos)
        if not m:
            d.errors.append((b.line_of("position"), f"Position: '{pos}' should be two whole numbers, e.g. 3, 2"))
        else:
            d.value((int(m.group(1)), int(m.group(2))), (p["x"], p["y"]), "position", "position", b.line_of("position"))
    turn = _date_field(b, "available", 1, d.errors)
    d.value(turn, p["turn"], "turn", "available date", b.line_of("available"))
    dl = b.get("deadline")
    dturn = _date_field(b, "deadline", 0, d.errors)
    expiry = "fail" if "fail" in dl.lower() else "bypass"
    cur_exp = p["expiry"] if p["deadline"] else "bypass"
    d.value((dturn, expiry if dturn else "bypass"), (p["deadline"], cur_exp if p["deadline"] else "bypass"),
            "deadline", "deadline", b.line_of("deadline"))
    needs = [D._path_list(v) for _ln, v in b.all("needs")]
    if sorted(sorted(g) for g in needs) != sorted(sorted(g) for g in p["needs"]):
        line = b.all("needs")[0][0] if b.all("needs") else b.line
        d.changes.append(Change("needs", "prerequisites", needs, line))
    excludes = [i for _ln, v in b.all("excludes") for i in D._path_list(v)]
    if sorted(excludes) != sorted(p["excludes"]):
        line = b.all("excludes")[0][0] if b.all("excludes") else b.line
        d.changes.append(Change("excludes", "mutually exclusive paths", excludes, line))
    line = b.all("if")[0][0] if b.all("if") else b.line
    d.cond_list(conds_from_draft(b.all("if"), ix), conds_from_asset(p["conditions"], ix), "conditions", "conditions", line)
    line = b.all("on done")[0][0] if b.all("on done") else b.line

    def base():
        bb = D.parse(D.path_to_text(p, ix, edit=True))[0][0]
        return effects_from_draft(bb.all("on done"), bb.outcomes, ix)
    d.eff_list(effects_from_draft(b.all("on done"), b.outcomes, ix), effects_from_asset(p["effects"], ix),
               "effects", "completion effects", line, base)
    return d


def diff_event(b: D.Block, e: dict, ix: ProjectIndex) -> _Diff:
    d = _Diff(b, ix)
    country = D.event_country(e)
    if b.get("country") and b.get("country") != country:
        d.errors.append((b.line_of("country"), f"Country: this event is filed under {country}; moving it isn't supported"))
    super_now = e["super"]
    if b.get("super") and (b.get("super").lower() in ("yes", "true", "y", "1")) != super_now:
        d.errors.append((b.line_of("super"), "Super: an event can't be turned into a super event (or back) here; make a "
                                             "new event instead"))
    default_owner = "" if super_now else country
    owner = b.get("owner") if "owner" in b.fields else default_owner
    if owner.lower() in ("none", "-", "nobody"):
        owner = ""
    d.value(owner, e["owner"], "owner", "owner", b.line_of("owner"))
    d.text("title", e["title"], "title", "title", required=True)
    d.text("text", e["text"], "text", "text", required=True)
    if super_now:
        d.text("quote", e["quote"], "quote", "quote")
        d.text("quote by", e["quote_by"], "quote_by", "quote's author")
    elif b.get("quote"):
        d.errors.append((b.line_of("quote"), "only super events have a quote"))
    for key, cur in (("silent", e["silent"]), ("pulp", e["pulp"]), ("headline", e.get("headline", False))):
        if key in b.fields:
            d.value(b.get(key).lower() in ("yes", "true", "y", "1"), cur, key, key, b.line_of(key))
    fires = D.parse_fires(b.get("fires"))
    if fires is None:
        d.errors.append((b.line_of("fires"), "Fires: write 'once', 'repeatable, every 6 turns' or 'when triggered'"))
    else:
        new = (fires[0], fires[1] if fires[0] == "repeatable" else None)
        cur = (e["mode"], e["cooldown"] if e["mode"] == "repeatable" else None)
        d.value(new, cur, "fires", "how it fires", b.line_of("fires"))
    d.value(_date_field(b, "from", 1, d.errors), e["first"], "first", "first date", b.line_of("from"))
    d.value(_date_field(b, "until", 0, d.errors), e["last"], "last", "last date", b.line_of("until"))
    ch = b.get("chance")
    m = re.match(r"^(\d+)\s*%?$", ch) if ch else None
    if ch and not m:
        d.errors.append((b.line_of("chance"), "Chance: a percentage from 1 to 100"))
    d.value(int(m.group(1)) if m else 100, e["chance"], "chance", "chance", b.line_of("chance"))
    line = b.all("requires")[0][0] if b.all("requires") else b.line
    d.cond_list(conds_from_draft(b.all("requires"), ix), conds_from_asset(e["conditions"], ix), "conditions",
                "requirements", line)
    old, new = e["options"], b.options
    base_opts = []

    def base(i):
        if not base_opts:
            base_opts.extend(D.parse(D.event_to_text(e, edit=True))[0][0].options)
        o = base_opts[i]
        return effects_from_draft(o.effects, o.outcomes, ix)
    if not new and old:
        d.errors.append((b.line, "an event needs at least one option"))
    if len(new) != len(old):
        d.changes.append(Change("options.count", f"number of options ({len(old)} -> {len(new)})", len(new), b.line))
    for i, o in enumerate(new):
        n = i + 1
        cur = old[i] if i < len(old) else {"text": None, "ai": None, "show_if": [], "effects": []}
        if _norm(o.text) != _norm(cur["text"]):
            d.changes.append(Change(f"option.{i}.text", f"option {n}'s text", o.text.strip(), o.line))
        if cur["ai"] is None or abs(o.ai - cur["ai"]) > 1e-6:
            d.changes.append(Change(f"option.{i}.ai", f"option {n}'s AI weight", o.ai, o.line))
        d.cond_list(conds_from_draft(o.show_if, ix), conds_from_asset(cur["show_if"], ix) if i < len(old) else ("new",),
                    f"option.{i}.show_if", f"option {n}'s show-if", o.line)
        d.eff_list(effects_from_draft(o.effects, o.outcomes, ix), effects_from_asset(cur["effects"], ix) if i < len(old)
                   else ("new",), f"option.{i}.effects", f"option {n}'s effects", o.line,
                   (lambda i=i: base(i)) if i < len(old) else None)
    return d


def _costs(items: list, errors) -> tuple:
    out = []
    for ln, v in items:
        for part in re.split(r"\s*[;,]\s*", v):
            if not part.strip():
                continue
            m = re.match(r"^([A-Za-z]\w*)\s+(-?\d+)$", part.strip())
            if not m:
                errors.append((ln, f"write 'COUNTER amount', e.g. 'TR_Economy 1', not '{part}'"))
                continue
            out.append((m.group(1), int(m.group(2))))
    return tuple(out)


def diff_decision(b: D.Block, dec: dict, ix: ProjectIndex) -> _Diff:
    d = _Diff(b, ix)
    base_apps = []

    def base_app(i, key, with_outcomes):
        if not base_apps:
            base_apps.extend(D.parse(D.decision_to_text(dec, edit=True))[0][0].approaches)
        a = base_apps[i]
        return effects_from_draft(a.fields.get(key, []), a.outcomes if with_outcomes else [], ix)
    if b.get("country") and b.get("country") != dec["iso"]:
        d.errors.append((b.line_of("country"), f"Country: this decision belongs to {dec['iso']}; moving it isn't supported"))
    ldr = b.get("leader")
    if "leader" in b.fields:
        key = None if ldr.lower() in ("any", "none", "-", "all", "any leader", "") else ix.resolve_leader(ldr)
        if ldr and key is None and ldr.lower() not in ("any", "none", "-", "all", "any leader"):
            d.errors.append((b.line_of("leader"), f"unknown leader '{ldr}' (or write 'any')"))
        else:
            d.value(key or "", dec["leader"] or "", "leader", "leader", b.line_of("leader"))
    d.text("title", dec["title"], "title", "title", required=True)
    d.text("text", dec["description"], "description", "text", required=True)
    d.text("category", dec["category"], "category", "category")
    d.value(_date_field(b, "from", 1, d.errors), dec["first"], "first", "first date", b.line_of("from"))
    d.value(_date_field(b, "until", 0, d.errors), dec["last"], "last", "last date", b.line_of("until"))
    rep = b.get("repeat").lower()
    m = re.search(r"(\d+)", rep)
    repeat = (bool(rep) and not rep.startswith(("no", "never", "once", "-")) and m is not None, int(m.group(1)) if m else 0)
    cur = (dec["repeatable"], dec["cooldown"] if dec["repeatable"] else 0)
    d.value((repeat[0], repeat[1] if repeat[0] else 0), cur, "repeat", "repeat", b.line_of("repeat"))
    if "hidden" in b.fields:
        d.value(not (b.get("hidden").lower() in ("yes", "true", "y", "1")), dec["show_unavailable"], "show_unavailable",
                "hidden", b.line_of("hidden"))
    line = b.all("if")[0][0] if b.all("if") else b.line
    d.cond_list(conds_from_draft(b.all("if"), ix), conds_from_asset(dec["conditions"], ix), "conditions", "conditions", line)
    old, new = dec["approaches"], b.approaches
    if not new:
        d.errors.append((b.line, "a decision needs at least one approach"))
    if len(new) != len(old):
        d.changes.append(Change("approaches.count", f"number of approaches ({len(old)} -> {len(new)})", len(new), b.line))
    empty = {"name": None, "text": None, "conditions": [], "costs": [], "upkeep": [], "duration": None, "start": [],
             "done": [], "cancel": [], "fail_if": [], "fail": [], "start_node": None, "completion_node": None}
    for i, a in enumerate(new):
        n = i + 1
        is_new = i >= len(old)
        cur = empty if is_new else old[i]
        f = a.fields

        def first(key, default=""):
            return f[key][0][1].strip() if f.get(key) else default
        if _norm(a.name) != _norm(cur["name"]):
            d.changes.append(Change(f"approach.{i}.name", f"approach {n}'s name", a.name.strip(), a.line))
        if _norm(first("text")) != _norm(cur["text"]):
            d.changes.append(Change(f"approach.{i}.text", f"approach {n}'s text", first("text"), a.line))
        costs = _costs(f.get("cost", []), d.errors)
        if is_new or costs != tuple((k, v) for k, v in cur["costs"]):
            d.changes.append(Change(f"approach.{i}.costs", f"approach {n}'s costs", costs, a.line))
        upkeep = _costs(f.get("per turn", []), d.errors)
        if is_new or upkeep != tuple((k, v) for k, v in cur["upkeep"]):
            d.changes.append(Change(f"approach.{i}.upkeep", f"approach {n}'s upkeep", upkeep, a.line))
        tk = re.match(r"(\d+)", first("takes", "0"))
        dur = int(tk.group(1)) if tk else 0
        if is_new or dur != cur["duration"]:
            d.changes.append(Change(f"approach.{i}.duration", f"approach {n}'s duration", dur, a.line))
        for key, akey, label in (("if", "conditions", "conditions"), ("fails if", "fail_if", "fail conditions")):
            d.cond_list(conds_from_draft(f.get(key, []), ix), ("new",) if is_new else conds_from_asset(cur[akey], ix),
                        f"approach.{i}.{akey}", f"approach {n}'s {label}", a.line)
        for key, akey, label, outs in (("on start", "start", "start effects", []), ("on done", "done", "effects", a.outcomes),
                                       ("on cancel", "cancel", "cancel effects", []), ("on fail", "fail", "fail effects", [])):
            d.eff_list(effects_from_draft(f.get(key, []), outs, ix), ("new",) if is_new else effects_from_asset(cur[akey], ix),
                       f"approach.{i}.{akey}", f"approach {n}'s {label}", a.line,
                       None if is_new else (lambda i=i, key=key, outs_=bool(outs): base_app(i, key, outs_)))
        for key, akey, label in (("start scene", "start_node", "start scene"), ("done scene", "completion_node", "done scene")):
            if _norm(first(key)) != _norm(cur[akey]):
                d.changes.append(Change(f"approach.{i}.{akey}", f"approach {n}'s {label}", first(key), a.line))
    return d


def diff(b: D.Block, ix: ProjectIndex) -> _Diff | None:
    if b.kind == "PATH" and b.id in ix.paths:
        return diff_path(b, ix.paths[b.id], ix)
    if b.kind == "EVENT" and b.id in ix.events:
        return diff_event(b, ix.events[b.id], ix)
    if b.kind == "DECISION" and b.id in ix.decisions:
        return diff_decision(b, ix.decisions[b.id], ix)
    return None


# ---- checking ---------------------------------------------------------------------------------------
def check_edit(b: D.Block, ix: ProjectIndex, others, own, P) -> list[Change]:
    kind = b.kind.lower()
    exists = {"PATH": ix.paths, "EVENT": ix.events, "DECISION": ix.decisions}[b.kind]
    if b.id not in exists:
        where = D._existing_kind(ix, b.id)
        P("error", b.line, f"there is no {kind} {b.id} in the project to edit" +
          (f" (it's a {where}: use ## EDIT {where.upper()})" if where else " (for a new one, drop EDIT from the header)"))
        return []
    d = diff(b, ix)
    for ln, msg in d.errors:
        P("error", ln, msg)
    # Check the references of what changes (what's already in the asset is left alone).
    for ch in d.changes:
        v = ch.value
        is_logic = ch.field.split(".")[-1] in ("conditions", "effects", "show_if", "fail_if", "start", "done", "cancel", "fail")
        items = v if is_logic and isinstance(v, tuple) else ()
        for e in items:
            if e and e[0] == "random":
                for _w, _m, effs in e[1]:
                    for x in effs:
                        D._check_refs(x, ch.line, ix, others, own, P, setting=True)
            elif e and e[0] != "raw":
                D._check_refs(e, ch.line, ix, others, own, P, setting=ch.field.endswith(("effects", "done", "start",
                                                                                          "cancel", "fail")))
        if ch.field == "needs":
            for g in v:
                for pid in g:
                    if pid not in ix.paths and own.ids.get(pid, ("",))[0] != "PATH" and others.ids.get(pid, ("",))[0] != "PATH":
                        P("error", ch.line, f"no path {pid}")
        if ch.field == "excludes":
            for pid in v:
                if pid not in ix.paths:
                    P("error", ch.line, f"no path {pid}")
        if ch.field == "position" and b.kind == "PATH":
            leader = ix.path_leader.get(b.id)
            for p in ix.leader_tree(leader) if leader else []:
                if p["id"] != b.id and (p["x"], p["y"]) == v:
                    P("warning", ch.line, f"{p['id']} already sits at {v[0]}, {v[1]} in this tree")
        if ch.field.endswith((".costs", ".upkeep")):
            for k, _n in v:
                var = ix.variables.get(k)
                if not var or var["type"] != "counter":
                    P("error", ch.line, f"{k} is not a registered counter")
    for key, limit in (("name", 60), ("title", 70), ("description", 420), ("text", 900)):
        if key in b.fields and len(b.get(key)) > limit:
            P("warning", b.line_of(key), f"{key.title()} is long ({len(b.get(key))} characters; aim for under {limit})")
    if not d.errors:
        if d.changes:
            P("note", b.line, "will change: " + ", ".join(dict.fromkeys(c.label for c in d.changes)))
        else:
            P("note", b.line, f"no changes from the project's {kind} yet (export leaves it alone)")
    return d.changes


# ---- writing a block back out (after a rewrite) ----------------------------------------------------
def block_to_text(b: D.Block) -> str:
    out = [f"## {'EDIT ' if b.edit else ''}{b.kind} {b.id}"]
    used = set()

    def put(key, label=None, indent="", fields=None):
        fields = b.fields if fields is None else fields
        for _ln, v in fields.get(key, []):
            out.append(f"{indent}{label or key.title()}: {v}")
        used.add(key) if fields is b.fields else None

    if b.kind == "PATH":
        for k in ("leader", "name", "position", "available", "deadline", "needs", "excludes", "if", "on done"):
            put(k, {"if": "If", "on done": "On done"}.get(k))
        for _ln, w, msg, effs in b.outcomes:
            out.append(f"{w:g}%: {msg} => {effs}")
        put("description")
        put("note")
    elif b.kind == "EVENT":
        for k in ("country", "owner", "super", "fires", "from", "until", "chance", "silent", "headline", "pulp", "requires",
                  "title", "text", "quote", "quote by", "note"):
            put(k, {"quote by": "Quote by"}.get(k))
        for o in b.options:
            out.append(f"Option: {o.text}")
            if o.ai != 1:
                out.append(f"  AI weight: {o.ai:g}")
            for _ln, v in o.show_if:
                out.append(f"  Show if: {v}")
            for _ln, v in o.effects:
                out.append(f"  {v}")
            for _ln, w, msg, effs in o.outcomes:
                out.append(f"  {w:g}%: {msg} => {effs}")
    else:
        for k in ("country", "leader", "category", "title", "text", "from", "until", "repeat", "hidden", "if", "note"):
            put(k)
        for a in b.approaches:
            out.append(f"Approach: {a.name}")
            for k in ("text", "if", "cost", "per turn", "takes", "on start", "on done"):
                put(k, {"per turn": "Per turn", "on start": "On start", "on done": "On done", "if": "If"}.get(k), "  ", a.fields)
            for _ln, w, msg, effs in a.outcomes:
                out.append(f"  {w:g}%: {msg} => {effs}")
            for k in ("on cancel", "fails if", "on fail", "start scene", "done scene"):
                put(k, {"on cancel": "On cancel", "fails if": "Fails if", "on fail": "On fail", "start scene": "Start scene",
                        "done scene": "Done scene"}.get(k), "  ", a.fields)
    for k, vals in b.fields.items():
        if k not in used and k != "scene":
            for _ln, v in vals:
                out.append(f"{k.title()}: {v}")
    if b.scene:
        out.append("Scene:")
        out.append(b.scene)
    return "\n".join(out)


TEXT_FIELDS = {"PATH": ("name", "description", "note"), "EVENT": ("title", "text", "quote", "quote by"),
               "DECISION": ("title", "text")}


def merge_texts(original: str, rewritten: str) -> tuple[str, list[str], int]:
    """Takes only the wording from the model's rewrite (names, descriptions, texts, option and approach texts) and
    puts it into the original EDIT blocks, so the rewrite can never change the mechanics. Returns
    (new draft text, notes, number of blocks changed)."""
    orig_blocks, _p = D.parse(original)
    new_blocks, _p2 = D.parse(rewritten)
    by_id = {b.id: b for b in new_blocks}
    notes, changed = [], 0
    lines = original.replace("\r\n", "\n").split("\n")
    out = lines[:orig_blocks[0].line - 1] if orig_blocks else lines
    for b in orig_blocks:
        span = lines[b.line - 1:b.end_line - 1]
        nb = by_id.get(b.id)
        if not b.edit or nb is None or nb.kind != b.kind:
            if b.edit and nb is None:
                notes.append(f"{b.id}: the model left it out; kept as it was")
            out += span
            continue
        before = block_to_text(b)
        for key in TEXT_FIELDS[b.kind]:
            if key in b.fields and nb.get(key):
                ln = b.fields[key][0][0]
                b.fields[key] = [(ln, nb.get(key))]
        if b.kind == "EVENT":
            if len(nb.options) == len(b.options):
                for o, no in zip(b.options, nb.options):
                    if no.text.strip():
                        o.text = no.text.strip()
            elif nb.options:
                notes.append(f"{b.id}: the model changed the number of options; kept the original option texts")
        if b.kind == "DECISION":
            if len(nb.approaches) == len(b.approaches):
                for a, na in zip(b.approaches, nb.approaches):
                    if na.name.strip():
                        a.name = na.name.strip()
                    if na.fields.get("text") and a.fields.get("text"):
                        a.fields["text"] = [(a.fields["text"][0][0], na.fields["text"][0][1])]
                    elif na.fields.get("text"):
                        a.fields["text"] = [(a.line, na.fields["text"][0][1])]
            elif nb.approaches:
                notes.append(f"{b.id}: the model changed the number of approaches; kept the original approach texts")
        after = block_to_text(b)
        if after != before:
            changed += 1
        out += after.split("\n") + [""]
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text).strip("\n") + "\n"
    return text, notes, changed


def edit_blocks_text(ix: ProjectIndex, ids: list[str], leader_hint: str | None = None) -> tuple[str, list[str]]:
    """EDIT blocks for existing items, in the draft format."""
    out, done = [], []
    for i in ids:
        if i in ix.paths:
            out.append(D.path_to_text(ix.paths[i], ix, edit=True, leader=ix.path_leader.get(i, leader_hint)))
        elif i in ix.events:
            out.append(D.event_to_text(ix.events[i], edit=True))
        elif i in ix.decisions:
            out.append(D.decision_to_text(ix.decisions[i], edit=True))
        else:
            continue
        done.append(i)
    return "\n\n".join(out), done
