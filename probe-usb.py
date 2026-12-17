#!/usr/bin/env nix
#! nix shell --impure --expr ``let pkgs = (builtins.getFlake "nixpkgs").legacyPackages.${builtins.currentSystem}; in pkgs.python3.withPackages (ps: [ ps.pyusb ps.pyserial ])`` --command python3
"""Probe USB devices, capabilities, and macOS USB-C / xHCI port diagnostics.

Designed to diagnose and inspect USB devices (such as the Rocky Talkie 5W GMRS)
at both the standard USB/libusb layer and the macOS IOKit USB-C/xHCI hardware layer.
"""

from __future__ import annotations

import argparse
import plistlib
import subprocess
import sys
import time
from typing import Any

import serial.tools.list_ports
import usb.backend.libusb1
import usb.core
import usb.util

USB_CLASSES: dict[int, str] = {
    0x00: "Defined at Interface level",
    0x01: "Audio",
    0x02: "Communications & CDC Control",
    0x03: "HID (Human Interface Device)",
    0x05: "Physical",
    0x06: "Image",
    0x07: "Printer",
    0x08: "Mass Storage",
    0x09: "Hub",
    0x0A: "CDC-Data",
    0x0B: "Smart Card",
    0x0D: "Content Security",
    0x0E: "Video",
    0x0F: "Personal Healthcare",
    0x10: "Audio/Video",
    0x11: "Billboard",
    0x12: "USB Type-C Bridge",
    0xDC: "Diagnostic Device",
    0xE0: "Wireless Controller",
    0xEF: "Miscellaneous",
    0xFE: "Application Specific (DFU/IrDA/Test)",
    0xFF: "Vendor Specific",
}

EP_TYPES: dict[int, str] = {
    usb.util.ENDPOINT_TYPE_CTRL: "Control",
    usb.util.ENDPOINT_TYPE_ISO: "Isochronous",
    usb.util.ENDPOINT_TYPE_BULK: "Bulk",
    usb.util.ENDPOINT_TYPE_INTR: "Interrupt",
}

SPEED_NAMES: dict[int, str] = {
    0: "Unknown",
    1: "Low Speed (1.5 Mbps)",
    2: "Full Speed (12 Mbps)",
    3: "High Speed (480 Mbps)",
    4: "SuperSpeed (5 Gbps)",
    5: "SuperSpeed+ (10 Gbps)",
}

XHCI_COMPLETION_CODES: dict[int, str] = {
    1: "Success",
    2: "Data Buffer Error",
    3: "Babble Detected Error",
    4: "USB Transaction Error (no ACK/NAK/STALL or bus error)",
    5: "TRB Error",
    6: "Stall Error",
    17: "Parameter Error",
}


def safe_get_string(dev: usb.core.Device, index: int) -> str | None:
    if not index:
        return None
    try:
        return usb.util.get_string(dev, index)
    except Exception:
        return None


