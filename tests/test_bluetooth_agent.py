"""Tests for the PianoBox Bluetooth pairing agent's acceptance policy."""

import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "bluetooth_agent.py"
SPEC = importlib.util.spec_from_file_location("pianobox_bluetooth_agent", SCRIPT)
agent_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(agent_module)


class PairingPolicyTest(unittest.TestCase):
    def test_accepts_only_while_pairable_or_already_paired(self):
        self.assertTrue(agent_module.pairing_allowed(pairable=True, paired=False))
        self.assertTrue(agent_module.pairing_allowed(pairable=False, paired=True))
        self.assertTrue(agent_module.pairing_allowed(pairable=True, paired=True))
        self.assertFalse(agent_module.pairing_allowed(pairable=False, paired=False))

    def test_legacy_pin_is_0000(self):
        self.assertEqual(agent_module.LEGACY_PIN, "0000")


class AgentMethodsTest(unittest.TestCase):
    """Exercise the D-Bus callbacks against a fake bus (Linux with python3-dbus)."""

    def setUp(self):
        if agent_module.BluetoothAgent is None:
            self.skipTest("python3-dbus is not installed")

    def _agent(self, pairable, paired):
        class Proxy:
            def __init__(self, path):
                self.path = path

            def get_dbus_method(self, method, interface):
                if method == "GetAll":
                    return lambda name: {"Paired": paired}
                return lambda: {
                    "/org/bluez/hci0": {
                        agent_module.ADAPTER_INTERFACE: {"Pairable": pairable}}}

        class Bus:
            def get_object(self, service, path, introspect=False):
                return Proxy(path)

        agent = object.__new__(agent_module.BluetoothAgent)
        agent._bus = Bus()
        agent._reregister = None
        return agent

    def test_authorization_follows_policy(self):
        dbus = agent_module.dbus
        self._agent(pairable=True, paired=False).RequestAuthorization("/org/bluez/hci0/dev_X")
        self._agent(pairable=False, paired=True).RequestAuthorization("/org/bluez/hci0/dev_X")
        with self.assertRaises(dbus.DBusException) as raised:
            self._agent(pairable=False, paired=False).RequestAuthorization(
                "/org/bluez/hci0/dev_X")
        self.assertEqual(raised.exception.get_dbus_name(), "org.bluez.Error.Rejected")

    def test_pin_and_passkey_answers(self):
        agent = self._agent(pairable=True, paired=False)
        self.assertEqual(agent.RequestPinCode("/org/bluez/hci0/dev_X"), "0000")
        self.assertEqual(agent.RequestPasskey("/org/bluez/hci0/dev_X"), 0)

    def test_confirmation_and_service_authorization(self):
        agent = self._agent(pairable=False, paired=True)
        agent.RequestConfirmation("/org/bluez/hci0/dev_X", 123456)
        agent.AuthorizeService("/org/bluez/hci0/dev_X", "1101")


if __name__ == "__main__":
    unittest.main()
