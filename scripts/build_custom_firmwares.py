#!/usr/bin/env python3
"""One explicit custom-firmware matrix for this MeshCore version branch."""
import argparse
import binascii
from contextlib import contextmanager
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "v1.19.0"
UPSTREAM = "a2921870ce519bc05db29e1a8aa6d717ba19624c"
DEFERRED = {
    "photon-nrf": "Photon-1W nRF BatteryInfo + power-saving repeater: waiting for upstream PowerSaving-v19",
    "rak1w": "RAK10724/RAK3401 + RAK13302 BatteryInfo + power-saving repeater: waiting for upstream PowerSaving-v19",
}
TARGETS = [
    {"key": "washtastic-ble", "group": "washtastic", "environment": "Washtastic_companion_radio_ble", "label": "Washtastic-Companion-BLE", "logging": False, "flash_end": 0xD4000},
    {"key": "washtastic-usb", "group": "washtastic", "environment": "Washtastic_companion_radio_usb", "label": "Washtastic-Companion-USB", "logging": False, "flash_end": 0xD4000},
    {"key": "washtastic-repeater", "group": "washtastic", "environment": "Washtastic_repeater", "label": "Washtastic-Repeater", "logging": False, "flash_end": 0xED000},
    {"key": "washtastic-repeater-logging", "group": "washtastic", "environment": "Washtastic_repeater_logging", "label": "Washtastic-Repeater-logging", "logging": True, "flash_end": 0xED000},
    {"key": "washtastic-room", "group": "washtastic", "environment": "Washtastic_room_server", "label": "Washtastic-Room-Server", "logging": False, "flash_end": 0xED000},
    {"key": "washtastic-room-logging", "group": "washtastic", "environment": "Washtastic_room_server_logging", "label": "Washtastic-Room-Server-logging", "logging": True, "flash_end": 0xED000},
    {"key": "rak4631", "group": "rak4631", "environment": "RAK_4631_batteryinfo_repeater", "label": "RAK4631-BatteryInfo-Repeater", "logging": False, "flash_end": 0xED000},
]


def select_targets(selection):
    if selection == "ready":
        return list(TARGETS)
    if selection == "all":
        if DEFERRED:
            raise ValueError("Full matrix is blocked: " + "; ".join(DEFERRED.values()) + ". Use --targets ready for available targets.")
        return list(TARGETS)
    selected = set()
    for key in selection.split(","):
        if key in DEFERRED:
            raise ValueError(DEFERRED[key])
        found = [item["key"] for item in TARGETS if key in (item["key"], item["group"], item["environment"])]
        if not found:
            raise ValueError(f"Unknown target: {key}")
        selected.update(found)
    return [item for item in TARGETS if item["key"] in selected]


