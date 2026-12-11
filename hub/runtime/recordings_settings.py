"""Recording playback loop preference."""

from .tracks import LOOP_MODES

RECORDING_DEFAULT = {"loop": "off"}


def defaults():
    return dict(RECORDING_DEFAULT)


def normalize(value):
    loaded = value if isinstance(value, dict) else {}
    loop = loaded.get("loop")
    if type(loop) is bool:
        loop = "all" if loop else "off"
    if loop not in LOOP_MODES:
        loop = RECORDING_DEFAULT["loop"]
    return {"loop": loop}
