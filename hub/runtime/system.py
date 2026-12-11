"""System information and power controls for the Hub."""

import ipaddress
import platform
import shutil
import socket
import subprocess
import time
from pathlib import Path

VERSION_FILE = Path(__file__).resolve().parents[2] / "VERSION"
UNITS = ("pianobox-engine.service", "pianobox-worker.service", "pianobox-hub.service")


class SystemControlError(RuntimeError):
    """The appliance cannot perform a system action."""


def _read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def _version():
    return _read(VERSION_FILE) or "unknown"


def _model():
    model = _read("/proc/device-tree/model").replace("\x00", "").strip()
    if model:
        return model
    product = _read("/sys/class/dmi/id/product_name")
    version = _read("/sys/class/dmi/id/product_version")
    if product and version:
        return product + " " + version
    return product or platform.machine() or "Unknown"


def _os():
    values = {}
    for line in _read("/etc/os-release").splitlines():
        key, separator, value = line.partition("=")
        if separator:
            values[key] = value.strip().strip('"')
    return values.get("PRETTY_NAME") or values.get("NAME") or platform.system() or "Unknown"


def _uptime():
    value = _read("/proc/uptime").split()
    try:
        return max(0, int(float(value[0])))
    except (IndexError, ValueError):
        return 0


def _addresses():
    values = []
    try:
        result = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2)
        if result.returncode == 0:
            values.extend(result.stdout.split())
    except (OSError, subprocess.TimeoutExpired):
        pass
    if not values:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None):
                values.append(info[4][0])
        except OSError:
            pass
    addresses = []
    for value in values:
        value = value.split("%", 1)[0]
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            continue
        if address.is_loopback or value in addresses:
            continue
        addresses.append(value)
    return sorted(addresses, key=lambda value: ":" in value)


def available():
    return bool(shutil.which("systemctl")) and Path("/run/systemd/system").is_dir()


def _run(*arguments):
    if not available():
        raise SystemControlError("Restart and shut down aren’t available on this device.")
    try:
        result = subprocess.run(["systemctl", "--no-block", "--no-ask-password", *arguments],
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SystemControlError("The computer couldn’t be controlled.") from error
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise SystemControlError(message or "That action couldn’t be started. Try again.")


def restart():
    _run("restart", *UNITS)


def reboot():
    _run("reboot")


def shutdown():
    _run("poweroff")


_static_info = None
_addresses_cache = ([], 0.0)


def _static():
    global _static_info
    if _static_info is None:
        _static_info = {
            "version": _version(),
            "hostname": socket.gethostname(),
            "model": _model(),
            "os": _os(),
            "kernel": platform.release() or "Unknown",
        }
    return _static_info


def _addresses_cached():
    global _addresses_cache
    now = time.monotonic()
    if now >= _addresses_cache[1]:
        _addresses_cache = (_addresses(), now + 30)
    return list(_addresses_cache[0])


def info():
    return _static() | {
        "uptime": _uptime(),
        "addresses": _addresses_cached(),
        "control": available(),
    }
