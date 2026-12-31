"""Pictures for Blood and Soil (the page's Images tab): leader portraits, flags and event images.

Drawn by ComfyUI with Z-Image Turbo, the model of the "Portrait - New Person" workflow (realistic, a few seconds a
picture with the GPU to itself), at a size with the game's proportions, then shrunk to the size the game uses:

  Portrait  832x1120 -> 156x210, background removed (BiRefNet), like Art/CountryLeaders
  Flag      1200x800 -> 350x233 (3:2; also 5:3, 19:12 and 2:1), flat and edge to edge, like Art/CountryFlags
  Event     1600x512 -> 750x240, a wide film still, like Art/Events and Art/SuperEvents

Every picture is kept in <gallery_dir>/<Portraits|Flags|Events>/<leader or event>/ with its game-size version and a
.json of its prompt and settings. "Put in the game" copies the game-size version into Assets/Resources/Art and points
the leader's portrait / flag or the event's image at it, backing up whatever it replaces. Nothing else touches the
project.
"""
from __future__ import annotations

import base64
import csv
import datetime as _dt
import io
import json
import math
import os
import random
import re
import socket
import struct
import subprocess
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import filecache as fc

# The LocalAI folder (this file is in LocalAI/tools/<tool>), so the folder can move (it moved from E: to the
# Desktop in Dec 2026).
LOCALAI = Path(__file__).resolve().parents[2].as_posix()

# ---- settings ---------------------------------------------------------------------------------------
# config.json "image" overrides any of these ("model" and each kind are merged key by key).
DEFAULTS: dict = {
    "comfy_url": "http://127.0.0.1:8188",
    "comfy_dir": f"{LOCALAI}/ComfyUI",
    "comfy_output": f"{LOCALAI}/ComfyUI Output",
    "gallery_dir": f"{LOCALAI}/ComfyUI Output/Blood and Soil",
    # The same model and sampler as ComfyUI's "Portrait - New Person" workflow.
    "model": {
        "label": "Z-Image Turbo (ComfyUI)", "unet": "z_image_turbo_bf16.safetensors", "clip": "qwen_3_4b.safetensors",
        "clip_type": "lumina2", "vae": "ae.safetensors", "shift": 3.0, "steps": 8, "cfg": 1.0,
        "sampler": "res_multistep", "scheduler": "simple", "bg_model": "birefnet.safetensors",
    },
    # Portraits from reference pictures: the "Portrait - From Reference" workflow (image 1 = the person, image 2 =
    # optional outfit / costume / style). Its VAE is in Stability Matrix's VAE folder (extra_model_paths.yaml).
    "ref_model": {
        "label": "Qwen-Image-Edit 2511 (ComfyUI)", "unet": "qwen_image_edit_2511_int8_convrot.safetensors",
        "clip": "qwen_2.5_vl_7b_fp8_scaled.safetensors", "clip_type": "qwen_image", "vae": "qwen_image_vae.safetensors",
        "lora": "Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors", "lora_strength": 1.0, "shift": 3.1,
        "steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "bg_model": "birefnet.safetensors",
        # Speed "Fast" on the page: the 4-step Lightning LoRA, half the steps (about half the time; Dec 2026).
        "fast_lora": "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors", "fast_steps": 4,
    },
    "kinds": {
        "portrait": {
            "label": "Portrait", "folder": "Portraits", "draw": [832, 1120], "game": [156, 210], "cutout": True,
            "art": "Art/CountryLeaders",
            # The style of the "Portrait - New Person" workflow.
            "style": "Photorealistic head-and-shoulders portrait photograph, facing the camera, centered. Natural skin "
                     "texture with pores, sharp focus on the eyes, soft studio lighting, plain medium grey studio "
                     "background. A real photograph, not a painting.",
            # From a reference picture: the same without "skin texture with pores", which roughened faces into
            # leather, and "sharp focus on the eyes" (Dec 2026 Nixon tests).
            "ref_style": "Photorealistic head-and-shoulders portrait photograph, facing the camera, centered, sharp "
                         "focus, soft studio lighting, plain medium grey studio background. A real photograph, not a "
                         "painting.",
        },
        "flag": {
            "label": "Flag", "folder": "Flags", "draw": [1200, 800], "game": [350, 233], "cutout": False,
            "art": "Art/CountryFlags",
            # Never the word "flag": with it, Z-Image draws cloth on a pole on a white page (tested Nov 2026). Described
            # as a full-bleed graphic with the layout given against the image, 12 of 12 came out flat and edge to edge.
            "style": "Flat 2D vector graphic design, full-bleed: the colour fields cover the entire canvas right up to "
                     "all four edges. Solid flat colours, crisp sharp edges, bold simple shapes, clean heraldic emblem.",
            # From a reference flag (image 1, drawn by Qwen-Image-Edit): keep it the flat graphic image 1 is.
            "ref_style": "A flat 2D graphic design filling the whole picture right up to all four edges, like image 1: "
                         "solid flat colours, crisp sharp edges, no cloth, folds, pole, border, frame or shadow.",
        },
        "event": {
            "label": "Event", "folder": "Events", "draw": [1600, 512], "game": [750, 240], "cutout": False,
            "art": "Art/Events",
            "style": "A wide cinematic still from a historical drama set in the 1960s, shot on faded colour film, "
                     "visible film grain, muted desaturated colours, natural dramatic light, wide panoramic "
                     "composition. No text, no captions, no borders, no watermark.",
        },
    },
    # Looks for event pictures. The style line ends the prompt; "what" tells the chat model what the picture is. An
    # artwork look must say the picture IS the artwork: "painting" alone gets a painting hanging in a gallery (Dec 2026).
    "event_looks": {
        "film": {"label": "Film still", "what": "a wide 1960s film still",
                 "style": "A wide cinematic still from a historical drama set in the 1960s, shot on faded colour film, "
                          "visible film grain, muted desaturated colours, natural dramatic light, wide panoramic "
                          "composition. No text, no captions, no borders, no watermark."},
        "photo": {"label": "Press photo", "what": "a 1960s black-and-white press photograph taken in the thick of it",
                  "style": "A 1960s black-and-white press photograph taken in the middle of the event: grainy, high "
                           "contrast, candid, motion blur, wide panoramic crop. No captions."},
        "painting": {"label": "Painting", "what": "a painting: the picture IS the painting, filling the whole frame",
                     "style": "The whole picture is the painting itself, filling the frame edge to edge, full-bleed: thick "
                              "oil paint, bold visible brushstrokes, expressive colour."},
        "cartoon": {"label": "Political cartoon",
                    "what": "a 1960s newspaper political cartoon: the picture IS the cartoon, filling the whole frame",
                    "style": "The whole picture is a 1960s newspaper political cartoon, filling the frame edge to edge: bold "
                             "black ink lines, cross-hatching, flat muted colours, exaggerated caricature, satirical."},
        "poster": {"label": "Propaganda poster",
                   "what": "a propaganda poster: the picture IS the poster, filling the whole frame",
                   "style": "The whole picture is a 1960s propaganda poster, filling the frame edge to edge: bold flat "
                            "colours, strong graphic shapes, heroic stylised figures, dramatic diagonal composition."},
    },
    # Events are drawn by Qwen-Image-Edit 2511 from a blank canvas by default: it follows content far better than
    # Z-Image Turbo ("a knife through the hand", text labels) and can copy reference pictures (a flag from the game:
    # neither model knows the swastika by itself). Dec 2026 tests. "zimage" = fast drafts.
    "event_model": "qwen",
    # Newer models for events (the Model box on the page; Dec 2026), next to "qwen" and "zimage": they draw a new scene
    # from an empty latent with the reference pictures shown as references, with no grey canvas, or change image 1
    # (a scene). Tested on 8 events against Qwen-Image-Edit 2511, which gives a game portrait's face to other people
    # too: FLUX.3 klein drew the person once, with that face, and kept the flags and banners (about 10 s a picture).
    # Qwen-Image 2.1 and FLUX.2 klein were tried too and deleted (README). Files in LocalAI\models\image (ComfyUI's
    # extra_model_paths.yaml). family: how the prompt names the pictures and which graph draws them.
    "event_engines": {
        "klein3": {"label": "FLUX.3 klein", "family": "flux3", "unet": "flux3-image-klein-int8-convrot.safetensors",
                   "clip": "qwen3vl_4b_int8_convrot.safetensors", "clip_type": "flux3", "vae": "flux2-vae.safetensors",
                   "steps": 16, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "alpha": 16.0},
    },
    "canvas_instruction": "Paint a completely new picture over the whole of image 1: ",
    # An event can instead start from a picture of the scene (image 1 on the page): it is cut to the event's shape and
    # changed as the prompt says, with no canvas_instruction (see scene_prompt). That is drawn by the full
    # Qwen-Image-Edit model, without the Lightning LoRA and with a negative prompt: with the LoRA, wounds and blood
    # came out as pasted-on comic splatter, skulls and "impact lines", and the people barely changed (Dec 2026 Kennedy
    # tests); without it they came out as part of the photograph. 20 steps looked the same as 30 (about 55 s a picture
    # against 78 s on an RTX 4090); Speed "Fast" on the page = the 8-step LoRA (about 12 s).
    "scene_edit": {"steps": 20, "cfg": 4.0,
                   "negative": "cartoon, comic book, illustration, drawing, painting, paint splatter, graphic splash, "
                               "motion lines, speed lines, sticker, low quality, blurry, deformed face"},
    # Speed "Best" for an event painted from scratch (Dec 2026): the full model without the Lightning LoRA, as for a
    # scene. The 8-step LoRA gives a glossy, over-sharp, modern look; at the same seed the full model looked like a real
    # film still, at about 50 s a picture instead of 15 s. The negative prompt names faults only, never a look, so the
    # Painting, Political cartoon and Propaganda poster looks still work.
    "event_best": {"steps": 20, "cfg": 4.0,
                   "negative": "low quality, blurry, deformed face, deformed hands, extra fingers, oversaturated colours, "
                               "plastic skin, glossy 3D render"},
    # Reference portraits that change something (clothes, image 2, your direction) are drawn in two passes: image 1
    # redrawn as a sharp photo of the same person first, then the change made on that. In one pass the face drifted
    # younger and generic (Dec 2026 Nixon tests). False = one pass.
    "ref_two_pass": True,
    # Drawing size "Small" (chosen per kind on the page, next to How many): each side this much of the full size,
    # rounded to 16 pixels, about half the pixels and about twice as fast. The game sizes stay the same.
    "small_scale": 0.71,
    # Flag shapes in the game (350 pixels wide): drawn size, game size. 3:2 is the most common.
    "flag_shapes": {"3:2": [[1200, 800], [350, 233]], "5:3": [[1200, 720], [350, 210]],
                    "19:12": [[1216, 768], [350, 222]], "2:1": [[1280, 640], [350, 175]]},
}
PLACEHOLDER_PORTRAIT = "Art/CountryLeaders/ZZ_Unknown.png"


def image_config(cfg: dict) -> dict:
    user = cfg.get("image") or {}
    out = {**DEFAULTS, **{k: v for k, v in user.items() if k not in ("model", "ref_model", "kinds", "event_looks")}}
    out["model"] = {**DEFAULTS["model"], **(user.get("model") or {})}
    out["ref_model"] = {**DEFAULTS["ref_model"], **(user.get("ref_model") or {})}
    out["event_looks"] = {k: {**v, **((user.get("event_looks") or {}).get(k) or {})} for k, v in DEFAULTS["event_looks"].items()}
    out["kinds"] = {k: {**v, **((user.get("kinds") or {}).get(k) or {})} for k, v in DEFAULTS["kinds"].items()}
    return out


class ImageError(Exception):
    pass


def _chat_state(url: str) -> dict:
    """The chat model's state for the Images tab's Unload / Load chat model button (kobold_ctl)."""
    try:
        import kobold_ctl
        return kobold_ctl.state(url)
    except Exception as e:  # noqa: BLE001
        return {"up": None, "can_load": False, "model": "", "error": str(e)}


def small_size(draw, scale: float) -> list:
    """The "Small" drawing size: the width scaled and rounded to 16 pixels (the models want multiples of 16), the height
    following the same shape. panel.js smallOf() does the same sum for its labels."""
    w, h = int(draw[0]), int(draw[1])
    sw = max(256, int(w * scale / 16 + 0.5) * 16)
    return [sw, max(256, int(sw * h / w / 16 + 0.5) * 16)]


# ---- which picture each leader and event uses ------------------------------------------------------------
_GUID = re.compile(r"^guid:\s*([0-9a-f]{32})", re.M)


def _ref_re(field: str) -> re.Pattern:
    return re.compile(rf"^(\s*{field}:\s*)\{{fileID:\s*(-?\d+)(?:,\s*guid:\s*([0-9a-f]{{32}}))?[^}}\n]*\}}", re.M)


ICON_RE, FLAG_RE, IMAGE_RE = _ref_re("characterIcon"), _ref_re("characterFlag"), _ref_re("eventImage")
IDEOLOGY_RE = _ref_re("characterIdeology")
_IDEOLOGY_NAME = re.compile(r"^\s*ideologyName:\s*(.*?)\s*$", re.M)

# What each Art .meta, character asset and event asset holds, read again only when the file changes (filecache).
_ART_FILES = fc.FileCache()
_CHARACTER_FIELDS = ("countryISO", "characterName", "characterIdeologyName", "characterDescription", "countryNewName")


def _ref_guid(rx: re.Pattern, text: str) -> str:
    """The guid a reference field points at, or "" when it is empty."""
    m = rx.search(text)
    g = (m.group(3) or "") if m else ""
    return "" if g == "0" * 32 else g


def _meta_head_guid(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as fh:
        m = _GUID.search(fh.read(200))
    return m.group(1) if m else ""


def _character_refs(path: str, root: Path, fields: bool) -> dict:
    """A character asset's portrait, flag and ideology guids, its key under root ("BY/BY_Garmaev" under Leaders,
    "Non-Leaders/AB_Karim" under Characters), and with fields its name, country and description (from its YAML)."""
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")
    key = f"{p.parent.relative_to(root).as_posix()}/{p.stem}" if not fields else p.relative_to(root).with_suffix("").as_posix()
    out = {"asset": p, "key": key, "icon": _ref_guid(ICON_RE, text), "flag": _ref_guid(FLAG_RE, text),
           "ideology": _ref_guid(IDEOLOGY_RE, text)}
    try:
        out["guid"] = _meta_head_guid(path + ".meta")     # what Unified Names lines point at
    except OSError:
        out["guid"] = ""
    if fields:
        try:
            import unity_yaml as uy
            d = uy.load(text)
        except Exception:  # noqa: BLE001
            d = {}
        out["fields"] = {k: str(d.get(k) or "") for k in _CHARACTER_FIELDS}
    return out


def _event_refs(path: str) -> dict:
    p = Path(path)
    return {"asset": p, "image": _ref_guid(IMAGE_RE, p.read_text(encoding="utf-8", errors="replace"))}


def _unified_refs(path: str) -> dict:
    """A Unified Names asset's names and its government lines' leader and flag guids (countries.py reads the rest)."""
    import unity_yaml as uy
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")
    if "UnifiedNames" not in text:
        return {"lines": []}
    d = uy.load(text)
    return {"asset": p, "id": p.stem, "whole": str(d.get("wholeCountry") or ""),
            "default_name": str(d.get("defaultName") or ""), "default_flag": uy.guid_of(d.get("defaultFlag")),
            "lines": [{"leader": uy.guid_of(g.get("leader")), "name": str(g.get("name") or ""),
                       "flag": uy.guid_of(g.get("flag"))}
                      for g in d.get("governments") or [] if isinstance(g, dict)]}


class ArtIndex:
    """Sprite GUIDs under Resources/Art -> file, and the picture fields of every leader and event asset."""

    def __init__(self, res: Path):
        self.res = res
        self.sprites: dict[str, str] = {}      # guid -> "Art/CountryLeaders/X.png"
        self.leaders: dict[str, dict] = {}     # "AM/AM_Semyonov" -> {"icon": rel, "flag": rel} (every character)
        self.others: dict[str, dict] = {}      # "Non-Leaders/JP_Takagi" -> name, iso, description...: not leaders
        self.ideologies: dict[str, str] = {}   # ideology asset guid -> its name ("Conservatism")
        self.events: dict[str, dict] = {}      # event id -> {"image": rel, "asset": Path}
        self.unified: dict[str, dict] = {}     # "RF/RF_Yegorov@Russia" -> a Unified Names government line (unified_lines)
        self.scanned = 0.0
        self.lock = threading.Lock()

    def fresh(self, max_age: float = 20.0) -> "ArtIndex":
        with self.lock:
            if time.time() - self.scanned > max_age:
                self._scan()
        return self

    def invalidate(self) -> None:
        self.scanned = 0.0

    def _sprite(self, g: str) -> str:
        return self.sprites.get(g, f"?missing {g[:8]}") if g else ""

    def _scan(self) -> None:
        """Walks Art, Characters and Events (~0.1 s), reading only the files that changed since the last scan (all of
        them, ~0.5 s, the first time)."""
        res = self.res
        get = _ART_FILES.get
        sprites = {}
        for p, st in fc.walk(res / "Art", (".png.meta", ".jpg.meta", ".jpeg.meta", ".psd.meta", ".tga.meta"),
                             ignore_case=True):
            try:
                g, rel = get(p, st, lambda q: (_meta_head_guid(q), Path(q).relative_to(res).as_posix()[:-5]))
            except OSError:
                continue
            if g:
                sprites[g] = rel
        self.sprites = sprites
        # Ideology assets (Resources/Ideologies): guid -> the ideology's own name ("Conservatism"), so a character's
        # shown sub-ideology ("Silent Conservatism") can be followed by the ideology it belongs to.
        ideologies = {}
        for p in (res / "Ideologies").glob("*.asset"):
            try:
                m = _GUID.search(Path(str(p) + ".meta").read_text(encoding="utf-8", errors="replace"))
                n = _IDEOLOGY_NAME.search(p.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if m:
                ideologies[m.group(1)] = (n.group(1) if n else "") or p.stem.replace("_", " ")
        self.ideologies = ideologies

        def entry(r: dict) -> dict:
            return {"icon": self._sprite(r["icon"]), "flag": self._sprite(r["flag"]), "asset": r["asset"],
                    "ideology_base": ideologies.get(r["ideology"], ""), "guid": r.get("guid", "")}

        chars = res / "Characters"
        root = chars / "Leaders"
        inside = str(root) + os.sep
        walked = fc.walk(chars, (".asset",))
        leaders, others, events = {}, {}, {}
        for p, st in walked:                    # leaders first, then the other characters
            if p.startswith(inside):
                try:
                    r = get(p, st, lambda q: _character_refs(q, root, False))
                except OSError:
                    continue
                leaders[r["key"]] = entry(r)
        # Characters that aren't leaders (Characters/Non-Leaders: ministers, generals, reporters): scenes show their
        # portraits by asset name just like leaders'. The project index only reads leaders, so they're read here.
        for p, st in walked:
            if not p.startswith(inside):
                try:
                    r = get(p, st, lambda q: _character_refs(q, chars, True))
                except OSError:
                    continue
                key, d, stem = r["key"], r["fields"], r["asset"].stem
                leaders[key] = entry(r)
                others[key] = {"key": key, "asset": stem, "folder": d["countryISO"], "iso": d["countryISO"],
                               "name": d["characterName"] or stem, "ideology": d["characterIdeologyName"],
                               "description": d["characterDescription"], "country_name": d["countryNewName"],
                               "non_leader": True}
        self.others = others
        for p, st in fc.walk(res / "Events", (".asset",)):
            try:
                r = get(p, st, _event_refs)
            except OSError:
                continue
            events[r["asset"].stem] = {"image": self._sprite(r["image"]), "asset": r["asset"]}
        self.leaders, self.events = leaders, events
        self.unified = self._unified_lines(res, leaders, get)
        self.scanned = time.time()

    def _unified_lines(self, res: Path, leaders: dict, get) -> dict:
        """The flag each Unified Names government line gives a whole country once its leader has unified it (Russia
        under a reunifying warlord, Egypt under Nasser), by "<leader key>@<asset name>". The game flies the line's
        flag, else the asset's default flag, else the leader's own (UnifiedNames.FlagFor). Dec 2026: none had a flag,
        so the Images tab lists them as flags that may be needed."""
        by_guid = {e["guid"]: k for k, e in leaders.items() if e.get("guid")}
        out = {}
        for p, st in fc.walk(res / "UnifiedNames", (".asset",)):
            try:
                u = get(p, st, _unified_refs)
            except Exception:  # noqa: BLE001 - one unreadable asset shouldn't hide the others
                continue
            for n, line in enumerate(u["lines"]):
                ldr = by_guid.get(line["leader"])
                key = f"{ldr}@{u['id']}"
                if not ldr or key in out:
                    continue
                out[key] = {"key": key, "leader": ldr, "leader_guid": line["leader"], "names": u["id"],
                            "whole": u["whole"] or u["id"], "name": line["name"] or u["default_name"] or u["whole"] or u["id"],
                            "flag": self._sprite(line["flag"]), "default_flag": self._sprite(u["default_flag"]),
                            "asset": u["asset"], "line": n}
        return out


def load_reports(repo: Path) -> tuple[dict, dict]:
    """Docs/Reports/Leaders_Art_Needed.csv and Events_Art_Needed.csv (make_reports.py), by leader key / event id."""
    out = []
    for name, key in (("Leaders_Art_Needed.csv", "Leader asset"), ("Events_Art_Needed.csv", "Event id")):
        rows = {}
        f = repo / "Docs" / "Reports" / name
        try:
            with open(f, encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    if r.get(key):
                        rows[r[key]] = r
        except OSError:
            pass
        out.append(rows)
    return out[0], out[1]


def _country(ix, iso: str) -> str:
    c = ix.countries.get(iso) or ix.countries.get(iso.split("_")[0]) or {}
    return c.get("name", iso)


def needs_portrait(cur: str) -> bool:
    return not cur or cur == PLACEHOLDER_PORTRAIT or cur.startswith("?missing")


FLAG_BADGES = {"same": "same flag – may need new", "none": "no flag", "missing": "flag file missing",
               "unified": "unified – may need a flag"}


def flags_ok_file(app) -> Path:
    return Path(app.ws.drafts_dir) / "flags_ok.json"


def load_flags_ok(app) -> dict:
    """{leader key: the flag file it had when it was marked fine}. A leader is only cleared while it keeps that flag."""
    try:
        return json.loads(flags_ok_file(app).read_text(encoding="utf-8")).get("leaders", {})
    except (OSError, json.JSONDecodeError, AttributeError):
        return {}


def save_flags_ok(app, ok: dict) -> None:
    f = flags_ok_file(app)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"about": "Leaders whose flag (shared with their nation, or none) was marked fine in the B&S "
                                      "Writer's Images tab. The mark comes back if the leader's flag changes.",
                             "leaders": dict(sorted(ok.items()))}, ensure_ascii=False, indent=1), encoding="utf-8")


