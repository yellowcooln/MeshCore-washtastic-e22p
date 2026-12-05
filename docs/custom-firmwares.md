# Custom MeshCore firmware — v1.19.0

This fork keeps the custom firmware matrix together on **one version branch,
`v1.19.0`**. It starts at the official MeshCore v1.19.0 source commit
`a2921870ce519bc05db29e1a8aa6d717ba19624c`; the companion, repeater and room-server
release tags all identify that source. This branch is not a new tag or release.

Board-specific environments declare capabilities; shared BatteryInfo support is
compiled only when requested. The ordinary upstream environments are retained.
Do not merge an entire old product/PowerSaving branch just to recover one board.
Old branches and published releases are not deleted or replaced by this work.

## Build matrix

| Board | Firmware | Added power saving | State |
| --- | --- | --- | --- |
| Washtastic ProMicro nRF52840 / E22P | Companion BLE | None | Ready |
| Washtastic ProMicro nRF52840 / E22P | Companion USB | None | Ready |
| Washtastic ProMicro nRF52840 / E22P | Repeater | None | Ready |
| Washtastic ProMicro nRF52840 / E22P | Repeater packet logging | None | Ready |
| Washtastic ProMicro nRF52840 / E22P | Room server | None | Ready |
| Washtastic ProMicro nRF52840 / E22P | Room server packet logging | None | Ready |
| Standard RAK4631 / WisBlock SX1262 | BatteryInfo repeater | None | Ready |
| Photon-1W XIAO nRF52840 | BatteryInfo + power-saving repeater only | Required | **Deferred: upstream PowerSaving-v19** |
| RAK10724: RAK3401 + RAK13302 1W | BatteryInfo + power-saving repeater only | Preserve prior implementation | **Deferred: upstream PowerSaving-v19** |

“None” means no added IoTThinks/custom power-saving engine or SX1262 RX duty
cycling. Upstream v1.19's existing MCU-sleep controls and saved settings remain
unchanged. Flashing does not reset a saved `powersaving` setting. Use
`powersaving off` if you want that stock option disabled on a deployed repeater.

Only the two Washtastic logging targets add `MESH_PACKET_LOGGING=1`.
Companions keep their current upstream BLE/USB/debug settings; this does not
inject packet logs into the companion protocol transport. “All builds” here is
the established six-flavor Washtastic release set, not KISS, terminal-chat or
sensor firmware.

The RAK 1W kit is **not** the standard RAK4631. Photon nRF is **not** Photon C6.
Their voltage readers, PA policy and SoftDevice layouts must not be interchanged.
The deferred groups have no pretend buildable environment; adding them requires
a real v19 power-saving integration and its own tests/builds. Keep the prior
Photon MAX17048 signed CRATE percent/hour reporting and the RAK10724 local
stock-sensor/concise-report fixes when those targets are integrated.

## One command to build the ready set

Install Python 3.11+ and PlatformIO (this workflow was developed with 6.1.19).
Run from a checkout of this version branch:

```sh
python3 scripts/build_custom_firmwares.py --plan --targets ready
python3 scripts/build_custom_firmwares.py --targets ready --output ../meshcore-v19-build
```

Use a **new output directory outside the checkout**. The builder never deletes
or overwrites an earlier build. It rejects dirty source by default. For a local
candidate only, add `--allow-dirty`; the manifest will say `source_dirty: true`
and a full source snapshot will be retained. Do not describe that as a clean
tagged release. Local `platformio.local.ini` and build-flag/path environment
overrides are rejected to avoid silently compiling different settings.

Select one board or a specific target when needed:

```sh
python3 scripts/build_custom_firmwares.py --targets washtastic --output ../washtastic-v19-build
python3 scripts/build_custom_firmwares.py --targets rak4631 --output ../rak4631-v19-build
python3 scripts/build_custom_firmwares.py --targets washtastic-repeater-logging --output ../wash-observer-v19-build
```

Target keys/environments are listed by `--plan`. Comma-separated keys are
supported and duplicates are removed. `--targets all`, `photon-nrf`, and `rak1w`
**fail with an explanation** while the power-saving targets are deferred;
`ready` deliberately means only the buildable set. This prevents a partial
matrix from being mistaken for all the firmware requested for this version.

### What the builder verifies

- Serializes PlatformIO operations with a shared core-directory lease. Do not
  run another PlatformIO process against this source/cache during the build.
- Builds, generates UF2, immediately retains each image outside `.pio`, then
  validates it before advancing to another environment.
- Checks ZIP integrity, application-only DFU layout, legacy init-packet CRC16,
  S140 6.1.1 FWID `0x00B6`, application vectors, UF2 family `0xADA52840`, block
  metadata and address bounds, and exact UF2/DFU application payload equality.
- Washtastic companions reserve flash from `0xD4000`; repeater/room and standard
  RAK4631 applications end before `0xED000`. These ready targets start at
  `0x26000`. These limits **must not be applied to the deferred Photon**.
- Checks runtime version, packet-logging markers and BatteryInfo inclusion
  against the selected target policy. Verifies copied hashes, captures complete
  build/dependency logs, and refuses source changes during a matrix.
- Retains source SHA, dirty state, the complete source manifest/snapshot,
  per-target receipts, and relative `SHA256SUMS.txt`. A failed matrix is not
  marked complete and earlier retained outputs are not silently replaced.