def probe_libusb_devices(
    vid_filter: int | None = None, pid_filter: int | None = None
) -> list[usb.core.Device]:
    backend = usb.backend.libusb1.get_backend()
    if backend is None:
        print("  [!] libusb1 backend not available")
        return []

    kwargs: dict[str, Any] = {"find_all": True, "backend": backend}
    if vid_filter is not None:
        kwargs["idVendor"] = vid_filter
    if pid_filter is not None:
        kwargs["idProduct"] = pid_filter

    devices = list(usb.core.find(**kwargs))
    if not devices:
        print("  (No enumerated USB devices visible via libusb)")
        return []

    for dev in devices:
        mfr = safe_get_string(dev, dev.iManufacturer) or "<unavailable>"
        prod = safe_get_string(dev, dev.iProduct) or "<unavailable>"
        ser = safe_get_string(dev, dev.iSerialNumber) or "<unavailable>"
        cls_name = USB_CLASSES.get(dev.bDeviceClass, f"0x{dev.bDeviceClass:02x}")
        speed = SPEED_NAMES.get(getattr(dev, "speed", 0) or 0, str(getattr(dev, "speed", "?")))

        print(
            f"  Device {dev.idVendor:04x}:{dev.idProduct:04x} "
            f"(Bus {dev.bus:03d} Addr {dev.address:03d}) — {mfr} / {prod}"
        )
        print(f"    Serial:        {ser}")
        print(f"    USB Version:   {dev.bcdUSB >> 8}.{(dev.bcdUSB >> 4) & 0xF}{dev.bcdUSB & 0xF}")
        print(f"    Speed:         {speed}")
        print(
            f"    Class/Sub/Pro: 0x{dev.bDeviceClass:02x} ({cls_name}) / "
            f"0x{dev.bDeviceSubClass:02x} / 0x{dev.bDeviceProtocol:02x}"
        )
        print(f"    MaxPacket0:    {dev.bMaxPacketSize0} bytes")

        # Probe optional MS OS String Descriptor (index 0xEE)
        ms_os = safe_get_string(dev, 0xEE)
        if ms_os:
            print(f"    MS OS String:  {ms_os!r}")

        for cfg in dev:
            attrs = []
            if cfg.bmAttributes & 0x40:
                attrs.append("Self-Powered")
            else:
                attrs.append("Bus-Powered")
            if cfg.bmAttributes & 0x20:
                attrs.append("Remote-Wakeup")
            print(
                f"    Configuration {cfg.bConfigurationValue}: "
                f"{cfg.bMaxPower * 2} mA ({', '.join(attrs)})"
            )
            for intf in cfg:
                icls = USB_CLASSES.get(intf.bInterfaceClass, f"0x{intf.bInterfaceClass:02x}")
                iname = safe_get_string(dev, intf.iInterface)
                iname_str = f" [{iname}]" if iname else ""
                print(
                    f"      Interface {intf.bInterfaceNumber} (alt {intf.bAlternateSetting}): "
                    f"class=0x{intf.bInterfaceClass:02x} ({icls}) "
                    f"sub=0x{intf.bInterfaceSubClass:02x} "
                    f"proto=0x{intf.bInterfaceProtocol:02x}{iname_str}"
                )
                if getattr(intf, "extra_descriptors", None):
                    raw = bytes(intf.extra_descriptors)
                    print(f"        Extra descriptors ({len(raw)} B): {raw.hex(' ')}")
                for ep in intf:
                    direction = (
                        "IN "
                        if usb.util.endpoint_direction(ep.bEndpointAddress)
                        == usb.util.ENDPOINT_IN
                        else "OUT"
                    )
                    etype = EP_TYPES.get(
                        usb.util.endpoint_type(ep.bmAttributes),
                        f"type={usb.util.endpoint_type(ep.bmAttributes)}",
                    )
                    print(
                        f"        Endpoint 0x{ep.bEndpointAddress:02x} ({direction}) "
                        f"{etype:<11s} maxPacket={ep.wMaxPacketSize} interval={ep.bInterval}"
                    )
    return devices


def probe_serial_ports() -> None:
    ports = list(serial.tools.list_ports.comports())
    if not ports:
        print("  (No serial ports found)")
        return
    for p in ports:
        vid_pid = f"{p.vid:04x}:{p.pid:04x}" if p.vid is not None and p.pid is not None else "n/a"
        print(f"  {p.device}  desc={p.description!r}  vid:pid={vid_pid}  hwid={p.hwid}")