def flag_status(ix, art: "ArtIndex", key: str, ldr: dict, cur: str, ok: dict | None = None) -> str:
    """"same" when a leader flies the nation's own flag (its starting leader's flag, or Flag_<ISO>.png), so they may
    need one of their own; "none" / "missing" when they have no flag or its file is gone; "" otherwise. The nation's
    starting leader is never marked, nor are the generic ZZ characters (ZZ_StandIn, the template every stand-in copies,
    has no flag on purpose), nor leaders marked fine (ok) while they keep the flag they had then."""
    if (ldr.get("folder") or "") == "ZZ":
        return ""
    if ok is not None and key in ok and ok[key] == cur:
        return ""
    if not cur:
        return "none"
    if cur.startswith("?missing"):
        return "missing"
    iso = ldr.get("folder") or ldr.get("iso") or ""
    country = ix.countries.get(iso) or {}
    start = country.get("starting_leader")
    if start == key:
        return ""
    nation = {f"Art/CountryFlags/Flag_{iso}.png"}
    if start and art.leaders.get(start, {}).get("flag"):
        nation.add(art.leaders[start]["flag"])
    return "same" if cur in nation else ""


def unified_status(u: dict, ok: dict | None = None) -> str:
    """For a Unified Names line (ArtIndex.unified): "unified" when neither the line nor its asset gives a flag, so the
    whole country flies the leader's own (a warlord's regional flag for all of Russia) and may need one; "missing"
    when its flag file is gone; "" otherwise, or while marked fine (ok, by the line's key) and still without a flag."""
    own = u["flag"] or u["default_flag"]
    if own.startswith("?missing"):
        return "missing"
    if own or (ok is not None and u["key"] in ok and ok[u["key"]] == u["flag"]):
        return ""
    return "unified"


def unified_current(art: "ArtIndex", u: dict) -> str:
    """The flag the unified country flies under the leader now: the line's, the asset's default, else the leader's."""
    return u["flag"] or u["default_flag"] or art.leaders.get(u["leader"], {}).get("flag", "")


def mark_flags_ok(app, keys: list[str] | None = None, undo: bool = False) -> dict:
    """Marks leaders' current flags as fine (keys=None: every leader marked now), or undoes it for keys."""
    ix = app.ws.ix
    art = app.images.art.fresh(0)
    ok = load_flags_ok(app)
    if undo:
        for k in keys or []:
            ok.pop(k, None)
        save_flags_ok(app, ok)
        return {"marked": 0, "undone": len(keys or [])}
    if keys is None:
        keys = [k for k, ldr in ix.leaders.items()
                if flag_status(ix, art, k, ldr, art.leaders.get(k, {}).get("flag", ""), ok)]
    n = 0
    for k in keys:
        if k in art.unified:                # a Unified Names line: fine while it has no flag of its own
            ok[k] = art.unified[k]["flag"]
            n += 1
            continue
        if k not in ix.leaders:
            raise ValueError(f"no leader {k}")
        ok[k] = art.leaders.get(k, {}).get("flag", "")
        n += 1
    save_flags_ok(app, ok)
    return {"marked": n, "undone": 0}


def event_iso(ix, eid: str, e: dict) -> str:
    """The country an event belongs to: the folder it is filed under in Events, or, for one filed elsewhere (SUPER,
    RA), the prefix of its id when that is a country code (DE_FallSchwarz: DE). "" when neither is one (GCW_, RA_,
    ZZ_). Not its Country Owner, which is only who sees it: AB_KazanAnswers is the Aryan Brotherhood's, shown to the
    Tatar Republic. Dec 2026: this used the owner, else the folder, so 410 super events with no owner were "SUPER"
    (Quick prompt put "SUPER." in the picture's prompt) and missing from their country's list."""
    top = (e.get("folder") or "").split("/")[0]
    if top in ix.countries:
        return top
    prefix = eid.split("_")[0]
    prefix = EVENT_PREFIX_ISO.get(prefix, prefix)
    return prefix if prefix in ix.countries else ""


# Event prefixes that aren't country codes (the designer, Dec 2026). GCW_ (the German Civil War) is Germany's. RA_
# events are for all of Russia, whichever warlord leads (AM, BY, RF, KO...; RU is Reichskommissariat Ukraine): they are
# set in "Russia" in the prompt and listed under no one country.
EVENT_PREFIX_ISO = {"GCW": "DE"}
EVENT_PREFIX_PLACE = {"RA": "Russia"}


def event_country_name(ix, eid: str, e: dict) -> str:
    """The name of the country (or place) an event is about, or ""."""
    iso = event_iso(ix, eid, e)
    return _country(ix, iso) if iso else EVENT_PREFIX_PLACE.get(eid.split("_")[0], "")


def needs_event_image(cur: str) -> bool:
    return not cur or cur.startswith("?missing") or Path(cur).name.startswith("ZZ_")


def character(app, key: str) -> dict | None:
    """A leader (project index) or another character (Characters/Non-Leaders, from the art index)."""
    return app.ws.ix.leaders.get(key) or app.images.art.fresh().others.get(key)


def targets(app, kind: str, iso: str = "", needs: bool = False, q: str = "", supers: str = "", who: str = "",
            has_art: bool = False, prio: str = "", made: str = "") -> dict:
    """Leaders (portraits, flags) or events to draw for, with what they use now and whether they need art.
    supers (events): "only" = super events only, "hide" = no super events. who (portraits): "leaders" = leaders only,
    "others" = only the characters that aren't leaders. has_art: only the ones with a picture in the game (not a
    placeholder), all of them: the Game portrait... pickers. (They used to take the first 800 of all, which are the
    ones that need art first, and in Dec 2026 more than 800 portraits did: the pickers were empty.)
    prio (portraits): only the characters without a portrait at these levels, e.g. "1" or "12" (portrait_need.py).
    made: "human" = only pictures ticked Human Made, "ai" = only the others (human_made.py). Neither has placeholders."""
    ix = app.ws.ix
    art = app.images.art.fresh()
    rep_leaders, rep_events = app.images.reports()
    ok = load_flags_ok(app) if kind == "flag" else {}
    import characters as CH
    import portrait_need as PN
    marks = CH.real_people(app.ws) if kind == "portrait" else {}       # real person or not, by asset name
    judged = PN.people(app.ws) if kind == "portrait" and not has_art else {}     # how much they need a portrait
    seen = PN.shown(app.ws, art) if judged else {}
    ql = q.strip().lower()
    out = []
    if kind in ("portrait", "flag"):
        people = list(ix.leaders.items()) + (list(art.others.items()) if kind == "portrait" else [])
        for key, ldr in people:
            folder = ldr["folder"]
            if iso and folder != iso and ldr["iso"] != iso:
                continue
            if (who == "leaders" and ldr.get("non_leader")) or (who == "others" and not ldr.get("non_leader")):
                continue
            a = art.leaders.get(key, {})
            cur = a.get("icon" if kind == "portrait" else "flag", "")
            row = rep_leaders.get(key) or {}
            flag_need = flag_status(ix, art, key, ldr, cur, ok) if kind == "flag" else ""
            need = needs_portrait(cur) if kind == "portrait" else bool(flag_need)
            if (needs and not need) or (has_art and (need or not cur)):
                continue
            country = ldr["country_name"] or _country(ix, ldr["iso"] or folder)
            if ql and ql not in f"{key} {ldr['name']} {country}".lower():
                continue
            badge = ("needs a portrait" if kind == "portrait" else FLAG_BADGES[flag_need]) if need else ""
            level = PN.level_of(ldr["asset"], judged, seen) if need and judged else {}
            if prio and str(level.get("level") or "-") not in prio:
                continue
            if level:
                badge = level["name"]
            other = " \u00b7 not a leader" if ldr.get("non_leader") else ""
            out.append({"key": key, "name": ldr["name"], "sub": f"{key} \u00b7 {country}{other}", "need": need,
                        "badge": badge, "current": cur, "priority": row.get("Priority", ""),
                        "non_leader": bool(ldr.get("non_leader")),
                        "real": marks.get(ldr["asset"]) or {} if kind == "portrait" else {}, "level": level})
        # The flag a whole country takes under each leader with a line in a Unified Names asset, listed after the
        # leader's own (Dec 2026): it may be needed, since without one the country flies the leader's own flag.
        for key, u in (art.unified.items() if kind == "flag" and not has_art else ()):
            ldr = ix.leaders.get(u["leader"])
            if not ldr or (iso and ldr["folder"] != iso and ldr["iso"] != iso):
                continue
            status = unified_status(u, ok)
            if needs and not status:
                continue
            if ql and ql not in f"{key} {ldr['name']} {u['name']} {u['whole']}".lower():
                continue
            row = rep_leaders.get(u["leader"]) or {}
            out.append({"key": key, "name": f"{ldr['name']} \u2013 {u['name']}",
                        "sub": f"{u['leader']} \u00b7 {u['whole']} once unified (UnifiedNames/{u['names']})",
                        "need": bool(status), "badge": FLAG_BADGES[status] if status else "",
                        "current": unified_current(art, u), "priority": row.get("Priority", ""), "unified": True})
    else:
        for eid, e in ix.events.items():
            if e.get("silent"):
                continue
            # Under its country, and under the country it is shown to (as the Events tab lists them).
            if iso and event_iso(ix, eid, e) != iso and e.get("owner") != iso:
                continue
            if (supers == "only" and not e["super"]) or (supers == "hide" and e["super"]):
                continue
            cur = art.events.get(eid, {}).get("image", "")
            # The art report leaves out events a player never sees with a picture (decided by the AI, no options).
            shown = not rep_events or eid in rep_events or not needs_event_image(cur)
            need = needs_event_image(cur) and shown
            if needs and not need:
                continue
            if ql and ql not in f"{eid} {e['title']}".lower():
                continue
            row = rep_events.get(eid) or {}
            cname = event_country_name(ix, eid, e)
            out.append({"key": eid, "name": e["title"] or eid, "sub": f"{eid} \u00b7 {'super event' if e['super'] else 'event'}"
                                                                      + (f" \u00b7 {cname}" if cname else ""),
                        "need": need, "badge": "needs a picture" if need else ("" if shown else "never shown"),
                        "current": cur, "priority": row.get("Priority", ""), "super": e["super"]})
    if made in ("ai", "human"):
        import human_made as HM
        human = HM.images(app.ws)
        out = [t for t in out if t["current"] and not t["current"].startswith("?") and not Path(t["current"]).name.startswith("ZZ_")
               and (t["current"] in human) == (made == "human")]
    out.sort(key=lambda t: (not t["need"], (t.get("level") or {}).get("level", 9), t["priority"] or "9", t["key"].lower()))
    total = len(out)
    return {"targets": out if has_art else out[:800], "total": total, "kind": kind}


def target_info(app, kind: str, key: str) -> dict:
    """Everything the page shows about a leader or event, and what the prompts are built from."""
    ix = app.ws.ix
    art = app.images.art.fresh()
    rep_leaders, rep_events = app.images.reports()
    icfg = app.images.icfg
    k = icfg["kinds"][kind]
    if kind == "flag" and "@" in key:
        return _unified_info(app, key)
    if kind in ("portrait", "flag"):
        ldr = ix.leaders.get(key) or (art.others.get(key) if kind == "portrait" else None)
        if not ldr:
            raise ValueError(f"no leader {key}" if kind == "flag" else f"no character {key}")
        a = art.leaders.get(key, {})
        row = rep_leaders.get(key) or {}
        country = ldr["country_name"] or _country(ix, ldr["iso"] or ldr["folder"])
        cur = a.get("icon" if kind == "portrait" else "flag", "")
        info = {
            "kind": kind, "key": key, "name": ldr["name"], "asset": ldr["asset"], "iso": ldr["iso"] or ldr["folder"],
            "country": country, "ideology": ldr["ideology"], "ideology_base": a.get("ideology_base", ""),
            "description": ldr["description"], "current": cur, "current_exists": bool(cur) and (ix.res / cur).exists(),
            "role": row.get("Role", "") or ("not a leader" if ldr.get("non_leader") else ""),
            "how": row.get("How they come to power", ""), "notes": row.get("Notes", ""),
            "non_leader": bool(ldr.get("non_leader")),
            "need": needs_portrait(cur) if kind == "portrait" else bool(flag_status(ix, art, key, ldr, cur, load_flags_ok(app))),
            "flag_status": flag_status(ix, art, key, ldr, cur) if kind == "flag" else "",
            "flag_ok": kind == "flag" and load_flags_ok(app).get(key) == cur and bool(flag_status(ix, art, key, ldr, cur)),
        }
        if kind == "portrait":
            import characters as CH
            import portrait_need as PN
            info["real"] = CH.real_of(app.ws, ldr["asset"])
            judged = PN.people(app.ws) if info["need"] else {}
            info["level"] = PN.level_of(ldr["asset"], judged, PN.shown(app.ws, art)) if judged else {}
        if kind == "portrait" and ldr.get("non_leader"):
            # Non-leader portraits live in Art/CountryCharacters (US_LeMay.png, US_Rusk.png...).
            info["subject"] = f"{ldr['name']}, of {country}, in the early 1960s"
            info["target_file"] = f"Art/CountryCharacters/{ldr['asset']}.png"
        elif kind == "portrait":
            info["subject"] = (f"{ldr['name']}, {ldr['ideology'] + ' ' if ldr['ideology'] else ''}leader of {country}, "
                               "in the early 1960s")
            info["target_file"] = f"{k['art']}/{ldr['asset']}.png"
        else:
            info["subject"] = ""        # a flag needs a described layout (see quick_prompt)
            info["target_file"] = _flag_file(cur, ldr["asset"])
            info["shape"] = _flag_shape(ix.res / cur if cur else None, icfg)
    else:
        e = ix.events.get(key)
        if not e:
            raise ValueError(f"no event {key}")
        from project_index import turn_to_date
        row = rep_events.get(key) or {}
        cur = art.events.get(key, {}).get("image", "")
        folder = e.get("folder", "")
        iso, owner = event_iso(ix, key, e), e.get("owner", "")
        info = {
            "kind": kind, "key": key, "name": e["title"] or key, "super": e["super"], "text": e.get("text", ""),
            "owner": owner, "iso": iso, "country": event_country_name(ix, key, e),
            "shown_to": _country(ix, owner) if owner and owner != iso else "",
            "date": turn_to_date(e["first"]) if (e.get("first") or 1) > 1 else "", "folder": folder, "current": cur,
            "current_exists": bool(cur) and (ix.res / cur).exists(), "need": needs_event_image(cur),
            "fires": row.get("Fires when (short)", ""), "suggestion": row.get("Suggested image subject", ""),
            "options": [o.get("text", "") for o in e.get("options") or []][:4],
            "target_file": _event_file(key, e),
        }
        info["subject"] = row.get("Suggested image subject", "") or (e["title"] or key)
    info.update({"draw": k["draw"], "game": k["game"], "style": k["style"], "label": k["label"],
                 "ref_style": k.get("ref_style") or k["style"]})
    if kind == "flag":
        shape = icfg["flag_shapes"].get(info["shape"])
        if shape:
            info["draw"], info["game"] = shape
    return info


def _unified_info(app, key: str) -> dict:
    """target_info for the flag of a Unified Names line ("RF/RF_Yegorov@Russia"): the leader's, for the whole country
    they have unified, under its name there. Put in the game as Flag_<leader asset>_<asset name>.png, and the line's
    flag is pointed at it."""
    art = app.images.art.fresh()
    u = art.unified.get(key)
    if not u:
        raise ValueError(f"no Unified Names line {key} (a leader in the governments list of a UnifiedNames asset)")
    info = target_info(app, "flag", u["leader"])
    asset = info["asset"]
    cur = unified_current(art, u)
    status = unified_status(u)
    own = f"Art/CountryFlags/Flag_{asset}_{u['names']}.png"
    info.update({
        "key": key, "name": f"{info['name']} \u2013 {u['name']}", "country": u["name"],
        "role": " \u00b7 ".join(x for x in (info.get("role"), f"{u['whole']} once unified") if x),
        "current": cur, "current_exists": bool(cur) and not cur.startswith("?") and (Path(app.ws.ix.res) / cur).exists(),
        "need": bool(unified_status(u, load_flags_ok(app))), "flag_status": status,
        "flag_ok": status == "unified" and load_flags_ok(app).get(key) == u["flag"],
        "target_file": u["flag"] if u["flag"] and Path(u["flag"]).stem == Path(own).stem else own,
        "shape": _flag_shape(Path(app.ws.ix.res) / cur if cur and not cur.startswith("?") else None, app.images.icfg),
        "unified": {"names": u["names"], "whole": u["whole"], "name": u["name"], "flag": u["flag"],
                    "default_flag": u["default_flag"], "leader": u["leader"], "leader_name": info["name"],
                    "leader_flag": info["current"],
                    "file": Path(u["asset"]).relative_to(Path(app.ws.repo)).as_posix()},
    })
    shape = app.images.icfg["flag_shapes"].get(info["shape"])
    if shape:
        info["draw"], info["game"] = shape
    return info


