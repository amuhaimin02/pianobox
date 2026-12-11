"""Backing track settings, limits, and titles."""

from pathlib import Path

MAX_TRACK_BYTES = 250 * 1024 * 1024
MAX_TRACK_SECONDS = 30 * 60
MIN_AB_SECONDS = 0.5
MIN_SPEED = 0.5
MAX_SPEED = 2.0
DEFAULT_SPEED = 1.0
PEAKS_PER_SECOND = 20
TRACK_DEFAULT = {"loop": "off", "shuffle": False}
LOOP_MODES = ("off", "one", "all")
AUDIO_EXTENSIONS = frozenset({
    "aac", "ac3", "aif", "aifc", "aiff", "alac", "amr", "ape", "au", "caf",
    "dff", "dts", "dsf", "eac3", "flac", "m4a", "m4b", "mka", "mp1", "mp2",
    "mp3", "mp4", "mpeg", "oga", "ogg", "opus", "rf64", "snd", "tta", "w64",
    "wav", "webm", "wma", "wv",
})


def defaults():
    return dict(TRACK_DEFAULT)


def normalize(value):
    loaded = value if isinstance(value, dict) else {}
    loop = loaded.get("loop")
    if type(loop) is bool:
        loop = "all" if loop else "off"
    if loop not in LOOP_MODES:
        loop = TRACK_DEFAULT["loop"]
    shuffle = loaded.get("shuffle")
    if type(shuffle) is not bool:
        shuffle = TRACK_DEFAULT["shuffle"]
    return {"loop": loop, "shuffle": shuffle}


def display_name(value, fallback="Track"):
    """Return a friendly track title from an uploaded or downloaded filename."""
    name = Path(str(value or "").replace("\\", "/")).name
    if name.lower().endswith(tuple(f".{suffix}" for suffix in AUDIO_EXTENSIONS)):
        name = name.rsplit(".", 1)[0]
    name = name.strip()[:120]
    return name or fallback

