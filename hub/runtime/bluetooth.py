"""Bluetooth adapter status, pairing mode, and paired-device controls."""

import re
import threading

try:
    import dbus
except ImportError:  # The Hub tests and non-Bluetooth installs may not have it.
    dbus = None

ADAPTER_NAME = "PianoBox Audio"
PAIRING_SECONDS = 120
BLUEZ = "org.bluez"
ADAPTER_INTERFACE = "org.bluez.Adapter1"
DEVICE_INTERFACE = "org.bluez.Device1"
OBJECT_MANAGER = "org.freedesktop.DBus.ObjectManager"
PROPERTIES = "org.freedesktop.DBus.Properties"
DBUS_TIMEOUT = 2.0
BUS_LOCK = threading.Lock()


class BluetoothError(Exception):
    """A Bluetooth request that could not be completed."""


def _service_error(error):
    names = {
        "org.freedesktop.DBus.Error.ServiceUnknown": "Bluetooth is starting or unavailable.",
        "org.freedesktop.DBus.Error.NoReply": "Bluetooth isn’t responding.",
        "org.freedesktop.DBus.Error.UnknownObject": "That Bluetooth device is no longer available.",
        "org.bluez.Error.NotReady": "Bluetooth is still starting.",
        "org.bluez.Error.Failed": "Bluetooth couldn’t complete that request. Try again.",
        "org.bluez.Error.NotAuthorized": "The Hub doesn’t have permission to use Bluetooth.",
    }
    return names.get(error.get_dbus_name(), "Bluetooth is unavailable.")


def _bus():
    if dbus is None:
        raise BluetoothError("Bluetooth isn’t set up on this device.")
    try:
        return dbus.SystemBus()
    except dbus.exceptions.DBusException as error:
        raise BluetoothError(_service_error(error)) from error


def _call(bus, service, path, interface, method, signature="", args=()):
    try:
        with BUS_LOCK:
            return bus.call_blocking(service, path, interface, method, signature, args,
                                     timeout=DBUS_TIMEOUT)
    except dbus.exceptions.DBusException as error:
        raise BluetoothError(_service_error(error)) from error


def _objects(bus):
    result = _call(bus, BLUEZ, "/", OBJECT_MANAGER, "GetManagedObjects")
    if not isinstance(result, dict):
        raise BluetoothError("Bluetooth isn’t responding. Turn it off and on, then try again.")
    return result


def _adapter(objects):
    for path, interfaces in objects.items():
        properties = interfaces.get(ADAPTER_INTERFACE)
        if properties is not None:
            return str(path), properties
    raise BluetoothError("No Bluetooth adapter was found.")


def _devices(objects, adapter_path):
    devices = []
    for path, interfaces in objects.items():
        properties = interfaces.get(DEVICE_INTERFACE)
        if not properties or str(properties.get("Adapter", "")) != adapter_path:
            continue
        paired = bool(properties.get("Paired", False))
        connected = bool(properties.get("Connected", False))
        if not paired and not connected:
            continue
        address = str(properties.get("Address", ""))
        devices.append({
            "id": address or str(path),
            "name": str(properties.get("Alias") or properties.get("Name") or "Bluetooth device"),
            "paired": paired,
            "connected": connected,
            "path": str(path),
        })
    devices.sort(key=lambda item: (not item["connected"], item["name"].casefold()))
    return devices


def _unavailable(message):
    return {
        "available": False,
        "powered": False,
        "discoverable": False,
        "pairable": False,
        "pairing": False,
        "adapter_name": ADAPTER_NAME,
        "devices": [],
        "connected": None,
        "message": message,
    }


def adapter_available():
    """True when BlueZ has an adapter, even if it is powered off."""
    if dbus is None:
        return False
    try:
        _adapter(_objects(_bus()))
    except BluetoothError:
        return False
    return True


