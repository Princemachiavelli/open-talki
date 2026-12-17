#!/usr/bin/env nix
#! nix shell --impure --expr ``let pkgs = (builtins.getFlake "nixpkgs").legacyPackages.${builtins.currentSystem}; in pkgs.python3.withPackages (ps: [ ps.pyserial ])`` --command python3
"""100% read-only EEPROM / memory dumper & channel decoder for Rocky Talkie 5W GMRS.

Protocol discovered on USB-C D+/D- (3.3 V TTL UART @ 9600 8N1, Normal mode):
  Radio TX = Green (D+)  -> Adapter RX
  Radio RX = White (D-)  -> Adapter TX
  Radio GND = Black      -> Adapter GND

Command (4 bytes):  'R' (0x52), addr_hi, addr_lo, checksum_8bit
Response (20 bytes): 'R' (0x52), addr_hi, addr_lo, data[16], checksum_8bit
Checksum: sum(bytes[:-1]) & 0xFF
"""

from __future__ import annotations

import argparse
import struct
import sys
import time
from pathlib import Path

import serial
import serial.tools.list_ports

BLOCK_SIZE = 16


def find_serial_port() -> str | None:
    for p in serial.tools.list_ports.comports():
        dev = p.device
        if "usbserial" in dev or "usbmodem" in dev or "ttyUSB" in dev or "ttyACM" in dev:
            return dev
    return None


def cs8(data: bytes) -> int:
    return sum(data) & 0xFF


def read_block(ser: serial.Serial, addr: int, retries: int = 3) -> bytes | None:
    hdr = struct.pack(">BH", 0x52, addr)
    req = hdr + bytes([cs8(hdr)])
    for _ in range(retries):
        ser.reset_input_buffer()
        ser.write(req)
        ser.flush()
        resp = ser.read(3 + BLOCK_SIZE + 1)
        if len(resp) == 3 + BLOCK_SIZE + 1 and resp[:3] == hdr:
            if resp[-1] == cs8(resp[:-1]):
                return resp[3:-1]
        time.sleep(0.03)
    return None


def decode_channels(mem: bytes) -> None:
    """Scan 16-byte aligned slots for plausible UHF/VHF radio frequencies (10 Hz ul32)."""
    print("\n=== Decoded Channel-Like 16-Byte Slots ===")
    print(f"{'Addr':<6s}  {'RX MHz':>10s}  {'TX MHz':>10s}  {'RXTone':>6s}  {'TXTone':>6s}  {'Tail (4B)'}")
    for addr in range(0, len(mem), 16):
        blk = mem[addr : addr + 16]
        if len(blk) < 16:
            break
        rxf, rxt, txf, txt = struct.unpack("<IHII", blk[:14]) if False else (
            struct.unpack("<I", blk[0:4])[0],
            struct.unpack("<H", blk[4:6])[0],
            struct.unpack("<I", blk[6:10])[0],
            struct.unpack("<H", blk[10:12])[0],
        )
        # Check if rxf is in 130..520 MHz (10 Hz units: 13_000_000 .. 52_000_000)
        if 13_000_000 <= rxf <= 52_000_000:
            tx_str = f"{txf / 100_000:.5f}" if 13_000_000 <= txf <= 52_000_000 else f"0x{txf:08x}"
            print(
                f"0x{addr:04x}  {rxf / 100_000:10.5f}  {tx_str:>10s}  "
                f"0x{rxt:04x}  0x{txt:04x}  {blk[12:16].hex(' ')}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only Rocky Talkie 5W GMRS EEPROM dumper.")
    parser.add_argument("--port", help="Serial device path (auto-detected if omitted)")
    parser.add_argument("--start", type=lambda s: int(s, 16), default=0x0000, help="Start address hex (default: 0000)")
    parser.add_argument("--end", type=lambda s: int(s, 16), default=0x0800, help="End address hex exclusive (default: 0800)")
    parser.add_argument("--out", default="rocky_talkie_5w_eeprom.bin", help="Output binary file")
    args = parser.parse_args()

    port = args.port or find_serial_port()
    if not port:
        print("Error: No USB serial port found.", file=sys.stderr)
        return 1

    out_buf = bytearray()
    with serial.Serial(port, baudrate=9600, timeout=0.25) as ser:
        print(f"Reading 0x{args.start:04x}..0x{args.end:04x} ({args.end - args.start} bytes) from {port} @ 9600 8N1...", flush=True)
        for addr in range(args.start, args.end, BLOCK_SIZE):
            blk = read_block(ser, addr)
            if blk is None:
                print(f"\nStopped at 0x{addr:04x} (no valid response).", flush=True)
                break
            out_buf.extend(blk)
            if (addr % 0x100) == 0:
                print(f"  0x{addr:04x}: {blk.hex(' ')}", flush=True)

    out_path = Path(args.out)
    out_path.write_bytes(out_buf)
    print(f"\nSaved {len(out_buf)} bytes to {out_path}", flush=True)
    if args.start == 0:
        decode_channels(bytes(out_buf))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
