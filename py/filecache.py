"""Walking the project's folders quickly, and reading again only the files that changed.

The project has ~18,000 asset, Yarn and .meta files. Dec 2026: every list in the Images tab waited 1-3 s, and 5-15 s
after "Send to Unity", because a check for changes walked them all with os.walk + os.stat (~0.5 s), and any change, even
to one file, parsed all ~8,000 assets again (~3 s), as did the Images tab's own picture index (~0.5 s).

os.scandir's entries carry each file's size and time on Windows without another call to the disk (~0.08 s for all of
them), and a file whose size and time are what they were last time is not read again.
"""
from __future__ import annotations

import os

Stamp = tuple  # (st_mtime_ns, st_size)


def walk(root, suffixes: tuple[str, ...], ignore_case: bool = False) -> list[tuple[str, Stamp]]:
    """(path, (mtime_ns, size)) for every file under root whose name ends with one of suffixes, in os.walk's order (a
    folder's files, then each of its subfolders in turn). [] when root doesn't exist."""
    out: list[tuple[str, Stamp]] = []
    if ignore_case:
        suffixes = tuple(s.lower() for s in suffixes)

    def visit(d: str) -> None:
        try:
            it = os.scandir(d)
        except OSError:
            return
        subdirs = []
        with it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        subdirs.append(e.path)
                    elif (e.name.lower() if ignore_case else e.name).endswith(suffixes):
                        st = e.stat(follow_symlinks=False)
                        out.append((e.path, (st.st_mtime_ns, st.st_size)))
                except OSError:
                    continue
        for s in subdirs:
            visit(s)

    visit(os.fspath(root))
    return out


class FileCache:
    """path -> what make(path) returned for it, kept while the file's (mtime, size) stays the same. Shared by the
    indexes that are rebuilt when the project changes, so a rebuild reads only the files that changed. Several threads
    may use it: at worst two read the same file."""

    def __init__(self):
        self._d: dict[str, tuple] = {}

    def get(self, path: str, stamp: Stamp | None, make):
        if stamp is None:                       # not seen by a walk: read it, but don't keep it
            return make(path)
        hit = self._d.get(path)
        if hit is not None and hit[0] == stamp:
            return hit[1]
        value = make(path)
        self._d[path] = (stamp, value)
        return value

    def __len__(self) -> int:
        return len(self._d)
