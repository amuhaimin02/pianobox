#!/usr/bin/env python3
"""Bluetooth pairing agent for PianoBox.

Replaces bluez-tools' bt-agent, whose callbacks prompt on stdin; under
systemd stdin is /dev/null, so every pairing request was rejected. This
agent instead accepts a request only while the Hub's pairing window is
open (adapter pairable) or for a device the box has already paired with.
"""

import signal
import sys

try:
    import dbus
    import dbus.service
except ImportError:  # Not installed off the box; the policy helpers still load.
    dbus = None

try:
    from gi.repository import GLib
except ImportError:
    GLib = None

AGENT_PATH = "/org/pianobox/bluetooth_agent"
AGENT_INTERFACE = "org.bluez.Agent1"
MANAGER_INTERFACE = "org.bluez.AgentManager1"
ADAPTER_INTERFACE = "org.bluez.Adapter1"
DEVICE_INTERFACE = "org.bluez.Device1"
OBJECT_MANAGER = "org.freedesktop.DBus.ObjectManager"
PROPERTIES = "org.freedesktop.DBus.Properties"
BLUEZ = "org.bluez"
LEGACY_PIN = "0000"


def pairing_allowed(pairable, paired):
    return bool(paired or pairable)


def _properties(bus, path, interface):
    try:
        proxy = bus.get_object(BLUEZ, path, introspect=False)
        return proxy.get_dbus_method("GetAll", PROPERTIES)(interface)
    except dbus.DBusException:
        return {}


def _paired(bus, device):
    return bool(_properties(bus, device, DEVICE_INTERFACE).get("Paired", False))


def _pairable(bus):
    try:
        proxy = bus.get_object(BLUEZ, "/", introspect=False)
        objects = proxy.get_dbus_method("GetManagedObjects", OBJECT_MANAGER)()
    except dbus.DBusException:
        return False
    return any(
        ADAPTER_INTERFACE in interfaces
        and bool(interfaces[ADAPTER_INTERFACE].get("Pairable", False))
        for interfaces in objects.values()
    )


if dbus is not None:

    class BluetoothAgent(dbus.service.Object):
        def __init__(self, bus, reregister=None):
            super().__init__(bus, AGENT_PATH)
            self._bus = bus
            self._reregister = reregister

        def _accept(self, device):
            return pairing_allowed(_pairable(self._bus), _paired(self._bus, device))

        def _require(self, device):
            if not self._accept(device):
                raise dbus.DBusException(
                    "Pairing rejected", "org.bluez.Error.Rejected")

        @dbus.service.method(AGENT_INTERFACE, in_signature="", out_signature="")
        def Release(self):
            print("Bluetooth pairing agent released; registering again.", flush=True)
            if self._reregister is not None:
                self._reregister()

        @dbus.service.method(AGENT_INTERFACE, in_signature="o", out_signature="")
        def RequestAuthorization(self, device):
            self._require(device)

        @dbus.service.method(AGENT_INTERFACE, in_signature="ou", out_signature="")
        def RequestConfirmation(self, device, passkey):
            print(f"Bluetooth pairing confirmation {passkey:06d} for {device}.", flush=True)
            self._require(device)

        @dbus.service.method(AGENT_INTERFACE, in_signature="os", out_signature="")
        def AuthorizeService(self, device, uuid):
            self._require(device)

        @dbus.service.method(AGENT_INTERFACE, in_signature="o", out_signature="s")
        def RequestPinCode(self, device):
            self._require(device)
            return LEGACY_PIN

        @dbus.service.method(AGENT_INTERFACE, in_signature="o", out_signature="u")
        def RequestPasskey(self, device):
            self._require(device)
            return 0

        @dbus.service.method(AGENT_INTERFACE, in_signature="os", out_signature="")
        def DisplayPinCode(self, device, pincode):
            print(f"Bluetooth PIN {pincode} requested by {device}.", flush=True)
            self._require(device)

        @dbus.service.method(AGENT_INTERFACE, in_signature="ouq", out_signature="")
        def DisplayPasskey(self, device, passkey, entered):
            print(f"Bluetooth passkey {passkey:06d} ({entered} entered) for {device}.",
                  flush=True)
            self._require(device)

        @dbus.service.method(AGENT_INTERFACE, in_signature="", out_signature="")
        def Cancel(self):
            pass

else:
    BluetoothAgent = None


def main():
    if dbus is None or GLib is None:
        print("The Bluetooth pairing agent needs python3-dbus and python3-gi.",
              file=sys.stderr, flush=True)
        return 1
    from dbus.mainloop.glib import DBusGMainLoop

    DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    loop = GLib.MainLoop()

    def register():
        try:
            manager = bus.get_object(BLUEZ, "/org/bluez", introspect=False)
            register_agent = manager.get_dbus_method("RegisterAgent", MANAGER_INTERFACE)
            try:
                register_agent(dbus.ObjectPath(AGENT_PATH), "NoInputNoOutput")
            except dbus.DBusException as error:
                if error.get_dbus_name() != "org.bluez.Error.AlreadyExists":
                    raise
            request_default = manager.get_dbus_method(
                "RequestDefaultAgent", MANAGER_INTERFACE)
            request_default(dbus.ObjectPath(AGENT_PATH))
        except dbus.DBusException as error:
            print(f"Bluetooth pairing agent registration failed: {error}",
                  file=sys.stderr, flush=True)
            return True
        print("Bluetooth pairing agent registered.", flush=True)
        return False

    BluetoothAgent(bus, reregister=lambda: GLib.timeout_add(1000, register))
    if register():
        GLib.timeout_add(2000, register)

    def stop():
        loop.quit()
        return False

    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, stop)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, stop)
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
