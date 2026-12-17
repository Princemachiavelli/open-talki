# AGENTS.md — Safety Rules & Repository Guidelines

## Hard Safety Rules (DO NOT VIOLATE)

1. **DO NOT write, flash, or erase firmware on the radio.**
   - **Never** send firmware bootloader erase (`0x39`) or write (`0x57`) commands in `"UP"` mode (`Vol +` & `Vol −` + Power, `38400 8N1`).
   - **Never** run blind byte/opcode scanners or `probe-iradio.py` against the radio in `"UP"` mode.
2. **DO NOT use any existing CHIRP driver to write/upload to the radio.**
   - No existing driver in `kk7ds/chirp` matches the Rocky Talkie 5W GMRS memory layout; uploading with another driver will overwrite factory RF calibration (`0x0000`–`0x009F`) or settings (`0x00A0`–`0x00AF`).
3. **Stay strictly read-only on hardware unless explicitly instructed otherwise.**
   - Safe read-only Normal-mode memory reads use `0x52` (`'R'`, 4-byte command: `52 <addr_hi> <addr_lo> <cs8>`) at `9600 8N1` via [`dump-eeprom.py`](./dump-eeprom.py).
   - Never overwrite factory calibration regions (`0x0000`–`0x009F`).
4. **Electrical safety:** Use **3.3 V logic only** on USB-C `D+`/`D−` (leave `VBUS`/Red disconnected while probing on battery).
   - Radio TX = Green (`D+`) → Adapter RX
   - Radio RX = White (`D−`) → Adapter TX
   - Radio GND = Black → Adapter GND

## Tooling & Documentation

- Use **Nix shebang scripts** (`#!/usr/bin/env nix`) for tools and utilities (or Homebrew only for macOS-specific tools unavailable in nixpkgs).
- Key files:
  - [`USB_FINDINGS.md`](./USB_FINDINGS.md) — USB-C, UART pinout, `"UP"` bootloader, and Normal-mode protocol findings.
  - [`MEMORY_MAP.md`](./MEMORY_MAP.md) — Decoded EEPROM/SRAM layout and CHIRP driver comparison.
  - [`dump-eeprom.py`](./dump-eeprom.py) — Read-only `9600 8N1` EEPROM dumper.
  - [`decode-eeprom.py`](./decode-eeprom.py) — Offline EEPROM decoder and `--diff` helper.
  - [`probe-usb.py`](./probe-usb.py) — USB / macOS `ioreg` USB-C & xHCI diagnostics.
