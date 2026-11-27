# MeshCore Washtastic E22P PowerSaving Firmware

Power-saving builds for the Boston Mesh Washtastic boards with a **ProMicro nRF52840 and E22P radio**, not the standard E22.

This branch is based on [IoTThinks PowerSaving-v18, commit `3957b6f4547f629bfdd2a54ddb09b9615576ea04`](https://github.com/IoTThinks/MeshCore/commit/3957b6f4547f629bfdd2a54ddb09b9615576ea04). It preserves that branch's MCU sleep, SX1262 RX duty cycling, preferences and recovery implementation. The board-specific changes are the same E22P enable-pin settings used by the [normal Washtastic v1.18.0 firmware](https://github.com/yellowcooln/MeshCore-washtastic-e22p/commit/1e0ca4801324f984b58ec598907996a6f2931ec9).

## Download and flash

The [main v1.18.0 release](https://github.com/yellowcooln/MeshCore-washtastic-e22p/releases/tag/v1.18.0) contains the normal firmware and separately named **`-PowerSaving`** files. Use the role you need:

| Role | Power-saving filenames |
| --- | --- |
| Companion BLE | `Companion-BLE-v1.18.0-PowerSaving.zip` / `.uf2` |
| Companion USB | `Companion-USB-v1.18.0-PowerSaving.zip` / `.uf2` |
| Repeater | `Repeater-v1.18.0-PowerSaving.zip` / `.uf2` |
| Repeater MQTT observer | `Repeater-v1.18.0-PowerSaving-logging.zip` / `.uf2` |
| Room server | `Room-Server-v1.18.0-PowerSaving.zip` / `.uf2` |
| Room-server MQTT observer | `Room-Server-v1.18.0-PowerSaving-logging.zip` / `.uf2` |

**Update the ProMicro bootloader first if you have not already done so:** [bootloader instructions](promicro-upgrade.md). The application images retain the existing **S140 6.1.1 / `0x26000` application layout**. They do not include a replacement bootloader or SoftDevice.

Use the intact application **DFU `.zip`** with the MeshCore flasher's custom-firmware option. Do not extract it first. The **`.uf2`** is the alternative for a compatible bootloader's USB drive. Only repeater and room-server filenames with `-logging` enable packet logging for [MQTT observers](https://analyzer.letsmesh.net/observer/onboard); do not use packet logging for a companion.

## Power-saving behavior

- Fresh installs default to **MCU power saving on** and **RX power saving balanced, level 6, preamble 16**. Existing saved settings take precedence, including an existing `off` setting.
- MCU sleep and radio RX duty cycling are independent controls. Turning off one does not disable the other.
- RX duty cycling trades receive-window margin for lower radio activity. Use a conservative profile or continuous RX if reception is unreliable; do not assume a profile is suitable for every SF/BW or deployment.
- `get radio.rxps` distinguishes the saved `desired` state from the actual `effective` state and reports driver errors. An enabled preference is not proof that duty cycling armed successfully.
- The E22P enable pin remains HIGH, as in the normal Washtastic firmware. This build does **not** cut power to the radio/PA supply or claim that the external amplifier sleeps with the SX1262.

Check or change settings from the node's CLI. The command names are shared by companion, repeater and room-server builds:

```text
powersaving
get radio.rxps
powersaving on
set radio.rxps balanced
```

For more receive margin:

```text
set radio.rxps conservative
```

To return to continuous RX while retaining MCU sleep:

```text
set radio.rxps off
```

To disable both:

```text
powersaving off
set radio.rxps off
```

See [the power-saving CLI reference](docs/cli_commands.md#rx-power-saving-rxps) for profile details and diagnostics. Configure frequency and modulation for your mesh as usual; power saving does not select a regional preset.

## Source and builds

Source branch: [`PowerSaving-v18-washtastic-e22p`](https://github.com/yellowcooln/MeshCore-washtastic-e22p/tree/PowerSaving-v18-washtastic-e22p).

With PlatformIO installed:

```bash
FIRMWARE_VERSION=v1.18.0-PowerSaving bash scripts/build-washtastic-firmwares.sh
```

The script builds all six flavors serially and copies each UF2/DFU pair into `out/` immediately, before another PlatformIO invocation can replace its build directory. The firmware version includes `PowerSaving` and the source commit suffix. The **Build Washtastic Firmwares** workflow can also be dispatched on this branch; its default artifact version is `v1.18.0-PowerSaving`.

Host verification:

```bash
python3 scripts/tests/test_washtastic_board.py -v
pio test -e native
```

The board tests execute the real extracted startup function against recording hardware stubs and preprocess the real pin header. They check E22P enable sequencing, success/failure propagation and the RX-enable override; they are not hardware tests.

Release files include a power-saving checksum file and build manifest identifying the exact source, upstream base and packaged roles. **Compilation and package integrity are verified; current draw, battery life and on-device RF behavior have not been measured for these builds.**

MeshCore and the inherited power-saving work retain their original [MIT license](license.txt) and attribution.
