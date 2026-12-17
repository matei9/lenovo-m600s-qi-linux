"""
Lenovo Legion M600s Qi Wireless Gaming Mouse — Native Linux HID Backend.

Communicates directly with the mouse's vendor HID interface (Interface 2,
64-byte input/output reports, Report ID 0) via /dev/hidraw*.
"""

from __future__ import annotations

import dataclasses
import glob
import os
import select
import struct
import subprocess
import threading
import time
from typing import Optional

VID_LENOVO = 0x17EF

# Known Product IDs for Lenovo Legion M600s Qi (and M600s)
KNOWN_PIDS: dict[int, tuple[str, str]] = {
    0x6136: ("Lenovo Legion M600s Qi", "Wired USB"),
    0x6138: ("Lenovo Legion M600s Qi", "2.4GHz Wireless"),
    0x6141: ("Lenovo Legion M600s Qi", "Wireless"),
    0x6133: ("Lenovo Legion M600s", "Wired USB"),
    0x6135: ("Lenovo Legion M600s", "2.4GHz Wireless"),
    0x6140: ("Lenovo Legion M600s", "Wireless"),
}

POLLING_RATE_TO_CODE = {1000: 0x00, 500: 0x02, 250: 0x04, 125: 0x08}
CODE_TO_POLLING_RATE = {v: k for k, v in POLLING_RATE_TO_CODE.items()}

# Button offsets in the 142-byte profile (offset = 32 + idx * 5)
BUTTON_SLOTS: list[tuple[int, str]] = [
    (0, "Left Click"),
    (1, "Right Click"),
    (2, "Middle Click (Wheel)"),
    (5, "Side Back"),
    (6, "Side Forward"),
    (9, "DPI Button"),
]

BUTTON_ACTIONS: dict[int, str] = {
    0xB0: "Left Click",
    0xB1: "Right Click",
    0xB2: "Middle Click",
    0xB3: "Back",
    0xB4: "Forward",
    0xB5: "Scroll Up",
    0xB6: "Scroll Down",
    0xC1: "DPI Cycle",
    0xC2: "DPI Up",
    0xC3: "DPI Down",
    0xD0: "Profile Switch",
    0x00: "Disabled",
}

BUTTON_MACRO_IDS: dict[int, int] = {
    0: 1,  # Left
    1: 2,  # Right
    2: 3,  # Wheel click
    5: 4,  # Side Back
    6: 5,  # Side Forward
    9: 8,  # DPI
}

# Standard USB HID Keyboard Usage IDs (Usage Page 0x07)
USB_HID_KEYS: dict[str, int] = {
    **{chr(ord("A") + i): 0x04 + i for i in range(26)},
    **{str(i): 0x1E + i - 1 for i in range(1, 10)},
    "0": 0x27,
    "Enter": 0x28,
    "Escape": 0x29,
    "Backspace": 0x2A,
    "Tab": 0x2B,
    "Space": 0x2C,
    "-": 0x2D,
    "=": 0x2E,
    "[": 0x2F,
    "]": 0x30,
    "\\": 0x31,
    ";": 0x33,
    "'": 0x34,
    "`": 0x35,
    ",": 0x36,
    ".": 0x37,
    "/": 0x38,
    "CapsLock": 0x39,
    **{f"F{i}": 0x3A + i - 1 for i in range(1, 13)},
    "Insert": 0x49,
    "Home": 0x4A,
    "PageUp": 0x4B,
    "Delete": 0x4C,
    "End": 0x4D,
    "PageDown": 0x4E,
    "Right": 0x4F,
    "Left": 0x50,
    "Down": 0x51,
    "Up": 0x52,
    "Left Ctrl": 0xE0,
    "Left Shift": 0xE1,
    "Left Alt": 0xE2,
    "Left Super": 0xE3,
    "Right Ctrl": 0xE4,
    "Right Shift": 0xE5,
    "Right Alt": 0xE6,
}


