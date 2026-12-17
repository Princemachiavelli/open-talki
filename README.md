# open-talki — Rocky Talkie 5W GMRS Reverse Engineering & CHIRP Driver

Reverse-engineering notes, memory map, utilities, and a full read/write **CHIRP-next** driver for the **Rocky Talkie 5W GMRS (Expedition Radio)** (FCC ID `2ATSN-RT5WV1`, model tag `"RLGE="`).

- **Upstream CHIRP PR:** [kk7ds/chirp#1804](https://github.com/kk7ds/chirp/pull/1804)

---

## Hardware Interface (3.3 V TTL UART on USB-C)

The radio does **not** contain a USB controller or USB-to-serial chip; its USB-C `D+`/`D−` pins connect directly to the MCU's **3.3 V TTL UART** (`9600 8N1` in Normal mode).

| USB-C Wire | Signal | Connect to 3.3 V USB-UART Adapter |
|---|---|---|
| Green (`D+`) | Radio TX | Adapter **RX** |
| White (`D−`) | Radio RX | Adapter **TX** |
| Black (`GND`) | Ground | Adapter **GND** |
| Red (`VBUS`) | 5 V Charge | **Leave disconnected** (run radio on battery) |

> **Safety:** Use **3.3 V logic only** (never 5 V TTL). Do not press PTT / transmit while wired to the adapter, and do **not** enter `"UP"` mode (`Vol +` & `Vol −` + Power, `38400 8N1` firmware bootloader) when using CHIRP.

---

## Using the CHIRP Driver Today

1. Open **CHIRP-next** → **Help → Enable Developer Functions**.
2. **File → Load Module…** → select [`rockytalkie_5w.py`](./rockytalkie_5w.py).
3. Select **Rocky Talkie → 5W GMRS** for **Download from Radio** / **Upload to Radio**.
4. Always save an unedited backup `.img` of your first download before making changes.

---

## Repository Contents

| File | Description |
|---|---|
| [`rockytalkie_5w.py`](./rockytalkie_5w.py) | CHIRP-next clone-mode driver (30 fixed GMRS channels, CTCSS/DCS/split tones, per-channel Dual-Watch B, all 8 user settings; skips factory calibration `0x0000`–`0x009F`). |
| [`test_rockytalkie_5w.py`](./test_rockytalkie_5w.py) | Unit tests for `rockytalkie_5w.py` (protocol simulation, calibration-skip & identity-guard assertions). |
| [`0001-rockytalkie_5w-Add-driver-for-Rocky-Talkie-5W-GMRS.patch`](./0001-rockytalkie_5w-Add-driver-for-Rocky-Talkie-5W-GMRS.patch) | Exported single-commit patch for `kk7ds/chirp`. |
| [`rocky_talkie_5w_eeprom.bin`](./rocky_talkie_5w_eeprom.bin) | Golden 4 KB raw baseline dump (`0x0000`–`0x0FFF`, including live SRAM snapshot `0x08E0`–`0x0FFF`). |
| [`rocky_talkie_5w_live.img`](./rocky_talkie_5w_live.img) | Golden CHIRP `.img` test image (2,272 B config + CHIRP metadata footer). |
| [`USB_FINDINGS.md`](./USB_FINDINGS.md) | USB-C diagnostics, UART pinout, `"UP"` bootloader notes, and confirmed Normal-mode R/W + Flash-commit protocol. |
| [`MEMORY_MAP.md`](./MEMORY_MAP.md) | Complete decoded EEPROM/SRAM layout, tone encoding, channel structs, and settings bitfields. |
| [`ARCHITECTURE.md`](./ARCHITECTURE.md) | ARM Cortex-M bare-metal C stack analysis and iRadio `"UP"` bootloader update process. |
| [`RELATED_MODELS.md`](./RELATED_MODELS.md) | Comparison against related CHIRP drivers (`iradio_uv_5118`, `retevis_rb15`, `ksun_m6`, `radtel_rt880g`, etc.). |
| [`AGENTS.md`](./AGENTS.md) | Hardware safety rules and repository guidelines. |
| [`dump-eeprom.py`](./dump-eeprom.py) | Nix-shebang read-only `9600 8N1` EEPROM dumper. |
| [`decode-eeprom.py`](./decode-eeprom.py) | Nix-shebang offline EEPROM decoder and `--diff` helper. |
| [`probe-usb.py`](./probe-usb.py) | Nix-shebang macOS `ioreg` USB-C & xHCI diagnostic script. |