def status():
    if dbus is None:
        return _unavailable("Bluetooth isn’t set up on this device.")
    try:
        bus = _bus()
        objects = _objects(bus)
        adapter_path, adapter = _adapter(objects)
    except BluetoothError as error:
        return _unavailable(str(error))

    devices = _devices(objects, adapter_path)
    connected = next((item for item in devices if item["connected"]), None)
    discoverable = bool(adapter.get("Discoverable", False))
    pairable = bool(adapter.get("Pairable", False))
    powered = bool(adapter.get("Powered", False))
    return {
        "available": True,
        "powered": powered,
        "discoverable": discoverable,
        "pairable": pairable,
        "pairing": discoverable or pairable,
        "adapter_name": str(adapter.get("Alias") or adapter.get("Name") or ADAPTER_NAME),
        "devices": devices,
        "connected": connected,
        "message": "",
    }


def _set(bus, adapter_path, name, value):
    _call(bus, BLUEZ, adapter_path, PROPERTIES, "Set", "ssv",
          (ADAPTER_INTERFACE, name, value))


def start_pairing(seconds=PAIRING_SECONDS):
    if dbus is None:
        raise BluetoothError("Bluetooth isn’t set up on this device.")
    bus = _bus()
    objects = _objects(bus)
    adapter_path, adapter = _adapter(objects)
    if not bool(adapter.get("Powered", False)):
        _set(bus, adapter_path, "Powered", dbus.Boolean(True))
    _set(bus, adapter_path, "DiscoverableTimeout", dbus.UInt32(seconds))
    _set(bus, adapter_path, "PairableTimeout", dbus.UInt32(seconds))
    _set(bus, adapter_path, "Discoverable", dbus.Boolean(True))
    _set(bus, adapter_path, "Pairable", dbus.Boolean(True))
    return status()


def cancel_pairing():
    if dbus is None:
        raise BluetoothError("Bluetooth isn’t set up on this device.")
    bus = _bus()
    objects = _objects(bus)
    adapter_path, _ = _adapter(objects)
    _set(bus, adapter_path, "Discoverable", dbus.Boolean(False))
    _set(bus, adapter_path, "Pairable", dbus.Boolean(False))
    return status()


def set_powered(enabled):
    """Power the adapter on or off without entering pairing mode."""
    if not isinstance(enabled, bool):
        raise BluetoothError("Bluetooth couldn’t be changed. Refresh and try again.")
    if dbus is None:
        raise BluetoothError("Bluetooth isn’t set up on this device.")
    bus = _bus()
    objects = _objects(bus)
    adapter_path, adapter = _adapter(objects)
    if bool(adapter.get("Powered", False)) == enabled:
        return status()
    if enabled:
        _set(bus, adapter_path, "Powered", dbus.Boolean(True))
    else:
        _set(bus, adapter_path, "Discoverable", dbus.Boolean(False))
        _set(bus, adapter_path, "Pairable", dbus.Boolean(False))
        _set(bus, adapter_path, "Powered", dbus.Boolean(False))
    return status()


def disconnect(address):
    """Disconnect a paired device without removing the pairing."""
    if not isinstance(address, str) or not re.fullmatch(r"[0-9A-Fa-f:]{17}", address):
        raise BluetoothError("Choose a paired device.")
    if dbus is None:
        raise BluetoothError("Bluetooth isn’t set up on this device.")
    bus = _bus()
    objects = _objects(bus)
    adapter_path, _ = _adapter(objects)
    device = next((item for item in _devices(objects, adapter_path)
                   if item["id"].lower() == address.lower()), None)
    if device is None:
        raise BluetoothError("That device isn’t paired.")
    if device["connected"]:
        _call(bus, BLUEZ, device["path"], DEVICE_INTERFACE, "Disconnect")
    return status()


def forget(address):
    if not isinstance(address, str) or not re.fullmatch(r"[0-9A-Fa-f:]{17}", address):
        raise BluetoothError("Choose a paired device.")
    if dbus is None:
        raise BluetoothError("Bluetooth isn’t set up on this device.")
    bus = _bus()
    objects = _objects(bus)
    adapter_path, _ = _adapter(objects)
    device = next((item for item in _devices(objects, adapter_path)
                   if item["id"].lower() == address.lower()), None)
    if device is None:
        raise BluetoothError("That device isn’t paired.")
    if device["connected"]:
        try:
            _call(bus, BLUEZ, device["path"], DEVICE_INTERFACE, "Disconnect")
        except BluetoothError:
            pass
    _call(bus, BLUEZ, adapter_path, ADAPTER_INTERFACE, "RemoveDevice", "o",
          (dbus.ObjectPath(device["path"]),))
    return status()