def validate_pair(uf2_path, dfu_path, flash_end):
    """Verify legacy application DFU and UF2 contain exactly the same image."""
    origin = 0x26000
    with zipfile.ZipFile(dfu_path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or archive.testzip() is not None:
            raise ValueError("Duplicate DFU entries or invalid ZIP CRC")
        manifest = json.loads(archive.read("manifest.json"))["manifest"]
        if any(value for key, value in manifest.items() if key not in ("application", "dfu_version")):
            raise ValueError("DFU must be application-only, without bootloader/SoftDevice")
        application = manifest["application"]
        bin_name, dat_name = application["bin_file"], application["dat_file"]
        if set(names) != {"manifest.json", bin_name, dat_name} or any("/" in n or "\\" in n for n in names):
            raise ValueError("Unexpected DFU archive layout")
        app, dat = archive.read(bin_name), archive.read(dat_name)
    if len(dat) < 12:
        raise ValueError("Missing legacy DFU init packet")
    device, _, _, count = struct.unpack_from("<HHIH", dat)
    if device != 82 or len(dat) != 12 + 2 * count:
        raise ValueError("Invalid nRF52840 init packet")
    fwids = list(struct.unpack_from(f"<{count}H", dat, 10))
    crc = struct.unpack_from("<H", dat, 10 + 2 * count)[0]
    if fwids != [0xB6]:
        raise ValueError("Wrong SoftDevice FWID: expected S140 6.1.1 (0x00B6)")
    if binascii.crc_hqx(app, 0xFFFF) != crc:
        raise ValueError("DFU application CRC16 mismatch")
    init = application.get("init_packet_data", {})
    if init.get("softdevice_req", fwids) != fwids or init.get("firmware_crc16", crc) != crc:
        raise ValueError("DFU init packet and manifest disagree")
    if len(app) < 8 or origin + len(app) > flash_end:
        raise ValueError("Application exceeds target linker boundaries")
    stack, reset = struct.unpack_from("<2I", app)
    if not (0x20000000 <= stack <= 0x20040000 and stack % 8 == 0 and reset & 1
            and origin <= reset - 1 < origin + len(app)):
        raise ValueError("Invalid application vectors")
    uf2 = Path(uf2_path).read_bytes()
    if not uf2 or len(uf2) % 512:
        raise ValueError("Invalid UF2 size")
    blocks = len(uf2) // 512
    if blocks != (len(app) + 255) // 256:
        raise ValueError("UF2 has missing or unexplained extra blocks")
    payload = bytearray()
    for index in range(blocks):
        block = uf2[index * 512:(index + 1) * 512]
        m0, m1, flags, address, length, number, total, family = struct.unpack_from("<8I", block)
        trailer = struct.unpack_from("<I", block, 508)[0]
        if (m0, m1, trailer) != (0x0A324655, 0x9E5D5157, 0x0AB16F30):
            raise ValueError("Invalid UF2 magic")
        if flags != 0x2000 or family != 0xADA52840 or number != index or total != blocks:
            raise ValueError("Invalid UF2 flags/family/block metadata")
        if address != origin + 256 * index or length != 256 or address + length > flash_end:
            raise ValueError("Invalid UF2 application address or payload size")
        payload.extend(block[32:288])
    if payload[:len(app)] != app:
        raise ValueError("UF2 and DFU application payloads differ")
    return {"application_bytes": len(app), "uf2_blocks": blocks,
            "application_origin": hex(origin), "flash_end": hex(flash_end),
            "softdevice_fwid": "0x00b6", "uf2_family": "0xada52840"}


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run_logged(command, log):
    with Path(log).open("a") as stream:
        stream.write("$ " + " ".join(command) + "\n")
        stream.flush()
        result = subprocess.run(command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        print("\n".join(Path(log).read_text(errors="replace").splitlines()[-45:]), flush=True)
    return result.returncode


def build_one(target, output):
    """Caller must hold the PlatformIO lease through this complete operation."""
    output = Path(output)
    environment = target["environment"]
    receipt_dir = output / "receipts" / environment
    receipt_dir.mkdir(parents=True, exist_ok=False)
    firmware = output / "firmware"
    firmware.mkdir(parents=True, exist_ok=True)
    log = receipt_dir / "build.log"
    for command in (["pio", "run", "-e", environment],
                    ["pio", "run", "-e", environment, "-t", "create_uf2"]):
        if run_logged(command, log):
            raise RuntimeError(f"PlatformIO failed for {environment}; see {log}")
    build = ROOT / ".pio" / "build" / environment
    prefix = target["label"] + "-" + VERSION
    files = []
    for extension in ("zip", "uf2", "hex", "elf"):
        source = build / ("firmware." + extension)
        destination = (firmware if extension in ("zip", "uf2") else receipt_dir) / (prefix + "." + extension)
        if destination.exists():
            raise ValueError(f"Refusing to replace retained artifact: {destination}")
        shutil.copy2(source, destination)
        if sha256(source) != sha256(destination):
            raise ValueError(f"Artifact copy mismatch: {destination.name}")
        files.append(destination)
    dfu, uf2 = firmware / (prefix + ".zip"), firmware / (prefix + ".uf2")
    validation = validate_pair(uf2, dfu, target["flash_end"])
    with zipfile.ZipFile(dfu) as archive:
        app_name = json.loads(archive.read("manifest.json"))["manifest"]["application"]["bin_file"]
        app = archive.read(app_name)
    if VERSION.encode() not in app:
        raise ValueError(f"Expected {VERSION} runtime version is missing in {environment}")
    for marker in (b"score=%d time=%d", b" RAW: "):
        if (marker in app) != target["logging"]:
            raise ValueError(f"Logging marker does not match target policy: {environment}")
    if (b"battery=%.2fv %d%% temp=%.1fF" in app) != (target["group"] == "rak4631"):
        raise ValueError(f"BatteryInfo marker does not match target policy: {environment}")
    # Retention and format validation finish before another PlatformIO command.
    if run_logged(["pio", "pkg", "list", "-e", environment], receipt_dir / "dependencies.log"):
        raise RuntimeError(f"Cannot capture resolved dependencies for {environment}")
    record = {**target, **validation, "hardware_tested": False,
              "files": {str(path.relative_to(output)): {"sha256": sha256(path), "bytes": path.stat().st_size}
                        for path in files}}
    (receipt_dir / "receipt.json").write_text(json.dumps(record, indent=2) + "\n")
    return record


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode().strip()


def source_files():
    paths = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT)
    result = {}
    for name in sorted(set(paths.decode().split("\0")) - {""}):
        path = ROOT / name
        if path.is_symlink():
            result[name] = {"symlink": os.readlink(path)}
        elif path.is_file():
            result[name] = {"sha256": sha256(path), "mode": path.stat().st_mode & 0o777}
        else:
            raise ValueError(f"Source path is not a regular file or link: {name}")
    return result


@contextmanager
def platformio_lease():
    core = Path(os.environ.get("PLATFORMIO_CORE_DIR", Path.home() / ".platformio"))
    core.mkdir(parents=True, exist_ok=True)
    with (core / ".custom-firmware-build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def build_targets(selected, output, allow_dirty=False):
    output = Path(output).resolve()
    if output == ROOT or ROOT in output.parents:
        raise ValueError("Output must be outside the source worktree")
    if output.exists():
        raise ValueError("Output already exists; choose a new directory (nothing will be deleted)")
    if (ROOT / "platformio.local.ini").exists():
        raise ValueError("Remove local PlatformIO overrides before a recorded matrix build")
    for key in ("PLATFORMIO_BUILD_FLAGS", "PLATFORMIO_BUILD_SRC_FILTER", "PLATFORMIO_BUILD_DIR", "PLATFORMIO_LIBDEPS_DIR"):
        if os.environ.get(key):
            raise ValueError(f"Unrecorded environment override is not allowed: {key}")
    dirty = bool(git("status", "--porcelain"))
    if dirty and not allow_dirty:
        raise ValueError("Source is dirty; commit first, or explicitly use --allow-dirty for a local candidate")
    if subprocess.run(["git", "merge-base", "--is-ancestor", UPSTREAM, "HEAD"], cwd=ROOT).returncode:
        raise ValueError("Source is not based on the recorded upstream release commit")
    with platformio_lease():
        source = source_files()
        output.mkdir(parents=True, exist_ok=False)
        source_bytes = (json.dumps(source, sort_keys=True, indent=2) + "\n").encode()
        (output / "source-manifest.json").write_bytes(source_bytes)
        # A full tracked/untracked source snapshot makes dirty-candidate provenance
        # honest and recoverable; ignored .pio, caches and local config are excluded.
        with (output / "source.tar.gz").open("wb") as raw:
            with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed:
                with tarfile.open(fileobj=compressed, mode="w") as archive:
                    for name in source:
                        info = archive.gettarinfo(str(ROOT / name), arcname=name)
                        info.uid = info.gid = 0
                        info.uname = info.gname = ""
                        info.mtime = 0
                        if info.isfile():
                            with (ROOT / name).open("rb") as stream:
                                archive.addfile(info, stream)
                        else:
                            archive.addfile(info)
        records = []
        manifest = {"version": VERSION, "upstream_commit": UPSTREAM, "source_commit": git("rev-parse", "HEAD"),
                    "source_dirty": dirty, "source_manifest_sha256": hashlib.sha256(source_bytes).hexdigest(),
                    "platformio": subprocess.check_output(["pio", "--version"], text=True).strip(),
                    "requested_environments": [item["environment"] for item in selected],
                    "deferred": DEFERRED, "hardware_tested": False, "complete": False, "builds": records}
        manifest_path = output / "build-manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
        for target in selected:
            if source_files() != source:
                raise ValueError("Source changed during the matrix; refusing mixed-revision firmware")
            print(f"Building and retaining {target['environment']} ...", flush=True)
            records.append(build_one(target, output))
            if source_files() != source:
                raise ValueError("Source changed during the build; retained candidate is incomplete")
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
            print(f"Validated {target['environment']}: {records[-1]['application_bytes']} application bytes", flush=True)
        manifest["complete"] = True
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
        (output / "README.txt").write_text(
            "MeshCore " + VERSION + " custom firmware\n\n"
            "Upload the BOARD/ROLE's intact application DFU .zip from firmware/ to the MeshCore custom flasher.\n"
            "Do not upload this directory, a source archive, .hex, .elf or .uf2 to the browser.\n"
            "The matching .uf2 is for a compatible bootloader drive only. No bootloader/SoftDevice is replaced.\n"
            "Washtastic: six standard flavors, with packet logging only in -logging files.\n"
            "RAK4631: BatteryInfo-only repeater; battery estimate and chip temperature in Fahrenheit.\n"
            "Photon nRF and RAK1W power-saving builds are DEFERRED until upstream PowerSaving-v19.\n"
            "No physical flashing, RF, current-draw or battery calibration testing is claimed.\n"
            "See source.tar.gz docs/custom-firmwares.md and build-manifest.json for exact provenance.\n")
        files = sorted(path for path in output.rglob("*") if path.is_file())
        (output / "SHA256SUMS.txt").write_text("".join(f"{sha256(path)}  {path.relative_to(output)}\n" for path in files))
        for path in files:
            if not path.stat().st_size:
                raise ValueError(f"Empty retained file: {path}")
        print(f"Completed and retained {len(records)} targets in {output}", flush=True)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", default="ready", help="ready, all, a board group, or comma-separated target keys/environments")
    parser.add_argument("--plan", action="store_true", help="Print selected and deferred targets as JSON; never compile")
    parser.add_argument("--output", type=Path, help="New artifact directory outside this source worktree")
    parser.add_argument("--allow-dirty", action="store_true", help="Permit an explicitly local candidate; retain complete source snapshot")
    args = parser.parse_args()
    try:
        selected = select_targets(args.targets)
    except ValueError as exc:
        parser.error(str(exc))
    if args.plan:
        print(json.dumps({"version": VERSION, "upstream_commit": UPSTREAM, "selected": selected, "deferred": DEFERRED}, indent=2))
        return
    if args.output is None:
        parser.error("--output is required unless --plan is used")
    try:
        build_targets(selected, args.output, args.allow_dirty)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Build failed: {exc}\n")


if __name__ == "__main__":
    main()
