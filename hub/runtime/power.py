"""Idle audio sleep preference."""

SLEEP_MINUTES = (0, 15, 30, 60, 120)
POWER_DEFAULT = {"sleep_minutes": 0}


def defaults():
    return dict(POWER_DEFAULT)


def normalize(value):
    if not isinstance(value, dict):
        return defaults()
    minutes = value.get("sleep_minutes")
    if type(minutes) is not int or minutes not in SLEEP_MINUTES:
        return defaults()
    return {"sleep_minutes": minutes}


def parse(changes):
    if not isinstance(changes, dict) or set(changes) != {"sleep_minutes"}:
        raise ValueError("Choose how long to wait before audio sleeps.")
    minutes = changes["sleep_minutes"]
    if type(minutes) is not int or minutes not in SLEEP_MINUTES:
        raise ValueError("That idle sleep time isn’t valid. Refresh the page and try again.")
    return {"sleep_minutes": minutes}
