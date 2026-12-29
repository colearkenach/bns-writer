"""Scenes whose options sit inside <<if>> blocks (a war that may or may not be on, somebody who may be dead): the node as
a tree, written one place at a time like every other scene (scene_writer.py). Commands, conditions and options stay
exactly as the project has them; only the developer notes are replaced.
"""
from __future__ import annotations

import re

CMD = re.compile(r"^\s*<<.*>>\s*$")
IF, ELSE, END = (re.compile(rf"^\s*<<\s*{w}\b") for w in ("if", "(?:elseif|else)", "endif"))


def _ind(l: str) -> str:
    return l[:len(l) - len(l.lstrip())]


def _wide(l: str) -> int:
    return len(_ind(l).expandtabs(4))


def parse(body: list[str]) -> list[dict]:
    """-> items: {t: cmd, s}, {t: notes, lines, ind}, {t: if, arms: [(condition line, items)], end}, {t: opts, opts:
    [{line, text, ind, items}]}."""
    lines = [l.rstrip() for l in body if l.strip()]
    return _block(lines, 0, len(lines))


def _block(L: list[str], i: int, j: int) -> list[dict]:
    out: list[dict] = []
    while i < j:
        l = L[i]
        if IF.match(l):
            arms, depth, start, k = [], 0, i, i
            cond = l
            while k < j:
                if IF.match(L[k]):
                    depth += 1
                elif END.match(L[k]):
                    depth -= 1
                    if depth == 0:
                        break
                elif ELSE.match(L[k]) and depth == 1:
                    arms.append((cond, _block(L, start + 1, k)))
                    cond, start = L[k], k
                k += 1
            arms.append((cond, _block(L, start + 1, min(k, j))))
            out.append({"t": "if", "arms": arms, "end": L[k] if k < j else _ind(l) + "<<endif>>"})
            i = k + 1
        elif l.strip().startswith("->"):
            k = i + 1
            while k < j and _wide(L[k]) > _wide(l):
                k += 1
            inner = L[i + 1:k]
            opt = {"line": l, "text": re.sub(r"\s*<<.*$", "", l.strip()[2:]).strip(), "ind": _ind(inner[0]) if inner else _ind(l) + "\t",
                   "items": _block(L, i + 1, k)}
            if out and out[-1]["t"] == "opts":
                out[-1]["opts"].append(opt)
            else:
                out.append({"t": "opts", "opts": [opt], "ind": _ind(l)})
            i = k
        elif CMD.match(l):
            out.append({"t": "cmd", "s": l})
            i += 1
        else:
            if out and out[-1]["t"] == "notes":
                out[-1]["lines"].append(l.strip())
            else:
                out.append({"t": "notes", "lines": [l.strip()], "ind": _ind(l)})
            i += 1
    return out


def talks(items: list[dict]) -> bool:
    """Whether a block has something to write: notes or options, at any depth."""
    return any(x["t"] in ("notes", "opts") or (x["t"] == "if" and any(talks(a) for _c, a in x["arms"])) for x in items)


def has_opts(items: list[dict]) -> bool:
    return any(x["t"] == "opts" or (x["t"] == "if" and any(has_opts(a) for _c, a in x["arms"])) for x in items)


def verbatim(items: list[dict]) -> list[str]:
    out = []
    for x in items:
        if x["t"] == "cmd":
            out.append(x["s"])
        elif x["t"] == "if":
            for c, a in x["arms"]:
                out += [c] + verbatim(a)
            out.append(x["end"])
    return out


def cases(items: list[dict], given: str = "") -> list[dict]:
    """The <<if>> arms that hold a talk of their own, in order: {n, cond, options, notes}."""
    out: list[dict] = []

    def walk(block, given, dead=()):
        for x in block:
            if x["t"] == "opts":
                for o in x["opts"]:
                    walk(o["items"], given, dead)
            if x["t"] != "if" or not any(talks(a) for _c, a in x["arms"]):
                continue
            seen = []
            for c, a in x["arms"]:
                said = condition(c, seen)
                lost = [*dead, *_dead(c, seen)]
                seen.append(c)
                full = f"{given}, and {said}" if given else said
                first = next((n for n, y in enumerate(a) if y["t"] not in ("cmd", "text")), len(a))     # hidden before anybody talks
                gone = [y["s"].split()[-1].strip(">") for y in a[:first] if y["t"] == "cmd" and re.match(r"\s*<<\s*hide_portrait\b", y["s"])]
                out.append({"n": len(out) + 1, "arm": id(a), "cond": full, "gone": gone, "dead": list(dict.fromkeys(lost)), "options": [o["text"] for y in a if y["t"] == "opts" for o in y["opts"]],
                            "notes": " ".join(re.sub(r"^Dev Note:\s*", "", n) for y in a if y["t"] == "notes" for n in y["lines"])})
                walk(a, full, lost)
    walk(items, given)
    return out


DEAD = r"flag\(\s*\"([A-Z]{2}_\w+?)_(?:Dead|Killed|Executed|Assassinated)(?:_\w+)?\"\s*\)"


