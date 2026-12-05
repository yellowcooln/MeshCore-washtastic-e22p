import binascii
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/build_custom_firmwares.py"


def builder():
    spec = importlib.util.spec_from_file_location("custom_builder", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class BuilderPlanTests(unittest.TestCase):
    def test_ready_plan_covers_matrix_and_reports_deferred_targets(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "--plan", "--targets", "ready"],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = json.loads(result.stdout)
        self.assertEqual(plan["version"], "v1.19.0")
        self.assertEqual(len(plan["selected"]), 7)
        self.assertEqual({item["environment"] for item in plan["selected"]}, {
            "Washtastic_companion_radio_ble", "Washtastic_companion_radio_usb",
            "Washtastic_repeater", "Washtastic_repeater_logging",
            "Washtastic_room_server", "Washtastic_room_server_logging",
            "RAK_4631_batteryinfo_repeater",
        })
        self.assertEqual(set(plan["deferred"]), {"photon-nrf", "rak1w"})
        self.assertEqual(sum(item["logging"] for item in plan["selected"]), 2)


    def test_selection_rejects_deferred_and_unknown_without_partial_build(self):
        module = builder()
        for selection in ("all", "photon-nrf", "rak1w", "washtastic,photon-nrf", "unknown", ""):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                module.select_targets(selection)
        self.assertEqual(len(module.select_targets("washtastic,washtastic-ble")), 6)
        self.assertEqual(len(module.select_targets("rak4631")), 1)


class ApplicationPairTests(unittest.TestCase):
    # Synthetic payload; manifest/.dat shape is grounded in the retained real
    # ProMicro v18 application DFU ZIP. This is not hardware or build evidence.
    def make_pair(self, path, fwid=0xB6):
        app = struct.pack("<2I", 0x20040000, 0x26009) + bytes(range(256)) + b"v1.19.0\0battery=%.2fv %d%% temp=%.1fF\0"
        crc = binascii.crc_hqx(app, 0xFFFF)
        dat = struct.pack("<HHIHHH", 82, 0xFFFF, 0xFFFFFFFF, 1, fwid, crc)
        manifest = {"manifest": {"application": {"bin_file": "firmware.bin", "dat_file": "firmware.dat",
                    "init_packet_data": {"softdevice_req": [fwid], "firmware_crc16": crc}}, "dfu_version": 0.5}}
        dfu = path / "app.zip"
        with zipfile.ZipFile(dfu, "w") as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            archive.writestr("firmware.bin", app)
            archive.writestr("firmware.dat", dat)
        blocks = []
        count = (len(app) + 255) // 256
        for index in range(count):
            block = bytearray(512)
            struct.pack_into("<8I", block, 0, 0x0A324655, 0x9E5D5157, 0x2000,
                             0x26000 + index * 256, 256, index, count, 0xADA52840)
            block[32:288] = app[index * 256:(index + 1) * 256].ljust(256, b"\xff")
            struct.pack_into("<I", block, 508, 0x0AB16F30)
            blocks.append(block)
        uf2 = path / "app.uf2"
        uf2.write_bytes(b"".join(blocks))
        return uf2, dfu, app

    def test_validator_accepts_only_exact_application_pair(self):
        module = builder()
        self.assertTrue(hasattr(module, "validate_pair"), "Application-pair validation is missing")
        with tempfile.TemporaryDirectory(prefix="hermes-verify-", dir=os.environ.get("TMPDIR")) as tmp:
            uf2, dfu, app = self.make_pair(Path(tmp))
            result = module.validate_pair(uf2, dfu, 0xED000)
            self.assertEqual(result["application_bytes"], len(app))
            self.assertEqual(result["softdevice_fwid"], "0x00b6")
            original = uf2.read_bytes()
            for offset in (0, 8, 12, 16, 20, 24, 28, 40, 508):
                damaged = bytearray(original)
                damaged[offset] ^= 1
                uf2.write_bytes(damaged)
                with self.subTest(offset=offset), self.assertRaises(ValueError):
                    module.validate_pair(uf2, dfu, 0xED000)
            uf2.write_bytes(original)
            with self.assertRaises(ValueError):
                module.validate_pair(uf2, dfu, 0x26100)
            uf2, dfu, _ = self.make_pair(Path(tmp), 0x123)
            with self.assertRaises(ValueError):
                module.validate_pair(uf2, dfu, 0xED000)


class BuildExecutionTests(ApplicationPairTests):
    def test_existing_or_in_tree_output_is_never_overwritten(self):
        module = builder()
        for output in (ROOT, ROOT / "out", ROOT.parent):
            with self.subTest(path=output), self.assertRaises(ValueError):
                module.build_targets(module.select_targets("rak4631"), output)

    def test_real_command_failure_is_logged_and_returned(self):
        module = builder()
        with tempfile.TemporaryDirectory(prefix="hermes-verify-", dir=os.environ.get("TMPDIR")) as tmp:
            log = Path(tmp) / "command.log"
            result = module.run_logged([sys.executable, "-c", "print('intentional failure fixture'); raise SystemExit(7)"], log)
            self.assertEqual(result, 7)
            self.assertIn("intentional failure fixture", log.read_text())
        files = module.source_files()
        self.assertEqual(files["src/helpers/BatteryInfoAdvert.h"]["sha256"], module.sha256(ROOT / "src/helpers/BatteryInfoAdvert.h"))

    def test_build_retains_and_validates_before_returning(self):
        from unittest.mock import patch
        module = builder()
        self.assertTrue(hasattr(module, "build_one"), "Build-and-retain entrypoint is missing")
        with tempfile.TemporaryDirectory(prefix="hermes-verify-", dir=os.environ.get("TMPDIR")) as tmp:
            path = Path(tmp)
            source, output = path / "source", path / "output"
            source.mkdir(); output.mkdir()
            target = dict(module.select_targets("rak4631")[0])
            build = source / ".pio/build" / target["environment"]
            build.mkdir(parents=True)
            uf2, dfu, _ = self.make_pair(build)
            (build / "firmware.uf2").write_bytes(uf2.read_bytes())
            (build / "firmware.zip").write_bytes(dfu.read_bytes())
            for ext in ("elf", "hex"):
                (build / ("firmware." + ext)).write_bytes(b"fixture")
            commands = []
            def runner(command, log):
                commands.append(command)
                Path(log).write_text("synthetic command boundary\n")
                return 0
            with patch.object(module, "ROOT", source), patch.object(module, "run_logged", runner):
                result = module.build_one(target, output)
            self.assertEqual(result["environment"], target["environment"])
            self.assertEqual(len(list((output / "firmware").glob("*.zip"))), 1)
            self.assertEqual(len(list((output / "firmware").glob("*.uf2"))), 1)
            self.assertEqual(len(commands), 3)
            with patch.object(module, "ROOT", source), patch.object(module, "run_logged", lambda *args: 7):
                with self.assertRaises(RuntimeError):
                    module.build_one(target, path / "failed-output")


if __name__ == "__main__":
    unittest.main()
