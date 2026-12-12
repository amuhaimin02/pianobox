"""Exercise the native BLE MIDI bridge with a private, simulated BlueZ bus."""

import contextlib
import ctypes
import socket
import subprocess
import time

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop


ADAPTER = "/org/bluez/hci0"
PEER = f"{ADAPTER}/dev_AA_BB_CC_DD_EE_FF"
ADDRESS = "AA:BB:CC:DD:EE:FF"
OM = "org.freedesktop.DBus.ObjectManager"
PROPERTIES = "org.freedesktop.DBus.Properties"
GATT = "org.bluez.GattManager1"
ADVERTISING = "org.bluez.LEAdvertisingManager1"
ADAPTER_INTERFACE = "org.bluez.Adapter1"
DEVICE_INTERFACE = "org.bluez.Device1"
CHARACTERISTIC = "org.bluez.GattCharacteristic1"
SERVICE = "03b80e5a-ede8-4b33-a751-6ce34ec4c700"


class Adapter(dbus.service.Object):
    def __init__(self, bus):
        super().__init__(bus, ADAPTER)
        self.properties = {"Powered": dbus.Boolean(True), "Pairable": dbus.Boolean(False)}
        self.application = None
        self.advertisement = None

    @dbus.service.method(GATT, in_signature="oa{sv}", sender_keyword="sender")
    def RegisterApplication(self, path, options, sender):
        self.application = (sender, path)

    @dbus.service.method(ADVERTISING, in_signature="oa{sv}", sender_keyword="sender")
    def RegisterAdvertisement(self, path, options, sender):
        self.advertisement = (sender, path)

    @dbus.service.method(ADVERTISING, in_signature="o")
    def UnregisterAdvertisement(self, path):
        assert self.advertisement[1] == path
        self.advertisement = None

    @dbus.service.signal(PROPERTIES, signature="sa{sv}as")
    def PropertiesChanged(self, interface, changed, invalidated):
        pass

    def pairable(self, value):
        self.properties["Pairable"] = dbus.Boolean(value)
        self.PropertiesChanged(ADAPTER_INTERFACE, {"Pairable": self.properties["Pairable"]}, [])