def _flag_file(cur: str, asset: str) -> str:
    """A flag named after the leader is theirs and is replaced; otherwise the new flag gets the leader's name."""
    if cur and Path(cur).stem == f"Flag_{asset}" and not cur.startswith("?"):
        return cur
    return f"Art/CountryFlags/Flag_{asset}.png"


def _event_file(eid: str, e: dict) -> str:
    if e.get("super"):
        return f"Art/SuperEvents/{eid}.png"
    top = (e.get("folder") or "").split("/")[0]
    return f"Art/Events/{top}/{eid}.png" if top else f"Art/Events/{eid}.png"


def _flag_shape(f: Path | None, icfg: dict) -> str:
    """The preset closest to the flag the leader uses now (3:2 when there is none)."""
    try:
        from PIL import Image
        with Image.open(f) as im:
            r = im.size[0] / im.size[1]
    except Exception:  # noqa: BLE001
        return "3:2"
    return min(icfg["flag_shapes"], key=lambda s: abs(icfg["flag_shapes"][s][1][0] / icfg["flag_shapes"][s][1][1] - r))


# ---- prompts ------------------------------------------------------------------------------------------
# Reference portraits (Dec 2026 tests, Nixon from a 156x210 game portrait): Qwen-Image-Edit keeps a likeness well when
# told plainly to keep the person exactly as in image 1, feature by feature. What lost it: chat-AI instructions that
# described the person from memory (15 years younger, "his characteristic grin", invented features), and changing the
# clothes in the same pass. So the program writes the keep-the-person part itself; the designer's direction or the chat
# AI only says what to change, and a change is drawn on a sharp redraw of image 1 (see ref_two_pass).
REF_CHANGE_2 = "Change only their clothes to the outfit from image 2."
# What image 1 decides unless the designer's direction asks to change it. Also what is cut from the chat AI's change.
_LOCKS = {
    "age": r"\b(?:older|younger|aged?|ages|ageing|aging|elderly|youthful|middle-aged|years?[- ]old"
           r"|(?:twent|thirt|fort|fift|sixt|sevent|eight)ies|\d0s|\d{2}(?=[- ]years?)"
           r"|(?:looked|look|looks|appeared) in (?:the )?(?:early |mid-?|late )?\d{4}s?)\b",
    "expression": r"\b(?:smil\w*|grin\w*|laugh\w*|beam\w*|smirk\w*|frown\w*|scowl\w*|sneer\w*|glar\w*|grimac\w*|pout\w*"
                  r"|wink\w*|expression\w*|stern\w*|serious\w*|angr\w*|furious|sad|sadly|sadness|happy|happily"
                  r"|happiness|cheer\w*|jovial|joy\w*|mouth|lips|teeth|tears|cry|crying|weep\w*|determined"
                  r"|confident\w*|friendly|stoic\w*|resolute\w*|gaze)\b",
    "hair": r"\b(?:hair\w*|bald\w*|beard\w*|moustach\w*|mustach\w*|sideburns?|stubble|clean-shaven|shaven|receding"
            r"|curly|wig)\b",
    "face": r"\b(?:face|faces|facial|features|eyes?|eyebrows?|brows?|nose|jowls?|jaw\w*|chin|cheeks?|cheekbones?"
            r"|forehead|ears?|complexion|skin|wrinkl\w*|freckl\w*|scar|scars|scarred|stocky|portly|heavy-?set)\b",
    # The style sets a plain grey studio background (the portrait is cut out); the chat AI liked offices with flags.
    "background": r"\b(?:background|backdrop|setting|scenery|behind (?:him|her|them)|office|room|desk|lighting|studio)\b",
}
# Splits a change into its clauses so one about the face can go and the clothes stay.
_CLAUSES = re.compile(r"(;\s*|,\s*(?=(?:with|and|giving|showing|his|her|their|a|an|as|aged|looking|while|now|keeping|leaving"
                      r"|but)\b)|\s+(?:and|with|while|giving|showing|keeping|leaving|but)\s+|\s+(?=as (?:he|she|they)\b))",
                      re.I)
# Clothes. Dec 2026: "Do not replace outfit" with an image 2 loaded came back from the chat AI as "Change only the outfit
# in image 1 to match the style of image 2" (2 of 2), because its instruction said to wear image 2's outfit. Now a
# direction that keeps the clothes keeps them: the chat AI is told so, and what it still writes about clothes is cut.
_CLOTHES = (r"\b(?:cloth\w*|outfits?|uniforms?|suits?|attire|dress(?:ed|es)?|garments?|garb|costumes?|robes?|jackets?"
            r"|coats?|tunics?|shirts?|blouses?|sweaters?|wardrobe|apparel|insignia|epaulettes?|lapels?|collars?"
            r"|neckties?|hats?|caps?|berets?|helmets?|medals?|ribbons?)\b")
# A direction is read piece by piece, so "Don't change clothes. Make him older." keeps the clothes and frees the age.
# Before, any mention freed a feature: "don't change his expression" freed the expression.
_PIECES = re.compile(r"[.;!?()\[\]\n]+|\s*\bbut\b\s*|(?:,\s*|\s+(?:and|then|also|plus)\s+)(?=(?:please\s+)?(?:change|make"
                     r"|give|put|add|turn|replace|swap|dress|remove|take|let|have|show|use|switch|paint|colou?r)\b)", re.I)
# A piece that says what to keep: "don't change his clothes", "keep the outfit", "clothes the same", "as it is".
_KEEP = re.compile(r"\b(?:don[’']?t|do not|does not|doesn[’']?t|never|should not|shouldn[’']?t|must not|mustn[’']?t"
                   r"|no need to|leave|keep\w*|same|unchanged|untouched|intact|retain\w*|preserv\w*|stays?|no changes?"
                   r"|change nothing)\b|\bwithout \w+ing\b|\bas[- ]is\b|\bas (?:it|they|he|she) (?:is|are|was|were)\b", re.I)
# ...that keeps everything ("Same as image 1", "no change", "keep him as he is"), clothes included.
_KEEP_ALL = re.compile(r"\b(?:everything|anything|all|nothing|no changes?|him|her|them|it|this|image 1|the (?:picture|image"
                       r"|photo|portrait))\b|\bas[- ]is\b|\bunchanged\b", re.I)


_ACCESSORIES = re.compile(r"\b(?:glasses|spectacles|sunglasses|monocle|pince-nez|eye-?patch|eye patch|earrings?)\b", re.I)


def _cloth_words(text: str) -> set:
    out = set()
    for w in re.findall(_CLOTHES, text or "", re.I):
        w = w.lower()
        out.add("cloth" if w.startswith("cloth") else "dress" if w.startswith("dress") else re.sub(r"s$", "", w))
    return out


def read_direction(direction: str) -> dict:
    """A reference portrait's direction, piece by piece. change: the pieces that ask for something; keep: the pieces
    that say what to keep; keep_clothes: it says to keep the clothes (or everything); clothes: the clothing words the
    change pieces name ("Keep the outfit, give him the medals from image 2": medal)."""
    change, keep, prev = [], [], ""
    for p in _PIECES.split(direction or ""):
        p = p.strip(" ,:-\"'“”")
        if not p:
            continue
        if _KEEP.search(p) and not re.search(r"\bimage\s*[23]\b", p, re.I):
            keep.append(p)
        else:
            # "Keep his uniform but make it black": "it" is the uniform.
            change.append(p + (" " + prev if prev and re.search(r"\b(?:it|its)\b", p, re.I) else ""))
        prev = p
    keep_clothes = any(_cloth_words(p) or (_KEEP_ALL.search(p) and not any(re.search(rx, p, re.I) for rx in _LOCKS.values()))
                       for p in keep)
    return {"change": change, "keep": keep, "keep_clothes": keep_clothes,
            "clothes": set().union(*map(_cloth_words, change)) if change else set()}


def _unlocked(direction: str) -> set:
    change = read_direction(direction)["change"]
    return {k for k, rx in _LOCKS.items() if any(re.search(rx, p, re.I) for p in change)}


def keep_text(direction: str = "") -> str:
    """Redraw image 1 as a sharp photo of the same person, feature by feature (the instruction that kept Nixon), less
    what the direction asks to change."""
    free = _unlocked(direction)
    feats = ["face shape", "nose", "eyes", "eyebrows", *([] if "expression" in free else ["mouth"]), "jaw", "ears",
             *([] if "hair" in free else ["hairline and hair"])]
    same = [x for x, k in (("the same age", "age"), ("the same facial expression", "expression")) if k not in free]
    return ("Make image 1 into a sharp, high-resolution colour photograph of the same person. Keep them exactly as they "
            f"are in image 1: the same {', '.join(feats)}" + (", " + " and ".join(same) if same else "") + ".")


def keep_else(direction: str = "", change: str = "") -> str:
    free = _unlocked(direction)
    # The clothes too when the direction keeps them and the change isn't about them ("give him glasses").
    clothes = (["clothes"] if read_direction(direction)["keep_clothes"] and not _cloth_words(change)
               and not re.search(r"\bimage\s*[23]\b", change, re.I) else [])
    kept = ["face", *[k for k in ("age", "hair", "expression") if k not in free], *clothes, "pose and the framing"]
    return f"Keep everything else in image 1 exactly the same: their {', '.join(kept)}."


_NO_CHANGE = re.compile(r"(?:change nothing|make no changes?|no changes?|nothing(?: to change)?|none)(?:\s+(?:in|to|about|on)"
                        r"\s+(?:image 1|it|them|the (?:picture|image|person)))?\.?", re.I)


def ref_portrait_prompt(style: str, change: str = "", direction: str = "", two_pass: bool = True) -> str:
    """A portrait from image 1. No change: image 1 redrawn as a sharp photo. A change: drawn on that redraw (two
    passes, the second gets this prompt), or in one pass after the keep instruction."""
    change = change.strip()
    if not change or _NO_CHANGE.fullmatch(change):
        return compose(ref_instruction(keep_text()), style)
    if change[-1] not in ".!?":
        change += "."
    return compose(ref_instruction(f"{change} {keep_else(direction, change)}" if two_pass
                                   else f"{keep_text(direction)} {change}"), style)


def scrub_change(text: str, direction: str) -> tuple[str, list]:
    """The chat AI's change without what it wrote about the person's face, age, hair or expression (image 1 decides
    those), or about their clothes when the direction keeps them, unless the designer's direction asks for it.
    Returns (text, the clauses left out)."""
    d = read_direction(direction)
    free = _unlocked(direction)
    rxs = [rx for k, rx in _LOCKS.items() if k not in free]
    # Glasses and the like sit on the face: "Change only the eyes in image 1 to add round glasses" isn't about the face
    # (Dec 2026: "give him round glasses" lost its glasses 2 times in 4 to the face rule).
    worn = _ACCESSORIES.search(" ".join(d["change"]))

    def locked(clause: str) -> bool:
        face_ok = worn and _ACCESSORIES.search(clause)
        if any(re.search(rx, clause, re.I) for rx in rxs if not (face_ok and rx == _LOCKS["face"])):
            return True
        # Clothes the direction keeps: a clause about clothes goes unless it is about ones the direction asks for.
        words = _cloth_words(clause) if d["keep_clothes"] else set()
        return bool(words) and not words & d["clothes"]

    dropped, out = [], []
    for sent in re.split(r"(?<=[.!?])\s+", text.strip()):
        end = sent[-1] if sent and sent[-1] in ".!?" else ""
        bits = _CLAUSES.split(sent[:-1] if end else sent)
        keep, gone = [], False
        for i in range(0, len(bits), 2):
            # A "with ..." clause belongs to the one before it: it goes when that one goes.
            if locked(bits[i]) or (gone and i and bits[i - 1].strip(" ,").lower() == "with"):
                if bits[i].strip():
                    dropped.append(bits[i].strip())
                gone = True
                continue
            gone = False
            keep.append((bits[i - 1] if i and keep else "") + bits[i])
        s = re.sub(r"^(?:and|with|while|giving|showing)\s+", "", "".join(keep).strip(" ,;"), flags=re.I)
        if s:
            out.append(s[0].upper() + s[1:] + (end or "."))
    return " ".join(out), dropped


# Qwen-Image-Edit keeps image 1's framing over the style's "head-and-shoulders": a full-length painting gave a full-length
# figure. Said in the instruction, 4 of 4 came out head-and-shoulders (Dec 2026). Added unless the instruction frames it.
REF_FRAME = ("Frame it as a close head-and-shoulders portrait, from the top of the head to the middle of the chest, with "
             "the face large in the frame, even if image 1 shows the whole figure.")
_FRAMED = re.compile(r"head[- ]and[- ]shoulders|close[- ]?up|full[- ]length|full[- ]body|waist[- ]up|bust|three[- ]quarter length",
                     re.I)


def ref_instruction(text: str) -> str:
    text = text.strip()
    if _FRAMED.search(text):
        return text
    if text and text[-1] not in ".!?":
        text += "."
    return f"{text} {REF_FRAME}".strip()


def compose(body: str, style: str) -> str:
    return f"{body.strip()}\n\n{style.strip()}".strip()


def unflag(text: str) -> str:
    """'A black flag with a yellow band' -> 'A black design with a yellow band' (see the flag style)."""
    return re.sub(r"\b(flag|banner|ensign)(s?)\b",
                  lambda m: ("Design" if m.group(1)[0].isupper() else "design") + m.group(2), text, flags=re.I)


_LOOK_WORDS = [
    ("cartoon", r"\b(cartoons?|caricatures?|comic|satirical drawing|editorial (?:drawing|illustration))\b"),
    ("poster", r"\b(posters?|propaganda)\b"),
    # "painting" as an artwork, not "troops paint slogans on the walls"
    ("painting", r"\b(?:an?|the|abstract|oil|style of|like a)\s+(?:\w+\s+)?painting\b|\bpainting of\b|\bpainted (?:in|like|as)\b"
                 r"|\b(?:oil on canvas|brush ?strokes?|abstract|expressionis\w*|watercolou?r|murals?|fresco)\b"),
    ("photo", r"\b(photo(?:graph)?s?|press photo|news photo|black[- ]and[- ]white)\b"),
]


def event_look(direction: str, chosen: str = "auto") -> str:
    """The look of an event picture: the one chosen, or (auto) the one the direction names ("abstract painting of the
    Gadsden flag" -> painting), else the film still."""
    if chosen and chosen != "auto":
        return chosen
    for key, rx in _LOOK_WORDS:
        if re.search(rx, direction or "", re.I):
            return key
    return "film"


# Events from a scene (Dec 2026): the designer's picture of the scene is image 1, the one that is changed. Before, an
# uploaded scene could only be image 2 next to a blank canvas, under "Paint a completely new picture": "image 2 exactly
# except the man in the car has been shot" came out as a different road, car and crowd every time. So image 1 is now
# cut to the event's shape (fit_scene) and the prompt says what changes and to keep the rest.
# Dec 2026, after the Kennedy tests: the keep part used to say "the people and their faces ... exactly as it is": with
# the 8-step LoRA it kept the shot man smiling under a pasted-on splash of blood. Now the poses and expressions the
# change describes may change, while everyone keeps their seat, face and hair (without that, the man in the jump seat
# in front of Kennedy vanished in 4 of 4 pictures; with it, 1 of 2). And it asks for the picture's own kind of
# realism, against comic effects.
# Dec 2026: "(only the poses and expressions ... change)" contradicted a face swap ("the bearded man in the middle gets
# the face of the man from image 2"): with it, 1 of 2 pictures redrew the whole scene with the portrait's face on an
# agent; without it, 2 of 2 kept the photo. So faces described above may change too.
SCENE_KEEP = ("Keep the rest of image 1 as it is: the same people in the same seats and places, each with their own face "
              "and hair (only the faces, poses and expressions described above change), the same vehicles, place and "
              "bystanders, the same framing, colours and grain. It stays the same kind of picture as image 1 (a "
              "photograph stays a real photograph), with no drawn or painted effects.")
SCENE_SAME = "Make image 1 into a sharp, high-resolution picture, exactly as it is."
SCENE_CROPS = ("top", "middle", "bottom")


# Words the image model draws as graphic effects (splashes, skulls, impact lines) in a scene edit (Dec 2026 tests).
_EFFECT_WORDS = re.compile(r"\b(?:gore|gory|splatter\w*|explo(?:de|des|ding|sion)|impact|action shot|motion blur|blurry|"
                           r"brain matter|high[- ]resolution|mist|haze|spurt\w*|tissue)\b", re.I)


def scene_direction(direction: str, others: int = 0) -> str:
    """The designer's direction for a scene, with the scene called image 1: before image 1 could be the scene it was
    uploaded as image 2, and directions still say "image 2 exactly except...". With no image 2 (others = 0) that is
    the scene."""
    if not others:
        direction = re.sub(r"\b(image|picture|pic)\s*2\b", r"\1 1", direction, flags=re.I)
    return direction


def scene_prompt(change: str, style: str = "") -> str:
    """An event drawn by changing image 1: the change, then keep the rest (no change: image 1 as it is)."""
    change = change.strip()
    if change and change[-1] not in ".!?":
        change += "."
    if change and not re.search(r"\bimage\s*1\b", change, re.I):
        change = "Change image 1: " + change        # Quick prompt: the direction as it is, said to be a change
    return compose(f"{change} {SCENE_KEEP}" if change else SCENE_SAME, style)


# Flags from a reference (Dec 2026): image 1 is a flag to start from (one of the game's, the leader's own, or an
# upload), drawn by Qwen-Image-Edit like a reference portrait; image 2 optionally an emblem or flag to borrow from.
# The prompt is the change, then keep the rest. Never the word "flag" (see the flag style and unflag).
FLAG_KEEP = ("Keep everything else in image 1 exactly the same: its colours, bands, layout, proportions and emblems, "
             "filling the whole picture.")
FLAG_SAME = "Redraw image 1 exactly as it is, sharp and clean, filling the whole picture."


def ref_flag_prompt(change: str, style: str) -> str:
    """A flag drawn by changing image 1: the change, then keep the rest (no change: image 1 as it is)."""
    change = unflag(change.strip())
    if not change or _NO_CHANGE.fullmatch(change):
        return compose(FLAG_SAME, style)
    if change[-1] not in ".!?":
        change += "."
    if not re.search(r"\bimage\s*1\b", change, re.I):
        change = "Change image 1: " + change        # Quick prompt: the direction as it is, said to be a change
    return compose(f"{change} {FLAG_KEEP}", style)


