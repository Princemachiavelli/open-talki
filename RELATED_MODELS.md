# Related Radio Models & CHIRP Drivers (for Deep Comparison)

Exhaustive scan of all 215 drivers in [`kk7ds/chirp`](https://github.com/kk7ds/chirp) and open-source flashers shows **no exact match** for the Rocky Talkie 5W GMRS (`FCC ID: 2ATSN-RT5WV1`, model tag `"RLGE="`), **but** confirms it belongs to the **iRadio / Radtel / Retevis RB15** OEM hardware & protocol family.

> **Safety reminder (see [`AGENTS.md`](./AGENTS.md)):** Do **not** use any of these drivers to write/upload to the Rocky Talkie 5W GMRS; their memory layouts and offsets do not match.

---

## Closest CHIRP Drivers & Open-Source Tools

### 1. Iradio UV-5118 / Abbree AR-518 — `chirp/drivers/iradio_uv_5118.py` *(Closest Overall)*
- **Similarities:**
  - `9600 8N1` serial protocol, `BLOCK_SIZE = 0x10` (16-byte blocks)
  - Same 4-byte read command (`'R'` + `>H` addr + `sum & 0xFF`) and 1-byte `0x06` ACK
  - Same 16-byte little-endian channel struct order (`ul32 rxfreq` in 10 Hz, `ul16 rxtone`, `ul32 txfreq`, `ul16 txtone`, `u8 flags`, `u8[3]`)
- **Differences:**
  - Requires `magic_enter = b"93\x05\x10\x81"` / `magic_exit = b"93\x05\xEE\x5F"`
  - Shifts all block addresses by `+0x0340`
  - Settings at `0x0039`, channels at `0x0050` (vs. Rocky Talkie settings at `0x00A0`, channels at `0x00B0`, repeaters at `0x07C0`)
  - Tone high-nibble encoding: `0x1000` (DCS N), `0x2000` (DCS I), `0x3000` (OFF) vs. Rocky Talkie `0xC000` (CTCSS), `0xD000` (DCS N), `0xF000`/`0xFFFF` (OFF)

### 2. Retevis RB15 / RB615 — `chirp/drivers/retevis_rb15.py` *(Closest Settings-Packing Idiom)*
- **Similarities:**
  - Ruggedized FRS/GMRS/PMR handheld in the same OEM family
  - `9600 8N1`, `BLOCK_SIZE = 0x10`, same `'R'` + `sum & 0xFF` protocol
  - Same 16-byte channel field order (`rxfreq, decQT, txfreq, encQT, flags, pad[3]`)
  - Same nibble packing in the settings byte: `squelch` (high nibble) + `volume` (low nibble) at `0x0163` (mirrors Rocky Talkie `0x00A3`)
- **Differences:**
  - Requires `magic = b"21\x05\x10x"`
  - Uses **big-endian** `u32`/`u16` frequencies & tones
  - Settings at `0x0162`, channels at `0x0170`
  - DCS encoding uses `0x8000` / `0xC000`

### 3. Radtel RT-890 / Iradio UV-5118 Plus / Ruyage UV58Plus — `iradio_uv_5118plus.py` & `DualTachyon/radtel-rt-890-flasher` *(Closest Bootloader)*
- **Similarities:**
  - **Identical `"UP"` bootloader architecture** (`RT-890-UART.cs`):
    - Dual side-key + Power entry combo (`Vol +` & `Vol −` + Power on Rocky Talkie)
    - Exact same two bootloader opcodes: `0x39` (5-byte erase/control) and `0x57` (`'W'`, 132-byte write block = `W` + 2 B addr + 128 B data + 1 B `sum & 0xFF`)
    - Same `0x06` ACK / `0xFF` NAK, and `0x52` (`'R'`) disabled in bootloader mode
    - ARM Cortex-M MCU (`0x08000000` flash, `0x20000000` SRAM — RT-890 uses Artery AT32 / Cortex-M)
- **Differences:**
  - RT-890 bootloader runs at `115200` (Rocky Talkie `"UP"` mode runs at `38400 8N1`)
  - Normal mode uses `115200` / `BLOCK_SIZE = 0x80`, `magic_enter = b"58\x05\x10\x82"`, write opcode `'I'`

### 4. Radtel RT-880G / iRadio UV-98 — `chirp/drivers/radtel_rt880g.py` & `nicsure/RT880-FWFlasher`
- **Similarities:**
  - Same `iradio_common` `magic_enter` pattern (`b"4R\x05\x10\x9b"`), `0x06` ACK, `sum & 0xFF`
  - Firmware flasher uses `38400` baud
- **Differences:**
  - `115200` normal mode, `BLOCK_SIZE = 0x400`, much larger multi-band memory map

### 5. KSUN M6 — `chirp/drivers/ksun_m6.py`
- **Similarities:**
  - Same `iradio`-style 5-byte `magic_enter` (`b"21\x05\x10..."`) and `0x10`-byte `'R'` block reads
- **Differences:**
  - `4800` baud, `(+2)` checksum offset

### 6. Retevis RT97S — `chirp/drivers/retevis_rt97s.py`
- **Similarities:**
  - GMRS repeater device using `9600 8N1`, `BLOCK_SIZE = 0x10`, `checksum_8bit`, `0x06` ACK
- **Differences:**
  - `lbcd` frequencies, completely different memory map (`0x0010` channels, `0x0330` settings)

---

## Ideas for Deeper Comparison Later
- Compare `iradio_uv_5118.py` & `retevis_rb15.py` settings bitfields (`0x0039..0x004F` / `0x0162..0x016F`) against Rocky Talkie's unmapped factory-fixed bytes in `0x00A0..0x00AF` (`0x00A1` bit 4, `0x00A2` bit 0, `0x00A4`, `0x00A5`, `0x00A9`, `0x00AE`).
- Compare `0x0000..0x009F` calibration tables against iRadio/RT-890 BK4819 calibration dumps (if documented in `DualTachyon/radtel-rt-890-flasher` or `nicsure` repos).
- Check whether Rocky Talkie 5W uses an Artery AT32 / STM32 / GD32 / PY32 Cortex-M MCU + BK4819 RF transceiver (consistent with the `0x0800xxxx` Thumb addresses and `0x2000xxxx` SRAM pointers observed in `0x08E0..0x0FFF`).
