"""Recording playback loop preference."""

RECORDING_DEFAULT = {"loop": False}


def defaults():
    return dict(RECORDING_DEFAULT)


def normalize(value):
    loaded = value if isinstance(value, dict) else {}
    loop = loaded.get("loop")
    # "one" is the legacy string form of loop-on; "all" (repeat the whole
    # list) is gone, so it reads back as off.
    return {"loop": loop is True or loop == "one"}
