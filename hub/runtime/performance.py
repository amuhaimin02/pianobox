"""Audio performance options and device-based defaults."""

import re
from pathlib import Path

BUFFER_SIZES = (128, 256, 512, 1024, 2048)
PERIOD_COUNTS = (2, 3, 4)
POLYPHONIES = (32, 64, 96, 128, 192, 256)
DEFAULT_BUFFER = 512
DEFAULT_PERIODS = 3


def _device_model():
    try:
        return Path("/proc/device-tree/model").read_text(errors="ignore").lower()
    except OSError:
        return ""


_PI4_MODELS = ("raspberry pi 4", "raspberry pi 400", "compute module 4")


def default_polyphony(model):
    """A Pi 4-class board needs a smaller voice budget than a Pi 5 or Orange Pi 5."""
    model = str(model or "").lower()
    return 32 if any(name in model for name in _PI4_MODELS) else 64


DEFAULT_POLYPHONY = default_polyphony(_device_model())
PERFORMANCE_DEFAULT = {"buffer": 0, "periods": 0, "polyphony": DEFAULT_POLYPHONY}

_HW_PARAM = re.compile(r"^\s*(PERIOD_SIZE|PERIODS|BUFFER_SIZE):\s*(.+)$", re.MULTILINE)


def defaults():
    return dict(PERFORMANCE_DEFAULT)


def normalize(value):
    loaded = value if isinstance(value, dict) else {}
    buffer = loaded.get("buffer")
    if type(buffer) is not int or buffer not in (0, *BUFFER_SIZES):
        buffer = 0
    periods = loaded.get("periods")
    if type(periods) is not int or periods not in (0, *PERIOD_COUNTS):
        periods = 0
    polyphony = loaded.get("polyphony")
    if type(polyphony) is not int or polyphony not in POLYPHONIES:
        polyphony = DEFAULT_POLYPHONY
    return {"buffer": buffer, "periods": periods, "polyphony": polyphony}


def parse_settings(payload):
    allowed = {
        "buffer": (0, *BUFFER_SIZES),
        "periods": (0, *PERIOD_COUNTS),
        "polyphony": POLYPHONIES,
    }
    labels = {"buffer": "audio buffer", "periods": "buffering safety",
              "polyphony": "notes at once"}
    if not payload or any(field not in allowed for field in payload):
        raise ValueError("Choose an audio performance setting.")
    for field, value in payload.items():
        if type(value) is not int or value not in allowed[field]:
            raise ValueError("That audio performance setting isn’t valid. Refresh and try again.")
    return payload


def parse_hw_params(text):
    """Return the period and buffer ranges from an ALSA hardware parameter dump."""
    ranges = {}
    for match in _HW_PARAM.finditer(text):
        numbers = [int(value) for value in re.findall(r"\d+", match.group(2))]
        if numbers:
            ranges[match.group(1)] = (min(numbers), max(numbers))
    return ranges


def recommend(capabilities=None):
    """Pick a safe standard buffer layout for the device's reported capabilities."""
    ranges = capabilities if isinstance(capabilities, dict) else {}
    period_range = ranges.get("PERIOD_SIZE")
    periods_range = ranges.get("PERIODS")
    buffer_range = ranges.get("BUFFER_SIZE")

    for buffer in (512, 256, 1024, 128, 2048):
        if period_range and not period_range[0] <= buffer <= period_range[1]:
            continue
        for periods in (3, 2, 4):
            if periods_range and not periods_range[0] <= periods <= periods_range[1]:
                continue
            if buffer_range and not buffer_range[0] <= buffer * periods <= buffer_range[1]:
                continue
            return {"buffer": buffer, "periods": periods,
                    "polyphony": DEFAULT_POLYPHONY}
    return {"buffer": DEFAULT_BUFFER, "periods": DEFAULT_PERIODS,
            "polyphony": DEFAULT_POLYPHONY}


def normalize_recommendation(value):
    choice = value if isinstance(value, dict) else {}
    buffer = choice.get("buffer")
    if type(buffer) is not int or buffer not in BUFFER_SIZES:
        buffer = DEFAULT_BUFFER
    periods = choice.get("periods")
    if type(periods) is not int or periods not in PERIOD_COUNTS:
        periods = DEFAULT_PERIODS
    polyphony = choice.get("polyphony")
    if type(polyphony) is not int or polyphony not in POLYPHONIES:
        polyphony = DEFAULT_POLYPHONY
    return {"buffer": buffer, "periods": periods, "polyphony": polyphony}


def resolve(value, recommended=None):
    audio = normalize(value)
    fallback = recommend()
    choice = normalize_recommendation(recommended) if recommended is not None else fallback
    return {
        "buffer": audio["buffer"] or choice["buffer"],
        "periods": audio["periods"] or choice["periods"],
        "polyphony": audio["polyphony"],
    }