def _dead(line: str, earlier: list[str]) -> list[str]:
    """Who is dead in this arm, by the flag it asks for: <<if flag("US_Kennedy_Dead")>>, or the else of <<if !flag(...)>>."""
    def said(l, no):
        if re.search(r"\|\||\bor\b", l):
            return []
        return [m.group(2) for m in re.finditer(r"(!\s*|\bnot\s+)?" + DEAD, l) if bool(m.group(1)) == no]
    if re.match(r"^\s*<<\s*else\s*>>", line):
        return [a for l in earlier if "&&" not in l and " and " not in l for a in said(l, True)]
    return said(line, False)


def condition(line: str, earlier: list[str]) -> str:
    m = re.match(r"^\s*<<\s*(if|elseif|else)\b\s*(.*?)\s*>>\s*$", line)
    word, expr = (m.group(1), m.group(2)) if m else ("if", line.strip())
    if word == "else":
        one = re.fullmatch(r"(\w[\w ]*) is (dead|alive)", spoken(re.sub(r"^\s*<<\s*\w+\s*|\s*>>\s*$", "", earlier[0]))) if len(earlier) == 1 else None
        if one:
            return f"if {one.group(1)} is {'alive' if one.group(2) == 'dead' else 'dead'}"
        return "if none of this holds: " + "; ".join(spoken(re.sub(r"^\s*<<\s*\w+\s*|\s*>>\s*$", "", e)) for e in earlier)
    return f"if {spoken(expr)}"


def spoken(expr: str) -> str:
    """flag("US_Kennedy_Dead") -> "Kennedy Dead" is true: the names are all a local model has to go by."""
    say = lambda name: re.sub(r"(?<=[a-z])(?=[A-Z])", " ", re.sub(r"^[A-Z]{2}_", "", name)).replace("_", " ")  # noqa: E731
    expr = re.sub(r"(!\s*|\bnot\s+)?flag\(\s*\"[A-Z]{2}_(\w+?)_Dead\"\s*\)",
                  lambda m: f"{say('XX_' + m.group(2))} is {'alive' if m.group(1) else 'dead'}", expr)
    s = re.sub(r"!\s*flag\(\s*\"(\w+)\"\s*\)|\bnot\s+flag\(\s*\"(\w+)\"\s*\)", lambda m: f"\"{say(m.group(1) or m.group(2))}\" is NOT true", expr)
    s = re.sub(r"flag\(\s*\"(\w+)\"\s*\)", lambda m: f"\"{say(m.group(1))}\" is true", s)
    s = re.sub(r"war_active\(\s*\"(\w+)\"\s*\)", lambda m: f"the war \"{say(m.group(1))}\" is being fought", s)
    return re.sub(r"\s*&&\s*", " and ", re.sub(r"\s*\|\|\s*", " or ", s))


def write(items: list[dict], talk, branch) -> list[str]:
    """Puts the scene together. talk(view, notes, options, case, size, start) and branch(view, options, i, cmds, openings,
    case) return finished lines without indent; view is what the player has read on the way to that place."""
    numbered = {c["arm"]: c for c in cases(items)}

    def run(block, view, case, start):
        out: list[str] = []
        ready = False                       # a talk that leads to the next options has been written
        for n, x in enumerate(block):
            after = next((y for y in block[n + 1:] if y["t"] != "cmd"), None)
            if x["t"] == "cmd":
                out.append(x["s"])
            elif x["t"] == "notes":
                opts = after["opts"] if after and after["t"] == "opts" else []
                size = "full" if opts else "short"
                got = talk(view, x["lines"], [o["text"] for o in opts], case, size, start and not view)
                out += [x["ind"] + l for l in got]
                view = view + got
                ready = bool(opts)
            elif x["t"] == "opts":
                if not ready:
                    got = talk(view, [], [o["text"] for o in x["opts"]], case, "full", start and not view)
                    out += [x["ind"] + l for l in got]
                    view = view + got
                openings: list[str] = []
                for i, o in enumerate(x["opts"]):
                    out.append(o["line"])
                    if has_opts(o["items"]) or any(y["t"] == "notes" for y in o["items"]):
                        out += run(o["items"], view + [f"-> {o['text']}"], case, False)
                    else:
                        cmds = verbatim(o["items"])
                        out += cmds
                        got = branch(view, x["opts"], i, cmds, openings, case)
                        out += [o["ind"] + l for l in got]
                        if got:
                            openings.append(got[0][:160])
                view = view + [f"-> {o['text']}" for o in x["opts"]]
                ready = False
            else:
                live = any(talks(a) for _c, a in x["arms"])
                for c, a in x["arms"]:
                    out.append(c)
                    mine = numbered.get(id(a)) or case
                    out += run(a, view, mine, start)
                    if live and not talks(a) and any(has_opts(b) for _d, b in x["arms"]):
                        ind = _ind(a[0]["s"]) if a and a[0]["t"] == "cmd" else _ind(c) + "\t"
                        out += [ind + l for l in talk(view, [], [], mine, "short", start and not view)]
                out.append(x["end"])
        return out
    return run(items, [], None, True)
