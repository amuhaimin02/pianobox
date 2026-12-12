#!/usr/bin/env python3
"""Configure BlueZ so PianoBox advertises itself as a Bluetooth speaker.

BlueZ's hostname plugin sets the adapter's major/minor device class from the
machine's DMI chassis type.  On laptop hardware that turns the box into a
"Computer, Laptop" and overrides any runtime hciconfig setting.  The installer
disables that plugin and uses this script to set the identity in main.conf.
Pass --remove to undo only PianoBox's identity when Bluetooth is disabled.
"""

import os
import stat
import sys
import tempfile
from pathlib import Path

SECTION = "General"
# JustWorksRepairing=confirm lets an already-paired device renew a lost bond
# through the agent; the default makes bluetoothd reject that outright.
IDENTITY = (("Name", "PianoBox Audio"), ("Class", "0x200414"),
            ("JustWorksRepairing", "confirm"))


def _section_bounds(lines):
    start = None
    for index, line in enumerate(lines):
        if line.strip() == f"[{SECTION}]":
            start = index
            break
    if start is None:
        return None, None
    end = len(lines)
    for index in range(start + 1, len(lines)):
        stripped = lines[index].strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            end = index
            break
    return start, end


def configure(text):
    """Return main.conf contents with the adapter identity applied."""
    lines = text.splitlines()
    start, end = _section_bounds(lines)
    if start is None:
        lines[0:0] = [f"[{SECTION}]"]
        start, end = 0, 1
    missing = []
    for key, value in IDENTITY:
        found = False
        for index in range(start + 1, end):
            stripped = lines[index].strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.split("=", 1)[0].strip() == key:
                lines[index] = f"{key} = {value}"
                found = True
        if not found:
            missing.append((key, value))
    # Keep the generated keys together, directly below the section header.
    for offset, (key, value) in enumerate(missing):
        lines.insert(start + 1 + offset, f"{key} = {value}")
    return "\n".join(lines).rstrip() + "\n"


def unconfigure(text):
    """Return main.conf contents with PianoBox's adapter identity removed.

    Only matching active values are removed, so a manually chosen name or a
    different Bluetooth class survives a switch to --no-bluetooth.
    """
    lines = text.splitlines()
    start, end = _section_bounds(lines)
    if start is None:
        return text
    values = dict(IDENTITY)
    kept = []
    for index, line in enumerate(lines):
        if start < index < end:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                key, separator, value = stripped.partition("=")
                if (separator and key.strip() in values
                        and value.strip() == values[key.strip()]):
                    continue
        kept.append(line)
    return "\n".join(kept).rstrip() + "\n"


def write_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def main():
    arguments = sys.argv[1:]
    remove = False
    if arguments[:1] == ["--remove"]:
        remove = True
        arguments = arguments[1:]
    if len(arguments) != 1:
        print(f"Usage: {Path(sys.argv[0]).name} [--remove] MAIN_CONF",
              file=sys.stderr)
        return 2
    path = Path(arguments[0])
    original = path.read_text() if path.exists() else ""
    updated = unconfigure(original) if remove else configure(original)
    if updated == original:
        return 0
    write_atomic(path, updated)
    if remove:
        print(f"Removed the PianoBox Bluetooth identity from {path}.")
    else:
        print(f"Configured {path} as a Bluetooth speaker.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
