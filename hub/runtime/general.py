"""General preferences for the Hub and live performance view."""

GENERAL_DEFAULT = {"keyboard": True, "chords": True, "cues": True}
SETTING_KEYS = ("keyboard", "chords", "cues")


def defaults():
    return dict(GENERAL_DEFAULT)


def normalize(value):
    if (not isinstance(value, dict)
            or type(value.get("keyboard")) is not bool
            or type(value.get("chords")) is not bool):
        return defaults()
    cues = value.get("cues", True)
    if type(cues) is not bool:
        return defaults()
    return {"keyboard": value["keyboard"], "chords": value["chords"], "cues": cues}


def parse(changes):
    if not isinstance(changes, dict) or not changes or set(changes) - set(SETTING_KEYS):
        raise ValueError("Those settings aren’t valid. Refresh and try again.")
    parsed = {}
    for key in SETTING_KEYS:
        if key not in changes:
            continue
        if type(changes[key]) is not bool:
            raise ValueError("Those settings aren’t valid. Refresh and try again.")
        parsed[key] = changes[key]
    return parsed