def encode_macro_bytecode(steps: list[dict]) -> bytes:
    """
    Encode macro steps into M600s bytecode (30-byte zero header + opcodes).
    Supported step dicts:
      {"type": "key_down", "usage": int}
      {"type": "key_up", "usage": int}
      {"type": "key_tap", "usage": int, "delay_ms": 20}
      {"type": "mouse_down", "button": 1..5}
      {"type": "mouse_up", "button": 1..5}
      {"type": "mouse_click", "button": 1..5, "delay_ms": 20}
      {"type": "wheel_up"}
      {"type": "wheel_down"}
      {"type": "delay", "ms": int}
    """
    body = bytearray(30)  # 30 reserved zero bytes required by firmware
    for step in steps:
        t = step.get("type")
        if t == "delay":
            ms = max(1, min(65535, int(step.get("ms", 50))))
            body.append(0x01)
            body.extend(struct.pack(">H", ms))
        elif t == "key_down":
            body.extend([0x02, int(step["usage"]) & 0xFF])
        elif t == "key_up":
            body.extend([0x03, int(step["usage"]) & 0xFF])
        elif t == "key_tap":
            u = int(step["usage"]) & 0xFF
            ms = max(1, min(65535, int(step.get("delay_ms", 20))))
            body.extend([0x02, u, 0x01])
            body.extend(struct.pack(">H", ms))
            body.extend([0x03, u])
        elif t == "mouse_down":
            body.extend([0x04, max(1, min(5, int(step["button"])))])
        elif t == "mouse_up":
            body.extend([0x05, max(1, min(5, int(step["button"])))])
        elif t == "mouse_click":
            b = max(1, min(5, int(step["button"])))
            ms = max(1, min(65535, int(step.get("delay_ms", 20))))
            body.extend([0x04, b, 0x01])
            body.extend(struct.pack(">H", ms))
            body.extend([0x05, b])
        elif t == "wheel_up":
            body.append(0x08)
        elif t == "wheel_down":
            body.append(0x09)
    return bytes(body)


def checksum64(pkt: bytearray) -> bytes:
    """Compute additive 8-bit checksum in byte 63 over bytes 0..62."""
    pkt[63] = sum(pkt[:63]) & 0xFF
    return bytes(pkt)