def fit_scene(data: bytes, width: int, height: int, crop: str = "middle") -> bytes:
    """Image 1 of an event cut to the drawing's shape and scaled to its size, so the model changes the picture as it
    is: a taller picture keeps its top, middle or bottom (crop), a wider one its middle. (ComfyUI's
    FluxKontextImageScale would cut it to 2.33:1 at most; the event is 3.1:1.)"""
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        w, h = im.size
        if w / h > width / height:
            nw = max(1, round(h * width / height))
            box = ((w - nw) // 2, 0, (w - nw) // 2 + nw, h)
        else:
            nh = max(1, round(w * height / width))
            y = {"top": 0, "bottom": h - nh}.get(crop, (h - nh) // 2)
            box = (0, y, w, y + nh)
        out = im.crop(box).resize((width, height), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def scene_size(width: int, height: int) -> tuple[int, int]:
    """The size an event's scene is changed at: about a megapixel, and exactly the size TextEncodeQwenImageEditPlus
    keeps when it scales image 1's reference copy (to a megapixel, in steps of 8), so the reference and the drawing
    line up pixel for pixel. Drawn at the event's own 1600x512, the reference was 1816x576 and everything was redrawn
    at a slightly different scale (Dec 2026). 1600x512 -> 1824x576; fit_scene cuts the result back to the event's
    shape and size."""
    def node(w, h):
        s = (1024 * 1024 / (w * h)) ** 0.5
        return round(w * s / 8) * 8, round(h * s / 8) * 8
    best = None
    for h in range(256, 2049, 16):
        w0 = round(h * width / height / 16) * 16
        for w in range(w0 - 64, w0 + 65, 16):
            if w >= 256 and node(w, h) == (w, h):
                err = abs(w / h - width / height)
                if best is None or err < best[0]:
                    best = (err, w, h)
    return (best[1], best[2]) if best else (width, height)


def quick_prompt(info: dict, subject: str) -> tuple[str, str]:
    """(prompt, caption) from the direction alone: no chat model."""
    s = (subject or info.get("subject") or info["name"]).strip()
    if info["kind"] == "flag":
        if not subject.strip():
            raise ImageError("Describe the flag in Direction first (how the picture is divided and in which colours, and "
                             "the emblem), or press Write prompt with AI.")
        s = unflag(s)
    if info["kind"] == "event":
        where = ", ".join(x for x in (info.get("country", ""), info.get("date", "")[:4]) if x)
        s = f"{s.rstrip('.')}. {where}." if where else s
    return compose(s, info["style"]), info["name"]


ERA = ("Blood and Soil is an alternate-history strategy game: the Axis won the Second World War, and play runs from "
       "1961 into the 1970s. The pictures must look like they belong to that world and decade.")
AI_SYSTEM = {
    "portrait": ERA + """

You write prompts for a photorealistic image model that draws the game's leader portraits. The image model does not know who anyone is, so describe the person so it can draw them.

Reply with exactly two lines and nothing else:
PROMPT: one paragraph of at most 70 words describing the person as they look in the early 1960s: sex, age, ethnicity and nationality, build, face shape and distinctive features, hair colour and style, facial hair, glasses, expression, and clothing (uniform with its colours and insignia, suit, robes...) that fits their role and regime. If they are a real historical person, describe what they really looked like at that age. Never write their name or any text. Don't describe the background, lighting or camera: that is added separately.
CAPTION: their name.""",
    "flag": ERA + """

You design flags for the game's countries and regimes, and write the prompt an image model uses to draw them.

Reply with exactly two lines and nothing else:
PROMPT: one paragraph of at most 80 words that describes the design against the picture itself, and NEVER uses the words flag, banner or standard (the image model then draws cloth on a pole). First say how the image is divided, e.g. "The image is divided into three horizontal bands of equal height: the top third is white, the middle third is blue, the bottom third is red." or "The left third of the image is a vertical green band; the rest is white above and red below." or "A white cross divides a red image into four parts." Then at most one or two simple emblems with their colours, size and position, e.g. "A golden double-headed eagle emblem sits in the centre." It must still read when shrunk to 350 by 233 pixels. Use colours and symbols that fit the regime's ideology and the country's history. No words or letters unless the designer asks for them.
CAPTION: a name for the flag, at most 6 words.""",
    "flag_ref": ERA + """

You write the change instruction for an image-editing model that makes a flag for one of the game's leaders by changing an existing one: image 1 (one of the game's flags, the one the leader flies now, or a picture the designer chose). If there is an image 2, it shows something to borrow (an emblem, a symbol, colours, another design), and the designer's direction says what. The image model sees the pictures and you don't. The program already tells it to keep the rest of image 1 as it is, so never describe what is already there: say only what changes.

Reply with exactly two lines and nothing else:
PROMPT: one or two sentences of at most 50 words, beginning "Change image 1:", saying what to add, remove, move or recolour (an emblem, a band, a canton, a border...), with colours, size and position, so it still reads when shrunk to 350 by 233 pixels. Call the pictures "image 1" and "image 2" and don't describe them. NEVER use the words flag, banner or standard (the image model then draws cloth on a pole): say "image 1" or "the design". Use colours and symbols that fit the regime's ideology and the country's history. No words or letters unless the designer asks for them. If the direction asks for no change, write only: Change nothing.
CAPTION: a name for the flag, at most 6 words.""",
    "portrait_ref": ERA + """

You write the change instruction for an image-editing model that makes one of the game's leader portraits from reference pictures. Image 1 shows the person (a photo, painting, drawing or statue). If there is an image 2, it shows something to borrow, and the designer's direction says what (an outfit, a hairstyle, medals...). The program already tells the image model to keep the person exactly as image 1 shows them: face, features, age, hair and expression. The image model sees image 1 and you don't, so never describe the person: not their face, features, age, hair, build or expression, not even what you remember of them. Anything you add about them makes the likeness worse (it once gave a scowling man a grin and took fifteen years off him). Never change the background, lighting, pose or framing either: the program sets those (a plain grey studio background, head and shoulders).

Reply with exactly two lines and nothing else:
PROMPT: one sentence of at most 40 words, beginning "Change only", saying what to change in image 1 and calling the pictures "image 1" and "image 2": {TASK} If there is nothing to change, write only: Change nothing.
CAPTION: their name.""",
    "event": ERA + """

You write prompts for an image model that draws the picture at the top of an event window, about three times as wide as it is tall. This picture is {LOOK}.

The image model follows the first words of the prompt best and drops what comes late or is vague: a prompt that opens with the camera, the place or the mood gets a static picture of people standing or walking. So:

Reply with exactly two lines and nothing else:
PROMPT: one paragraph of at most 85 words. Begin with the main action, as the very first words, in strong concrete verbs that show bodies and faces in motion: "Panicked civilians sprinting toward the camera, mouths open screaming, a woman dragging a child by the hand...", "A young man holds a huge red flag high above his head, the flag billowing across the sky...", "A masked priest plunges a dagger into a bound victim on a stone altar, blood spilling...". Everything the designer's direction asks for must be in that opening and big enough to see: a flag, a weapon, fire, blood, a crowd, a body. Then what is behind them, then the place with details of the era (vehicles, weapons, buildings, clothing), time of day and weather; the mood last, in a few words. People by role, uniform and age, never by name (the image model doesn't know them). Put in only the people, groups, uniforms and flags that the event text or the direction gives: don't add soldiers, paramilitaries, flags or symbols of your own. Avoid words the image model ties to modern films and games: never "stormtroopers" (it draws Star Wars armour); say what uniform they wear instead. Describe flags, emblems and symbols by their exact shapes and colours so the image model can draw them, e.g. "a black hooked cross tilted 45 degrees in a white circle on a red field", unless a reference picture shows it: then write only "the flag from image 2" (or image 3) and don't describe it. Spell out how things touch or pierce each other ("a knife driven through the back of the hand, pinning it to the table, the blade sticking out of the palm"). {ART}If the direction asks for words in the picture (labels in a cartoon, a slogan on a poster), give each in double quotes, one to three words; otherwise no text, captions or signs with writing.
CAPTION: a title for the picture, at most 6 words.""",
    "event_scene": ERA + """

You write the change instruction for an image-editing model that makes the picture at the top of an event window by changing a picture the designer chose: image 1, a photo, painting or film still of the scene. The image model sees image 1 and you don't. The program already tells it to keep the rest of image 1 as it is (the place, the vehicles, the bystanders, the framing), so never describe what is already there and never invent the rest of the scene: say only what changes.

Describe the changed moment as a camera would see it: plain physical facts about bodies, faces and things. For each person who changes, say how their pose, head, eyes, mouth and expression change (someone who has just been shot doesn't keep smiling: "his head knocked back and to the side, eyes shut, mouth slack, his smile gone, his body slumping toward the woman beside him"), and how the people next to them react ("the woman in the pink suit turns toward him, mouth open in a scream"). Show wounds and blood the way a real photograph shows them: on bodies and clothes, where it is, which way it runs and what it soaks ("dark red blood running from his hairline down the side of his face onto his white collar", "blood on his shoulder and the seat beside him"). Nothing hanging in the air: mist, haze, a cloud or a spray of blood becomes a pink fog over half the picture. No tissue, bits or matter: they come out as heaps of red mince on the car. The image model draws some words as comic-book effects, splashes or stickers pasted on top, so never write: gore, gory, splatter, explosion, exploding, burst, impact, action shot, motion blur, blurry, speed, high resolution, cinematic, dramatic, brain matter. Don't give colours or materials to things you can't see in image 1 (say "the seat", not "the tan leather seat").

The people stay who they are: the image model has to redraw a face that turns to a new angle or opens wide, and then it stops looking like the person. So keep each person where they are in image 1 and change their pose as little as the moment needs: a head that slumps or tips sideways, eyes shut, mouth slack, rather than a face thrown back to the sky or a wide-open scream (a scream is fine for someone who isn't the point of the picture).

Reply with exactly two lines and nothing else:
PROMPT: at most 80 words, beginning "Change image 1:", then what changes. Everything the designer's direction asks for must be there and big enough to see: what people do, wounds and blood, fire, smoke, a flag, a weapon. Point at people and things by where they are and what they wear in image 1 ("the man in the dark suit on the left of the back seat of the open car"), never by name (the image model doesn't know names). If someone gets the face of the person from image 2 (or 3), point at them that way and write "gets the face and hair of the man from image 2", with what that means for anything the direction names (a beard gone, shorter hair); then name each other person's own look in a few words and say they keep their own faces ("the agent on the left keeps his own face, sunglasses and moustache"). Otherwise the image model gives the portrait's face to the others too, or redraws the whole picture. If the direction calls the scene "image 2" but there are no other pictures, it means image 1. Call other pictures "image 2" or "image 3" only when the program lists them, and don't describe them. No text, captions or signs with writing unless the direction asks for words (then in double quotes, one to three words).
CAPTION: a title for the picture, at most 6 words.""",
}


def ref_ai_task(direction: str, refs: int) -> tuple[str, bool]:
    """What the chat AI may change in a reference portrait: only what the designer's direction asks. It used to change
    the clothes every time (image 2's outfit, or clothes for the role), even with an empty direction or one that said
    to keep them. Returns (the task for AI_SYSTEM's {TASK}, whether the direction keeps the clothes)."""
    d = read_direction(direction)
    task = ("exactly what the designer's direction asks to change (glasses, a medal, an older face, a different "
            "expression, other clothes...), and nothing else: add no change it doesn't ask for.")
    if d["keep_clothes"]:
        task += (" The direction says to keep their clothes: they stay exactly as they are in image 1, so don't mention "
                 "clothes, an outfit or a uniform at all"
                 + (f", apart from the {', '.join(sorted(d['clothes']))} it asks for." if d["clothes"] else "."))
    else:
        task += (" Change their clothes only if the direction asks for that, in so many words or by asking for a role, "
                 "rank or look that needs other clothes; then describe them (a uniform with its colours and insignia, a "
                 "suit, robes...) as they would be for their role and regime in the early 1960s, unless image 2 shows them.")
    if refs > 1:
        task += (" Use image 2 only for what the direction says it is for (an outfit, a hairstyle, medals...); if the "
                 "direction doesn't mention image 2, don't use it.")
    return task, d["keep_clothes"]


def ai_messages(app, info: dict, subject: str, refs: int = 0, about: list | None = None,
                scene: bool = False) -> list[dict]:
    kind = info["kind"]
    lines = []
    if kind in ("portrait", "flag"):
        if info.get("non_leader"):
            lines += [f"Character (not a leader): {info['name']} (asset {info['key']})", f"Country: {info['country']}"]
        else:
            u = info.get("unified") or {}
            lines += [f"Leader: {u.get('leader_name') or info['name']} (asset {u.get('leader') or info['key']})",
                      f"Country while they rule: {info['country']}", f"Ideology: {info['ideology'] or 'unknown'}"]
        if info.get("role"):
            lines.append(f"Role: {info['role']}")
        if info.get("description"):
            lines.append(f"Description: {info['description'][:1200]}")
        if info.get("how"):
            lines.append(f"How they come to power: {info['how'][:600]}")
        if kind == "flag":
            from prompts import design_notes
            try:
                notes = design_notes(app.ws.ix, info["iso"], 2500)
            except Exception:  # noqa: BLE001
                notes = ""
            u = info.get("unified")
            if u:
                lines.append(f"This flag is for the whole of {u['whole']} once {u['leader_name']} has unified it, as "
                             f"{u['name']} (not for the regime they lead before).")
            if info.get("current"):
                lines.append(f"The flag it uses now: {Path(info['current']).stem}" + ("" if info.get("need") else " (fine)")
                             + (" (the leader's own, as no flag is set for the unified country)"
                                if u and not (u["flag"] or u["default_flag"]) else ""))
            if info.get("notes"):
                lines.append(f"Notes: {info['notes'][:400]}")
            if notes:
                lines.append(f"From the country's design notes:\n{notes}")
    else:
        lines += [f"Event: {info['name']} ({info['key']}, {'super event' if info.get('super') else 'event'})",
                  f"Country: {info['country'] or 'none in particular (it concerns several countries or the world)'}",
                  f"Date: {('about ' + info['date']) if info['date'] else 'the 1960s'}"]
        if info.get("shown_to"):
            lines.append(f"Shown to the player of: {info['shown_to']} (the event is about {info['country'] or 'others'})")
        if info.get("text"):
            lines.append(f"Event text: {info['text'][:1500]}")
        if info.get("options"):
            lines.append("The player's answers: " + " | ".join(o for o in info["options"] if o))
        if info.get("suggestion"):
            lines.append(f"Suggested subject: {info['suggestion']}")
    if refs and kind in ("portrait", "flag"):
        if kind == "portrait":
            lines.append("Reference pictures: image 1 (the person)" + (" and image 2 (outfit, costume or style to borrow)"
                                                                       if refs > 1 else "; no image 2"))
        else:
            lines.append("Reference pictures: image 1 (the design to change)" + (
                " and image 2 (an emblem, symbol or design to borrow from)" if refs > 1 else "; no image 2"))
        # Picked from the game's art (Game portrait... / Game flag...): say what they are.
        for a in about or []:
            n, label = int(a.get("slot") or 0), str(a.get("label") or "").strip()[:80]
            if n not in (1, 2) or not label:
                continue
            if a.get("what") == "portrait":
                lines.append(f"Image {n} is the game's portrait of {label}"
                             + (" (another character: draw the person as image 1 shows them)." if n == 1 else "."))
            elif a.get("what") == "flag":
                lines.append(f"Image {n} is one of the game's flags ({label}).")
            elif a.get("what") == "current":
                lines.append(f"Image {n} is the one {info['name']} uses now.")
    elif refs and kind == "event":
        lines.append("Reference pictures the image model will see: " + ("image 2" if refs == 1 else "image 2 and image 3")
                     + ". The designer's direction says what they are (a flag, an emblem, a uniform, a person, a place); "
                       "where they belong in the picture, name them exactly so, e.g. 'carrying the flag from image 2', "
                       "and don't describe them again.")
        # Picked from the game's art (Game flag... / Game portrait...): say what they are.
        for a in about or []:
            n, label = int(a.get("slot") or 0), str(a.get("label") or "").strip()[:80]
            if n not in (2, 3) or not label:
                continue
            if a.get("what") == "portrait":
                lines.append(f"Image {n} is the game's portrait of {label}: where they appear, write 'the man from image {n}' "
                             f"(or 'the woman from image {n}'), never their name, and don't describe their face.")
            elif a.get("what") == "flag":
                lines.append(f"Image {n} is one of the game's flags ({label}).")
    if scene and kind == "event":
        lines.append("Image 1: the picture of the scene to change (the designer chose it; you can't see it).")
    lines.append(f"The designer's direction: {subject.strip() or 'none'}")
    system = AI_SYSTEM["portrait_ref" if refs and kind == "portrait" else "flag_ref" if refs and kind == "flag"
                       else "event_scene" if scene and kind == "event" else kind]
    if refs and kind == "portrait":
        task, keep_clothes = ref_ai_task(subject, refs)
        system = system.replace("{TASK}", task)
        if keep_clothes:
            lines.append("Their clothes: keep them exactly as they are in image 1 (the direction says so).")
    if kind == "event":
        look = info.get("look", "film")
        system = system.replace("{LOOK}", info.get("look_what", "a wide 1960s film still")).replace(
            "{ART}", "" if look in ("film", "photo") else
            "The picture IS the artwork and fills the whole frame: never describe it hanging on a wall, in a frame, in a "
            "gallery or under studio lighting. ")
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(lines)}]


# Events with a game portrait in (Dec 2026 Kaczynski tests): Qwen gives the portrait's face to every person the prompt
# doesn't tell apart from them. "FBI agents in dark suits" came out as five Kaczynskis, and he himself was left out. A
# line saying only he has that face changed nothing; him first and each other man described on his own fixed it. The
# chat model doesn't write that by itself, even told to in its instructions (Cydonia kept "two FBI agents in dark suits
# and fedoras", and lost the opening in 2 of 3 when the rule was in the system prompt), so a second, short pass rewrites
# its prompt that way. With the fill-in form below, 3 of 3 came out right; with rules alone, 1 of 3.
PEOPLE_PASS = """You edit prompts for an image model. One person in the picture comes from a portrait, image {N}. The image model gives that portrait's face to every other person it can't tell apart from them, so a group such as "agents in dark suits" or "Guardsmen in helmets" comes out as copies of the person from image {N}.

Rewrite the prompt in exactly this order:
1. "The man from image {N}" (or "The woman from image {N}") and what they do.
2. The other people up close, at most three, one by one, each in this form: "one <role>, a <age> <build> man with <hair colour or bald> and <a moustache, a beard, glasses, or clean-shaven>, in <their clothes from the prompt: uniform and its colour, helmet or hat, suit>, <what he does>". Always write "man" or "woman" in it (a "lean agent with glasses" was drawn as a woman), and always keep what they wear (without it, Guardsmen came out as modern policemen). Make up looks that fit the scene and differ from each other. No scars, wounds, bruises or marks on faces unless the prompt already has them: the image model draws them as a mutilated face. Every group in the prompt becomes its people, one by one, or goes far into the background.
3. Everyone else: "far behind them, ..." or seen from behind.
4. The place, the details of the era, the light and the mood, as in the prompt.
At most 110 words. Never a name.

Reply with the rewritten prompt only, one paragraph."""


def people_pass(client, desc: str, slot: int) -> str:
    """The chat model's event prompt rewritten so the person from image <slot> (a game portrait) comes first and every
    other person up close has a face of their own; the prompt as it was if the rewrite looks wrong."""
    text, _ = client.stream_chat([{"role": "system", "content": PEOPLE_PASS.replace("{N}", str(slot))},
                                  {"role": "user", "content": desc}], max_tokens=320, temperature=0.5)
    out = re.sub(r"\s*\n\s*", " ", re.sub(r"^\s*PRO\w{0,6}\s*:\s*", "", re.sub(r"[*_`]+", "", text).strip(), flags=re.I))
    out = out.strip().strip('"')
    if not re.search(rf"\bimage\s*{slot}\b", out, re.I) or not (len(desc) * 0.6 <= len(out) <= len(desc) * 3 + 200):
        return desc
    # A scar the pass made up (Dec 2026: "a thin scar across his cheek" came out at Speed Best as a face with no
    # features and a bloody gash). Only when the prompt it was given has none.
    if not _FACE_MARK.search(desc):
        out = _FACE_MARK_CLAUSE.sub("", out)
        out = re.sub(r"\bwith\s*,", "with", re.sub(r"\s+,", ",", re.sub(r"\s{2,}", " ", out)))
    return out


_FACE_MARK = re.compile(r"\b(?:scar\w*|wounds?|wounded|bruis\w*|burn marks?|pockmark\w*|birthmark\w*)\b", re.I)
# "and a thin scar across his left cheek", "with a scarred face", ", a jagged scar on his jaw" (up to the next comma)
_FACE_MARK_CLAUSE = re.compile(
    r"(?:,?\s+(?:and|with)\s+|,\s*)(?:an?\s+)?(?:[\w-]+\s+){0,2}(?:scar(?:red|s)?|bruis\w*|birthmark|pockmark\w*)\b[^,.;]*",
    re.I)


_OTHER_PEOPLE = re.compile(r"\b(?:agents?|soldiers?|men|people|crowds?|police(?:m[ae]n)?|officers?|guards(?:men)?|troops"
                           r"|others|everyone|mob|marshals?|cops?|fbi|guardsmen|militia\w*|rebels|workers|civilians)\b",
                           re.I)


# CAPTION: and its misspellings (CAPTITION, CAPTON, CAPTIONS), not "Captain". Dec 2026: Cydonia wrote "CAPTITION: The
# Capture of the Leader", which stayed in the prompt, and Qwen painted the words across the bottom of the picture.
_CAPTION = r"CAP[A-Z]{0,4}TI?ONS?\s*:"


def parse_ai_reply(text: str) -> tuple[str, str]:
    t = re.sub(r"[*_`]+", "", text).strip()
    caption = re.search(rf"^\s*{_CAPTION}\s*(.+)$", t, re.M | re.I)
    b = re.sub(rf"^\s*{_CAPTION}.*$", "", t, flags=re.M | re.I).strip()
    if not caption:
        # On the same line as the prompt: the caption is always last.
        caption = re.search(rf"\s{_CAPTION}\s*(.+)$", b, re.I | re.S)
        if caption:
            b = b[:caption.start()].strip()
    b = re.sub(r"^\s*PRO\w{0,6}\s*:\s*", "", b, flags=re.I)      # PROMPT: (local models sometimes misspell it)
    b = re.sub(r"\s*\n\s*", " ", b).strip().strip('"')
    return b, (caption.group(1).strip().strip('"') if caption else "")


def build_prompt(app, body: dict) -> dict:
    kind = body.get("kind")
    if kind not in DEFAULTS["kinds"]:
        raise ValueError(f"unknown kind {kind}")
    info = target_info(app, kind, body.get("target", ""))
    subject = str(body.get("subject") or "")
    refs = int(body.get("refs") or 0) if kind in ("portrait", "event", "flag") else 0
    two_pass = bool(image_config(app.cfg).get("ref_two_pass", True))
    notes = []
    # An event changed from a picture of the scene (image 1) instead of painted from scratch: see scene_prompt.
    scene = kind == "event" and bool(body.get("scene"))
    if scene:
        subject = scene_direction(subject, refs)
    if kind == "event":
        looks = image_config(app.cfg)["event_looks"]
        chosen = str(body.get("look") or "auto")
        look = event_look(subject, chosen)
        if scene and chosen == "auto" and look == "film":
            # Auto keeps image 1's own look (a colour photo stays one); a look picked or named still applies.
            info.update({"look": "keep", "look_what": "image 1 as it is", "style": ""})
            notes.append("Look: image 1's own (pick one under Look to change it)")
        else:
            if look not in looks:
                raise ValueError(f"unknown look {look}")
            info.update({"look": look, "look_what": looks[look]["what"], "style": looks[look]["style"]})
            notes.append(f"Look: {looks[look]['label']}" + (" (from your direction)" if chosen == "auto"
                                                             and look != "film" else ""))
    if refs and kind == "portrait":
        d = read_direction(subject)
        # Nothing asked to change ("Don't change his clothes", "Same as image 1"; for the chat AI also an empty
        # direction): a sharp photograph of image 1 as it is, one pass, no chat AI. The chat AI used to swap the
        # outfit here (image 2's, or clothes for the role).
        if (d["keep"] and d["keep_clothes"] and not d["change"]) or (body.get("ai") and not d["change"]):
            notes.append(("Your direction only says what to keep" if d["keep"] else "Direction is empty")
                         + ", so nothing changes: the prompt is a sharp photograph of image 1 as it is. To change something,"
                           " say it in Direction, e.g. \"clothes that fit his role\", \"the uniform from image 2\" or "
                           "\"give him round glasses\"." + (" The prompt doesn't use image 2." if refs > 1 else ""))
            return {"positive": ref_portrait_prompt(info["ref_style"]), "caption": info["name"], "notes": notes,
                    "info": info, "look": ""}
    if refs and kind == "flag" and not subject.strip():
        # Nothing asked: image 1 as it is (the chat AI would invent a change).
        notes.append("Direction is empty, so nothing changes: the prompt redraws image 1 as it is. Say what to change, "
                     "e.g. \"put a golden eagle in the centre\" or \"put the emblem from image 2 in the top left corner\".")
        return {"positive": ref_flag_prompt("", info["ref_style"]), "caption": info["name"], "notes": notes,
                "info": info, "look": ""}
    if body.get("ai"):
        from llm_client import KoboldClient
        client = KoboldClient(app.cfg["kobold_url"], retry_seconds=20, log=lambda m: None)
        st = client.status()
        if not st["up"]:
            raise ImageError("KoboldCpp (the chat AI) isn't running, so the AI can't write the prompt. Use Quick prompt, "
                             "or press Load chat model (bottom of this tab) and try again when it's up.")
        about = body.get("refs_about") if isinstance(body.get("refs_about"), list) else []
        text, _ = client.stream_chat(ai_messages(app, info, subject, refs, about, scene), max_tokens=320,
                                     temperature=float(body.get("temperature") or 0.6))
        desc, caption = parse_ai_reply(text)
        if not desc:
            raise ImageError("The chat AI gave no prompt; try again or use Quick prompt.")
        if kind == "flag":
            desc = unflag(desc)
        if refs and kind == "portrait":
            desc, left_out = scrub_change(desc, subject)
            if left_out:
                notes.append("Left out of the AI's instruction (image 1 decides the face, age, hair and expression, and "
                             "the clothes when your direction keeps them, unless your direction asks to change them): "
                             + "; ".join(f'"{x}"' for x in left_out))
        if refs and kind == "event":
            people = {int(a.get("slot") or 0) for a in about if a.get("what") == "portrait"}
            if not scene and people & {2, 3}:
                before = desc
                desc = people_pass(client, desc, min(people & {2, 3}))
                if desc != before:
                    notes.append("Rewrote the prompt so the person from the game portrait comes first and everyone near "
                                 "them has a face of their own (the image model gives a portrait's face to everyone it "
                                 "can't tell apart).")
            # The chat model can't see the pictures; if it didn't name them, tell the image model to copy them.
            named = [n for n in (2, 3)[:refs] if re.search(rf"\bimage\s*{n}\b", desc, re.I)]
            if len(named) < refs:
                desc = desc.rstrip() + " " + " ".join(
                    f"The person from image {n} is in the picture, with the same face." if n in people
                    else f"Image {n} appears in the picture exactly as it is in image {n}."
                    for n in (2, 3)[:refs] if n not in named)
        if refs and kind == "portrait":
            positive = ref_portrait_prompt(info["ref_style"], desc, subject, two_pass)
        elif refs and kind == "flag":
            positive = ref_flag_prompt(desc, info["ref_style"])
        elif scene:
            positive = scene_prompt(desc, info["style"])
        else:
            positive = compose(desc, info["style"])
        notes.append(f"Written by {st['model'].replace('koboldcpp/', '')}.")
    elif refs and kind == "portrait":
        # The keep-the-person instruction, your direction as the change (image 2 alone: wear its outfit), the style.
        positive = ref_portrait_prompt(info["ref_style"], subject.strip() or (REF_CHANGE_2 if refs > 1 else ""),
                                       subject, two_pass)
        caption = info["name"]
    elif refs and kind == "flag":
        # Your direction as the change to image 1, then keep the rest.
        positive, caption = ref_flag_prompt(subject, info["ref_style"]), info["name"]
    elif scene:
        # Your direction as the change to image 1, then keep the rest (empty: image 1 as it is).
        positive, caption = scene_prompt(subject, info["style"]), info["name"]
        effects = sorted({w.lower() for w in _EFFECT_WORDS.findall(subject)})
        if effects:
            notes.append("Quick prompt uses your words as they are; the image model tends to draw "
                         + ", ".join(f'"{w}"' for w in effects) + " as comic-book effects pasted on top (mist or haze: a "
                         "pink fog over the picture). Say what a camera would see instead (\"his head knocked back, eyes "
                         "shut, blood running down the side of his face onto his collar and the seat\"), or press Write "
                         "prompt with AI, which does that.")
    else:
        positive, caption = quick_prompt(info, subject)
        if kind == "portrait":
            notes.append("The image model doesn't know who people are by name: describe their looks, upload a picture "
                         "of them as image 1, or use Write prompt with AI.")
    if kind == "event" and refs and not body.get("ai"):
        # Your own words with a game portrait in: the image model gives its face to everyone it can't tell apart.
        about = body.get("refs_about") if isinstance(body.get("refs_about"), list) else []
        ports = sorted({int(a.get("slot") or 0) for a in about if a.get("what") == "portrait"} & {2, 3})
        if ports and _OTHER_PEOPLE.search(subject):
            n = ports[0]
            notes.append(f"With a game portrait as image {n}, the image model gives its face to every person you don't "
                         f"tell apart from them. Start with the man from image {n} and give each of the others a look of "
                         "their own (age, hair, a moustache, glasses, a helmet: \"a grey-haired agent with a thick "
                         "moustache\"), or press Write prompt with AI, which does that.")
    return {"positive": positive, "caption": caption or info["name"], "notes": notes, "info": info,
            "look": info.get("look", "")}


# ---- ComfyUI ----------------------------------------------------------------------------------------------
class Comfy:
    def __init__(self, url: str):
        self.base = url.rstrip("/")
        u = urllib.parse.urlparse(self.base)
        self.host, self.port = u.hostname or "127.0.0.1", u.port or 80

    def _open(self, path: str, data: bytes | None = None, headers: dict | None = None, timeout: float = 10):
        req = urllib.request.Request(self.base + path, data=data, headers=headers or {})
        return urllib.request.urlopen(req, timeout=timeout)

    def get(self, path: str, timeout: float = 10):
        with self._open(path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def post(self, path: str, body: dict, timeout: float = 30):
        try:
            with self._open(path, json.dumps(body).encode("utf-8"), {"Content-Type": "application/json"}, timeout) as r:
                raw = r.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            try:
                j = json.loads(detail)
            except json.JSONDecodeError:
                raise ImageError(f"ComfyUI returned HTTP {e.code}: {detail[:400]}") from e
            raise ImageError(_comfy_error_text(j)) from e

    def status(self) -> dict:
        from llm_client import nothing_listening
        if nothing_listening(self.base):
            return {"up": False, "stuck": False, "error": f"ComfyUI isn't running ({self.base})"}
        try:
            st = self.get("/system_stats", timeout=3)
            dev = (st.get("devices") or [{}])[0]
            return {"up": True, "version": st.get("system", {}).get("comfyui_version", ""),
                    "vram_free": dev.get("vram_free", 0), "vram_total": dev.get("vram_total", 0), "error": ""}
        except Exception as e:  # noqa: BLE001
            # Its port open but no answer: running, but stuck or busy (a click into its window used to freeze it in
            # "Select" mode; run_comfyui.py now switches that off). Don't offer to start a second one.
            import socket
            try:
                with socket.create_connection((self.host, self.port), timeout=1):
                    stuck = True
            except OSError:
                stuck = False
            return {"up": False, "stuck": stuck, "error": str(e)}

    def options(self, node: str, field: str) -> list[str]:
        """The choices of a node's dropdown (model files), in either of ComfyUI's formats."""
        try:
            spec = self.get(f"/object_info/{node}", timeout=10)[node]["input"]["required"][field]
        except Exception:  # noqa: BLE001
            return []
        if spec and isinstance(spec[0], list):
            return list(spec[0])
        if spec and spec[0] == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
            return list(spec[1].get("options") or [])
        return []

    def upload(self, data: bytes, name: str) -> str:
        """Puts a picture in ComfyUI's input folder (subfolder bns-writer); returns the name LoadImage takes."""
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in (("overwrite", "true"), ("type", "input"), ("subfolder", "bns-writer")):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
                     f"Content-Type: image/png\r\n\r\n".encode() + data + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        with self._open("/upload/image", b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={boundary}"},
                        timeout=60) as r:
            j = json.loads(r.read().decode("utf-8"))
        return f"{j['subfolder']}/{j['name']}" if j.get("subfolder") else j["name"]

    def queue(self, graph: dict, client_id: str) -> str:
        j = self.post("/prompt", {"prompt": graph, "client_id": client_id})
        if j.get("node_errors"):
            raise ImageError(_comfy_error_text(j))
        return j["prompt_id"]

    def history(self, pid: str) -> dict | None:
        return self.get(f"/history/{pid}").get(pid)

    def queue_position(self, pid: str) -> tuple[bool, int]:
        q = self.get("/queue")
        running = any(item[1] == pid for item in q.get("queue_running", []))
        pending = sorted(q.get("queue_pending", []), key=lambda it: it[0])
        ahead = next((i for i, it in enumerate(pending) if it[1] == pid), 0)
        return running, ahead + len(q.get("queue_running", [])) if not running else 0

    def view(self, img: dict) -> bytes:
        qs = urllib.parse.urlencode({"filename": img["filename"], "subfolder": img.get("subfolder", ""),
                                     "type": img.get("type", "output")})
        with self._open(f"/view?{qs}", timeout=60) as r:
            return r.read()

    def cancel(self, pid: str) -> None:
        try:
            self.post(f"/api/jobs/{pid}/cancel", {})
        except Exception:  # noqa: BLE001
            try:
                self.post("/interrupt", {"prompt_id": pid})
            except Exception:  # noqa: BLE001
                pass

    def free(self) -> None:
        try:
            self.post("/free", {"unload_models": True, "free_memory": True})
        except Exception:  # noqa: BLE001
            pass


def _comfy_error_text(j: dict) -> str:
    err = j.get("error")
    msg = err.get("message", "") if isinstance(err, dict) else str(err or "")
    details = []
    for node in (j.get("node_errors") or {}).values():
        for e in node.get("errors", []):
            details.append(f"{node.get('class_type', '?')}: {e.get('message', '')} {e.get('details', '')}".strip())
    text = "ComfyUI refused the job: " + (msg or "error")
    if details:
        text += " (" + "; ".join(details)[:600] + ")"
    if "not in list" in text or "value_not_in_list" in text:
        text += ". A model file is missing from ComfyUI's model folders."
    return text


class ComfyEvents(threading.Thread):
    """Reads ComfyUI's websocket for one client: step progress and live previews. Best effort: if it can't
    connect, the job still finishes by polling the history."""

    def __init__(self, comfy: Comfy, client_id: str, on_progress, on_preview):
        super().__init__(daemon=True)
        self.comfy, self.client_id = comfy, client_id
        self.on_progress, self.on_preview = on_progress, on_preview
        self.stop = threading.Event()
        self.sock: socket.socket | None = None

    def run(self):
        try:
            self._run()
        except Exception:  # noqa: BLE001 - progress is optional
            pass
        finally:
            try:
                if self.sock:
                    self.sock.close()
            except OSError:
                pass

    def _run(self):
        s = socket.create_connection((self.comfy.host, self.comfy.port), timeout=10)
        self.sock = s
        key = base64.b64encode(os.urandom(16)).decode()
        s.sendall((f"GET /ws?clientId={self.client_id} HTTP/1.1\r\nHost: {self.comfy.host}:{self.comfy.port}\r\n"
                   f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                   f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = s.recv(4096)
            if not chunk:
                return
            buf += chunk
        head, _, rest = bytes(buf).partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            return
        buf = bytearray(rest)
        s.settimeout(1.0)

        def need(n: int) -> bool:
            while len(buf) < n:
                if self.stop.is_set():
                    return False
                try:
                    chunk = s.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    return False
                buf.extend(chunk)
            return True

        message, msg_op = bytearray(), 0
        while not self.stop.is_set():
            if not need(2):
                return
            b0, b1 = buf[0], buf[1]
            fin, op, ln, off = b0 & 0x80, b0 & 0x0F, b1 & 0x7F, 2
            if ln == 126:
                if not need(4):
                    return
                ln, off = struct.unpack(">H", bytes(buf[2:4]))[0], 4
            elif ln == 127:
                if not need(10):
                    return
                ln, off = struct.unpack(">Q", bytes(buf[2:10]))[0], 10
            if b1 & 0x80:
                off += 4
            if not need(off + ln):
                return
            payload = bytes(buf[off:off + ln])
            del buf[:off + ln]
            if op == 8:
                return
            if op == 9:   # ping -> pong (client frames are masked)
                mask = os.urandom(4)
                s.sendall(bytes([0x8A, 0x80 | len(payload)]) + mask + bytes(p ^ mask[i % 4] for i, p in enumerate(payload)))
                continue
            if op in (1, 2):
                message, msg_op = bytearray(payload), op
            elif op == 0:
                message.extend(payload)
            else:
                continue
            if fin:
                self._handle(msg_op, bytes(message))

    def _handle(self, op: int, data: bytes):
        if op == 1:
            try:
                j = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return
            if j.get("type") == "progress":
                d = j.get("data") or {}
                self.on_progress(d.get("prompt_id"), int(d.get("value", 0)), int(d.get("max", 0)), d.get("node"))
        elif op == 2 and len(data) > 8:
            event = struct.unpack(">I", data[:4])[0]
            if event == 1:            # PREVIEW_IMAGE: type, image
                self.on_preview(data[8:])
            elif event == 4:          # PREVIEW_IMAGE_WITH_METADATA: meta length, meta json, image
                n = struct.unpack(">I", data[4:8])[0]
                self.on_preview(data[8 + n:])


def zimage_graph(m: dict, positive: str, width: int, height: int, batch: int, seed: int, cutout: bool) -> dict:
    """Z-Image Turbo as in the "Portrait - New Person" workflow; with cutout, a second output with the background
    removed by BiRefNet."""
    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": m["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": m["clip"], "type": m.get("clip_type", "lumina2"),
                                                      "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": m["vae"]}},
        "5": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": float(m.get("shift", 3))}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": positive, "clip": ["2", 0]}},
        "7": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["6", 0]}},
        "8": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": batch}},
        "9": {"class_type": "KSampler", "inputs": {
            "model": ["5", 0], "seed": seed, "steps": int(m.get("steps", 8)), "cfg": float(m.get("cfg", 1)),
            "sampler_name": m.get("sampler", "res_multistep"), "scheduler": m.get("scheduler", "simple"),
            "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["8", 0], "denoise": 1.0}},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}},
        "11": {"class_type": "PreviewImage", "inputs": {"images": ["10", 0]}},
    }
    if cutout:
        g["40"] = {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": m.get("bg_model", "birefnet.safetensors")}}
        g["41"] = {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["40", 0], "image": ["10", 0]}}
        g["42"] = {"class_type": "SoftCutOut", "inputs": {"image": ["10", 0], "mask": ["41", 0]}}
        g["13"] = {"class_type": "PreviewImage", "inputs": {"images": ["42", 0]}}
    return g


def qwen_edit_graph(m: dict, positive: str, width: int, height: int, batch: int, seed: int, image1: str,
                    image2: str | None, cutout: bool, image3: str | None = None, scale1: bool = True,
                    negative: str = "") -> dict:
    """The "Portrait - From Reference" workflow: Qwen-Image-Edit 2511 + the 8-step Lightning LoRA, image 1 (the
    person) and optionally image 2 (an outfit, costume or style) shown to the model with the instruction.
    scale1=False: image 1 is already the drawing's shape and size (an event's scene, see scene_size) and skips
    FluxKontextImageScale, which would cut it to 2.33:1. lora_strength 0 in m: the full model, no LoRA (with cfg
    above 1 and the negative prompt)."""
    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": m["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": m["clip"], "type": m.get("clip_type", "qwen_image"),
                                                      "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": m["vae"]}},
        "4": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": m["lora"],
                                                               "strength_model": float(m.get("lora_strength", 1))}},
        "5": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["4", 0], "shift": float(m.get("shift", 3.1))}},
        "6": {"class_type": "CFGNorm", "inputs": {"model": ["5", 0], "strength": 1.0}},
        "8": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": batch}},
        "20": {"class_type": "LoadImage", "inputs": {"image": image1}},
        "21": {"class_type": "FluxKontextImageScale", "inputs": {"image": ["20", 0]}},
        "30": {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {"clip": ["2", 0], "vae": ["3", 0],
                                                                        "image1": ["21", 0], "prompt": positive}},
        "31": {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {"clip": ["2", 0], "vae": ["3", 0],
                                                                        "image1": ["21", 0], "prompt": ""}},
        "32": {"class_type": "FluxKontextMultiReferenceLatentMethod",
               "inputs": {"conditioning": ["30", 0], "reference_latents_method": "index_timestep_zero"}},
        "33": {"class_type": "FluxKontextMultiReferenceLatentMethod",
               "inputs": {"conditioning": ["31", 0], "reference_latents_method": "index_timestep_zero"}},
        "9": {"class_type": "KSampler", "inputs": {
            "model": ["6", 0], "seed": seed, "steps": int(m.get("steps", 8)), "cfg": float(m.get("cfg", 1)),
            "sampler_name": m.get("sampler", "euler"), "scheduler": m.get("scheduler", "simple"),
            "positive": ["32", 0], "negative": ["33", 0], "latent_image": ["8", 0], "denoise": 1.0}},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}},
        "11": {"class_type": "PreviewImage", "inputs": {"images": ["10", 0]}},
    }
    if not scale1:
        del g["21"]
        g["30"]["inputs"]["image1"] = g["31"]["inputs"]["image1"] = ["20", 0]
    if not float(m.get("lora_strength", 1)):
        del g["4"]
        g["5"]["inputs"]["model"] = ["1", 0]
    if negative:
        g["31"]["inputs"]["prompt"] = negative
    if image2:
        g["22"] = {"class_type": "LoadImage", "inputs": {"image": image2}}
        g["23"] = {"class_type": "FluxKontextImageScale", "inputs": {"image": ["22", 0]}}
        g["30"]["inputs"]["image2"] = ["23", 0]
    if image3:
        g["24"] = {"class_type": "LoadImage", "inputs": {"image": image3}}
        g["25"] = {"class_type": "FluxKontextImageScale", "inputs": {"image": ["24", 0]}}
        g["30"]["inputs"]["image3"] = ["25", 0]
    if cutout:
        g["40"] = {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": m.get("bg_model", "birefnet.safetensors")}}
        g["41"] = {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["40", 0], "image": ["10", 0]}}
        g["42"] = {"class_type": "SoftCutOut", "inputs": {"image": ["10", 0], "mask": ["41", 0]}}
        g["13"] = {"class_type": "PreviewImage", "inputs": {"images": ["42", 0]}}
    return g


