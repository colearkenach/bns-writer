"""A small reader for the Unity YAML that ScriptableObject assets are saved in.

Handles what Blood and Soil's .asset files use: block mappings and sequences (Unity puts "- " at
the same indent as the key), flow mappings like {fileID: 0, guid: ..., type: 2}, and plain,
single-quoted and double-quoted scalars that wrap over several lines. Values stay strings; callers
convert what they need. Standard library only.
"""
from __future__ import annotations

import re

_KEY_RE = re.compile(r"^([^\s:'\"{}\[\],#][^:]*?|'[^']*'|\"[^\"]*\"):(?:\s+(.*))?$")


def load(text: str) -> dict:
    """Parses the first document of an asset (the MonoBehaviour) and returns its mapping."""
    lines = text.replace("\r\n", "\n").split("\n")
    start = 0
    for i, line in enumerate(lines):
        if line.startswith("--- "):
            start = i + 1
            break
    end = len(lines)
    for i in range(start, len(lines)):
        if lines[i].startswith("--- "):
            end = i
            break
    body = [l for l in lines[start:end]]
    if not body:
        return {}
    parser = _Parser(body)
    doc = parser.block(0)
    if isinstance(doc, dict) and len(doc) == 1:
        only = next(iter(doc.values()))
        if isinstance(only, dict):
            return only          # MonoBehaviour: {...}
    return doc if isinstance(doc, dict) else {}


def load_file(path) -> dict:
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        return load(f.read())


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


class _Parser:
    def __init__(self, lines: list[str]):
        self.lines = lines
        self.i = 0

    def _skip_blank(self):
        while self.i < len(self.lines) and (not self.lines[self.i].strip() or self.lines[self.i].lstrip().startswith("#")):
            self.i += 1

    def block(self, indent: int):
        self._skip_blank()
        if self.i >= len(self.lines):
            return None
        line = self.lines[self.i]
        ind = _indent(line)
        if line[ind:].startswith("- ") or line[ind:] == "-":
            return self.sequence(ind)
        return self.mapping(ind)

    def mapping(self, indent: int) -> dict:
        out: dict = {}
        while True:
            self._skip_blank()
            if self.i >= len(self.lines):
                return out
            line = self.lines[self.i]
            ind = _indent(line)
            if ind != indent or line[ind:].startswith("- "):
                return out
            m = _KEY_RE.match(line[ind:])
            if not m:
                self.i += 1          # something we don't understand: skip it
                continue
            key = m.group(1).strip("'\"")
            rest = (m.group(2) or "").rstrip()
            self.i += 1
            if rest == "" or rest.startswith("#"):
                self._skip_blank()
                if self.i < len(self.lines):
                    nxt = self.lines[self.i]
                    nind = _indent(nxt)
                    if nind > indent or (nind == indent and nxt[nind:].startswith("- ")):
                        out[key] = self.block(nind)
                        continue
                out[key] = ""
            else:
                out[key] = self.scalar(rest, indent)

    def sequence(self, indent: int) -> list:
        out: list = []
        while True:
            self._skip_blank()
            if self.i >= len(self.lines):
                return out
            line = self.lines[self.i]
            ind = _indent(line)
            if ind != indent or not (line[ind:].startswith("- ") or line[ind:] == "-"):
                return out
            item = line[ind + 2:] if len(line) > ind + 1 else ""
            if item.strip() == "":
                self.i += 1
                self._skip_blank()
                out.append(self.block(_indent(self.lines[self.i])) if self.i < len(self.lines) else None)
                continue
            if _KEY_RE.match(item) and not item.startswith(("{", "[", "'", '"')):
                # "- key: value" starts a mapping one level in: rewrite the dash as spaces and parse it.
                self.lines[self.i] = " " * (ind + 2) + item
                out.append(self.mapping(ind + 2))
            else:
                self.i += 1
                out.append(self.scalar(item.rstrip(), indent))

    # ---- scalars -------------------------------------------------------------
    def scalar(self, rest: str, key_indent: int):
        if rest.startswith("{") or rest.startswith("["):
            text = rest
            # Flow collections can wrap onto the next lines.
            while _unbalanced(text) and self.i < len(self.lines):
                text += " " + self.lines[self.i].strip()
                self.i += 1
            value, _ = _flow(text, 0)
            return value
        if rest.startswith('"'):
            text = rest
            while not _closed_double(text) and self.i < len(self.lines):
                text += "\n" + self.lines[self.i]
                self.i += 1
            return _double(text)
        if rest.startswith("'"):
            text = rest
            while not _closed_single(text) and self.i < len(self.lines):
                text += "\n" + self.lines[self.i]
                self.i += 1
            return _single(text)
        if rest in ("|", "|-", ">", ">-", "|+", ">+"):
            return self._literal(rest, key_indent)
        # Plain scalar: continues on deeper-indented lines.
        parts = [rest.strip()]
        while self.i < len(self.lines):
            nxt = self.lines[self.i]
            if not nxt.strip():
                break
            if _indent(nxt) <= key_indent:
                break
            if _KEY_RE.match(nxt.strip()) and _indent(nxt) <= key_indent + 2 and False:
                break
            parts.append(nxt.strip())
            self.i += 1
        return " ".join(parts)

    def _literal(self, style: str, key_indent: int) -> str:
        out = []
        block_indent = None
        while self.i < len(self.lines):
            nxt = self.lines[self.i]
            if nxt.strip() and _indent(nxt) <= key_indent:
                break
            if block_indent is None and nxt.strip():
                block_indent = _indent(nxt)
            out.append(nxt[block_indent:] if block_indent and len(nxt) >= block_indent else nxt.strip())
            self.i += 1
        text = "\n".join(out)
        if style.startswith(">"):
            text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
        return text.rstrip("\n") if style.endswith("-") else text


