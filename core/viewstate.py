"""Saved 3D views (camera bookmarks): validation and (de)serialisation. Pure Python.

A view state is {'yaw', 'pitch', 'dist', 'target': [x, y, z], 'clip': [3 x {'enabled', 'frac', 'keep_high'}]}."""
import json
import math

MAX_BOOKMARKS = 100
MAX_NAME = 60
PITCH_LIMIT = 1.55          # radians, just below straight up / down


def clean_state(state):
    """A validated, normalised copy of a view state; raises ValueError for damaged data."""
    try:
        yaw, pitch, dist = float(state["yaw"]), float(state["pitch"]), float(state["dist"])
        target = [float(v) for v in state["target"]]
        raw_clip = state.get("clip", [])
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError("The saved view is damaged.") from exc
    if len(target) != 3 or not all(math.isfinite(v) for v in target + [yaw, pitch, dist]) or dist <= 0:
        raise ValueError("The saved view is damaged.")
    clip = []
    for i in range(3):
        c = raw_clip[i] if isinstance(raw_clip, list) and len(raw_clip) == 3 and isinstance(raw_clip[i], dict) else {}
        try:
            frac = float(c.get("frac", 0.5))
        except (TypeError, ValueError):
            frac = 0.5
        clip.append({"enabled": bool(c.get("enabled", False)), "keep_high": bool(c.get("keep_high", True)),
                     "frac": min(1.0, max(0.0, frac)) if math.isfinite(frac) else 0.5})
    return {"yaw": yaw, "pitch": min(PITCH_LIMIT, max(-PITCH_LIMIT, pitch)), "dist": dist, "target": target,
            "clip": clip}


def clean_bookmarks(data):
    """{name: state} without the damaged entries (at most MAX_BOOKMARKS, names cut to MAX_NAME characters)."""
    out = {}
    if not isinstance(data, dict):
        return out
    for name, state in data.items():
        if len(out) >= MAX_BOOKMARKS:
            break
        name = " ".join(str(name).split())[:MAX_NAME]
        if not name:
            continue
        cleaned = _try_clean(state)
        if cleaned is not None:
            out[name] = cleaned
    return out


def _try_clean(state):
    try:
        return clean_state(state)
    except ValueError:
        return None


def dumps(bookmarks):
    return json.dumps(bookmarks, ensure_ascii=False, separators=(",", ":"))


def loads(text):
    """Bookmarks from stored JSON text; empty for missing or damaged text."""
    if not text:
        return {}
    try:
        return clean_bookmarks(json.loads(text))
    except ValueError:
        return {}