def qwen_two_pass_graph(m: dict, restore: str, positive: str, width: int, height: int, batch: int, seed: int,
                        image1: str, image2: str | None, cutout: bool) -> dict:
    """Two passes in one ComfyUI job: pass 1 redraws image 1 as a sharp photo of the same person (the restore
    instruction, one per picture asked for); pass 2 makes the change on each, that photo being its image 1 (image 2
    stays the outfit). Pass 1's sampler is node 9, pass 2's are p2_<i>_ks; the pictures end up in node 10 as usual."""
    g = qwen_edit_graph(m, restore, width, height, batch, seed, image1, None, False)
    del g["11"]
    g["50"] = g.pop("10")
    if image2:
        g["22"] = {"class_type": "LoadImage", "inputs": {"image": image2}}
        g["23"] = {"class_type": "FluxKontextImageScale", "inputs": {"image": ["22", 0]}}
    g["58"] = {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}}
    outs = []
    for i in range(batch):
        p = f"p2_{i}_"
        g[p + "pick"] = {"class_type": "ImageFromBatch", "inputs": {"image": ["50", 0], "batch_index": i, "length": 1}}
        g[p + "scale"] = {"class_type": "FluxKontextImageScale", "inputs": {"image": [p + "pick", 0]}}
        for name, text in (("pos", positive), ("neg", "")):
            enc = {"clip": ["2", 0], "vae": ["3", 0], "image1": [p + "scale", 0], "prompt": text}
            if image2 and name == "pos":
                enc["image2"] = ["23", 0]
            g[p + name] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": enc}
            g[p + name + "_ref"] = {"class_type": "FluxKontextMultiReferenceLatentMethod",
                                    "inputs": {"conditioning": [p + name, 0], "reference_latents_method": "index_timestep_zero"}}
        g[p + "ks"] = {"class_type": "KSampler", "inputs": {
            "model": ["6", 0], "seed": seed + 1 + i, "steps": int(m.get("steps", 8)), "cfg": float(m.get("cfg", 1)),
            "sampler_name": m.get("sampler", "euler"), "scheduler": m.get("scheduler", "simple"),
            "positive": [p + "pos_ref", 0], "negative": [p + "neg_ref", 0], "latent_image": ["58", 0], "denoise": 1.0}}
        g[p + "dec"] = {"class_type": "VAEDecode", "inputs": {"samples": [p + "ks", 0], "vae": ["3", 0]}}
        outs.append(p + "dec")
    last = outs[0]
    for j, o in enumerate(outs[1:], 1):
        g[f"p2_join{j}"] = {"class_type": "ImageBatch", "inputs": {"image1": [last, 0], "image2": [o, 0]}}
        last = f"p2_join{j}"
    g["10"] = g.pop(last)           # nothing else points at the last node
    g["11"] = {"class_type": "PreviewImage", "inputs": {"images": ["10", 0]}}
    if cutout:
        g["40"] = {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": m.get("bg_model", "birefnet.safetensors")}}
        g["41"] = {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["40", 0], "image": ["10", 0]}}
        g["42"] = {"class_type": "SoftCutOut", "inputs": {"image": ["10", 0], "mask": ["41", 0]}}
        g["13"] = {"class_type": "PreviewImage", "inputs": {"images": ["42", 0]}}
    return g