def _unbalanced(text: str) -> bool:
    depth, quote = 0, None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
    return depth > 0


def _closed_double(text: str) -> bool:
    i = 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == '"':
            return True
        i += 1
    return False


def _closed_single(text: str) -> bool:
    i = 1
    while i < len(text):
        if text[i] == "'":
            if i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            return True
        i += 1
    return False


def _fold(raw: str) -> str:
    """YAML line folding inside quoted scalars: one line break becomes a space, an empty line a newline."""
    lines = raw.split("\n")
    if len(lines) == 1:
        return raw
    out = lines[0].rstrip(" ")
    empties = 0
    for l in lines[1:]:
        s = l.strip(" ")
        if not s:
            empties += 1
            continue
        if empties:
            out += "\n" * empties
            empties = 0
        elif out.endswith("\\\x00"):
            out = out[:-2]
        else:
            out += " "
        out += s
    return out


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/", "0": "\0", " ": " ", "a": "\a",
            "b": "\b", "e": "\x1b", "f": "\f", "v": "\v", "N": "\x85", "_": "\xa0", "L": " ", "P": " "}


def _double(text: str) -> str:
    end = 1
    while end < len(text):
        if text[end] == "\\":
            end += 2
            continue
        if text[end] == '"':
            break
        end += 1
    raw = text[1:end]
    # An escaped line break joins the lines without a space.
    raw = re.sub(r"\\\n\s*", "", raw)
    raw = _fold(raw)
    out, i = [], 0
    while i < len(raw):
        ch = raw[i]
        if ch != "\\" or i + 1 >= len(raw):
            out.append(ch)
            i += 1
            continue
        nxt = raw[i + 1]
        if nxt == "x":
            out.append(chr(int(raw[i + 2:i + 4], 16)))
            i += 4
        elif nxt == "u":
            out.append(chr(int(raw[i + 2:i + 6], 16)))
            i += 6
        elif nxt == "U":
            out.append(chr(int(raw[i + 2:i + 10], 16)))
            i += 10
        else:
            out.append(_ESCAPES.get(nxt, nxt))
            i += 2
    return "".join(out)


def _single(text: str) -> str:
    i, end = 1, len(text)
    while i < len(text):
        if text[i] == "'":
            if i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            end = i
            break
        i += 1
    return _fold(text[1:end]).replace("''", "'")


def _flow(text: str, i: int):
    """Parses a flow collection or scalar starting at text[i]. Returns (value, next index)."""
    while i < len(text) and text[i] == " ":
        i += 1
    if i >= len(text):
        return "", i
    ch = text[i]
    if ch == "{":
        out = {}
        i += 1
        while True:
            while i < len(text) and text[i] in " ,":
                i += 1
            if i >= len(text) or text[i] == "}":
                return out, i + 1
            j = i
            while j < len(text) and text[j] not in ":,}":
                j += 1
            key = text[i:j].strip()
            if j < len(text) and text[j] == ":":
                value, i = _flow(text, j + 1)
            else:
                value, i = "", j
            out[key] = value
    if ch == "[":
        out = []
        i += 1
        while True:
            while i < len(text) and text[i] in " ,":
                i += 1
            if i >= len(text) or text[i] == "]":
                return out, i + 1
            value, i = _flow(text, i)
            out.append(value)
    if ch == '"':
        j = i + 1
        while j < len(text):
            if text[j] == "\\":
                j += 2
                continue
            if text[j] == '"':
                break
            j += 1
        return _double(text[i:j + 1]), j + 1
    if ch == "'":
        j = i + 1
        while j < len(text):
            if text[j] == "'":
                if j + 1 < len(text) and text[j + 1] == "'":
                    j += 2
                    continue
                break
            j += 1
        return _single(text[i:j + 1]), j + 1
    j = i
    while j < len(text) and text[j] not in ",}]":
        j += 1
    return text[i:j].strip(), j


def refs(doc: dict) -> dict[str, dict]:
    """The SerializeReference table: rid -> {'class': ..., 'data': {...}}."""
    out = {}
    table = (doc.get("references") or {}) if isinstance(doc.get("references"), dict) else {}
    for item in table.get("RefIds") or []:
        if not isinstance(item, dict):
            continue
        t = item.get("type") or {}
        out[str(item.get("rid"))] = {"class": t.get("class", "") if isinstance(t, dict) else "",
                                     "data": item.get("data") if isinstance(item.get("data"), dict) else {}}
    return out


def guid_of(value) -> str:
    """The guid of an object reference like {fileID: 11400000, guid: ..., type: 2}, or ''."""
    if isinstance(value, dict):
        g = value.get("guid") or ""
        return g if g and set(g) != {"0"} else ""
    return ""


if __name__ == "__main__":
    import json
    import sys
    for p in sys.argv[1:]:
        print(json.dumps(load_file(p), ensure_ascii=False, indent=2)[:4000])
