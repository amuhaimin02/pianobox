"""First-run setup progress for the Hub."""

SETUP_DEFAULT = {"complete": False}


def defaults():
    return dict(SETUP_DEFAULT)


def normalize(value):
    if not isinstance(value, dict) or type(value.get("complete")) is not bool:
        return defaults()
    return {"complete": value["complete"]}


def parse(changes):
    if not isinstance(changes, dict) or set(changes) != {"complete"}:
        raise ValueError("The setup step couldn’t be saved. Try again.")
    if type(changes["complete"]) is not bool:
        raise ValueError("The setup step couldn’t be saved. Try again.")
    return changes