def run_ioreg_plist(args: list[str]) -> list[dict[str, Any]]:
    proc = subprocess.run(
        ["/usr/sbin/ioreg", "-a", *args],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        data = plistlib.loads(proc.stdout)
    except Exception:
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return [data]
    return []


def iter_ioreg_nodes(nodes: list[dict[str, Any]]):
    for node in nodes:
        yield node
        children = node.get("IORegistryEntryChildren")
        if isinstance(children, list):
            yield from iter_ioreg_nodes(children)


def find_child(node: dict[str, Any], name: str) -> dict[str, Any] | None:
    for child in node.get("IORegistryEntryChildren", []) or []:
        if child.get("IORegistryEntryName") == name:
            return child
    return None


def probe_macos_usbc_ports() -> dict[str, dict[str, Any]]:
    """Inspect Apple Silicon USB-C PD/HPM ports (IOPort) via ioreg."""
    summary: dict[str, dict[str, Any]] = {}
    trees = run_ioreg_plist(["-r", "-c", "IOPort", "-l"])

    ports_found = []
    for node in iter_ioreg_nodes(trees):
        if node.get("IORegistryEntryName") == "Port-USB-C":
            ports_found.append(node)

    if not ports_found:
        print("  (No Port-USB-C@* entries found in IORegistry)")
        return summary

    for port in ports_found:
        name = port.get("Description") or port.get("PortDescription") or port.get("IORegistryEntryName", "Port-USB-C")
        connected = bool(port.get("ConnectionActive", False))
        connect_str = port.get("IOAccessoryUSBConnectString", "None")
        orientation = port.get("PlugOrientation", 0)
        active_transports = port.get("TransportsActive", [])
        unauth_transports = port.get("TransportsUnauthorized", [])
        auth_pending = port.get("AuthorizationPending", False)
        user_auth_pending = port.get("UserAuthorizationPending", False)
        user_auth_status = port.get("UserAuthorizationStatusDescription", "n/a")
        sop_vid = port.get("SOPVID")
        sop_pid = port.get("SOPPID")

        cc_node = find_child(port, "CC")
        has_usb_pd = bool(cc_node and find_child(cc_node, "SOP"))

        usb2_node = find_child(port, "USB2")
        usb3_node = find_child(port, "USB3")

        power_in = find_child(port, "Power In")
        pd_win = None
        if power_in:
            for src in power_in.get("IORegistryEntryChildren", []) or []:
                if src.get("PowerSourceName") == "USB-PD" and "WinningPowerSourceOption" in src:
                    opt = src["WinningPowerSourceOption"]
                    pd_win = f"{opt.get('Voltage (mV)', 0)/1000:.1f}V @ {opt.get('Max Current (mA)', 0)}mA ({opt.get('Max Power (mW)', 0)/1000:.1f}W)"

        info = {
            "connected": connected,
            "connect_str": connect_str,
            "orientation": orientation,
            "active_transports": list(active_transports),
            "unauth_transports": list(unauth_transports),
            "has_usb_pd": has_usb_pd,
        }
        summary[name] = info

        print(f"  {name}: ConnectionActive={connected}  Role/Type={connect_str}  Orientation=CC{orientation}")
        if sop_vid is not None or sop_pid is not None:
            v = int.from_bytes(sop_vid, "big") if isinstance(sop_vid, (bytes, bytearray)) else sop_vid
            p = int.from_bytes(sop_pid, "big") if isinstance(sop_pid, (bytes, bytearray)) else sop_pid
            print(f"    USB-PD SOP:    Yes (VID=0x{v:04x} PID=0x{p:04x}){f' — {pd_win}' if pd_win else ''}")
        else:
            print(f"    USB-PD SOP:    {'Yes' if has_usb_pd else 'No (plain 5V USB-C Rd/Rp resistor signaling)'}")
        print(f"    Transports:    Active={list(active_transports)}  Unauthorized={list(unauth_transports)}")
        print(
            f"    Auth/TRM:      AuthPending={auth_pending}  UserPromptPending={user_auth_pending}  "
            f"UserStatus={user_auth_status!r}"
        )
        for label, tnode in (("USB2", usb2_node), ("USB3", usb3_node)):
            if tnode:
                print(
                    f"    {label} Transport: Active={tnode.get('Active')}  "
                    f"DataRole={tnode.get('DataRoleDescription')}  "
                    f"DataRate={tnode.get('DataRateDescription')}  "
                    f"TRM={tnode.get('TRM_StateDescription')}/{tnode.get('AuthorizationStatusDescription')} "
                    f"(IdRestricted={tnode.get('TRM_IdentificationRestricted')}, "
                    f"Profile={tnode.get('TRM_ProfileDescription')!r})"
                )
    return summary


def probe_macos_xhci_ports() -> dict[str, dict[str, Any]]:
    """Inspect xHCI root-hub port status and enumeration error counters."""
    summary: dict[str, dict[str, Any]] = {}
    trees = run_ioreg_plist(["-r", "-c", "AppleUSBXHCI", "-l"])
    if not trees:
        trees = run_ioreg_plist(["-r", "-c", "AppleT8122USBXHCI", "-l"])

    for node in iter_ioreg_nodes(trees):
        cls = node.get("IOObjectClass") or node.get("IOClass") or ""
        if "XHCIARMPort" not in cls and "USBHostPort" not in cls:
            continue
        name = node.get("IORegistryEntryName", "unknown-port")
        usb_c_num = node.get("UsbCPortNumber")
        port_status = node.get("port-status")
        stats = node.get("port-statistics") or {}
        conn = stats.get("kPortStatConnectCount", 0)
        addr_fail = stats.get("kPortStatAddressFailureCount", 0)
        enum_fail = stats.get("kPortStatEnumerationFailureCount", 0)
        oc = stats.get("kPortStatOverCurrentCount", 0)
        summary[name] = {
            "usb_c_num": usb_c_num,
            "port_status": port_status,
            "connect": conn,
            "addr_fail": addr_fail,
            "enum_fail": enum_fail,
        }
        status_hex = f"0x{port_status:04x}" if isinstance(port_status, int) else str(port_status)
        print(
            f"  {name} (USB-C Port {usb_c_num}, {cls}): "
            f"port-status={status_hex}  connects={conn}  "
            f"addressFailures={addr_fail}  enumFailures={enum_fail}  overCurrent={oc}"
        )
    return summary


def probe_recent_usb_logs(minutes: int) -> None:
    predicate = (
        'process == "kernel" AND ('
        'eventMessage CONTAINS "AppleUSBXHCICommandRing::setAddress" OR '
        'eventMessage CONTAINS "AppleUSBHostPort::createDevice" OR '
        'eventMessage CONTAINS "AppleUSBHostPort::disconnect" OR '
        'eventMessage CONTAINS "IOPortTransportStateUSB2::setActive"'
        ")"
    )
    proc = subprocess.run(
        [
            "/usr/bin/log",
            "show",
            "--last",
            f"{minutes}m",
            "--info",
            "--predicate",
            predicate,
            "--style",
            "compact",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [
        ln
        for ln in proc.stdout.splitlines()
        if ln.strip()
        and not ln.startswith("Filtering the log")
        and not ln.startswith("Skipping debug")
        and not ln.startswith("Timestamp")
    ]
    if not lines:
        print(f"  (No kernel USB enumeration events in the last {minutes} minutes)")
        return
    for ln in lines[-25:]:
        note = ""
        if "result code 4" in ln:
            note = f"  <-- {XHCI_COMPLETION_CODES[4]}"
        print(f"  {ln}{note}")


def run_once(args: argparse.Namespace) -> None:
    print("=== 1. Enumerated USB Devices (libusb / pyusb) ===")
    probe_libusb_devices(args.vid, args.pid)
    print()

    print("=== 2. Serial Ports (/dev/cu.*) ===")
    probe_serial_ports()
    print()

    if sys.platform == "darwin":
        print("=== 3. macOS USB-C / HPM Port Status (ioreg) ===")
        probe_macos_usbc_ports()
        print()

        print("=== 4. macOS xHCI Root Port Statistics (ioreg) ===")
        probe_macos_xhci_ports()
        print()

        if args.log_minutes > 0:
            print(f"=== 5. Recent macOS Kernel USB Enumeration Logs (last {args.log_minutes}m) ===")
            probe_recent_usb_logs(args.log_minutes)
            print()


def watch_loop(args: argparse.Namespace) -> None:
    print("Watching for USB / USB-C / xHCI state changes (Ctrl-C to stop)...")
    prev_devs: set[tuple[int, int, int, int]] = set()
    prev_xhci: dict[str, dict[str, Any]] = {}
    prev_usbc: dict[str, dict[str, Any]] = {}

    backend = usb.backend.libusb1.get_backend()
    try:
        while True:
            devs = list(usb.core.find(find_all=True, backend=backend)) if backend else []
            cur_devs = {(d.bus, d.address, d.idVendor, d.idProduct) for d in devs}
            if cur_devs != prev_devs:
                print(f"\n[{time.strftime('%H:%M:%S')}] libusb device list changed!")
                probe_libusb_devices(args.vid, args.pid)
                prev_devs = cur_devs

            if sys.platform == "darwin":
                trees = run_ioreg_plist(["-r", "-c", "AppleUSBXHCI", "-l"])
                cur_xhci: dict[str, dict[str, Any]] = {}
                for node in iter_ioreg_nodes(trees):
                    cls = node.get("IOObjectClass") or node.get("IOClass") or ""
                    if "XHCIARMPort" not in cls and "USBHostPort" not in cls:
                        continue
                    name = node.get("IORegistryEntryName", "unknown")
                    stats = node.get("port-statistics") or {}
                    cur_xhci[name] = {
                        "port_status": node.get("port-status"),
                        "connect": stats.get("kPortStatConnectCount", 0),
                        "addr_fail": stats.get("kPortStatAddressFailureCount", 0),
                        "enum_fail": stats.get("kPortStatEnumerationFailureCount", 0),
                    }
                if prev_xhci and cur_xhci != prev_xhci:
                    print(f"\n[{time.strftime('%H:%M:%S')}] xHCI port state changed:")
                    for k, v in cur_xhci.items():
                        if prev_xhci.get(k) != v:
                            print(f"  {k}: {prev_xhci.get(k)} -> {v}")
                prev_xhci = cur_xhci

                usbc_trees = run_ioreg_plist(["-r", "-c", "IOPort", "-l"])
                cur_usbc: dict[str, dict[str, Any]] = {}
                for node in iter_ioreg_nodes(usbc_trees):
                    if node.get("IORegistryEntryName") == "Port-USB-C":
                        desc = node.get("Description") or node.get("PortDescription") or "Port-USB-C"
                        cur_usbc[str(desc)] = {
                            "connected": bool(node.get("ConnectionActive", False)),
                            "role": node.get("IOAccessoryUSBConnectString"),
                            "active": list(node.get("TransportsActive", [])),
                            "unauth": list(node.get("TransportsUnauthorized", [])),
                        }
                if prev_usbc and cur_usbc != prev_usbc:
                    print(f"\n[{time.strftime('%H:%M:%S')}] USB-C port state changed:")
                    for k, v in cur_usbc.items():
                        if prev_usbc.get(k) != v:
                            print(f"  {k}: {prev_usbc.get(k)} -> {v}")
                prev_usbc = cur_usbc

            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopped.")


def parse_hex(val: str) -> int:
    return int(val, 16)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check connected USB devices, probe capabilities, and inspect macOS USB-C/xHCI diagnostics."
    )
    parser.add_argument("--vid", type=parse_hex, help="Filter by USB Vendor ID (hex, e.g. 1a86)")
    parser.add_argument("--pid", type=parse_hex, help="Filter by USB Product ID (hex, e.g. 7523)")
    parser.add_argument(
        "--log-minutes",
        type=int,
        default=15,
        help="Minutes of macOS kernel USB enumeration logs to inspect (default: 15; 0 to skip)",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Continuously watch for USB device attach/enumeration and probe immediately",
    )
    args = parser.parse_args()

    run_once(args)
    if args.watch:
        watch_loop(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