def engine_prompt(text: str, family: str, order: list[int]) -> str:
    """The prompt's "image N" (the page's numbering: 1 = the scene, 2 and 3 = references) renamed for one of the
    event_engines, which gets only the pictures there are, in this order of slots, and names them its own way."""
    idx = {slot: i for i, slot in enumerate(order)}

    def name(i: int) -> str:
        return f"<ref_image_{i}>" if family == "flux3" else f"image {i + 1}"

    return re.sub(r"\bimage\s*([1-3])\b", lambda mt: name(idx[int(mt.group(1))]) if int(mt.group(1)) in idx
                  else mt.group(0), text, flags=re.I)


def klein_graph(m: dict, positive: str, width: int, height: int, batch: int, seed: int, images: list[str]) -> dict:
    """FLUX.3 klein as BFL's flux3_klein_int8_mi2i workflow: the pictures go through ReferenceMultiLatent (each scaled
    to a megapixel, <ref_image_0> in the prompt), the model's shift is log(alpha), and it draws on an empty latent of
    this size at cfg 1 (the negative is the positive zeroed out)."""
    shift = math.log(float(m.get("alpha", 16.0)))
    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": m["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": m["clip"], "type": m["clip_type"], "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": m["vae"]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": positive}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "7": {"class_type": "ModelSamplingFlux", "inputs": {"model": ["1", 0], "max_shift": shift, "base_shift": shift,
                                                            "width": width, "height": height}},
        "8": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": width, "height": height, "batch_size": batch}},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}},
        "11": {"class_type": "PreviewImage", "inputs": {"images": ["10", 0]}},
    }
    pos, neg = ["4", 0], ["5", 0]
    for i, name in enumerate(images):
        g[f"r{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
    if images:
        g["6"] = {"class_type": "ReferenceMultiLatent", "inputs": {
            "positive": pos, "negative": neg, "vae": ["3", 0], "resolution": "resize", "resolution.megapixels": 1.0,
            **{f"images.image{i}": [f"r{i}", 0] for i in range(len(images))}}}
        pos, neg = ["6", 0], ["6", 1]
    g["9"] = {"class_type": "KSampler", "inputs": {
        "model": ["7", 0], "seed": seed, "steps": int(m["steps"]), "cfg": float(m["cfg"]), "sampler_name": m["sampler"],
        "scheduler": m["scheduler"], "positive": pos, "negative": neg, "latent_image": ["8", 0], "denoise": 1.0}}
    return g


def start_comfy(icfg: dict) -> str:
    """Starts ComfyUI like 'Start ComfyUI.bat' does, minimized, without opening a browser."""
    d = Path(icfg["comfy_dir"])
    py = d / "python_embeded" / "python.exe"
    main = d / "ComfyUI" / "main.py"
    if not py.exists() or not main.exists():
        raise ImageError(f"ComfyUI was not found in {d}")
    u = urllib.parse.urlparse(icfg["comfy_url"])
    # run_comfyui.py switches the window's QuickEdit off first: a click into the window froze ComfyUI (Dec 2026)
    launcher = d / "run_comfyui.py"
    lead = [str(py), "-s", str(launcher)] if launcher.exists() else [str(py), "-s"]
    args = ["cmd", "/c", "start", "ComfyUI (close to stop)", "/min", *lead, str(main),
            "--listen", u.hostname or "127.0.0.1", "--port", str(u.port or 8188), "--enable-manager",
            "--preview-method", "auto", "--output-directory", icfg["comfy_output"]]
    subprocess.Popen(args, cwd=str(d), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return "ComfyUI is starting in a minimized window (\"ComfyUI (close to stop)\"); it takes about 20 seconds."


# ---- the game-size versions ---------------------------------------------------------------------------
def to_game(png: bytes, size: tuple[int, int] | list, sharpen: bool = True) -> bytes:
    """Crops (centred) to the game's proportions and shrinks to its size with a light sharpening, like the portrait
    workflow's ImageScale + ImageSharpen. Keeps transparency."""
    from PIL import Image, ImageFilter
    tw, th = int(size[0]), int(size[1])
    with Image.open(io.BytesIO(png)) as src:
        src.load()
        im = src.convert("RGBA" if src.mode in ("RGBA", "LA", "PA") or "transparency" in src.info else "RGB")
    sw, sh = im.size
    want = tw / th
    if abs(sw / sh - want) > 0.004:
        if sw / sh > want:
            nw = round(sh * want)
            im = im.crop(((sw - nw) // 2, 0, (sw - nw) // 2 + nw, sh))
        else:
            nh = round(sw / want)
            im = im.crop((0, (sh - nh) // 2, sw, (sh - nh) // 2 + nh))
    im = im.resize((tw, th), Image.LANCZOS)
    if sharpen:
        if im.mode == "RGBA":
            rgb, a = im.convert("RGB"), im.getchannel("A")
            rgb = rgb.filter(ImageFilter.UnsharpMask(radius=1, percent=45, threshold=2))
            im = Image.merge("RGBA", (*rgb.split(), a))
        else:
            im = im.filter(ImageFilter.UnsharpMask(radius=1, percent=45, threshold=2))
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    return out.getvalue()


def _flatten(png: bytes, colour=(128, 128, 128)) -> bytes:
    """A transparent picture on a plain background (the studio grey of the portrait style)."""
    from PIL import Image
    with Image.open(io.BytesIO(png)) as im:
        im.load()
        if im.mode not in ("RGBA", "LA", "PA") and "transparency" not in im.info:
            return png
        rgba = im.convert("RGBA")
    bg = Image.new("RGB", rgba.size, colour)
    bg.paste(rgba, mask=rgba.getchannel("A"))
    out = io.BytesIO()
    bg.save(out, "PNG")
    return out.getvalue()


# The game keeps portraits at 156x210. As a reference picture (Game portrait... / Their portrait) that copy is blown
# up about five times to the model's megapixel, and in events the face came out with cracked, leathery skin (Dec 2026
# Kaczynski tests). 413 of the 415 game portraits with a gallery folder have the same pixels as a picture's
# .game_bg.png or .game.png there, so the drawing it was made from (832x1120 or 592x800) is sent instead.
PORTRAIT_ART = ("CountryLeaders", "CountryCharacters")
_FULL_SIZE: dict = {}


def _grey_pixels(data: bytes):
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        rgba = im.convert("RGBA")
    bg = Image.new("RGBA", rgba.size, (128, 128, 128, 255))
    bg.alpha_composite(rgba)
    return bg.convert("RGB")


def full_size_portrait(portraits_dir: Path, art_file: Path) -> Path | None:
    """The gallery drawing a game portrait (Art/CountryLeaders/X.png or Art/CountryCharacters/X.png) was made from:
    under Portraits/<country>/X/, the picture whose game-size version has the same pixels. None if there is none."""
    from PIL import ImageChops, ImageStat
    try:
        key = (str(art_file), art_file.stat().st_mtime_ns)
    except OSError:
        return None
    if key in _FULL_SIZE:
        f = _FULL_SIZE[key]
        if f is None or f.exists():
            return f
    found = None
    try:
        game = _grey_pixels(art_file.read_bytes())
        for folder in sorted(portraits_dir.glob(f"*/{art_file.stem}")):
            for small in sorted(folder.glob("*.png")):
                if not small.name.endswith((".game_bg.png", ".game.png")):
                    continue
                full = small.with_name(small.name.split(".game")[0] + ".png")
                if not full.exists():
                    continue
                g = _grey_pixels(small.read_bytes())
                if g.size == game.size and ImageStat.Stat(ImageChops.difference(g, game).convert("L")).mean[0] < 0.5:
                    found = full
                    break
            if found:
                break
    except Exception:  # noqa: BLE001
        found = None
    _FULL_SIZE[key] = found
    return found


def _recompress(png: bytes) -> bytes:
    """ComfyUI's previews are barely compressed; re-save smaller, keeping their embedded text."""
    try:
        from PIL import Image, PngImagePlugin
        with Image.open(io.BytesIO(png)) as im:
            info = PngImagePlugin.PngInfo()
            for k, v in (im.info or {}).items():
                if isinstance(v, str):
                    info.add_text(k, v)
            out = io.BytesIO()
            im.save(out, "PNG", pnginfo=info, compress_level=6)
        data = out.getvalue()
        return data if len(data) < len(png) else png
    except Exception:  # noqa: BLE001
        return png


# ---- gallery --------------------------------------------------------------------------------------------
_SAFE_NAME = re.compile(r"^[\w\-. ()]+\.png$")
VARIANTS = ("cut", "game", "game_bg")       # NAME.cut.png, NAME.game.png, NAME.game_bg.png next to NAME.png


class Gallery:
    def __init__(self, root: str | Path, kinds: dict):
        self.root = Path(root)
        self.kinds = kinds

    def folder(self, kind: str, target: str) -> Path:
        if kind not in self.kinds:
            raise ValueError(f"unknown kind {kind}")
        parts = [p for p in (target or "_unsorted").replace("\\", "/").split("/") if p not in ("", ".", "..")]
        base = (self.root / self.kinds[kind]["folder"]).resolve()
        p = base.joinpath(*parts).resolve()
        if base not in p.parents:
            raise ValueError("bad target")
        return p

    def file(self, kind: str, target: str, name: str, variant: str = "") -> Path:
        if not _SAFE_NAME.match(name or "") or any(f".{v}." in name for v in VARIANTS):
            raise ValueError("bad file name")
        if variant and variant not in VARIANTS:
            raise ValueError("bad variant")
        f = self.folder(kind, target) / (name[:-4] + (f".{variant}" if variant else "") + ".png")
        if not f.exists():
            raise FileNotFoundError(f.name)
        return f

    def save(self, kind: str, target: str, images: dict, meta: dict, caption: str) -> str:
        """images: {"": full, "cut": ..., "game": ..., "game_bg": ...}. Returns the picture's name."""
        folder = self.folder(kind, target)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        slug = re.sub(r"[^\w\-]+", "_", caption or "").strip("_")[:40]
        base = f"{stamp}_{slug}" if slug else stamp
        i = 1
        while (folder / f"{base}_{i}.png").exists():
            i += 1
        name = f"{base}_{i}.png"
        for variant, data in images.items():
            if data:
                f = folder / (name[:-4] + (f".{variant}" if variant else "") + ".png")
                f.write_bytes(_recompress(data) if not variant or variant == "cut" else data)
        (folder / (name[:-4] + ".json")).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        self._thumb(folder / name)
        return name

    @staticmethod
    def _thumb_path(f: Path) -> Path:
        return f.parent / ".thumbs" / (f.stem + ".jpg")

    def _thumb(self, f: Path) -> Path | None:
        t = self._thumb_path(f)
        if t.exists() and t.stat().st_mtime >= f.stat().st_mtime:
            return t
        try:
            from PIL import Image
            t.parent.mkdir(exist_ok=True)
            with Image.open(f) as im:
                im = im.convert("RGB")
                im.thumbnail((480, 480))
                im.save(t, "JPEG", quality=84)
            return t
        except Exception:  # noqa: BLE001
            return None

    def thumb(self, kind: str, target: str, name: str) -> Path:
        f = self.file(kind, target, name)
        return self._thumb(f) or f

    def list(self, kind: str, target: str) -> list[dict]:
        folder = self.folder(kind, target)
        if not folder.exists():
            return []
        out = []
        for f in sorted(folder.glob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True):
            if any(f.name.endswith(f".{v}.png") for v in VARIANTS):
                continue
            meta = {}
            side = f.with_suffix(".json")
            if side.exists():
                try:
                    meta = json.loads(side.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    meta = {}
            variants = [v for v in VARIANTS if (folder / f"{f.stem}.{v}.png").exists()]
            out.append({"name": f.name, "time": f.stat().st_mtime, "meta": meta, "variants": variants})
        return out[:120]

    def delete(self, kind: str, target: str, name: str) -> None:
        """Moves a picture, its other sizes and its .json to the folder's .trash subfolder."""
        f = self.file(kind, target, name)
        trash = f.parent / ".trash"
        trash.mkdir(exist_ok=True)
        for x in [f, f.with_suffix(".json")] + [f.parent / f"{f.stem}.{v}.png" for v in VARIANTS]:
            if x.exists():
                os.replace(x, trash / x.name)
        t = self._thumb_path(f)
        if t.exists():
            t.unlink()

    # Reference pictures (portraits from a picture of the person, an outfit...), kept per leader in refs/.
    def refs_folder(self, kind: str, target: str) -> Path:
        return self.folder(kind, target) / "refs"

    def save_ref(self, kind: str, target: str, data: bytes, original: str = "") -> str:
        """Stores an uploaded picture as PNG (at most 2048 pixels on its longest side); the same picture twice is
        stored once. Returns its name."""
        from PIL import Image
        try:
            with Image.open(io.BytesIO(data)) as im:
                im.load()
                if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
                    rgba = im.convert("RGBA")
                    bg = Image.new("RGB", rgba.size, (255, 255, 255))
                    bg.paste(rgba, mask=rgba.getchannel("A"))
                    im2 = bg
                else:
                    im2 = im.convert("RGB")
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"that file isn't a picture this tool can read ({e})") from e
        im2.thumbnail((2048, 2048))
        out = io.BytesIO()
        im2.save(out, "PNG", optimize=True)
        png = out.getvalue()
        import hashlib
        digest = hashlib.sha1(png).hexdigest()[:10]
        slug = re.sub(r"[^\w\-]+", "_", Path(original or "ref").stem).strip("_")[:40] or "ref"
        folder = self.refs_folder(kind, target)
        folder.mkdir(parents=True, exist_ok=True)
        old = next(iter(folder.glob(f"*_{digest}.png")), None)
        if old:
            return old.name
        name = f"{_dt.datetime.now():%Y%m%d-%H%M%S}_{slug}_{digest}.png"
        (folder / name).write_bytes(png)
        return name

    def ref_file(self, kind: str, target: str, name: str) -> Path:
        if not _SAFE_NAME.match(name or ""):
            raise ValueError("bad file name")
        f = self.refs_folder(kind, target) / name
        if not f.exists():
            raise FileNotFoundError(name)
        return f

    def list_refs(self, kind: str, target: str) -> list[dict]:
        folder = self.refs_folder(kind, target)
        if not folder.exists():
            return []
        return [{"name": f.name, "time": f.stat().st_mtime}
                for f in sorted(folder.glob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True)][:40]


# ---- jobs ------------------------------------------------------------------------------------------------
class ImageJobs:
    """One picture job at a time, run in the background so it finishes even if the page is closed."""

    def __init__(self, app):
        self.app = app
        self.job: dict | None = None
        self.last: dict | None = None
        self.preview: bytes | None = None
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.art = ArtIndex(Path(app.ws.ix.res))
        self._reports: tuple | None = None
        self._reports_t = 0.0
        self._models: dict | None = None
        self._models_t = 0.0
        # The image model this helper last drew with ("qwen", "zimage" or a key of event_engines): a job for another
        # one unloads it first, so two big models never share the GPU (Dec 2026).
        self._engine: str | None = None

    @property
    def icfg(self) -> dict:
        return image_config(self.app.cfg)

    def engine_label(self, engine: str | None) -> str:
        icfg = self.icfg
        if engine == "qwen":
            return icfg["ref_model"]["label"]
        if engine == "zimage":
            return icfg["model"]["label"]
        return ((icfg.get("event_engines") or {}).get(engine or "") or {}).get("label", engine or "nothing")

    def switch(self, engine: str) -> str:
        """The Model box changed: unload the model in memory if it's a different one; the new one loads with the next
        picture."""
        old = self._engine
        if self.job is not None or not old or old == engine:
            return f"{self.engine_label(engine)} loads with the next picture." if old != engine else \
                f"{self.engine_label(engine)} is the model in memory."
        self.comfy().free()
        self._engine = None
        return f"Unloaded {self.engine_label(old)}; {self.engine_label(engine)} loads with the next picture."

    def _use_engine(self, c: "Comfy", engine: str, job: dict) -> None:
        if self._engine and self._engine != engine:
            job["message"] = f"Unloading {self.engine_label(self._engine)} for {self.engine_label(engine)}…"
            c.free()
        self._engine = engine

    def _engine_missing(self, c: "Comfy", m: dict) -> list[str]:
        """The files of one of event_engines that ComfyUI doesn't have (fast_lora only if m uses it)."""
        self._missing_models(c)               # fills self._models
        have = self._models or {}
        need = [("unet", m["unet"]), ("clip", m["clip"]), ("vae", m["vae"])] + ([("lora", m["lora"])] if m.get("lora") else [])
        return [f for k, f in need if have.get(k) and f not in have[k]]

    def comfy(self) -> Comfy:
        return Comfy(self.icfg["comfy_url"])

    def gallery(self) -> Gallery:
        return Gallery(self.icfg["gallery_dir"], self.icfg["kinds"])

    def reports(self) -> tuple[dict, dict]:
        if self._reports is None or time.time() - self._reports_t > 60:
            self._reports = load_reports(Path(self.app.ws.repo))
            self._reports_t = time.time()
        return self._reports

    def _missing_models(self, c: Comfy, ref: bool = False) -> list[str]:
        """Model files the graph needs that ComfyUI doesn't have (checked once per ComfyUI start). ref: the
        reference-picture workflow (Qwen-Image-Edit) instead of Z-Image Turbo."""
        m = self.icfg["ref_model" if ref else "model"]
        # Read again after a minute: ComfyUI sees files added to its model folders without a restart.
        if self._models is None or time.time() - self._models_t > 60:
            self._models_t = time.time()
            self._models = {"unet": c.options("UNETLoader", "unet_name"), "clip": c.options("CLIPLoader", "clip_name"),
                            "vae": c.options("VAELoader", "vae_name"),
                            "bg_model": c.options("LoadBackgroundRemovalModel", "bg_removal_name"),
                            "lora": c.options("LoraLoaderModelOnly", "lora_name")}
        have = self._models
        keys = ("unet", "clip", "vae", "bg_model") + (("lora",) if ref else ())
        return [m[k] for k in keys if have.get(k) and m.get(k) not in have[k]]

    def status(self) -> dict:
        icfg = self.icfg
        c = self.comfy()
        comfy = c.status()
        if not comfy["up"]:
            self._models = None
        missing = self._missing_models(c) if comfy["up"] else []
        ref_missing = self._missing_models(c, ref=True) if comfy["up"] else []
        job = self.job or self.last
        kinds = {k: {"label": v["label"], "draw": v["draw"], "game": v["game"], "style": v["style"],
                     "transparent": bool(v.get("cutout"))} for k, v in icfg["kinds"].items()}
        return {"comfy": {**comfy, "url": icfg["comfy_url"]}, "model": icfg["model"]["label"], "missing": missing,
                "event_looks": {k: v["label"] for k, v in icfg["event_looks"].items()},
                "ref_model": icfg["ref_model"]["label"], "ref_missing": ref_missing,
                "ready": comfy["up"] and not missing, "kinds": kinds, "flag_shapes": icfg["flag_shapes"],
                "small_scale": float(icfg.get("small_scale", 0.71)),
                "chat": _chat_state(self.app.cfg.get("kobold_url", "")),
                "fast_steps": int(icfg["ref_model"].get("fast_steps", 4)) if icfg["ref_model"].get("fast_lora") else 0,
                "steps": int(icfg["ref_model"].get("steps", 8)),
                "scene_steps": int((icfg.get("scene_edit") or {}).get("steps", 20)),
                "best_steps": int((icfg.get("event_best") or {}).get("steps", 20)),
                "scene_size": list(scene_size(*icfg["kinds"]["event"]["draw"])),
                # The Model box for events: Qwen-Image-Edit 2511, the newer models, Z-Image Turbo.
                "event_engines": [{"id": "qwen", "label": icfg["ref_model"]["label"], "missing": ref_missing}]
                + [{"id": k, "label": v["label"], "missing": self._engine_missing(c, v) if comfy["up"] else [],
                    "steps": int(v["steps"]), "fast_steps": int(v.get("fast_steps", 0)) if v.get("fast_lora") else 0,
                    "fast_missing": bool(comfy["up"] and v.get("fast_lora")
                                         and self._engine_missing(c, {**v, "lora": v["fast_lora"]}))}
                   for k, v in (icfg.get("event_engines") or {}).items()]
                + [{"id": "zimage", "label": icfg["model"]["label"], "missing": missing}],
                "engine": self._engine, "engine_label": self.engine_label(self._engine) if self._engine else "",
                "fast_missing": bool(comfy["up"] and self._models and self._models.get("lora")
                                     and icfg["ref_model"].get("fast_lora") not in self._models["lora"]),
                "gallery_dir": icfg["gallery_dir"], "busy": self.job is not None,
                "job": self._public(job) if job else None}

    @staticmethod
    def _public(job: dict) -> dict:
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def start(self, body: dict) -> dict:
        if not self.lock.acquire(blocking=False):
            raise ValueError("a picture is already being drawn; stop it first")
        try:
            job = self._prepare(body)
        except Exception:
            self.lock.release()
            raise
        self.job = job
        self.cancel = threading.Event()
        self.preview = None
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return self._public(job)

    def _prepare(self, body: dict) -> dict:
        icfg = self.icfg
        kind = body.get("kind")
        if kind not in icfg["kinds"]:
            raise ValueError(f"unknown kind {kind}")
        k = icfg["kinds"][kind]
        positive = str(body.get("positive", "")).strip()
        if not positive:
            raise ValueError("the prompt is empty: build one first (Quick prompt or Write prompt with AI)")
        target = str(body.get("target") or "")
        draw, game = list(k["draw"]), list(k["game"])
        shape = ""
        if kind == "flag":
            shape = body.get("shape") or "3:2"
            if shape not in icfg["flag_shapes"]:
                raise ValueError(f"unknown flag shape {shape}")
            draw, game = [list(x) for x in icfg["flag_shapes"][shape]]
        size = "small" if body.get("size") == "small" else "full"
        if size == "small":
            draw = small_size(draw, float(icfg.get("small_scale", 0.71)))
        count = max(1, min(4, int(body.get("count") or 1)))
        seed = body.get("seed")
        seed = int(seed) if str(seed or "").strip().isdigit() else random.randint(0, 2**48)
        ev_model = str(body.get("model") or icfg.get("event_model", "qwen")) if kind == "event" else ""
        new = (icfg.get("event_engines") or {}).get(ev_model) if kind == "event" else None
        # canvas: an event drawn by a model that takes the reference pictures (images 1-3 on the page); with new, one
        # of event_engines (no grey canvas, see engine_prompt), else Qwen-Image-Edit 2511.
        canvas = kind == "event" and (ev_model == "qwen" or new is not None)
        refs, ref_meta = self._refs(kind, target, body.get("refs") or [], canvas)
        m = new or icfg["ref_model" if refs or canvas else "model"]
        # An event changed from a picture of the scene: the full model (see scene_edit), drawn at scene_size and cut
        # back to the event's size; Speed "fast" = the 8-step Lightning LoRA. Small changes nothing there (the model
        # works on a megapixel either way).
        scene = canvas and any(r["slot"] == 1 for r in ref_meta)
        if scene and not re.search(r"\bimage\s*1\b", positive, re.I):
            # Dec 2026: a prompt for a picture painted from scratch was drawn with the designer's photo still in image
            # 1, and the model mixed the photo and the new scene into neither. A prompt for a scene always says what to
            # change in image 1 (Write prompt with AI and Quick prompt start it "Change image 1:").
            raise ImageError("Image 1 (your picture of the scene) is loaded, so the picture would be image 1 changed, but "
                             "the prompt describes a whole new picture and doesn't say what to change in image 1. Remove "
                             "image 1 to paint this from scratch, or press Write prompt with AI or Quick prompt again for "
                             "a change to image 1.")
        edit_size = None
        if new:
            # One of event_engines: a scene is changed at scene_size like Qwen-Image-Edit's; no Best (its normal is
            # its full model); Fast = its turbo LoRA, if it has one.
            if scene:
                draw, size = list(k["draw"]), "full"
                edit_size = scene_size(*draw)
            speed = "fast" if body.get("speed") == "fast" and m.get("fast_lora") else "normal"
            if speed == "fast":
                m = {**m, "lora": m["fast_lora"], "steps": int(m.get("fast_steps", 8))}
        elif scene:
            sc = icfg.get("scene_edit") or {}
            draw = list(k["draw"])
            size = "full"
            edit_size = scene_size(*draw)
            speed = "fast" if body.get("speed") == "fast" else "normal"
            if speed == "normal":
                m = {**m, "lora_strength": 0.0, "steps": int(sc.get("steps", 20)), "cfg": float(sc.get("cfg", 4.0)),
                     "negative": str(sc.get("negative") or "")}
        elif canvas and body.get("speed") == "best":
            # An event painted from scratch by the full model (see event_best).
            eb = icfg.get("event_best") or {}
            speed = "best"
            m = {**m, "lora_strength": 0.0, "steps": int(eb.get("steps", 20)), "cfg": float(eb.get("cfg", 4.0)),
                 "negative": str(eb.get("negative") or "")}
        else:
            # Speed "fast": Qwen with the 4-step Lightning LoRA (half the steps) instead of the 8-step one.
            speed = "fast" if body.get("speed") == "fast" and (refs or canvas) and m.get("fast_lora") else "normal"
            if speed == "fast":
                m = {**m, "lora": m["fast_lora"], "steps": int(m.get("fast_steps", 4))}
        restore, warning = "", ""
        if kind == "portrait" and refs:
            # A prompt that changes anything is drawn on a sharp redraw of image 1 (see ref_two_pass), unless image 1 is
            # a picture from the gallery: that is already one (pass 2 alone, half the time).
            plain = ref_portrait_prompt(k.get("ref_style") or k["style"])
            if icfg.get("ref_two_pass", True) and positive != plain.strip() and ref_meta[0]["source"] != "gallery":
                restore = plain
            try:
                from PIL import Image
                with Image.open(io.BytesIO(refs[0][1])) as im:
                    w1, h1 = im.size
                if min(w1, h1) < 400:
                    warning = (f"Image 1 is only {w1}x{h1} pixels, so the model has to invent the fine detail of the "
                               "face: a larger, sharper picture of them (500 pixels or more across) keeps the likeness "
                               "better.")
            except Exception:  # noqa: BLE001
                pass
        return {
            "id": int(time.time() * 1000), "kind": kind, "target": target, "label": m["label"],
            "status": "starting", "message": "Starting…", "progress": None, "images": [], "error": None,
            "started": time.time(), "finished": None, "preview_seq": 0, "count": count,
            "meta": {"kind": kind, "target": target, "positive": positive, "model": m["unet"], "width": draw[0],
                     "height": draw[1], "game_width": game[0], "game_height": game[1], "shape": shape, "seed": seed,
                     "steps": m.get("steps"), "cfg": m.get("cfg"), "sampler": m.get("sampler"),
                     "scheduler": m.get("scheduler"), "count": count, "caption": str(body.get("caption") or "")[:60],
                     "subject": str(body.get("subject") or "")[:1000], "transparent": bool(k.get("cutout")),
                     "mode": "reference" if refs else "text", "refs": ref_meta,
                     "engine": ev_model if new else "qwen" if refs or canvas else "zimage",
                     "passes": 2 if restore else 1, "size": size, "speed": speed,
                     **({"lora": m["lora"]} if (refs or canvas) and m.get("lora") and float(m.get("lora_strength", 1))
                        else {}),
                     **({"edit_size": list(edit_size), "negative": m.get("negative", "")} if edit_size else {}),
                     **({"negative": m.get("negative", "")} if speed == "best" else {}),
                     **({"restore": restore} if restore else {})},
            "warning": warning, "_model": m,
            "_cutout": bool(k.get("cutout")), "_refs": refs, "_canvas": canvas, "_new": bool(new), "_restore": restore,
            "_crop": next((r.get("crop", "middle") for r in ref_meta if r["slot"] == 1), "middle"),
            "_edit_size": edit_size,
        }

    def _refs(self, kind: str, target: str, wanted: list, canvas: bool = False) -> tuple[list, list]:
        """[(slot, png bytes)] for the reference pictures asked for: an upload, a gallery picture, the portrait the game
        uses now, or (art) any picture under Assets/Resources/Art such as a flag. Portraits: images 1 (the person) and
        2. Events drawn by Qwen (canvas): images 2 and 3, and optionally image 1, a picture of the scene to change (in
        place of the blank canvas; its meta keeps the crop: top, middle or bottom). Flags: image 1 (the flag to start
        from: one of the game's, the leader's own or an upload) and 2 (an emblem or flag to borrow from)."""
        if not wanted or not (kind in ("portrait", "flag") or (kind == "event" and canvas)):
            return [], []
        slots = (1, 2) if kind in ("portrait", "flag") else (1, 2, 3)
        g = self.gallery()
        out, meta = [], []
        for r in sorted(wanted, key=lambda r: int(r.get("slot") or 1)):
            slot = int(r.get("slot") or 1)
            src = r.get("source")
            if slot not in slots or any(s == slot for s, _ in out):
                raise ValueError("reference pictures here are " + " and ".join(f"image {s}" for s in slots))
            if src == "upload":
                f = g.ref_file(kind, target, r.get("name", ""))
            elif src == "gallery":
                f = g.file(kind, target, r.get("name", ""))
            elif src == "current":
                info = target_info(self.app, kind, target)
                if not info["current_exists"] or (kind == "portrait" and needs_portrait(info["current"])):
                    raise ValueError(f"this leader has no {'flag' if kind == 'flag' else 'portrait'} in the game yet "
                                     "to start from")
                f = Path(self.app.ws.ix.res) / info["current"]
            elif src == "art":
                art = (Path(self.app.ws.ix.res) / "Art").resolve()
                f = (Path(self.app.ws.ix.res) / r.get("name", "")).resolve()
                if art not in f.parents or not f.exists() or f.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                    raise ValueError(f"no picture {r.get('name', '')} in the game's art")
            else:
                raise ValueError(f"unknown reference source {src}")
            full = None
            if src in ("current", "art") and f.parent.name in PORTRAIT_ART:
                # The full-size drawing the game's 156x210 portrait was made from, if the gallery has it.
                full = full_size_portrait(g.root / g.kinds["portrait"]["folder"], f)
            data = (full or f).read_bytes()
            if src in ("current", "art"):
                data = _flatten(data)     # the game's pictures can be transparent: show the model a solid background
            out.append((slot, data))
            meta.append({"slot": slot, "source": src, "name": r.get("name", "") if src != "current" else f.name,
                         **({"full_size": full.relative_to(g.root).as_posix()} if full else {}),
                         **({"crop": r.get("crop") if r.get("crop") in SCENE_CROPS else "middle"}
                            if kind == "event" and slot == 1 else {})})
        if kind == "portrait" and out and out[0][0] != 1:
            raise ValueError("image 2 (an outfit or style) needs an image 1 (the person)")
        if kind == "flag" and out and out[0][0] != 1:
            raise ValueError("image 2 (an emblem or flag to borrow from) needs an image 1 (the flag to start from)")
        return out, meta

    def _run(self, job: dict):
        try:
            self._run_comfy(job)
            if self.cancel.is_set():
                job["status"], job["message"] = "cancelled", "Stopped."
            elif job["status"] != "error":
                n = len(job["images"])
                job["status"] = "done"
                job["message"] = (f"Done: {n} picture{'s' if n != 1 else ''} in {time.time() - job['started']:.0f}s."
                                  + (f" {job['warning']}" if job.get("warning") else ""))
        except ImageError as e:
            job["status"], job["error"], job["message"] = "error", str(e), str(e)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            job["status"], job["error"], job["message"] = "error", f"{type(e).__name__}: {e}", f"{type(e).__name__}: {e}"
        finally:
            job["finished"] = time.time()
            job.pop("_refs", None)
            self.last, self.job = job, None
            self.lock.release()

    def _run_comfy(self, job: dict):
        c = self.comfy()
        cst = c.status()
        if cst.get("stuck"):
            raise ImageError("ComfyUI is running but not answering. If its window's title starts with \"Select\", "
                             "click into it and press Esc; otherwise it may still be busy, so try again in a minute.")
        if not cst["up"]:
            raise ImageError(f"ComfyUI is not running at {c.base}. Press 'Start ComfyUI' (or run Start ComfyUI.bat) "
                             "and try again.")
        refs = job.get("_refs") or []
        m, icfg = job["meta"], self.icfg
        qm = job.get("_model") or icfg["ref_model"]      # the model's settings (Qwen Fast: the 4-step LoRA)
        if job.get("_new"):
            missing = self._engine_missing(c, qm)
            if missing:
                raise ImageError(f"ComfyUI doesn't have {', '.join(missing)} ({qm['label']}). Its files go in "
                                 f"{LOCALAI}/models/image (diffusion_models, text_encoders, vae, loras); restart ComfyUI "
                                 "after adding them" + (", or pick Speed: Normal." if qm.get("lora") else "."))
        else:
            qwen = bool(refs) or bool(job.get("_canvas"))
            missing = self._missing_models(c, ref=qwen)
            if missing:
                raise ImageError("ComfyUI doesn't have " + ", ".join(missing) + (" (the Portrait - From Reference "
                                 "workflow's models)." if qwen else " (the Portrait - New Person workflow's models)."))
            if (qwen and qm.get("lora") and float(qm.get("lora_strength", 1)) and self._models
                    and self._models.get("lora") and qm["lora"] not in self._models["lora"]):
                raise ImageError(f"ComfyUI doesn't have {qm['lora']} (needed for Speed: Fast); pick Normal.")
        self._use_engine(c, m["engine"], job)
        if job.get("_new"):
            # One of event_engines: the pictures there are (image 1 = the scene cut to scene_size, if any), in slot
            # order, as references; the prompt's "image N" renamed to match (engine_prompt).
            import hashlib
            order, names = [], []
            ew, eh = m["width"], m["height"]
            for slot, data in refs:
                if slot == 1:
                    ew, eh = job.get("_edit_size") or (ew, eh)
                    data = fit_scene(data, ew, eh, job.get("_crop", "middle"))
                order.append(slot)
                names.append(c.upload(data, f"{'scene' if slot == 1 else 'ref'}_{hashlib.sha1(data).hexdigest()[:16]}.png"))
            positive = engine_prompt(m["positive"], qm["family"], order)
            if positive != m["positive"]:
                m["sent_prompt"] = positive          # kept in the picture's .json
            job["message"] = f"Sending the prompt{' and pictures' if names else ''} to {qm['label']}…"
            graph = klein_graph(qm, positive, ew, eh, job["count"], m["seed"], names)
        elif job.get("_canvas"):
            # Qwen-Image-Edit drawing an event: image 1 is a blank canvas of the drawing size, with the instruction to
            # paint over it, or the designer's picture of the scene cut to that size, with the change as the
            # instruction. Any reference pictures are images 2 and 3.
            import hashlib
            from PIL import Image
            scene = next((data for slot, data in refs if slot == 1), None)
            others = [(slot, data) for slot, data in refs if slot != 1]
            job["message"] = ("Sending image 1 (the scene)" if scene else "Sending the canvas") + (
                " and the reference pictures" if others else "") + " to ComfyUI…"
            ew, eh = m["width"], m["height"]
            if scene:
                ew, eh = job.get("_edit_size") or (ew, eh)
                data = fit_scene(scene, ew, eh, job.get("_crop", "middle"))
                image1 = c.upload(data, f"scene_{hashlib.sha1(data).hexdigest()[:16]}.png")
                instruction = m["positive"]
            else:
                buf = io.BytesIO()
                Image.new("RGB", (m["width"], m["height"]), (128, 128, 128)).save(buf, "PNG")
                image1 = c.upload(buf.getvalue(), f"canvas_{m['width']}x{m['height']}.png")
                instruction = icfg.get("canvas_instruction", "") + m["positive"]
            names = {slot: c.upload(data, f"ref_{hashlib.sha1(data).hexdigest()[:16]}.png") for slot, data in others}
            graph = qwen_edit_graph(qm, instruction, ew, eh, job["count"], m["seed"], image1,
                                    names.get(2), job["_cutout"], names.get(3), scale1=not scene,
                                    negative=qm.get("negative", ""))      # a scene, or Speed Best (full model)
        elif refs:
            job["message"] = "Sending the reference pictures to ComfyUI…"
            import hashlib
            names = {slot: c.upload(data, f"ref_{hashlib.sha1(data).hexdigest()[:16]}.png") for slot, data in refs}
            if job.get("_restore"):
                graph = qwen_two_pass_graph(qm, job["_restore"], m["positive"], m["width"], m["height"],
                                            job["count"], m["seed"], names[1], names.get(2), job["_cutout"])
            else:
                graph = qwen_edit_graph(qm, m["positive"], m["width"], m["height"], job["count"],
                                        m["seed"], names[1], names.get(2), job["_cutout"])
        else:
            graph = zimage_graph(icfg["model"], m["positive"], m["width"], m["height"], job["count"], m["seed"],
                                 job["_cutout"])
        client_id = uuid.uuid4().hex

        def on_progress(pid, value, mx, node=None):
            if pid in (None, job.get("prompt_id")):
                job["progress"] = {"value": value, "max": mx}
                job["status"] = "drawing"
                job["message"] = f"Drawing: step {value} of {mx}"
                if job.get("_restore") and node == "9":
                    job["message"] = f"Pass 1 of 2, image 1 redrawn as a sharp photo: step {value} of {mx}"
                elif job.get("_restore") and str(node or "").startswith("p2_"):
                    i = int(str(node).split("_")[1])
                    of = f", picture {i + 1} of {job['count']}" if job["count"] > 1 else ""
                    job["message"] = f"Pass 2 of 2, the change{of}: step {value} of {mx}"

        def on_preview(data: bytes):
            self.preview = data
            job["preview_seq"] += 1

        events = ComfyEvents(c, client_id, on_progress, on_preview)
        events.start()
        try:
            pid = c.queue(graph, client_id)
            job["prompt_id"] = pid
            job["status"], job["message"] = "queued", "Queued in ComfyUI…"
            deadline = time.time() + 20 * 60
            while True:
                if self.cancel.wait(0.6):
                    c.cancel(pid)
                    return
                try:
                    h = c.history(pid)
                except OSError:
                    # ComfyUI can stop answering for more than 10 s while Qwen's weights stream from RAM (chat model
                    # loaded). That used to end the job with "TimeoutError: timed out" while ComfyUI went on to draw
                    # the pictures, which were then never saved (Dec 2026, 3 times in helper.log). Keep waiting.
                    job["message"] = "ComfyUI is busy and slow to answer; still waiting…"
                    h = None
                if h:
                    break
                if job["status"] in ("queued", "loading"):
                    try:
                        running, ahead = c.queue_position(pid)
                        if running:
                            job["status"], job["message"] = "loading", ("Loading the model (the first picture after "
                                                                        "starting ComfyUI takes a little longer)…")
                        elif ahead:
                            job["message"] = f"Waiting in ComfyUI's queue ({ahead} job(s) ahead)…"
                    except Exception:  # noqa: BLE001
                        pass
                if time.time() > deadline:
                    c.cancel(pid)
                    raise ImageError("ComfyUI did not finish within 20 minutes")
        finally:
            events.stop.set()
        status = h.get("status") or {}
        if status.get("status_str") == "error":
            msgs = [m2[1] for m2 in status.get("messages", []) if m2 and m2[0] == "execution_error"]
            detail = msgs[0].get("exception_message", "") if msgs else ""
            if "out of memory" in detail.lower() or "allocation" in detail.lower():
                detail += " (the GPU ran out of memory: press Free GPU, close the chat AI, or draw fewer at once)"
            raise ImageError(f"ComfyUI failed: {detail.strip() or 'see the ComfyUI window'}")
        outs = h.get("outputs") or {}
        full = (outs.get("11") or {}).get("images", [])
        cut = (outs.get("13") or {}).get("images", [])
        if not full and not self.cancel.is_set():
            raise ImageError("ComfyUI finished without a picture (was it stopped?)")
        job["status"], job["message"] = "saving", "Saving…"
        game = (m["game_width"], m["game_height"])
        for i, img in enumerate(full):
            png = c.view(img)
            if job.get("_edit_size"):
                png = fit_scene(png, m["width"], m["height"])     # a scene, changed at scene_size: back to the event's
            images = {"": png}
            if job["_cutout"] and i < len(cut):
                cut_png = c.view(cut[i])
                images["cut"] = cut_png
                images["game"] = to_game(cut_png, game)
                images["game_bg"] = to_game(png, game)
            else:
                images["game"] = to_game(png, game)
            meta = {**m, "index": i + 1, "created": _dt.datetime.now().isoformat(timespec="seconds")}
            name = self.gallery().save(job["kind"], job["target"], images, meta, m.get("caption") or "")
            job["images"].append(name)

    def stop(self) -> None:
        job = self.job
        self.cancel.set()
        if job and job.get("prompt_id"):
            self.comfy().cancel(job["prompt_id"])


# ---- putting a picture in the game -------------------------------------------------------------------------
FIELDS = {"portrait": ("characterIcon", ICON_RE), "flag": ("characterFlag", FLAG_RE), "event": ("eventImage", IMAGE_RE)}


def _template_meta(folder: Path, *fallbacks: Path) -> str:
    """The import settings of a single-sprite picture in the same folder, else in each fallback folder and its
    subfolders. (Art/Events keeps its pictures in country subfolders, all of them multi-sprite, so an event falls
    back to Art/SuperEvents, Dec 2026.)"""
    tried = set()
    for d, deep in [(folder, False)] + [(f, True) for f in fallbacks]:
        if not d.exists():
            continue
        for meta in sorted(d.rglob("*.png.meta") if deep else d.glob("*.png.meta")):
            if meta in tried:
                continue
            tried.add(meta)
            text = meta.read_text(encoding="utf-8", errors="replace")
            if "textureType: 8" in text and re.search(r"^\s*spriteMode: 1\s*$", text, re.M):
                return text
    raise ImageError(f"no single-sprite picture to copy the import settings from in {folder} or "
                     + ", ".join(str(f) for f in fallbacks))


def _sprite_file_id(meta_text: str) -> str:
    """The fileID that points at the picture's sprite: 21300000 for a single sprite; for a multi-sprite picture (Unity
    gives new pictures in Art/Events those, Dec 2026) the id of its first sprite."""
    if re.search(r"^\s*spriteMode: 2\s*$", meta_text, re.M):
        m = (re.search(r"^\s*nameFileIdTable:\s*\n\s+[^\n:]+:\s*(-?\d+)\s*$", meta_text, re.M)
             or re.search(r"^\s*213:\s*(-?\d+)\s*$", meta_text, re.M))
        if m:
            return m.group(1)
    return "21300000"


def put_in_game(app, body: dict) -> dict:
    """Copies a picture's game-size version into Assets/Resources/Art and points the leader's portrait / flag or the
    event's image at it. Replaced files are backed up to WriterDrafts/.history first."""
    kind, target, name = body.get("kind"), str(body.get("target") or ""), str(body.get("name") or "")
    if kind not in FIELDS:
        raise ValueError(f"unknown kind {kind}")
    imgs = app.images
    ws = app.ws
    res = Path(ws.ix.res)
    info = target_info(app, kind, target)
    variant = "game_bg" if (kind == "portrait" and body.get("background")) else "game"
    src = imgs.gallery().file(kind, target, name, variant)
    data = src.read_bytes()
    rel = info["target_file"]
    if not rel.startswith("Art/") or ".." in rel:
        raise ValueError(f"bad target file {rel}")
    dest = res / rel
    art_dir = res / imgs.icfg["kinds"][kind]["art"]
    art = imgs.art.fresh(0)
    line = art.unified.get(target) if kind == "flag" and "@" in target else None
    asset = line["asset"] if line else (art.events if kind == "event" else art.leaders).get(target, {}).get("asset")
    if not asset or not Path(asset).exists():
        raise ValueError(f"no asset file for {target}")
    asset = Path(asset)
    field, rx = FIELDS[kind]
    text = asset.read_bytes().decode("utf-8")
    if line:
        field = f"the flag of {line['leader'].split('/')[-1]}'s line under governments"
        if not _unified_line_re(line["leader_guid"]).search(text.replace("\r\n", "\n")):
            raise ImageError(f"{asset.name} has no governments line for {line['leader']} with a flag")
    elif not rx.search(text):
        raise ImageError(f"{asset.name} has no {field} line")
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    hist = Path(ws.drafts_dir) / ".history"
    backups = []
    # 1. The picture (an existing file keeps its .meta, so everything that uses it keeps working)
    replaced = dest.exists()
    if replaced:
        b = hist / "art" / f"{rel}.{stamp}{dest.suffix}"
        b.parent.mkdir(parents=True, exist_ok=True)
        b.write_bytes(dest.read_bytes())
        backups.append(str(b))
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    meta = Path(str(dest) + ".meta")
    file_id = "21300000"
    if meta.exists():
        meta_text = meta.read_text(encoding="utf-8", errors="replace")
        guid = _GUID.search(meta_text).group(1)
        file_id = _sprite_file_id(meta_text)
    else:
        guid = uuid.uuid4().hex
        supers = res / "Art" / "SuperEvents"
        fallbacks = [art_dir] if kind != "event" else [supers] if info.get("super") else [art_dir, supers]
        tpl = _template_meta(dest.parent, *fallbacks, res / "Art")
        meta.write_text(_GUID.sub(f"guid: {guid}", tpl, count=1), encoding="utf-8", newline="\n")
    # 2. The asset's field (a unified flag: its line in the Unified Names asset)
    changed_asset, b = (_point_unified_line(ws, asset, line["leader_guid"], guid, file_id, stamp) if line
                        else _point_field(ws, asset, kind, guid, file_id, stamp))
    if b:
        backups.append(b)
    imgs.art.invalidate()
    import human_made as HM
    try:
        HM.set_mark(ws, "images", rel, False)      # a drawn picture is AI, whatever the file held before
    except ValueError:
        pass                                       # the marks file can't be read: the picture is in all the same
    # 3. Unity: an open editor with the bridge imports these two files now; otherwise Unity imports them when it next
    # gets focus / opens
    unity = _refresh_unity(ws, [f"Assets/Resources/{rel}", asset.relative_to(Path(ws.repo)).as_posix()])
    return {"file": f"Assets/Resources/{rel}", "replaced": replaced, "asset": asset.relative_to(Path(ws.repo)).as_posix(),
            "field": field, "guid": guid, "asset_changed": changed_asset, "backups": backups, "unity": unity,
            "size": list(info["game"])}


def _point_field(ws, asset: Path, kind: str, guid: str, file_id: str, stamp: str) -> tuple[bool, str]:
    """Points the asset's portrait / flag / event image field at the sprite (guid, file_id), backing the asset up to
    WriterDrafts/.history/project first. Returns (whether it changed, the backup's path or "")."""
    field, rx = FIELDS[kind]
    text = asset.read_bytes().decode("utf-8")
    m = rx.search(text)
    if not m:
        raise ImageError(f"{asset.name} has no {field} line")
    if m.group(3) == guid and m.group(2) == file_id:
        return False, ""
    b = Path(ws.drafts_dir) / ".history" / "project" / asset.relative_to(Path(ws.repo)).as_posix()
    b = b.with_name(f"{b.name}.{stamp}")
    b.parent.mkdir(parents=True, exist_ok=True)
    b.write_bytes(asset.read_bytes())
    new_ref = f"{{fileID: {file_id}, guid: {guid}, type: 3}}"
    asset.write_bytes((text[:m.start()] + m.group(1) + new_ref + text[m.end():]).encode("utf-8"))
    return True, str(b)


def _unified_line_re(leader_guid: str) -> re.Pattern:
    """A Unified Names governments line's flag reference: "- leader: {...guid...}", its own indented lines up to
    "flag: {...}" (an ideologies line starts "- ideology:", so it never matches)."""
    return re.compile(r"^([ \t]*-[ \t]+leader:[ \t]*\{[^}\n]*guid:[ \t]*" + re.escape(leader_guid)
                      + r"[^}\n]*\}[ \t]*\n(?:[ \t]+[^\s-][^\n]*\n)*?[ \t]+flag:[ \t]*)\{[^}\n]*\}", re.M)


def _point_unified_line(ws, asset: Path, leader_guid: str, guid: str, file_id: str, stamp: str) -> tuple[bool, str]:
    """Points a Unified Names asset's governments line (the leader's) flag at the sprite, backing the asset up to
    WriterDrafts/.history/project first. Returns (whether it changed, the backup's path or "")."""
    import unity_yaml as uy
    raw = asset.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    m = _unified_line_re(leader_guid).search(text)
    if not m:
        raise ImageError(f"{asset.name} has no governments line for that leader with a flag")
    new_ref = f"{{fileID: {file_id}, guid: {guid}, type: 3}}"
    new = text[:m.start()] + m.group(1) + new_ref + text[m.end():]
    if new == text:
        return False, ""
    lines = [g for g in uy.load(new).get("governments") or [] if isinstance(g, dict)
             and uy.guid_of(g.get("leader")) == leader_guid]
    if not lines or uy.guid_of(lines[0].get("flag")) != guid:
        raise ImageError(f"couldn't set the flag in {asset.name}: it didn't read back")
    b = Path(ws.drafts_dir) / ".history" / "project" / asset.relative_to(Path(ws.repo)).as_posix()
    b = b.with_name(f"{b.name}.{stamp}")
    b.parent.mkdir(parents=True, exist_ok=True)
    b.write_bytes(asset.read_bytes())
    asset.write_bytes(new.replace("\n", nl).encode("utf-8"))
    return True, str(b)


# Where the game keeps event pictures (Art/Events/<country>/..., Art/SuperEvents/...).
EVENT_ART = ("Art/Events/", "Art/SuperEvents/")


def event_art(app) -> dict:
    """Every event and super event picture in the game, with the events that use each: the Images tab's Use a
    picture the game has... (Dec 2026: an event could only get a picture by drawing one, even when another event's
    picture fitted, such as the Pacific War's for Australia's America at War.)"""
    ix = app.ws.ix
    art = app.images.art.fresh()
    used: dict[str, list[str]] = {}
    for eid, a in art.events.items():
        used.setdefault(a.get("image", ""), []).append(eid)
    files = []
    for rel in sorted(set(art.sprites.values()), key=str.lower):
        if not rel.startswith(EVENT_ART):
            continue
        files.append({"file": rel, "super": rel.startswith("Art/SuperEvents/"),
                      "used_by": [{"id": e, "title": (ix.events.get(e) or {}).get("title") or e}
                                  for e in sorted(used.get(rel, []))]})
    return {"files": files}


def use_game_art(app, body: dict) -> dict:
    """Points an event's image at a picture already in the game (Art/Events or Art/SuperEvents), which other events
    may use too. Only the event's asset changes (backed up to WriterDrafts/.history first); the picture is left as
    it is. A picture drawn for the event later is still saved under the event's own name (_event_file), so it never
    replaces the shared one."""
    target, rel = str(body.get("target") or ""), str(body.get("file") or "").replace("\\", "/")
    ws = app.ws
    if not rel.startswith(EVENT_ART) or ".." in rel:
        raise ValueError(f"not one of the game's event pictures: {rel}")
    f = Path(ws.ix.res) / rel
    meta = Path(str(f) + ".meta")
    if not f.exists():
        raise ValueError(f"no picture {rel} in the game's art")
    if not meta.exists():
        raise ValueError(f"{rel} has no .meta yet: click into Unity once so it imports the picture, then try again")
    if target not in ws.ix.events:
        raise ValueError(f"no event {target}")
    asset = app.images.art.fresh(0).events.get(target, {}).get("asset")
    if not asset or not Path(asset).exists():
        raise ValueError(f"no asset file for {target}")
    asset = Path(asset)
    meta_text = meta.read_text(encoding="utf-8", errors="replace")
    m = _GUID.search(meta_text)
    if not m:
        raise ImageError(f"{meta.name} has no guid")
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    changed, backup = _point_field(ws, asset, "event", m.group(1), _sprite_file_id(meta_text), stamp)
    app.images.art.invalidate()
    asset_rel = asset.relative_to(Path(ws.repo)).as_posix()
    unity = _refresh_unity(ws, [asset_rel], "the change") if changed else ""
    return {"file": rel, "asset": asset_rel, "asset_changed": changed, "backups": [backup] if backup else [],
            "unity": unity}


def _refresh_unity(ws, files: list, what: str = "the picture") -> str:
    """Asks the open editor to import just these files. It used to refresh the whole project, which also compiled any
    scripts edited meanwhile (a domain reload of up to a minute for one 156x210 picture, Dec 2026)."""
    try:
        import unity_bridge as UB
        from bns_writer import BRIDGE_REL
        st = UB.state(ws.repo, BRIDGE_REL)
    except Exception as e:  # noqa: BLE001
        return f"Couldn't check Unity ({e}); it imports {what} when it next gets focus or opens."
    if not st.get("open"):
        return f"Unity is closed: it imports {what} when the project opens."
    if not st.get("bridge") or st.get("playing"):
        return f"Unity is open: it imports {what} when you click into its window."
    # An older bridge in the project does a full refresh, which also compiles this update to it (once).
    updated = UB.install(ws.repo, BRIDGE_REL)
    r = UB.request(ws.repo, emit=lambda m: None, timeout=90, files=files, import_only=True)
    if not r.get("ok"):
        return f"Unity: {r.get('message', 'no answer')}"
    return "Unity imported it." + (" (It also updated its writer bridge, so this one took longer; the next ones "
                                   f"import just {what}.)" if updated else "")
