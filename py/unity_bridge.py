"""Talking to the Unity editor for "Publish to Unity".

The editor side is unity/WriterBridge.cs, installed into the project on the first publish. It polls
Temp/WriterBridge/request.json, imports what the tool wrote, then reports Yarn compile errors and/or runs Build Country
Content, and answers in result.json. When Unity is closed, the B&S Writer runs the build in batch mode instead.

This file and unity/WriterBridge.cs are shared by the B&S Writer and the Yarn Writer (LocalAI\\tools\\bns-writer and
yarn-writer): keep the copies identical. Standard library only.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRIDGE_SOURCE = HERE / "unity" / "WriterBridge.cs"
ALIVE_SECONDS = 20          # a heartbeat younger than this means the bridge is running in an open editor


def folder(project: Path) -> Path:
    return Path(project) / "Temp" / "WriterBridge"


def unity_running(project: Path) -> bool:
    """True while a Unity editor has this project open (it keeps Temp/UnityLockfile locked)."""
    lock = Path(project) / "Temp" / "UnityLockfile"
    if not lock.exists():
        return False
    try:
        fd = os.open(lock, os.O_RDWR)
    except OSError:
        return True
    os.close(fd)
    return False


def heartbeat(project: Path) -> dict | None:
    f = folder(project) / "heartbeat.txt"
    try:
        age = time.time() - f.stat().st_mtime
        lines = f.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return None
    version = 0
    for l in lines:
        if l.startswith("version "):
            try:
                version = int(l.split()[1])
            except (IndexError, ValueError):
                pass
    return {"age": age, "version": version, "playing": "playing" in lines}


def state(project: Path, bridge_rel: str) -> dict:
    """open: Unity has the project open. bridge: the bridge answered in the last few seconds.
    installed: the bridge file is in the project and up to date."""
    project = Path(project)
    running = unity_running(project)
    hb = heartbeat(project) if running else None
    alive = bool(hb and hb["age"] < ALIVE_SECONDS)
    return {"open": running, "bridge": alive, "playing": bool(alive and hb["playing"]),
            "installed": installed(project, bridge_rel), "exe": str(unity_exe(project) or "")}


def installed(project: Path, bridge_rel: str) -> bool:
    dest = Path(project) / bridge_rel
    try:
        return dest.read_bytes() == BRIDGE_SOURCE.read_bytes()
    except OSError:
        return False


def install(project: Path, bridge_rel: str) -> str | None:
    """Copies WriterBridge.cs into the project if it is missing or older. Returns a log line, or None if up to date."""
    dest = Path(project) / bridge_rel
    if installed(project, bridge_rel):
        return None
    new = not dest.exists()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(BRIDGE_SOURCE.read_bytes())
    return f"{'installed' if new else 'updated'} the Unity bridge ({bridge_rel})"


def request(project: Path, *, build: bool = False, check_yarn: bool = False, files: list[str] | None = None,
            emit=print, cancel=None, timeout: float = 1200, quit_batch: bool = False, import_only: bool = False) -> dict:
    """Asks the open editor to import (and optionally check Yarn / build). files: asset paths ("Assets/...") the tool
    wrote; with check_yarn, the Yarn projects holding them are recompiled and only those are reported. import_only:
    import just those files instead of refreshing the whole project (bridge v2; an older bridge does a full refresh).
    Waits for the answer: {"ok": bool, "message": str, "log": [str]} (+ "cancelled": True if stopped)."""
    d = folder(project)
    d.mkdir(parents=True, exist_ok=True)
    rid = uuid.uuid4().hex
    (d / "result.json").unlink(missing_ok=True)
    tmp = d / "request.tmp"
    tmp.write_text(json.dumps({"id": rid, "build": build, "checkYarn": check_yarn, "files": list(files or []),
                               "stage": "", "quit": quit_batch, "importOnly": import_only}), encoding="utf-8")
    os.replace(tmp, d / "request.json")
    start = time.time()
    shown, nudged = None, False
    while True:
        if cancel is not None and cancel.is_set():
            _withdraw(d, rid)
            return {"ok": False, "cancelled": True, "message": "stopped before Unity answered", "log": []}
        try:
            r = json.loads((d / "result.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            r = None
        if r and r.get("id") == rid:
            (d / "result.json").unlink(missing_ok=True)
            r.setdefault("log", [])
            return r
        try:
            sid, _, text = (d / "status.txt").read_text(encoding="utf-8").partition("\n")
            if sid == rid and text != shown:
                shown = text
                emit(f"Unity: {text}...")
        except OSError:
            pass
        waited = time.time() - start
        if not unity_running(project):
            _withdraw(d, rid)
            return {"ok": False, "message": "Unity was closed before it answered.", "log": []}
        hb = heartbeat(project)
        if not nudged and waited > 12 and shown is None and (hb is None or hb["age"] > 10):
            nudged = True
            emit("Unity hasn't picked it up yet. Click into the Unity window once (Unity only notices new scripts "
                 "when it gets focus); publishing carries on by itself.")
        if waited > timeout:
            _withdraw(d, rid)
            return {"ok": False, "message": f"Unity didn't answer within {int(timeout / 60)} minutes.", "log": []}
        time.sleep(0.5)


def _withdraw(d: Path, rid: str):
    try:
        if json.loads((d / "request.json").read_text(encoding="utf-8")).get("id") == rid:
            (d / "request.json").unlink()
    except (OSError, ValueError):
        pass


def unity_exe(project: Path) -> Path | None:
    """The Unity.exe of the project's editor version, from Unity Hub's install folders."""
    try:
        text = (Path(project) / "ProjectSettings" / "ProjectVersion.txt").read_text(encoding="utf-8")
    except OSError:
        return None
    version = next((l.split(":", 1)[1].strip() for l in text.splitlines() if l.startswith("m_EditorVersion:")), "")
    if not version:
        return None
    roots = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Unity" / "Hub" / "Editor"]
    try:
        secondary = json.loads((Path(os.environ.get("APPDATA", "")) / "UnityHub" / "secondaryInstallPath.json")
                               .read_text(encoding="utf-8"))
        if isinstance(secondary, str) and secondary:
            roots.append(Path(secondary))
    except (OSError, ValueError):
        pass
    for root in roots:
        exe = root / version / "Editor" / "Unity.exe"
        if exe.exists():
            return exe
    return None


def batch(project: Path, method: str, *, emit=print, timeout: float = 3600) -> tuple[int, Path]:
    """Runs a static method in a hidden batch-mode Unity (the project must be closed). Returns (exit code, log file).
    Not cancellable: stopping Unity in the middle of an import can damage the Library folder."""
    project = Path(project)
    exe = unity_exe(project)
    if exe is None:
        raise RuntimeError("couldn't find the project's Unity version in Unity Hub's install folder")
    log = project / "Logs" / "writer_publish.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    proc = subprocess.Popen([str(exe), "-batchmode", "-nographics", "-projectPath", str(project),
                             "-executeMethod", method, "-logFile", str(log)],
                            cwd=str(project), creationflags=flags)
    start, last = time.time(), 0.0
    while proc.poll() is None:
        waited = time.time() - start
        if waited - last >= 30:
            last = waited
            emit(f"Unity (batch mode) still working... {int(waited)} s")
        if waited > timeout:
            proc.kill()
            raise RuntimeError(f"Unity's batch run took over {int(timeout / 60)} minutes and was stopped")
        time.sleep(1)
    return proc.returncode, log