class Bluez(dbus.service.Object):
    def __init__(self, bus):
        super().__init__(bus, "/")
        self.adapter = Adapter(bus)
        self.peer = dbus.service.Object(bus, PEER)
        self.bonded = False

    @dbus.service.method(OM, out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        return {
            ADAPTER: {ADAPTER_INTERFACE: self.adapter.properties, GATT: {}, ADVERTISING: {}},
            PEER: {DEVICE_INTERFACE: {"Address": ADDRESS, "Bonded": dbus.Boolean(self.bonded)}},
        }

    def bond(self):
        self.bonded = True
        msg = dbus.lowlevel.SignalMessage(PEER, PROPERTIES, "PropertiesChanged")
        msg.append(DEVICE_INTERFACE, {"Bonded": dbus.Boolean(True)}, [], signature="sa{sv}as")
        self.connection.send_message(msg)


# dbus-python uses GLib for async dispatch. Pump it while polling the native probe.
iterate = ctypes.CDLL("libglib-2.0.so.0").g_main_context_iteration
iterate.argtypes = [ctypes.c_void_p, ctypes.c_int]
iterate.restype = ctypes.c_int


# The bridge refreshes adapter/advertisement state every 5s while advertising,
# and a switch takes two cycles (unregister, then register).
def wait(check, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while iterate(None, 0):
            pass
        result = check()
        if result:
            return result
        time.sleep(0.025)
    raise AssertionError(f"Timed out waiting for simulated BlueZ: {check}")


@contextlib.contextmanager
def fake_bluez():
    daemon = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address=1"], stdout=subprocess.PIPE, text=True)
    bus = None
    try:
        address = daemon.stdout.readline().strip()
        bus = dbus.bus.BusConnection(address, mainloop=DBusGMainLoop())
        name = dbus.service.BusName("org.bluez", bus=bus, do_not_queue=True)
        yield address, Bluez(name), bus
    finally:
        if bus is not None:
            bus.close()
        daemon.terminate()
        daemon.wait(timeout=5)


def call(bus, owner, path, interface, method, *args):
    result = []
    proxy = bus.get_object(owner, path, introspect=False)
    proxy.get_dbus_method(method, interface)(
        *args, reply_handler=lambda *values: result.append(values), error_handler=result.append)
    wait(lambda: result)
    if isinstance(result[0], dbus.DBusException):
        raise result[0]
    return result[0]


def acquire(bus, application, method, mtu=23):
    owner, path = application
    descriptor, accepted_mtu = call(
        bus, owner, path + "/service/io", CHARACTERISTIC, method,
        dbus.Dictionary({"device": dbus.ObjectPath(PEER), "link": "LE", "mtu": dbus.UInt16(mtu)},
                        signature="sv"))
    assert accepted_mtu == mtu
    return socket.socket(fileno=descriptor.take())


def exercise(state, send, bluez, bus):
    def status():
        return state.engine_status().get("bluetooth_midi", {})

    def wait_note(outbound, note):
        def present():
            try:
                return note in outbound.recv(512)
            except BlockingIOError:
                return False
        wait(present)

    application = wait(lambda: bluez.adapter.application)
    objects, = call(bus, *application, OM, "GetManagedObjects")
    assert objects[application[1] + "/service"]["org.bluez.GattService1"]["UUID"] == SERVICE
    flags = objects[application[1] + "/service/io"]["org.bluez.GattCharacteristic1"]["Flags"]
    assert "notify" in flags and "write-without-response" in flags, flags
    assert not any(flag.startswith("encrypt-") for flag in flags), flags
    wait(lambda: bluez.adapter.advertisement and bluez.adapter.advertisement[1].endswith("_reconnect"))
    bluez.adapter.pairable(True)
    discovery = wait(lambda: bluez.adapter.advertisement and
                     bluez.adapter.advertisement[1].endswith("_discovery") and
                     bluez.adapter.advertisement)
    advertisement, = call(bus, *discovery, PROPERTIES, "GetAll", "org.bluez.LEAdvertisement1")
    assert advertisement["LocalName"] == "PianoBox MIDI"
    assert advertisement["ServiceUUIDs"] == [SERVICE]
    wait(lambda: status().get("pairing"))
    # macOS CoreMIDI subscribes over an unbonded link. The first session
    # checks that path before the simulated device is bonded.
    with acquire(bus, application, "AcquireNotify") as outbound, \
         acquire(bus, application, "AcquireWrite") as inbound:
        outbound.setblocking(False)
        wait(lambda: status().get("sending") and status().get("device") == ADDRESS)
        send("903c64")
        wait_note(outbound, bytes.fromhex("90 3c 64"))
        time.sleep(0.1)
        send("803c00")
        wait_note(outbound, bytes.fromhex("80 3c 00"))
    wait(lambda: not status().get("device") and not status().get("sending"))
    bluez.bond()
    bluez.adapter.pairable(False)
    wait(lambda: bluez.adapter.advertisement and bluez.adapter.advertisement[1].endswith("_reconnect"))
    reconnect, = call(bus, *bluez.adapter.advertisement, PROPERTIES, "GetAll", "org.bluez.LEAdvertisement1")
    assert reconnect["LocalName"] == "PianoBox MIDI"
    assert reconnect["ServiceUUIDs"] == [SERVICE]
    with acquire(bus, application, "AcquireNotify") as outbound, \
         acquire(bus, application, "AcquireWrite") as inbound:
        outbound.setblocking(False)
        wait(lambda: status().get("sending") and status().get("device") == ADDRESS)

        send("peak")
        send("903c64")
        wait_note(outbound, bytes.fromhex("90 3c 64"))
        time.sleep(0.15)
        assert int(send("peak")) <= 150, "the USB keyboard was audible while an app received MIDI"
        send("803c00")
        wait_note(outbound, bytes.fromhex("80 3c 00"))

        inbound.send(bytes.fromhex("80 80 90 3c 64"))
        time.sleep(0.18)
        assert int(send("peak")) > 150, "the remote note did not reach the instrument"
        try:
            assert not outbound.recv(512), "the remote note echoed back to the app"
        except BlockingIOError:
            pass
        inbound.send(bytes.fromhex("80 80 b0 40 7f 80 80 3c 00"))
        time.sleep(0.15)
        assert int(send("peak")) > 150, "the remote sustain pedal did not hold the note"

    wait(lambda: not status().get("device") and not status().get("sending"))
    time.sleep(0.25)
    send("peak")
    time.sleep(0.15)
    assert int(send("peak")) <= 150, "disconnect left a note sustained"
    send("903c64")
    time.sleep(0.15)
    assert int(send("peak")) > 150, "USB keyboard playback did not resume"
    send("803c00")

    with acquire(bus, application, "AcquireNotify"), acquire(bus, application, "AcquireWrite") as inbound:
        wait(lambda: status().get("sending"))
        send("903c64")
        inbound.send(bytes.fromhex("80 80 91 3c 64"))
        time.sleep(0.15)
        assert int(send("peak")) > 150, "the app note did not play"
    wait(lambda: not status().get("device"))
    time.sleep(0.25)
    send("peak")
    time.sleep(0.1)
    assert int(send("peak")) <= 150, "a shared note kept sounding after the app disconnected"
    send("803c00")

    with (acquire(bus, application, "AcquireNotify", mtu=517) as outbound,
          acquire(bus, application, "AcquireWrite", mtu=517) as inbound):
        outbound.setblocking(False)
        wait(lambda: status().get("sending"))
        inbound.send(bytes.fromhex("80 80 90 3c 64"))
        time.sleep(0.15)
        assert int(send("peak")) > 150, "the reconnected app did not play"
        burst = bytes.fromhex("80 80 b0 01 00 ff 01 00") + bytes.fromhex("01 00") * 250
        for _ in range(8):
            inbound.send(burst)
        wait_note(outbound, bytes.fromhex("b0 7b 00"))
        time.sleep(0.25)
        send("peak")
        time.sleep(0.12)
        assert int(send("peak")) <= 150, "a Bluetooth MIDI queue overflow left a stuck note"
        inbound.send(bytes.fromhex("80 80 90 3c 64"))
        time.sleep(0.15)
        assert int(send("peak")) > 150, "the Bluetooth MIDI connection did not recover after an overflow"