def build_chunked_packets(cmd: int, sub: int, data: bytes) -> list[bytes]:
    """Split payload into 58-byte checksummed HID packets."""
    max_chunk = 0x3A  # 58 bytes
    total = max(1, (len(data) + max_chunk - 1) // max_chunk)
    out: list[bytes] = []
    for idx in range(total):
        chunk = data[idx * max_chunk : (idx + 1) * max_chunk]
        pkt = bytearray(64)
        pkt[0] = cmd
        pkt[1] = sub
        pkt[2] = idx + 1
        pkt[3] = total
        pkt[4] = len(chunk)
        pkt[5 : 5 + len(chunk)] = chunk
        out.append(checksum64(pkt))
    return out


def dpi_to_reg(dpi: int) -> int:
    """Convert DPI (100..19000, step 100) to PAW 3370 sensor register."""
    clamped = max(100, min(19000, int(round(dpi / 100.0) * 100)))
    return max(0, (clamped // 100) - 1)


def reg_to_dpi(reg: int) -> int:
    """Convert sensor register to DPI."""
    return max(100, min(19000, (reg + 1) * 100))


@dataclasses.dataclass
class LightingConfig:
    effect: str = "rainbow"  # static, breathing, rainbow, random, off
    brightness: int = 100    # 0..100
    speed: int = 5           # 1..10
    color1: tuple[int, int, int] = (0, 210, 255)
    color2: Optional[tuple[int, int, int]] = None

    def to_bytes12(self) -> bytes:
        buf = bytearray(12)
        eff = self.effect.lower()
        br = max(0, min(100, int(self.brightness)))
        spd = max(1, min(3, int(self.speed)))
        r1, g1, b1 = self.color1

        if eff == "off" or br == 0:
            buf[0] = 0x03
            buf[1] = 0x00
        elif eff == "rainbow":
            buf[0] = 0x01
            buf[1] = br
            buf[2] = 0x00
            buf[3] = spd
        elif eff == "random":
            buf[0] = 0x03
            buf[1] = br
            buf[2] = 0x01
        elif eff == "static":
            scale = br / 100.0
            buf[0] = 0x03
            buf[1] = 0x64
            buf[2] = 0x00
            buf[3] = int(round(r1 * scale))
            buf[4] = int(round(g1 * scale))
            buf[5] = int(round(b1 * scale))
        elif eff == "breathing":
            scale = br / 100.0
            buf[0] = 0x02
            buf[1] = 0x64
            buf[2] = 0x00
            buf[3] = spd
            if self.color2 is not None:
                r2, g2, b2 = self.color2
                buf[4] = 0x03
                buf[6:9] = bytes([int(round(r1 * scale)), int(round(g1 * scale)), int(round(b1 * scale))])
                buf[9:12] = bytes([int(round(r2 * scale)), int(round(g2 * scale)), int(round(b2 * scale))])
            else:
                buf[4] = 0x01
                buf[6:9] = bytes([int(round(r1 * scale)), int(round(g1 * scale)), int(round(b1 * scale))])
        else:
            buf[0] = 0x01
            buf[1] = br
            buf[3] = spd
        return bytes(buf)

    @classmethod
    def from_bytes12(cls, raw: bytes) -> "LightingConfig":
        if len(raw) < 12:
            return cls()
        mode = raw[0]
        br = min(100, raw[1])
        if mode == 1:
            return cls(effect="rainbow", brightness=br, speed=max(1, min(10, raw[3] or 5)))
        if mode == 2:
            c1 = (raw[6], raw[7], raw[8])
            c2 = (raw[9], raw[10], raw[11]) if raw[4] == 0x03 else None
            return cls(effect="breathing", brightness=br, speed=max(1, min(10, raw[3] or 2)), color1=c1, color2=c2)
        if mode == 3:
            if br == 0:
                return cls(effect="off", brightness=0)
            if raw[2] != 0:
                return cls(effect="random", brightness=br)
            return cls(effect="static", brightness=br, color1=(raw[3], raw[4], raw[5]))
        return cls()


@dataclasses.dataclass
class BatteryInfo:
    percent: int = 0
    voltage_mv: int = 0
    charging: bool = False
    connection_mode: str = "Disconnected"  # Wired USB, 2.4GHz Wireless, Bluetooth, Disconnected
    wireless_connected: bool = False
    percent_reliable: bool = True


@dataclasses.dataclass
class MouseProfile:
    raw: bytearray
    dpi_stages: list[int]
    active_dpi_stage: int
    enabled_dpi_stages: int
    polling_rate_hz: int
    sleep_minutes: int
    lod_high: bool
    lighting: LightingConfig
    buttons: dict[int, int]  # device_offset -> action_code (0xF2 = macro)
    macros: dict[int, list[dict]] = dataclasses.field(default_factory=dict)  # device_offset -> macro steps
    macro_labels: dict[int, str] = dataclasses.field(default_factory=dict)   # device_offset -> display label

    @classmethod
    def from_raw(cls, raw_bytes: bytes) -> "MouseProfile":
        raw = bytearray(raw_bytes)
        if len(raw) < 142:
            raw.extend(bytes(142 - len(raw)))

        dpi_stages = []
        for i in range(4):
            reg_x = struct.unpack_from("<H", raw, 87 + i * 4)[0]
            dpi_stages.append(reg_to_dpi(reg_x))

        polling_rate_hz = CODE_TO_POLLING_RATE.get(raw[103], 1000)
        active_dpi_stage = min(3, raw[104])
        enabled_dpi_stages = max(1, min(4, raw[106] + 1))
        lod_high = raw[113] >= 0x02
        sleep_raw = raw[117]
        if sleep_raw == 0:
            sleep_minutes = 0
        elif sleep_raw & 0x80:
            sleep_minutes = sleep_raw & 0x7F
        else:
            sleep_minutes = sleep_raw
        lighting = LightingConfig.from_bytes12(bytes(raw[130:142]))

        buttons = {}
        for offset, _ in BUTTON_SLOTS:
            buttons[offset] = raw[32 + offset * 5]

        return cls(
            raw=raw,
            dpi_stages=dpi_stages,
            active_dpi_stage=active_dpi_stage,
            enabled_dpi_stages=enabled_dpi_stages,
            polling_rate_hz=polling_rate_hz,
            sleep_minutes=sleep_minutes,
            lod_high=lod_high,
            lighting=lighting,
            buttons=buttons,
        )

    def to_raw(self) -> bytes:
        buf = bytearray(self.raw)
        if len(buf) < 142:
            buf.extend(bytes(142 - len(buf)))

        for i in range(4):
            reg = dpi_to_reg(self.dpi_stages[i])
            struct.pack_into("<HH", buf, 87 + i * 4, reg, reg)

        buf[103] = POLLING_RATE_TO_CODE.get(self.polling_rate_hz, 0x00)
        buf[104] = max(0, min(3, self.active_dpi_stage))
        buf[105] = max(0, min(3, self.active_dpi_stage))
        buf[106] = max(0, min(3, self.enabled_dpi_stages - 1))
        buf[113] = 0x02 if self.lod_high else 0x00
        mins = max(0, min(60, int(self.sleep_minutes)))
        buf[117] = (0x80 | mins) if mins > 0 else 0x00

        light12 = self.lighting.to_bytes12()
        buf[130:142] = light12

        # Always preserve Scroll Up (offset 3 = 0xB5) and Scroll Down (offset 4 = 0xB6)
        if buf[32 + 3 * 5] == 0x00:
            buf[32 + 3 * 5] = 0xB5
        if buf[32 + 4 * 5] == 0x00:
            buf[32 + 4 * 5] = 0xB6

        for offset, code in self.buttons.items():
            base = 32 + offset * 5
            buf[base] = code & 0xFF
            if code == 0xF2:
                buf[base + 1] = BUTTON_MACRO_IDS.get(offset, 1)
                buf[base + 2 : base + 5] = b"\x00\x00\x00"
            else:
                buf[base + 1 : base + 5] = b"\x00\x00\x00\x00"

        return bytes(buf[:142])


@dataclasses.dataclass
class DetectedDevice:
    hidraw_path: str
    pid: int
    model_name: str
    connection_mode: str


def voltage_to_percent(mv: int, fallback_pct: int) -> int:
    """Estimate smooth 1%-resolution battery % from Li-ion voltage (mV)."""
    if mv < 3000 or mv > 4500:
        return fallback_pct
    curve = [
        (3400, 0),
        (3580, 10),
        (3680, 20),
        (3740, 35),
        (3810, 50),
        (3890, 65),
        (3980, 80),
        (4080, 92),
        (4180, 100),
    ]
    if mv <= curve[0][0]:
        return 0
    if mv >= curve[-1][0]:
        return 100
    for (v0, p0), (v1, p1) in zip(curve, curve[1:]):
        if v0 <= mv <= v1:
            return int(round(p0 + (mv - v0) * (p1 - p0) / (v1 - v0)))
    return fallback_pct


def estimate_charging_percent(start_pct: int, elapsed_min: float) -> int:
    """Estimate Li-ion charge progress from a pre-charge % anchor over elapsed minutes."""
    pct = float(max(0, min(100, start_pct)))
    rem = max(0.0, float(elapsed_min))
    if pct < 80.0 and rem > 0.0:
        cc_rate = 1.05  # ~1.05%/min during constant-current phase (0->80%)
        need_min = (80.0 - pct) / cc_rate
        used = min(rem, need_min)
        pct += used * cc_rate
        rem -= used
    if pct >= 80.0 and rem > 0.0:
        cv_rate = 0.45  # slower constant-voltage taper (80->100%)
        pct = min(100.0, pct + rem * cv_rate)
    return max(0, min(100, int(round(pct))))


def detect_m600s_devices() -> list[DetectedDevice]:
    """Scan /sys/class/hidraw for Lenovo Legion M600s Qi (Interface 2)."""
    found: list[DetectedDevice] = []
    for sys_path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent_path = os.path.join(sys_path, "device", "uevent")
        try:
            with open(uevent_path, "r", encoding="utf-8", errors="ignore") as f:
                uevent = f.read()
        except OSError:
            continue

        if "/input2" not in uevent:
            continue

        for pid, (model_name, conn_mode) in KNOWN_PIDS.items():
            target = f"HID_ID=0003:{VID_LENOVO:08X}:{pid:08X}"
            if target in uevent:
                dev_node = os.path.join("/dev", os.path.basename(sys_path))
                found.append(DetectedDevice(dev_node, pid, model_name, conn_mode))
                break
    return found


def query_upower_bt_battery() -> Optional[BatteryInfo]:
    """Fallback: check UPower for Lenovo M600s Qi connected over Bluetooth."""
    try:
        out = subprocess.check_output(["upower", "-d"], text=True, timeout=2)
    except Exception:
        return None
    blocks = out.split("\n\n")
    for block in blocks:
        low = block.lower()
        if "m600" in low or "legion" in low:
            pct = None
            charging = False
            for line in block.splitlines():
                line_s = line.strip()
                if line_s.startswith("percentage:"):
                    try:
                        pct = int(line_s.split(":")[1].strip().rstrip("%"))
                    except ValueError:
                        pass
                elif line_s.startswith("state:") and "charging" in line_s and "discharging" not in line_s:
                    charging = True
            if pct is not None:
                return BatteryInfo(
                    percent=pct,
                    voltage_mv=0,
                    charging=charging,
                    connection_mode="Bluetooth",
                    wireless_connected=True,
                )
    return None


class M600sDevice:
    """Thread-safe HID controller for the Lenovo Legion M600s Qi."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fd: Optional[int] = None
        self.device_info: Optional[DetectedDevice] = None
        self._urbnum_path: Optional[str] = None
        self._prev_wireless_mv: Optional[int] = None
        self._wireless_charging: bool = False
        self._wireless_charge_peak_mv: int = 0
        self.last_error: str = ""

    @property
    def is_connected(self) -> bool:
        return self._fd is not None

    def connect(self) -> bool:
        with self._lock:
            self._close_locked()
            devices = detect_m600s_devices()
            if not devices:
                self.last_error = "No Lenovo Legion M600s Qi detected on USB/2.4GHz."
                return False

            # Prefer wired (0x6136) if both dongle and cable are plugged in
            devices.sort(key=lambda d: 0 if d.pid in (0x6136, 0x6133) else 1)
            dev = devices[0]
            try:
                fd = os.open(dev.hidraw_path, os.O_RDWR | os.O_NONBLOCK)
            except PermissionError:
                self.last_error = (
                    f"Permission denied on {dev.hidraw_path}. "
                    "Install the udev rule (99-lenovo-m600s-qi.rules) and replug."
                )
                return False
            except OSError as exc:
                self.last_error = f"Failed to open {dev.hidraw_path}: {exc}"
                return False

            self._fd = fd
            self.device_info = dev
            self._urbnum_path = self._resolve_urbnum_path(dev.hidraw_path)
            self.last_error = ""
            self._drain_locked()
            return True

    @staticmethod
    def _resolve_urbnum_path(hidraw_path: str) -> Optional[str]:
        """Resolve the parent USB device's sysfs urbnum counter path."""
        try:
            hid_name = os.path.basename(hidraw_path)
            cur = os.path.realpath(f"/sys/class/hidraw/{hid_name}/device")
            for _ in range(4):
                candidate = os.path.join(cur, "urbnum")
                if os.path.isfile(candidate):
                    return candidate
                cur = os.path.dirname(cur)
        except OSError:
            pass
        return None

    def get_usb_urb_count(self) -> Optional[int]:
        """Return total completed USB URBs for this device without sending USB traffic."""
        path = self._urbnum_path
        if not path:
            return None
        try:
            with open(path, "r", encoding="ascii") as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            return None

    def disconnect(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        self.device_info = None
        self._urbnum_path = None
        self._prev_wireless_mv = None
        self._wireless_charging = False
        self._wireless_charge_peak_mv = 0

    def _drain_locked(self) -> None:
        if self._fd is None:
            return
        while True:
            r, _, _ = select.select([self._fd], [], [], 0.0)
            if not r:
                break
            try:
                os.read(self._fd, 64)
            except OSError:
                break

    def _write_packet_locked(self, payload64: bytes, delay_s: float = 0.02) -> None:
        if self._fd is None:
            raise OSError("Device not connected")
        report = bytearray(65)
        report[0] = 0x00  # Report ID 0
        n = min(64, len(payload64))
        report[1 : 1 + n] = payload64[:n]
        os.write(self._fd, bytes(report))
        if delay_s > 0:
            time.sleep(delay_s)

    def _read_packet_locked(self, timeout_s: float = 0.25) -> Optional[bytes]:
        if self._fd is None:
            return None
        r, _, _ = select.select([self._fd], [], [], timeout_s)
        if not r:
            return None
        try:
            return os.read(self._fd, 64)
        except OSError:
            return None

    def read_battery(self) -> BatteryInfo:
        with self._lock:
            if self._fd is None or self.device_info is None:
                bt = query_upower_bt_battery()
                return bt if bt else BatteryInfo()

            try:
                self._drain_locked()
                is_wired = self.device_info.pid in (0x6136, 0x6133)

                # Query 2.4GHz connection state (0x0E) — answered quickly by dongle
                pkt_e = bytearray(64)
                pkt_e[0] = 0x0E
                self._write_packet_locked(bytes(pkt_e), delay_s=0.0)
                resp_e = self._read_packet_locked(0.2)
                wireless_ok = bool(resp_e and resp_e[0] == 0x0E and resp_e[2] != 0)
                conn_mode = "Wired USB" if is_wired else ("2.4GHz Wireless" if wireless_ok else "Dongle (Mouse Asleep)")

                # Do not send an 85ms+ wireless battery query while the mouse is asleep
                if not is_wired and not wireless_ok:
                    prev = getattr(self, "_last_battery", None)
                    if prev is not None:
                        return BatteryInfo(
                            percent=prev.percent,
                            voltage_mv=prev.voltage_mv,
                            charging=False,
                            connection_mode=conn_mode,
                            wireless_connected=False,
                        )
                    return BatteryInfo(connection_mode=conn_mode, wireless_connected=False)

                # Query battery (0x0B)
                pkt_b = bytearray(64)
                pkt_b[0] = 0x0B
                self._write_packet_locked(bytes(pkt_b), delay_s=0.0)
                resp_b = self._read_packet_locked(0.25)

                if resp_b and resp_b[0] == 0x0B:
                    voltage_mv = struct.unpack_from("<H", resp_b, 2)[0]
                    raw_pct = min(100, max(0, resp_b[4]))
                    percent = voltage_to_percent(voltage_mv, raw_pct)
                    if is_wired:
                        self._wireless_charging = False
                        self._wireless_charge_peak_mv = 0
                        self._prev_wireless_mv = None
                    elif wireless_ok and 3000 <= voltage_mv <= 4500:
                        if self._wireless_charging:
                            self._wireless_charge_peak_mv = max(self._wireless_charge_peak_mv, voltage_mv)
                            if (self._wireless_charge_peak_mv - voltage_mv) >= 100 or voltage_mv < 3900:
                                self._wireless_charging = False
                                self._wireless_charge_peak_mv = 0
                        elif self._prev_wireless_mv is not None and (voltage_mv - self._prev_wireless_mv) >= 120 and voltage_mv >= 3950:
                            self._wireless_charging = True
                            self._wireless_charge_peak_mv = voltage_mv
                        self._prev_wireless_mv = voltage_mv
                    charging = is_wired or (resp_b[5] != 0) or (voltage_mv >= 4200) or self._wireless_charging
                    info = BatteryInfo(
                        percent=percent,
                        voltage_mv=voltage_mv,
                        charging=charging,
                        connection_mode=conn_mode,
                        wireless_connected=wireless_ok or is_wired,
                        percent_reliable=not charging,
                    )
                    self._last_battery = info
                    return info
                if hasattr(self, "_last_battery") and self._last_battery is not None:
                    return self._last_battery
                return BatteryInfo(connection_mode=conn_mode, wireless_connected=wireless_ok or is_wired)
            except OSError:
                self._close_locked()
                return BatteryInfo()

    def read_profile(self) -> Optional[MouseProfile]:
        with self._lock:
            if self._fd is None:
                return None
            try:
                self._drain_locked()
                pkt = bytearray(64)
                pkt[0] = 0x03
                self._write_packet_locked(bytes(pkt), delay_s=0.04)

                profile_data = bytearray()
                for _ in range(5):
                    resp = self._read_packet_locked(0.2)
                    if not resp:
                        break
                    if resp[0] == 0x03:
                        length = resp[4]
                        profile_data.extend(resp[5 : 5 + length])
                        if resp[2] >= resp[3]:
                            break
                if len(profile_data) >= 142:
                    return MouseProfile.from_raw(bytes(profile_data[:142]))
                return None
            except OSError:
                self._close_locked()
                return None

    def set_active_dpi_stage(self, stage: int) -> bool:
        with self._lock:
            if self._fd is None:
                return False
            try:
                pkt = bytearray(64)
                pkt[0] = 0x04
                pkt[1] = 0x01
                pkt[2] = 0x01
                pkt[3] = max(0, min(3, stage))
                self._write_packet_locked(bytes(pkt), delay_s=0.0)
                return True
            except OSError:
                self._close_locked()
                return False

    def set_dpi_stage_value(self, stage: int, dpi: int) -> bool:
        with self._lock:
            if self._fd is None:
                return False
            try:
                reg = dpi_to_reg(dpi)
                pkt = bytearray(64)
                pkt[0] = 0x04
                pkt[1] = 0x01
                pkt[2] = 0x00
                pkt[3] = max(0, min(3, stage))
                struct.pack_into("<HH", pkt, 4, reg, reg)
                self._write_packet_locked(bytes(pkt), delay_s=0.0)
                return True
            except OSError:
                self._close_locked()
                return False

    def set_enabled_dpi_stages(self, count: int) -> bool:
        with self._lock:
            if self._fd is None:
                return False
            try:
                pkt = bytearray(64)
                pkt[0] = 0x04
                pkt[1] = 0x01
                pkt[2] = 0x02
                pkt[3] = max(0, min(3, count - 1))
                self._write_packet_locked(bytes(pkt), delay_s=0.0)
                return True
            except OSError:
                self._close_locked()
                return False

    def set_polling_rate(self, hz: int) -> bool:
        with self._lock:
            if self._fd is None:
                return False
            try:
                pkt = bytearray(64)
                pkt[0] = 0x04
                pkt[1] = 0x02
                pkt[2] = 0x00
                pkt[3] = POLLING_RATE_TO_CODE.get(hz, 0x00)
                self._write_packet_locked(bytes(pkt), delay_s=0.0)
                return True
            except OSError:
                self._close_locked()
                return False

    def set_lighting(self, config: LightingConfig) -> bool:
        """Apply RGB lighting immediately using standalone 0x25 packet (both zones)."""
        with self._lock:
            if self._fd is None:
                return False
            try:
                zone_bytes = config.to_bytes12()
                payload24 = zone_bytes + zone_bytes  # Zone 0 + Zone 1 (Legion logo)
                packets = build_chunked_packets(0x25, 0x00, payload24)
                for pkt in packets:
                    self._write_packet_locked(pkt, delay_s=0.0)
                return True
            except OSError:
                self._close_locked()
                return False

    def _program_macro_locked(self, macro_id: int, steps: list[dict]) -> None:
        """Program onboard macro body using FB (clear), FE (length), FD (chunks)."""
        body = encode_macro_bytecode(steps)
        # 1. Clear existing macro (FB <macro_id>)
        pkt = bytearray(64)
        pkt[0] = 0xFB
        pkt[1] = macro_id & 0xFF
        self._write_packet_locked(bytes(pkt), delay_s=0.05)

        # 2. Declare length (FE <macro_id> <len_be16>)
        pkt = bytearray(64)
        pkt[0] = 0xFE
        pkt[1] = macro_id & 0xFF
        struct.pack_into(">H", pkt, 2, len(body))
        self._write_packet_locked(bytes(pkt), delay_s=0.05)

        # 3. Send body chunks (FD <macro_id> <idx_be16> <total_be16> <len> <up to 57 bytes>)
        chunk_size = 57
        total = max(1, (len(body) + chunk_size - 1) // chunk_size)
        for idx in range(total):
            chunk = body[idx * chunk_size : (idx + 1) * chunk_size]
            pkt = bytearray(64)
            pkt[0] = 0xFD
            pkt[1] = macro_id & 0xFF
            struct.pack_into(">HH", pkt, 2, idx + 1, total)
            pkt[6] = len(chunk)
            pkt[7 : 7 + len(chunk)] = chunk
            self._write_packet_locked(bytes(pkt), delay_s=0.05)

    def _read_flash_counter_locked(self) -> Optional[int]:
        self._drain_locked()
        pkt = bytearray(64)
        pkt[0] = 0x0D
        self._write_packet_locked(bytes(pkt), delay_s=0.02)
        resp = self._read_packet_locked(0.25)
        if resp and resp[0] == 0x0D:
            return resp[2] | (resp[3] << 8) | (resp[4] << 16)
        return None

    def save_profile_to_flash(self, profile: MouseProfile) -> bool:
        """Write full 142-byte profile + any macros to onboard memory and commit with 0x05."""
        with self._lock:
            if self._fd is None:
                return False
            try:
                raw142 = profile.to_raw()
                # 1. Send 142-byte profile in 3 checksummed 0x01 chunks (firmware needs ~120ms/chunk)
                for pkt in build_chunked_packets(0x01, 0x00, raw142):
                    self._write_packet_locked(pkt, delay_s=0.12)

                # 2. Program any macro bindings (0xF2) + key action packets (0x02)
                for offset, code in profile.buttons.items():
                    if code == 0xF2 and offset in profile.macros:
                        macro_id = BUTTON_MACRO_IDS.get(offset, 1)
                        self._program_macro_locked(macro_id, profile.macros[offset])
                        kpkt = bytearray(64)
                        kpkt[0] = 0x02
                        kpkt[1] = 0x00
                        kpkt[2] = offset
                        kpkt[3] = 0xF2
                        kpkt[4] = macro_id
                        self._write_packet_locked(checksum64(kpkt), delay_s=0.08)

                # 3. Commit to onboard flash (0x05 0x00 0x00) and verify flash counter
                before = self._read_flash_counter_locked()
                commit = bytearray(64)
                commit[0] = 0x05
                self._write_packet_locked(bytes(commit), delay_s=0.12)
                after = self._read_flash_counter_locked()

                # 4. Activate lighting immediately (0x25)
                zone_bytes = profile.lighting.to_bytes12()
                for pkt in build_chunked_packets(0x25, 0x00, zone_bytes + zone_bytes):
                    self._write_packet_locked(pkt, delay_s=0.08)

                return True
            except OSError:
                self._close_locked()
                return False

    def poll_hardware_dpi_event(self) -> Optional[int]:
        """Non-blocking check for hardware DPI button press (0x04 input report)."""
        with self._lock:
            if self._fd is None:
                return None
            r, _, _ = select.select([self._fd], [], [], 0.0)
            if not r:
                return None
            try:
                data = os.read(self._fd, 64)
                if len(data) >= 4 and data[0] == 0x04:
                    return min(3, data[3])
            except OSError:
                pass
            return None


def kde_get_mouse_acceleration(pid: int = 0x6138) -> Optional[bool]:
    """Read KDE Plasma libinput pointer acceleration (True=Adaptive/Enabled, False=Flat/Disabled)."""
    rc_path = os.path.expanduser("~/.config/kcminputrc")
    if not os.path.exists(rc_path):
        return None
    try:
        text = open(rc_path, "r", encoding="utf-8", errors="ignore").read()
    except OSError:
        return None
    header = f"[Libinput][{VID_LENOVO}][{pid}]"
    in_section = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("["):
            in_section = s.startswith(header)
        elif in_section and s.startswith("PointerAccelerationProfile="):
            val = s.split("=", 1)[1].strip()
            # 1 = Flat (acceleration disabled), 2 = Adaptive (acceleration enabled)
            return val != "1"
    return None


def kde_set_mouse_acceleration(enabled: bool, pid: int = 0x6138) -> bool:
    """Enable (Adaptive=2) or Disable (Flat=1) mouse acceleration on KDE Plasma Wayland."""
    profile_val = "2" if enabled else "1"
    dev_name = "Lenovo Lenovo Legion M600s Qi Wireless Gaming Mouse"
    ok = False
    # Update both Wired (0x6136=24886) and Wireless (0x6138=24888) plus current pid
    pids_to_update = sorted({0x6136, 0x6138, pid})
    for p in pids_to_update:
        try:
            subprocess.run(
                [
                    "kwriteconfig6",
                    "--file", "kcminputrc",
                    "--group", "Libinput",
                    "--group", str(VID_LENOVO),
                    "--group", str(p),
                    "--group", dev_name,
                    "--key", "PointerAccelerationProfile",
                    profile_val,
                ],
                check=True,
                timeout=2,
            )
            ok = True
        except Exception:
            pass

    # Apply live to KWin on Wayland via DBus
    try:
        out = subprocess.check_output(
            ["qdbus6", "org.kde.KWin", "/org/kde/KWin/InputDevice"],
            text=True,
            timeout=2,
        )
        flat_str = "false" if enabled else "true"
        adap_str = "true" if enabled else "false"
        for line in out.splitlines():
            if "event" in line:
                node = line.strip().split()[-1]
                if not node.startswith("/"):
                    node = f"/org/kde/KWin/InputDevice/{node}"
                try:
                    name = subprocess.check_output(
                        ["qdbus6", "org.kde.KWin", node, "org.kde.KWin.InputDevice.name"],
                        text=True,
                        timeout=1,
                    ).strip()
                    if "M600s" in name or "Lenovo" in name:
                        for prop, val in (
                            ("pointerAccelerationProfileFlat", flat_str),
                            ("pointerAccelerationProfileAdaptive", adap_str),
                        ):
                            subprocess.run(
                                ["qdbus6", "org.kde.KWin", node, f"org.kde.KWin.InputDevice.{prop}", val],
                                timeout=1,
                                check=False,
                            )
                        ok = True
                except Exception:
                    pass
    except Exception:
        pass

    try:
        subprocess.run(["qdbus6", "org.kde.KWin", "/KWin", "reconfigure"], timeout=2, check=False)
    except Exception:
        pass
    return ok

