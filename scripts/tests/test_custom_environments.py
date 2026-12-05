import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
WASHTASTIC = (
    "Washtastic_companion_radio_ble", "Washtastic_companion_radio_usb",
    "Washtastic_repeater", "Washtastic_repeater_logging",
    "Washtastic_room_server", "Washtastic_room_server_logging",
)


class CustomEnvironmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run(["pio", "project", "config", "--json-output"], cwd=ROOT,
                                check=True, capture_output=True, text=True)
        cls.config = {name: dict(options) for name, options in json.loads(result.stdout)}

    def test_custom_targets_are_separate_and_capabilities_do_not_leak(self):
        for name in WASHTASTIC:
            with self.subTest(environment=name):
                self.assertTrue("env:" + name in self.config, f"Missing dedicated environment: {name}")
                config = self.config["env:" + name]
                flags = " ".join(config["build_flags"])
                self.assertIn("-D P_LORA_EN=2", flags)
                self.assertIn("-D SX126X_RXEN=RADIOLIB_NC", flags)
                self.assertIn("-D WASHTASTIC_E22P=1", flags)
                self.assertNotIn("ENABLE_BATTERY_INFO_ADVERT", flags)
                self.assertNotIn("ENABLE_RX_POWERSAVING", flags)
                self.assertNotIn("RXPowerSaving", flags)
                self.assertEqual("MESH_PACKET_LOGGING=1" in flags, name.endswith("_logging"))
                linker = config["board_build.ldscript"]
                self.assertEqual(linker, "boards/nrf52840_s140_v6_extrafs.ld" if "companion" in name
                                 else "boards/nrf52840_s140_v6.ld")
                self.assertIn("v1.19.0", flags)
        self.assertTrue("env:RAK_4631_batteryinfo_repeater" in self.config, "Missing BatteryInfo-only RAK4631 environment")
        rak = self.config["env:RAK_4631_batteryinfo_repeater"]
        flags = " ".join(rak["build_flags"])
        self.assertIn("-D ENABLE_BATTERY_INFO_ADVERT=1", flags)
        self.assertNotIn("ENABLE_RX_POWERSAVING", flags)
        self.assertNotIn("P_LORA_EN=2", flags)
        base = self.config["env:RAK_4631_repeater"]
        self.assertEqual(rak["lib_deps"], base["lib_deps"])
        self.assertEqual(rak["build_src_filter"], base["build_src_filter"])
        for name in ("ProMicro_repeater", "ProMicro_companion_radio_ble", "RAK_4631_repeater"):
            flags = " ".join(self.config["env:" + name]["build_flags"])
            self.assertNotIn("ENABLE_BATTERY_INFO_ADVERT", flags)
            self.assertNotIn("P_LORA_EN=2", flags)


if __name__ == "__main__":
    unittest.main()