Output layout:

```text
meshcore-v19-build/
  firmware/                 # Direct application DFU .zip and matching .uf2
  receipts/                 # Full logs, dependency list, ELF/HEX and receipts
  source.tar.gz             # Exact source snapshot, not browser-flashable
  source-manifest.json
  build-manifest.json       # Selected/completed targets and deferred groups
  README.txt
  SHA256SUMS.txt
```

Verify everything from the output directory:

```sh
sha256sum -c SHA256SUMS.txt
```

There is no automatic public release, source push, generated-binary commit,
bootloader update or physical flashing. Large retained packages belong on the
operator's bulk artifact storage; compiler output and hot tool caches stay on
fast storage.

## GitHub Actions

The existing registered file
`.github/workflows/build-washtastic-firmwares.yml` is now **Build Custom
Firmwares**. It is a manual-only GitHub-hosted job calling the same tests and
builder, with one artifact containing the selected matrix and provenance. It
neither publishes releases nor writes to the repository. Select `v1.19.0` as
the source branch. A newly added workflow exists locally until its branch is
published; local tests do not prove hosted execution.

## Washtastic hardware policy

The established ProMicro/E22P radio pin map and SPI remap are retained. Pin2 is
an enable held HIGH **before** radio initialization, not a RadioLib RX/TX switch:
`P_LORA_EN=2`, `SX126X_RXEN=RADIOLIB_NC`. Existing `SX126X_POWER_EN` also stays
HIGH. No PA-rail toggling or new DCDC behavior is introduced. Radio drive stays
at the prior 22dBm setting; this is not a measured external PA-output claim.
Generic ProMicro environments keep their original RXEN default and initialization.

## RAK4631 BatteryInfo behavior

Environment: `RAK_4631_batteryinfo_repeater`. This is standard RAK4631 SX1262
firmware, without the old custom RXPS engine, CLI additions, preferences or
Dispatcher changes. It inherits current upstream RAK sensor libraries, ADC
calibration, display behavior and radio handling.

Successful manual and scheduled **flood** advertisements also enqueue one
channel status report on the existing BatteryInfo channel/key. This preserves
the prior reporting behavior; it does **not** introduce low-voltage thresholds,
LOW/OK labels or a new alarm timer.

Example only, not a hardware measurement:

```text
battery=3.60v 50% temp=77.0F
```

- Voltage comes from the board abstraction. Percentage is the existing rounded,
  clamped linear 3.0V–4.2V estimate, not a true fuel-gauge state of charge.
- Temperature is the nRF52840 **chip die**, not ambient, displayed in Fahrenheit.
  Unreadable temperature is omitted. There are no empty humidity/pressure/
  altitude placeholders; standard binary telemetry stays in its original units.
- Advertisements retain v1.19 scoped routing. The side message preserves the
  prior unscoped group flood and configured path-hash width. It is an additional
  RF transmission, not a private telemetry channel.
- No independent transmission timer is added. Scheduled reports follow
  `flood.advert.interval` (47 hours on a fresh upstream node); saved settings
  win. To deliberately use three hours: `set flood.advert.interval 3`.
- Local/zero-hop and boot-local adverts send no BatteryInfo side message.
  Oversized messages are dropped rather than truncating a reading/unit.

Physical acceptance after choosing a board and configuring legal radio settings:

```text
ver
get flood.advert.interval
advert
advert.zerohop
```

Confirm one report follows the flood advert. Confirm the zero-hop advert causes
neither a channel report nor a flood. Build/host tests do not prove this RF
behavior, voltage accuracy, current draw, USB recovery or receive reliability.

## Which file to flash

Use the clearly named **application DFU `.zip`** for the exact board and role
from `firmware/` with the MeshCore custom-firmware flasher:
<https://flasher.meshcore.io/>. Keep the inner ZIP intact. Do not upload
`source.tar.gz`, a workflow download wrapper, `.uf2`, `.hex`, `.elf` or JSON to
the browser's custom-file input.

The matching `.uf2` is optional drive-copy flashing for a **compatible installed
bootloader**. Neither output replaces the bootloader or SoftDevice; these
ready images expect S140 6.1.1. Keep a physical USB recovery route and verify
the actual board/bootloader before flashing. The ProMicro OTAFIX lineage is
needed for the prior tested BLE-DFU flow; do not assume any arbitrary Adafruit
bootloader supports it, and do not replace a bootloader merely to install this
application without checking compatibility first.

## Tests and next-version maintenance

```sh
python3 -m unittest discover -s scripts/tests -v
pio test -e native
pio test -e native_kiss_modem
```

Python tests exercise actual extracted radio/repeater paths with recording
hardware/packet ports, resolved PlatformIO environments, and builder/package
contracts. Synthetic archive fixtures are tests, not compiled firmware evidence.
Native tests retain current upstream coverage and the original BatteryInfo
formatter cases. Real compilation/retained-artifact validation is separate from
these tests, and physical hardware qualification is separate again.

For the next upstream release: resolve the exact role tag(s), create one new
version branch, carry forward the scoped custom delta, update the matrix/base
and runtime version strings together, rerun tests and every selected build,
then verify retained pairs. Add Photon/RAK1W to this same matrix only after the
chosen upstream PowerSaving-v19 exists and their hardware/reporting policies
are preserved. Do not create another hardware-branch fanout or retire old
releases as an incidental cleanup.
