#!/usr/bin/env python3
"""
Lenovo Legion M600s Qi — Legion Accessory Central for Linux (PyQt6 + System Tray).

- Non-blocking background HID worker thread (no GUI or cursor freeze)
- Official Lenovo Legion Accessory Central visual theme & extracted M600s Qi assets
- Interactive clickable mouse photo for button remapping
- Live DPI, RGB lighting with glow preview, polling rate, LOD, KDE mouse acceleration
- Live battery & voltage telemetry + dynamic system tray icon + wireless sleep timer
"""

from __future__ import annotations

import dataclasses
import json
import queue
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from m600s_dialogs import AllButtonsDialog, KeyboardKeyDialog, MacroEditorDialog
from m600s_hid import (
    BUTTON_ACTIONS,
    BUTTON_SLOTS,
    BatteryInfo,
    LightingConfig,
    M600sDevice,
    MouseProfile,
    detect_m600s_devices,
    estimate_charging_percent,
    kde_get_mouse_acceleration,
    kde_set_mouse_acceleration,
)

APP_NAME = "Lenovo Legion M600s Qi"
BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "assets"
AUTOSTART_PATH = Path.home() / ".config" / "autostart" / "lenovo-m600s-qi.desktop"
CONFIG_PATH = Path.home() / ".config" / "lenovo-m600s-qi" / "profile.json"
LAUNCHER_PATH = BASE_DIR / "lenovo-m600s-qi"

STYLESHEET = """
QMainWindow {
    background-color: #0B0E14;
}
QWidget {
    color: #E6ECF5;
    font-family: "Inter", "Noto Sans", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#TopBar {
    background-color: rgba(14, 18, 26, 235);
    border-bottom: 1px solid #1E283A;
}
QFrame#Sidebar {
    background-color: rgba(13, 17, 25, 230);
    border-right: 1px solid #1E283A;
}
QFrame#Card {
    background-color: rgba(20, 26, 38, 215);
    border: 1px solid #263248;
    border-radius: 10px;
}
QPushButton#NavBtn {
    background-color: transparent;
    color: #93A3BC;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 0px;
    text-align: left;
    padding: 14px 18px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton#NavBtn:hover {
    background-color: rgba(0, 149, 255, 25);
    color: #FFFFFF;
}
QPushButton#NavBtnActive {
    background-color: rgba(0, 149, 255, 40);
    color: #FFFFFF;
    border: none;
    border-left: 3px solid #0095FF;
    border-radius: 0px;
    text-align: left;
    padding: 14px 18px;
    font-size: 13px;
    font-weight: 700;
}
QPushButton {
    background-color: #1C2434;
    color: #E6ECF5;
    border: 1px solid #2E3B54;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #253046;
    border-color: #0095FF;
}
QPushButton:pressed {
    background-color: #0077CC;
}
QPushButton#Primary {
    background-color: #0095FF;
    color: #FFFFFF;
    border: none;
}
QPushButton#Primary:hover {
    background-color: #1FA5FF;
}
QPushButton#StageActive {
    background-color: #0095FF;
    color: #FFFFFF;
    border: 1px solid #45B6FF;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #232E42;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #0095FF;
    width: 16px;
    height: 16px;
    margin: -5px 0;
    border-radius: 8px;
}
QSlider::sub-page:horizontal {
    background: #0095FF;
    border-radius: 3px;
}
QSpinBox, QComboBox {
    background-color: #111622;
    border: 1px solid #2E3B54;
    border-radius: 6px;
    padding: 6px 10px;
    color: #E6ECF5;
}
QProgressBar {
    background-color: #111622;
    border: 1px solid #2E3B54;
    border-radius: 6px;
    text-align: center;
    font-weight: 700;
    height: 20px;
}
QProgressBar::chunk {
    border-radius: 5px;
    background-color: #22C55E;
}
"""


def render_battery_tray_icon(battery: BatteryInfo, connected: bool) -> QIcon:
    """Render a crisp 64x64 battery icon for the system tray."""
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    if not connected and battery.connection_mode == "Disconnected":
        color = QColor("#64748B")
        text = "?"
    else:
        pct = battery.percent
        if battery.charging:
            color = QColor("#38BDF8")
        elif pct >= 50:
            color = QColor("#22C55E")
        elif pct >= 20:
            color = QColor("#F59E0B")
        else:
            color = QColor("#EF4444")
        text = "⚡" if (battery.charging and not battery.percent_reliable) else f"{pct}"

    p.setPen(QPen(color, 4))
    p.setBrush(QColor("#0B0E14"))
    p.drawRoundedRect(QRectF(4, 10, 56, 44), 10, 10)

    if connected or battery.connection_mode != "Disconnected":
        bar_pct = 100 if (battery.charging and not battery.percent_reliable) else battery.percent
        fill_w = max(0, min(48, int(48 * (bar_pct / 100.0))))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(8, 44, fill_w, 6), 3, 3)

    p.setPen(QColor("#FFFFFF"))
    font = QFont("Sans", 20 if len(text) <= 2 else 16, QFont.Weight.Bold)
    p.setFont(font)
    p.drawText(QRectF(4, 10, 56, 36), Qt.AlignmentFlag.AlignCenter, text)

    if battery.charging:
        p.setBrush(QColor("#FACC15"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(44, 42, 18, 18))
        p.setBrush(QColor("#0B0E14"))
        p.drawPolygon([
            QPointF(54, 44),
            QPointF(48, 52),
            QPointF(52, 52),
            QPointF(51, 58),
            QPointF(58, 50),
            QPointF(54, 50),
        ])

    p.end()
    return QIcon(pm)


# ------------------------------------------------ Background HID Worker --
class HidWorker(QThread):
    """Runs all HID I/O off the Qt GUI thread so the UI & cursor never freeze."""

    connected_sig = pyqtSignal(bool, str, int)
    battery_sig = pyqtSignal(object)
    profile_sig = pyqtSignal(object)
    status_sig = pyqtSignal(str)
    hw_dpi_sig = pyqtSignal(int)

    def __init__(self, device: M600sDevice) -> None:
        super().__init__()
        self.device = device
        self._q: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._running = True

    def enqueue(self, op: str, arg: Any = None) -> None:
        self._q.put((op, arg))

    def stop(self) -> None:
        self._running = False
        self._q.put(("quit", None))

    def run(self) -> None:
        while self._running:
            try:
                op, arg = self._q.get(timeout=0.25)
            except queue.Empty:
                # Non-blocking hardware DPI button check while idle
                stage = self.device.poll_hardware_dpi_event()
                if stage is not None:
                    self.hw_dpi_sig.emit(stage)
                continue

            if op == "quit":
                break
            elif op == "connect_sync":
                ok = self.device.connect()
                pid = self.device.device_info.pid if self.device.device_info else 0x6138
                msg = (
                    f"Connected to {self.device.device_info.hidraw_path}"
                    if ok and self.device.device_info
                    else (self.device.last_error or "Mouse not found")
                )
                self.connected_sig.emit(ok, msg, pid)
                if ok:
                    prof = self.device.read_profile()
                    if prof:
                        self.profile_sig.emit(prof)
                self.battery_sig.emit(self.device.read_battery())
            elif op == "battery":
                if not self.device.is_connected:
                    self.device.connect()
                self.battery_sig.emit(self.device.read_battery())
            elif op == "active_dpi":
                if self.device.set_active_dpi_stage(int(arg)):
                    self.status_sig.emit(f"Active DPI switched to Stage {int(arg) + 1}")
            elif op == "dpi_val":
                idx, dpi = arg
                if self.device.set_dpi_stage_value(idx, dpi):
                    self.status_sig.emit(f"Stage {idx + 1} DPI → {dpi}")
            elif op == "enabled_stages":
                if self.device.set_enabled_dpi_stages(int(arg)):
                    self.status_sig.emit(f"Enabled DPI stages → {arg}")
            elif op == "polling":
                if self.device.set_polling_rate(int(arg)):
                    self.status_sig.emit(f"Polling rate → {arg} Hz")
            elif op == "lighting":
                cfg: LightingConfig = arg
                if self.device.set_lighting(cfg):
                    self.status_sig.emit(f"Lighting → {cfg.effect.title()} ({cfg.brightness}%)")
            elif op == "save_flash":
                prof: MouseProfile = arg
                self.status_sig.emit("Saving profile to onboard flash...")
                if self.device.save_profile_to_flash(prof):
                    self.status_sig.emit("Saved all settings to mouse onboard flash!")
                else:
                    self.status_sig.emit("Failed to save profile to mouse.")
            elif op == "kde_accel":
                enabled, pid = arg
                ok = kde_set_mouse_acceleration(enabled, pid)
                mode = "Enabled (Adaptive)" if enabled else "Disabled (Flat / Raw)"
                self.status_sig.emit(f"KDE Mouse Acceleration → {mode}" if ok else "Could not update KDE acceleration")


# ------------------------------------ Interactive Mouse Photo Remapper --
class MouseButtonMapWidget(QWidget):
    """Full-area official M600s Qi photo with clickable hotspots & floating binding labels."""

    button_clicked = pyqtSignal(int, QPoint)  # (device_offset, global_pos)

    # (offset, number, name, nx, ny, label_side)
    HOTSPOTS: list[tuple[int, str, str, float, float, str]] = [
        (0, "1", "Left Click", 0.21, 0.29, "left"),
        (1, "2", "Right Click", 0.39, 0.29, "right"),
        (2, "3", "Middle Click", 0.30, 0.25, "top_far"),
        (6, "4", "Side Forward", 0.77, 0.38, "right"),
        (5, "5", "Side Back", 0.77, 0.50, "right"),
        (9, "6", "DPI Button", 0.67, 0.60, "left"),
    ]

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(560, 420)
        self.setMouseTracking(True)
        img_path = ASSETS_DIR / "m600sqi_buttons.png"
        self._pixmap = QPixmap(str(img_path)) if img_path.exists() else QPixmap()
        self.selected_offset: Optional[int] = None
        self._hover_offset: Optional[int] = None
        self._img_rect = QRectF()
        self._binding_labels: dict[int, str] = {}

    def set_binding_labels(self, labels: dict[int, str]) -> None:
        self._binding_labels = dict(labels)
        self.update()

    def _compute_img_rect(self) -> QRectF:
        if self._pixmap.isNull():
            return QRectF(0, 0, self.width(), self.height())
        pw, ph = self._pixmap.width(), self._pixmap.height()
        scale = min((self.width() - 40) / pw, (self.height() - 20) / ph)
        w, h = pw * scale, ph * scale
        return QRectF((self.width() - w) / 2.0, (self.height() - h) / 2.0, w, h)

    def _hotspot_center(self, nx: float, ny: float) -> QPointF:
        r = self._img_rect
        return QPointF(r.left() + nx * r.width(), r.top() + ny * r.height())

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        self._img_rect = self._compute_img_rect()
        if not self._pixmap.isNull():
            p.drawPixmap(self._img_rect.toRect(), self._pixmap)

        font_lbl = QFont("Sans", 9, QFont.Weight.Bold)
        for offset, num, name, nx, ny, side in self.HOTSPOTS:
            c = self._hotspot_center(nx, ny)
            is_sel = offset == self.selected_offset
            is_hov = offset == self._hover_offset
            radius = 17.0 if (is_sel or is_hov) else 14.0

            if is_sel or is_hov:
                glow = QRadialGradient(c, radius * 2.0)
                glow.setColorAt(0.0, QColor(0, 149, 255, 175))
                glow.setColorAt(1.0, QColor(0, 149, 255, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(glow))
                p.drawEllipse(c, radius * 2.0, radius * 2.0)

            fill = QColor("#0095FF") if is_sel else (QColor("#1F7AD8") if is_hov else QColor(15, 22, 34, 225))
            border = QColor("#FFFFFF") if is_sel else QColor("#0095FF")
            p.setPen(QPen(border, 2.2))
            p.setBrush(fill)
            p.drawEllipse(c, radius, radius)

            p.setPen(QColor("#FFFFFF"))
            p.setFont(QFont("Sans", 10, QFont.Weight.Bold))
            p.drawText(QRectF(c.x() - radius, c.y() - radius, radius * 2, radius * 2), Qt.AlignmentFlag.AlignCenter, num)

            # Floating pill showing current binding
            bind_txt = self._binding_labels.get(offset, name)
            p.setFont(font_lbl)
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(bind_txt) + 16
            th = 22
            if side == "left":
                rx, ry = c.x() - radius - tw - 10, c.y() - th / 2
            elif side == "right":
                rx, ry = c.x() + radius + 10, c.y() - th / 2
            elif side == "top_far":
                rx, ry = c.x() - tw / 2, self._img_rect.top() + self._img_rect.height() * 0.05
                # Thin connector line from pill bottom to hotspot top
                p.setPen(QPen(QColor("#0095FF"), 1.5))
                p.drawLine(QPointF(c.x(), ry + th), QPointF(c.x(), c.y() - radius))
            else:
                rx, ry = c.x() - tw / 2, c.y() - radius - th - 8
            pill = QRectF(rx, ry, tw, th)
            p.setPen(QPen(QColor("#0095FF") if (is_hov or is_sel) else QColor("#2E3B54"), 1.2))
            p.setBrush(QColor(14, 19, 30, 225))
            p.drawRoundedRect(pill, 6, 6)
            p.setPen(QColor("#E6ECF5"))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, bind_txt)

        p.end()

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        hit = None
        for offset, _num, _name, nx, ny, _side in self.HOTSPOTS:
            c = self._hotspot_center(nx, ny)
            if (pos - c).manhattanLength() <= 26:
                hit = offset
                break
        if hit != self._hover_offset:
            self._hover_offset = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit is not None else Qt.CursorShape.ArrowCursor)
            self.update()

    def mousePressEvent(self, event) -> None:
        pos = event.position()
        for offset, _num, _name, nx, ny, _side in self.HOTSPOTS:
            c = self._hotspot_center(nx, ny)
            if (pos - c).manhattanLength() <= 26:
                self.selected_offset = offset
                self.update()
                self.button_clicked.emit(offset, self.mapToGlobal(event.position().toPoint()))
                return


# ------------------------------------------ Lighting Hero Glow Preview --
class MouseLightingPreview(QWidget):
    """Official M600s Qi hero photo with live animated RGB preview on the Legion logo."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(280, 340)
        img_path = ASSETS_DIR / "m600sqi_hero.png"
        mask_path = ASSETS_DIR / "m600sqi_logo_mask.png"
        self._pixmap = QPixmap(str(img_path)) if img_path.exists() else QPixmap()
        self._logo_mask = QPixmap(str(mask_path)) if mask_path.exists() else QPixmap()
        self._cached_size = None
        self._scaled_mouse = QPixmap()
        self._scaled_mask = QPixmap()
        self._tinted_buf = QPixmap()
        self._effect = "rainbow"
        self._color1 = QColor("#00D2FF")
        self._color2: Optional[QColor] = None
        self._brightness = 100
        self._speed = 5
        self._phase = 0.0
        self._rand_color = QColor("#00D2FF")
        self._rand_tick = 0

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)  # ~60 FPS
        self._anim_timer.timeout.connect(self._tick)
        self._anim_timer.start()

    def set_preview(
        self,
        effect: str,
        color1: QColor,
        color2: Optional[QColor],
        brightness: int,
        speed: int,
    ) -> None:
        self._effect = effect.lower()
        self._color1 = QColor(color1)
        self._color2 = QColor(color2) if color2 is not None else None
        self._brightness = max(0, min(100, brightness))
        self._speed = max(1, min(3, speed))
        self.update()

    def _tick(self) -> None:
        if not self.isVisible():
            return
        if self._effect in ("rainbow", "breathing", "random"):
            # Calibrated to match M600s Qi hardware speed levels 1 (Slow), 2 (Medium), 3 (Fast)
            step_map = {1: 0.0012, 2: 0.0028, 3: 0.0055}
            self._phase = (self._phase + step_map.get(self._speed, 0.0028)) % 1.0
            if self._effect == "random":
                self._rand_tick += 1
                if self._rand_tick >= {1: 90, 2: 50, 3: 25}.get(self._speed, 50):
                    self._rand_tick = 0
                    hue = int((self._phase * 360 * 7) % 360)
                    self._rand_color = QColor.fromHsv(hue, 230, 255)
            self.update()

    def _current_color_and_intensity(self) -> tuple[QColor, float]:
        import math

        br = self._brightness / 100.0
        if self._effect == "off" or br <= 0.0:
            return QColor(0, 0, 0), 0.0
        if self._effect == "static":
            return self._color1, br
        if self._effect == "rainbow":
            return QColor.fromHsv(int(self._phase * 360) % 360, 235, 255), br
        if self._effect == "random":
            return self._rand_color, br
        if self._effect == "breathing":
            wave = 0.5 - 0.5 * math.cos(self._phase * 2.0 * math.pi)
            if self._color2 is not None:
                c = QColor(
                    int(self._color1.red() * (1 - wave) + self._color2.red() * wave),
                    int(self._color1.green() * (1 - wave) + self._color2.green() * wave),
                    int(self._color1.blue() * (1 - wave) + self._color2.blue() * wave),
                )
                return c, br
            return self._color1, br * wave
        return self._color1, br

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        if not self._pixmap.isNull():
            pw, ph = self._pixmap.width(), self._pixmap.height()
            scale = min(self.width() / pw, self.height() / ph)
            w, h = int(pw * scale), int(ph * scale)
            rect = QRectF((self.width() - w) / 2.0, (self.height() - h) / 2.0, w, h)

            if self._cached_size != (w, h):
                self._cached_size = (w, h)
                self._scaled_mouse = self._pixmap.scaled(
                    w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
                if not self._logo_mask.isNull():
                    self._scaled_mask = self._logo_mask.scaled(
                        w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                    )
                    self._tinted_buf = QPixmap(self._scaled_mask.size())

            color, intensity = self._current_color_and_intensity()
            logo_center = QPointF(rect.center().x(), rect.top() + rect.height() * 0.68)

            # Ambient glow behind the mouse
            if intensity > 0.01:
                c_bg = QColor(color)
                c_bg.setAlpha(int(145 * intensity))
                grad = QRadialGradient(logo_center, rect.width() * 0.44)
                grad.setColorAt(0.0, c_bg)
                grad.setColorAt(1.0, QColor(0, 0, 0, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(grad))
                p.drawEllipse(logo_center, rect.width() * 0.44, rect.width() * 0.44)

            p.drawPixmap(int(rect.left()), int(rect.top()), self._scaled_mouse)

            # Tint ONLY the exact LEGION letter pixels using pre-scaled cached mask
            if not self._scaled_mask.isNull():
                self._tinted_buf.fill(Qt.GlobalColor.transparent)
                tp = QPainter(self._tinted_buf)
                tp.drawPixmap(0, 0, self._scaled_mask)
                tp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                if intensity <= 0.01:
                    tp.fillRect(self._tinted_buf.rect(), QColor(52, 56, 62, 235))
                else:
                    c_let = QColor(color)
                    c_let.setAlpha(int(255 * max(0.25, intensity)))
                    tp.fillRect(self._tinted_buf.rect(), c_let)
                tp.end()
                p.drawPixmap(int(rect.left()), int(rect.top()), self._tinted_buf)

            if intensity > 0.01:
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
                c_glow = QColor(color)
                c_glow.setAlpha(int(95 * intensity))
                g2 = QRadialGradient(logo_center, rect.width() * 0.16)
                g2.setColorAt(0.0, c_glow)
                g2.setColorAt(1.0, QColor(0, 0, 0, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(g2))
                p.drawEllipse(logo_center, rect.width() * 0.16, rect.width() * 0.16)
        p.end()


# -------------------------------------------------- Background Canvas --
class LegionBackdrop(QWidget):
    """Paints the official Legion dark blue wave background smoothly (cached on resize)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        bg = ASSETS_DIR / "bg_legion.png"
        self._bg = QPixmap(str(bg)) if bg.exists() else QPixmap()
        self._cached_size = None
        self._scaled_bg = QPixmap()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0B0E14"))
        if not self._bg.isNull():
            if self._cached_size != self.size():
                self._cached_size = self.size()
                self._scaled_bg = self._bg.scaled(
                    self.size(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            p.setOpacity(0.55)
            x = (self.width() - self._scaled_bg.width()) // 2
            y = (self.height() - self._scaled_bg.height()) // 2
            p.drawPixmap(x, y, self._scaled_bg)
        p.end()


# ------------------------------------------------------- Main Window --
class M600sWindow(QMainWindow):
    def __init__(self, start_minimized: bool = False) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(940, 650)

        self.device = M600sDevice()
        self.worker = HidWorker(self.device)
        self.worker.connected_sig.connect(self._on_connected)
        self.worker.battery_sig.connect(self._on_battery)
        self.worker.profile_sig.connect(self._on_profile_loaded)
        self.worker.status_sig.connect(self._set_status)
        self.worker.hw_dpi_sig.connect(self._on_hw_dpi_event)

        self.battery = BatteryInfo()
        self.profile: Optional[MouseProfile] = None
        self.current_pid: int = 0x6138
        self._remembered_dpi_stage: Optional[int] = None
        self._last_wireless_pct: Optional[int] = None
        self._last_wireless_ts: Optional[float] = None
        self._charge_start_pct: Optional[int] = None
        self._charge_start_ts: Optional[float] = None
        self._post_charge_until: float = 0.0
        self._post_charge_cap_pct: Optional[int] = None
        self.color1 = QColor(0, 210, 255)
        self.color2 = QColor(255, 42, 75)
        self._low_batt_notified = False
        self._syncing_ui = False

        # Debounce timers so sliders never flood the 2.4GHz wireless dongle
        self._lighting_debounce = QTimer(self)
        self._lighting_debounce.setSingleShot(True)
        self._lighting_debounce.setInterval(180)
        self._lighting_debounce.timeout.connect(self._send_lighting_now)

        self._dpi_pending: Optional[tuple[int, int]] = None
        self._dpi_debounce = QTimer(self)
        self._dpi_debounce.setSingleShot(True)
        self._dpi_debounce.setInterval(180)
        self._dpi_debounce.timeout.connect(self._send_dpi_now)

        self._build_ui()
        self._load_local_config()
        self._build_tray()

        self.worker.start()
        self.worker.enqueue("connect_sync")

        self._battery_timer = QTimer(self)
        self._battery_timer.timeout.connect(self._on_battery_timer)
        self._battery_timer.start(300000 if start_minimized else 60000)

        self._battery_idle_timer = QTimer(self)
        self._battery_idle_timer.setSingleShot(True)
        self._battery_idle_timer.setInterval(1500)
        self._battery_idle_timer.timeout.connect(self._on_battery_idle_check)
        self._pending_batt_urb: Optional[int] = None
        self._pending_batt_deadline: float = 0.0
        self._last_batt_req_ts: float = 0.0

        # Lightweight 2s /sys/class/hidraw hotplug watcher (zero USB traffic)
        self._last_dev_sig: Optional[tuple[str, int]] = None
        self._hotplug_timer = QTimer(self)
        self._hotplug_timer.timeout.connect(self._check_hotplug)
        self._hotplug_timer.start(2000)

        if not start_minimized:
            self.show()

    # ------------------------------------------------------------------ UI --
    def _build_ui(self) -> None:
        backdrop = LegionBackdrop()
        self.setCentralWidget(backdrop)
        root_layout = QVBoxLayout(backdrop)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # Top Bar (Legion Accessory Central style)
        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_bar.setFixedHeight(68)
        tb_l = QHBoxLayout(top_bar)
        tb_l.setContentsMargins(18, 8, 18, 8)
        tb_l.setSpacing(14)

        logo_lbl = QLabel()
        logo_path = ASSETS_DIR / "legion_logo.png"
        if logo_path.exists():
            logo_lbl.setPixmap(QPixmap(str(logo_path)).scaledToHeight(28, Qt.TransformationMode.SmoothTransformation))
        else:
            logo_lbl.setText("LEGION")
            logo_lbl.setStyleSheet("font-size: 20px; font-weight: 900; color: #FFFFFF;")
        tb_l.addWidget(logo_lbl)

        sep = QLabel("|")
        sep.setStyleSheet("color: #2E3B54; font-size: 20px;")
        tb_l.addWidget(sep)

        dev_col = QVBoxLayout()
        dev_col.setSpacing(1)
        dev_title = QLabel("M600s Qi Wireless Gaming Mouse")
        dev_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #FFFFFF;")
        self.conn_lbl = QLabel("Connecting...")
        self.conn_lbl.setStyleSheet("font-size: 11px; color: #8FA2BF;")
        dev_col.addWidget(dev_title)
        dev_col.addWidget(self.conn_lbl)
        tb_l.addLayout(dev_col, 1)

        # Battery gauge
        batt_col = QVBoxLayout()
        batt_col.setSpacing(2)
        self.batt_bar = QProgressBar()
        self.batt_bar.setRange(0, 100)
        self.batt_bar.setFixedWidth(165)
        self.batt_detail_lbl = QLabel("-- % | -- V")
        self.batt_detail_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.batt_detail_lbl.setStyleSheet("font-size: 11px; color: #8FA2BF;")
        batt_col.addWidget(self.batt_bar)
        batt_col.addWidget(self.batt_detail_lbl)
        tb_l.addLayout(batt_col)

        btn_reconn = QPushButton("Reconnect")
        btn_reconn.clicked.connect(lambda: self.worker.enqueue("connect_sync"))
        btn_save = QPushButton("Save to Mouse")
        btn_save.setObjectName("Primary")
        btn_save.clicked.connect(self._save_to_flash)
        tb_l.addWidget(btn_reconn)
        tb_l.addWidget(btn_save)
        root_layout.addWidget(top_bar)

        # Body: Left Sidebar + Right Stacked Pages
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(195)
        sb_l = QVBoxLayout(sidebar)
        sb_l.setContentsMargins(0, 16, 0, 16)
        sb_l.setSpacing(4)

        self.nav_buttons: list[QPushButton] = []
        nav_items = [
            "Buttons",
            "Sensor && DPI",
            "RGB Lighting",
            "Power && Sleep",
        ]
        for idx, title in enumerate(nav_items):
            b = QPushButton(title)
            b.setObjectName("NavBtnActive" if idx == 0 else "NavBtn")
            b.clicked.connect(lambda _, i=idx: self._switch_page(i))
            sb_l.addWidget(b)
            self.nav_buttons.append(b)

        sb_l.addStretch()
        btn_exp = QPushButton("Export Profile")
        btn_exp.clicked.connect(self._export_json)
        btn_imp = QPushButton("Import Profile")
        btn_imp.clicked.connect(self._import_json)
        sb_pad = QVBoxLayout()
        sb_pad.setContentsMargins(14, 0, 14, 0)
        sb_pad.setSpacing(8)
        sb_pad.addWidget(btn_exp)
        sb_pad.addWidget(btn_imp)
        sb_l.addLayout(sb_pad)
        body.addWidget(sidebar)

        # Stacked content pages
        right_col = QVBoxLayout()
        right_col.setContentsMargins(20, 18, 20, 12)
        right_col.setSpacing(10)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_buttons_page())
        self.stack.addWidget(self._build_dpi_page())
        self.stack.addWidget(self._build_lighting_page())
        self.stack.addWidget(self._build_power_page())
        right_col.addWidget(self.stack, 1)

        self.status_lbl = QLabel("Ready")
        self.status_lbl.setStyleSheet("color: #8FA2BF; font-size: 12px;")
        right_col.addWidget(self.status_lbl)

        body.addLayout(right_col, 1)
        root_layout.addLayout(body, 1)

    def _switch_page(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        for i, b in enumerate(self.nav_buttons):
            b.setObjectName("NavBtnActive" if i == idx else "NavBtn")
            b.style().unpolish(b)
            b.style().polish(b)

    # ------------------------------------------------------- Page 0: Buttons
    def _build_buttons_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)
        layout.setContentsMargins(0, 0, 0, 0)

        # Top toolbar for Buttons page
        bar = QFrame()
        bar.setObjectName("Card")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(14, 10, 14, 10)
        hint = QLabel("Click any numbered button on the mouse photo to remap it (Mouse, Keyboard Key, or Macro)")
        hint.setStyleSheet("color: #9EB0CC; font-size: 12px;")
        bl.addWidget(hint, 1)

        all_btn = QPushButton("All Buttons List…")
        all_btn.clicked.connect(self._open_all_buttons_dialog)
        bl.addWidget(all_btn)
        layout.addWidget(bar)

        # Full-area interactive mouse photo
        photo_card = QFrame()
        photo_card.setObjectName("Card")
        pl = QVBoxLayout(photo_card)
        pl.setContentsMargins(8, 8, 8, 8)
        self.mouse_map = MouseButtonMapWidget()
        self.mouse_map.button_clicked.connect(self._open_button_remap_menu)
        pl.addWidget(self.mouse_map, 1)
        layout.addWidget(photo_card, 1)

        self._button_codes: dict[int, int] = {0: 0xB0, 1: 0xB1, 2: 0xB2, 5: 0xB3, 6: 0xB4, 9: 0xC1}
        self._button_macros: dict[int, list[dict]] = {}
        self._button_labels: dict[int, str] = {}
        self._refresh_button_map_labels()
        return page

    def _get_button_binding_label(self, offset: int) -> str:
        code = self._button_codes.get(offset, 0x00)
        if code == 0xF2:
            return self._button_labels.get(offset, "Macro")
        return BUTTON_ACTIONS.get(code, f"0x{code:02X}")

    def _refresh_button_map_labels(self) -> None:
        labels = {offset: self._get_button_binding_label(offset) for offset, _ in BUTTON_SLOTS}
        self.mouse_map.set_binding_labels(labels)

    def _open_button_remap_menu(self, offset: int, global_pos: QPoint) -> None:
        slot_name = dict(BUTTON_SLOTS).get(offset, f"Button {offset}")
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background-color: #141A26; border: 1px solid #0095FF; padding: 6px; }"
            "QMenu::item { padding: 7px 18px; color: #E6ECF5; }"
            "QMenu::item:selected { background-color: #0095FF; color: #FFFFFF; border-radius: 4px; }"
        )

        header = QAction(f"Remap: {slot_name}", menu)
        header.setEnabled(False)
        menu.addAction(header)
        menu.addSeparator()

        # Submenu: Standard Mouse & DPI Actions
        mouse_sub = menu.addMenu("Mouse / DPI Action")
        for code, name in BUTTON_ACTIONS.items():
            act = QAction(name, mouse_sub)
            act.triggered.connect(lambda _, o=offset, c=code: self._assign_mouse_action(o, c))
            mouse_sub.addAction(act)

        # Keyboard Key / Shortcut
        kb_act = QAction("Keyboard Key / Shortcut…", menu)
        kb_act.triggered.connect(lambda _, o=offset, n=slot_name: self._assign_keyboard_key(o, n))
        menu.addAction(kb_act)

        # Multi-step Macro
        macro_act = QAction("Keyboard / Mouse Macro…", menu)
        macro_act.triggered.connect(lambda _, o=offset, n=slot_name: self._assign_macro(o, n))
        menu.addAction(macro_act)

        menu.exec(global_pos)

    def _assign_mouse_action(self, offset: int, code: int) -> None:
        self._button_codes[offset] = code
        self._button_macros.pop(offset, None)
        self._button_labels.pop(offset, None)
        self._refresh_button_map_labels()
        slot_name = dict(BUTTON_SLOTS).get(offset, "")
        self.status_lbl.setText(f"{slot_name} → {BUTTON_ACTIONS.get(code, '')} (click 'Save to Mouse' to apply)")

    def _assign_keyboard_key(self, offset: int, slot_name: str) -> None:
        dlg = KeyboardKeyDialog(slot_name, self)
        if dlg.exec() and dlg.result_steps:
            self._button_codes[offset] = 0xF2
            self._button_macros[offset] = dlg.result_steps
            self._button_labels[offset] = dlg.result_label
            self._refresh_button_map_labels()
            self.status_lbl.setText(f"{slot_name} → {dlg.result_label} (click 'Save to Mouse' to apply)")

    def _assign_macro(self, offset: int, slot_name: str) -> None:
        dlg = MacroEditorDialog(slot_name, self._button_macros.get(offset), self)
        if dlg.exec() and dlg.result_steps:
            self._button_codes[offset] = 0xF2
            self._button_macros[offset] = dlg.result_steps
            self._button_labels[offset] = dlg.result_label
            self._refresh_button_map_labels()
            self.status_lbl.setText(f"{slot_name} → {dlg.result_label} (click 'Save to Mouse' to apply)")

    def _open_all_buttons_dialog(self) -> None:
        def _remap_from_list(offset: int, anchor_btn: QPushButton) -> None:
            pos = anchor_btn.mapToGlobal(QPoint(0, anchor_btn.height()))
            self._open_button_remap_menu(offset, pos)

        dlg = AllButtonsDialog(self._get_button_binding_label, _remap_from_list, self)
        dlg.exec()

    # ----------------------------------------------------- Page 1: Sensor/DPI
    def _build_dpi_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)

        # Active stage + enabled stages
        top_card = QFrame()
        top_card.setObjectName("Card")
        tl = QHBoxLayout(top_card)
        tl.setContentsMargins(14, 12, 14, 12)
        tl.addWidget(QLabel("Active DPI Stage:"))
        self.stage_buttons: list[QPushButton] = []
        for i in range(4):
            b = QPushButton(f"Stage {i + 1}")
            b.clicked.connect(lambda _, idx=i: self._select_dpi_stage(idx))
            self.stage_buttons.append(b)
            tl.addWidget(b)
        tl.addStretch()
        tl.addWidget(QLabel("Enabled Stages:"))
        self.enabled_stages_spin = QSpinBox()
        self.enabled_stages_spin.setRange(1, 4)
        self.enabled_stages_spin.setValue(4)
        self.enabled_stages_spin.valueChanged.connect(self._on_enabled_stages_changed)
        tl.addWidget(self.enabled_stages_spin)
        layout.addWidget(top_card)

        # 4 DPI Stages
        self.dpi_sliders: list[QSlider] = []
        self.dpi_spins: list[QSpinBox] = []
        defaults = [400, 800, 1600, 2400]

        for i in range(4):
            card = QFrame()
            card.setObjectName("Card")
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 10, 14, 10)
            lbl = QLabel(f"Stage {i + 1}")
            lbl.setFixedWidth(60)
            lbl.setStyleSheet("font-weight: 700;")

            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(1, 190)
            slider.setValue(defaults[i] // 100)

            spin = QSpinBox()
            spin.setRange(100, 19000)
            spin.setSingleStep(100)
            spin.setSuffix(" DPI")
            spin.setValue(defaults[i])
            spin.setFixedWidth(115)

            slider.valueChanged.connect(lambda val, idx=i: self._on_dpi_slider_move(idx, val * 100))
            slider.sliderReleased.connect(lambda idx=i: self._on_dpi_slider_release(idx))
            spin.valueChanged.connect(lambda val, idx=i: self._on_dpi_spin(idx, val))

            row.addWidget(lbl)
            row.addWidget(slider, 1)
            row.addWidget(spin)
            for preset in (400, 800, 1600, 3200):
                pb = QPushButton(str(preset))
                pb.setFixedWidth(60)
                pb.setStyleSheet("padding: 6px 4px;")
                pb.clicked.connect(lambda _, idx=i, v=preset: self.dpi_spins[idx].setValue(v))
                row.addWidget(pb)

            self.dpi_sliders.append(slider)
            self.dpi_spins.append(spin)
            layout.addWidget(card)

        # Polling Rate, LOD, and KDE Mouse Acceleration
        perf_card = QFrame()
        perf_card.setObjectName("Card")
        pl = QGridLayout(perf_card)
        pl.setContentsMargins(14, 12, 14, 12)
        pl.setSpacing(12)

        pl.addWidget(QLabel("Polling Rate:"), 0, 0)
        self.poll_combo = QComboBox()
        self.poll_combo.addItems(["125 Hz", "250 Hz", "500 Hz", "1000 Hz"])
        self.poll_combo.setCurrentText("1000 Hz")
        self.poll_combo.currentTextChanged.connect(self._on_polling_changed)
        pl.addWidget(self.poll_combo, 0, 1)

        pl.addWidget(QLabel("Lift-Off Distance (LOD):"), 0, 2)
        self.lod_combo = QComboBox()
        self.lod_combo.addItems(["Low (1mm)", "High (2mm)"])
        pl.addWidget(self.lod_combo, 0, 3)

        self.accel_chk = QCheckBox("Enable Mouse Acceleration (KDE Adaptive Profile — uncheck for Flat / Raw Gaming Input)")
        accel_state = kde_get_mouse_acceleration(self.current_pid)
        self.accel_chk.setChecked(bool(accel_state) if accel_state is not None else False)
        self.accel_chk.toggled.connect(self._on_accel_toggled)
        pl.addWidget(self.accel_chk, 1, 0, 1, 4)

        layout.addWidget(perf_card)
        layout.addStretch()
        return page

    # ------------------------------------------------------ Page 2: Lighting
    def _build_lighting_page(self) -> QWidget:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setSpacing(16)

        # Left: Hero mouse preview with live glow
        prev_card = QFrame()
        prev_card.setObjectName("Card")
        pl = QVBoxLayout(prev_card)
        self.light_preview = MouseLightingPreview()
        pl.addWidget(self.light_preview, 1)
        layout.addWidget(prev_card, 2)

        # Right: Controls
        ctrl_card = QFrame()
        ctrl_card.setObjectName("Card")
        cl = QVBoxLayout(ctrl_card)
        cl.setContentsMargins(16, 16, 16, 16)
        cl.setSpacing(12)

        grid = QGridLayout()
        grid.setSpacing(10)

        grid.addWidget(QLabel("Effect Mode:"), 0, 0)
        self.effect_combo = QComboBox()
        self.effect_combo.addItems(["Rainbow", "Static", "Breathing", "Random", "Off"])
        self.effect_combo.currentTextChanged.connect(self._schedule_lighting)
        grid.addWidget(self.effect_combo, 0, 1, 1, 2)

        self.bright_title_lbl = QLabel("Brightness:")
        grid.addWidget(self.bright_title_lbl, 1, 0)
        self.bright_slider = QSlider(Qt.Orientation.Horizontal)
        self.bright_slider.setRange(0, 100)
        self.bright_slider.setValue(100)
        self.bright_lbl = QLabel("100%")
        self.bright_lbl.setFixedWidth(42)
        self.bright_slider.valueChanged.connect(self._on_bright_move)
        self.bright_slider.sliderReleased.connect(self._schedule_lighting)
        grid.addWidget(self.bright_slider, 1, 1)
        grid.addWidget(self.bright_lbl, 1, 2)

        self.speed_title_lbl = QLabel("Speed:")
        grid.addWidget(self.speed_title_lbl, 2, 0)
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(1, 3)
        self.speed_slider.setValue(2)
        self.speed_lbl = QLabel("Medium")
        self.speed_lbl.setFixedWidth(58)
        self.speed_slider.valueChanged.connect(self._on_speed_move)
        self.speed_slider.sliderReleased.connect(self._schedule_lighting)
        grid.addWidget(self.speed_slider, 2, 1)
        grid.addWidget(self.speed_lbl, 2, 2)

        grid.addWidget(QLabel("Primary Color:"), 3, 0)
        self.c1_btn = QPushButton("Choose Color 1")
        self.c1_btn.clicked.connect(self._pick_color1)
        grid.addWidget(self.c1_btn, 3, 1, 1, 2)

        self.dual_color_chk = QCheckBox("2nd Color (Breathing)")
        self.dual_color_chk.toggled.connect(self._schedule_lighting)
        grid.addWidget(self.dual_color_chk, 4, 0)
        self.c2_btn = QPushButton("Choose Color 2")
        self.c2_btn.clicked.connect(self._pick_color2)
        grid.addWidget(self.c2_btn, 4, 1, 1, 2)
        cl.addLayout(grid)

        # Quick swatches
        sw_lbl = QLabel("Quick Legion Colors:")
        sw_lbl.setStyleSheet("color: #8FA2BF; font-size: 12px;")
        cl.addWidget(sw_lbl)
        sw_grid = QGridLayout()
        swatches = [
            ("Legion Cyan", "#00C8FF"),
            ("Legion Red", "#FF0000"),
            ("Purple", "#8000FF"),
            ("Pure Green", "#00FF00"),
            ("Gold", "#FF7A00"),
            ("White", "#FFFFFF"),
        ]
        for idx, (name, hex_c) in enumerate(swatches):
            b = QPushButton(name)
            b.setStyleSheet(f"border-left: 5px solid {hex_c};")
            b.clicked.connect(lambda _, h=hex_c: self._apply_swatch(h))
            sw_grid.addWidget(b, idx // 3, idx % 3)
        cl.addLayout(sw_grid)
        cl.addStretch()

        self._refresh_color_buttons()
        layout.addWidget(ctrl_card, 3)
        return page

    # --------------------------------------------------------- Page 3: Power
    def _build_power_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)

        sleep_card = QFrame()
        sleep_card.setObjectName("Card")
        sl = QVBoxLayout(sleep_card)
        sl.setContentsMargins(16, 16, 16, 16)
        sl.setSpacing(10)

        t = QLabel("Wireless Inactivity Sleep Timer")
        t.setStyleSheet("font-size: 15px; font-weight: 700; color: #FFFFFF;")
        sl.addWidget(t)
        sl.addWidget(QLabel("Time of inactivity before the mouse enters wireless sleep mode (0 = Never)."))

        row = QHBoxLayout()
        row.addWidget(QLabel("Sleep After:"))
        self.sleep_spin = QSpinBox()
        self.sleep_spin.setRange(0, 60)
        self.sleep_spin.setSuffix(" min")
        self.sleep_spin.setValue(3)
        row.addWidget(self.sleep_spin)
        for mins in (1, 3, 5, 10, 15, 30, 0):
            pb = QPushButton("Never" if mins == 0 else f"{mins}m")
            pb.clicked.connect(lambda _, m=mins: self.sleep_spin.setValue(m))
            row.addWidget(pb)
        row.addStretch()
        sl.addLayout(row)

        save_btn = QPushButton("Save Sleep Timer to Mouse")
        save_btn.setObjectName("Primary")
        save_btn.clicked.connect(self._save_to_flash)
        sl.addWidget(save_btn)
        layout.addWidget(sleep_card)

        sys_card = QFrame()
        sys_card.setObjectName("Card")
        sys_l = QVBoxLayout(sys_card)
        sys_l.setContentsMargins(16, 16, 16, 16)
        sys_l.setSpacing(10)
        st = QLabel("System Tray & Notifications")
        st.setStyleSheet("font-size: 15px; font-weight: 700; color: #FFFFFF;")
        sys_l.addWidget(st)

        low_row = QHBoxLayout()
        self.low_batt_chk = QCheckBox("Send desktop notification when battery drops to or below:")
        self.low_batt_chk.setChecked(True)
        self.low_batt_spin = QSpinBox()
        self.low_batt_spin.setRange(1, 95)
        self.low_batt_spin.setSuffix("%")
        self.low_batt_spin.setValue(15)
        self.low_batt_spin.setFixedWidth(72)
        self.low_batt_spin.setEnabled(self.low_batt_chk.isChecked())
        self.low_batt_chk.toggled.connect(self._on_low_batt_prefs_changed)
        self.low_batt_spin.valueChanged.connect(self._on_low_batt_prefs_changed)
        low_row.addWidget(self.low_batt_chk)
        low_row.addWidget(self.low_batt_spin)
        low_row.addStretch()
        sys_l.addLayout(low_row)

        self.autostart_chk = QCheckBox("Start minimized in system tray on login")
        self.autostart_chk.setChecked(AUTOSTART_PATH.exists())
        self.autostart_chk.toggled.connect(self._toggle_autostart)
        sys_l.addWidget(self.autostart_chk)
        layout.addWidget(sys_card)

        layout.addStretch()
        return page

    # --------------------------------------------------------------- Tray --
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(render_battery_tray_icon(self.battery, False))
        self.tray.activated.connect(self._on_tray_activated)

        menu = QMenu()
        menu.aboutToShow.connect(self._request_battery_now)
        self.tray_status_act = QAction("Battery: --%", self)
        self.tray_status_act.setEnabled(False)
        menu.addAction(self.tray_status_act)
        menu.addSeparator()

        dpi_menu = menu.addMenu("Quick DPI Stage")
        self.tray_dpi_actions: list[QAction] = []
        for i in range(4):
            act = QAction(f"Stage {i + 1}", self)
            act.triggered.connect(lambda _, idx=i: self._select_dpi_stage(idx))
            dpi_menu.addAction(act)
            self.tray_dpi_actions.append(act)

        rgb_menu = menu.addMenu("Quick Lighting")
        for eff in ("Rainbow", "Static", "Breathing", "Random", "Off"):
            act = QAction(eff, self)
            act.triggered.connect(lambda _, e=eff: self.effect_combo.setCurrentText(e))
            rgb_menu.addAction(act)

        menu.addSeparator()
        open_act = QAction("Open Control Center", self)
        open_act.triggered.connect(self._show_window)
        menu.addAction(open_act)

        quit_act = QAction("Quit", self)
        quit_act.triggered.connect(self._quit_app)
        menu.addAction(quit_act)

        self.tray.setContextMenu(menu)
        self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible():
                self.hide()
                self._update_battery_poll_interval()
            else:
                self._show_window()

    def _show_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self._update_battery_poll_interval()
        self._request_battery_now()

    def _quit_app(self) -> None:
        self.worker.stop()
        self.worker.wait(1000)
        self.device.disconnect()
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event) -> None:
        event.ignore()
        self.hide()
        self._update_battery_poll_interval()

    # --------------------------------------------------- Worker Callbacks --
    def _set_status(self, text: str) -> None:
        self.status_lbl.setText(text)

    def _check_hotplug(self) -> None:
        """Detect USB cable plug/unplug or dongle removal within 2s with zero HID traffic."""
        devs = detect_m600s_devices()
        devs.sort(key=lambda d: 0 if d.pid in (0x6136, 0x6133) else 1)
        sig = (devs[0].hidraw_path, devs[0].pid) if devs else None
        if sig != self._last_dev_sig:
            self._last_dev_sig = sig
            self.worker.enqueue("connect_sync")

    def _on_connected(self, ok: bool, msg: str, pid: int) -> None:
        self.current_pid = pid
        self.status_lbl.setText(msg)
        accel = kde_get_mouse_acceleration(pid)
        if accel is not None:
            self.accel_chk.blockSignals(True)
            self.accel_chk.setChecked(accel)
            self.accel_chk.blockSignals(False)

    def _on_profile_loaded(self, prof: MouseProfile) -> None:
        self.profile = prof
        self._syncing_ui = True
        try:
            for i in range(4):
                dpi = prof.dpi_stages[i]
                self.dpi_sliders[i].setValue(dpi // 100)
                self.dpi_spins[i].setValue(dpi)
            self.enabled_stages_spin.setValue(prof.enabled_dpi_stages)
            if self._remembered_dpi_stage is not None:
                target_stage = min(self._remembered_dpi_stage, max(0, prof.enabled_dpi_stages - 1))
                if prof.active_dpi_stage != target_stage:
                    prof.active_dpi_stage = target_stage
                    self.worker.enqueue("active_dpi", target_stage)
                self._remembered_dpi_stage = prof.active_dpi_stage
            else:
                self._remembered_dpi_stage = prof.active_dpi_stage
                self._save_local_config()
            self._highlight_active_stage(prof.active_dpi_stage)
            self._refresh_tray_dpi_actions()

            self.poll_combo.setCurrentText(f"{prof.polling_rate_hz} Hz")
            self.lod_combo.setCurrentIndex(1 if prof.lod_high else 0)
            self.sleep_spin.setValue(prof.sleep_minutes)

            eff_map = {"rainbow": "Rainbow", "static": "Static", "breathing": "Breathing", "random": "Random", "off": "Off"}
            self.effect_combo.setCurrentText(eff_map.get(prof.lighting.effect.lower(), "Rainbow"))
            self.bright_slider.setValue(prof.lighting.brightness)
            self.bright_lbl.setText(f"{prof.lighting.brightness}%")
            spd = max(1, min(3, prof.lighting.speed))
            self.speed_slider.setValue(spd)
            self.speed_lbl.setText({1: "Slow", 2: "Medium", 3: "Fast"}[spd])
            self.color1 = QColor(*prof.lighting.color1)
            if prof.lighting.color2:
                self.color2 = QColor(*prof.lighting.color2)
                self.dual_color_chk.setChecked(True)
            else:
                self.dual_color_chk.setChecked(False)
            self._refresh_color_buttons()

            for offset, _ in BUTTON_SLOTS:
                self._button_codes[offset] = prof.buttons.get(offset, 0x00)
            self._refresh_button_map_labels()
        finally:
            self._syncing_ui = False

    def _resolve_display_battery(self, battery: BatteryInfo) -> tuple[BatteryInfo, Optional[int], bool]:
        """Avoid showing inflated charging voltage as 95-100% by anchoring from last wireless %."""
        now = time.time()
        if not battery.charging:
            if self._charge_start_ts is not None:
                if self._charge_start_pct is not None:
                    self._post_charge_cap_pct = estimate_charging_percent(
                        self._charge_start_pct,
                        max(0.0, (now - self._charge_start_ts) / 60.0),
                    )
                    self._post_charge_until = now + 90.0
                self._charge_start_pct = None
                self._charge_start_ts = None
                self._save_local_config()

            if (
                battery.wireless_connected
                and self._post_charge_cap_pct is not None
                and now < self._post_charge_until
                and battery.percent > self._post_charge_cap_pct + 8
            ):
                clamped = min(100, self._post_charge_cap_pct + 8)
                return dataclasses.replace(battery, percent=clamped, percent_reliable=True), clamped, True

            self._post_charge_until = 0.0
            self._post_charge_cap_pct = None
            if battery.wireless_connected and battery.percent_reliable and battery.voltage_mv > 0:
                if self._last_wireless_pct != battery.percent:
                    self._last_wireless_pct = battery.percent
                    self._last_wireless_ts = now
                    self._save_local_config()
                else:
                    self._last_wireless_ts = now
            return battery, battery.percent, False

        if self._charge_start_ts is None:
            if (
                self._last_wireless_pct is not None
                and self._last_wireless_ts is not None
                and (now - self._last_wireless_ts) <= 3600
            ):
                self._charge_start_pct = self._last_wireless_pct
                self._charge_start_ts = now
                self._save_local_config()

        if (
            self._charge_start_pct is not None
            and self._charge_start_ts is not None
            and 0 <= (now - self._charge_start_ts) <= 14400
        ):
            est = estimate_charging_percent(
                self._charge_start_pct,
                (now - self._charge_start_ts) / 60.0,
            )
            return dataclasses.replace(battery, percent=est, percent_reliable=True), est, True

        return battery, None, False

    def _on_battery(self, battery: BatteryInfo) -> None:
        resolved_batt, pct, is_estimated = self._resolve_display_battery(battery)
        self.battery = resolved_batt
        connected = self.device.is_connected or resolved_batt.connection_mode == "Bluetooth"
        volt = resolved_batt.voltage_mv / 1000.0
        charge_txt = " ⚡ Charging (est.)" if is_estimated else (" ⚡ Charging" if resolved_batt.charging else "")

        if connected:
            self.conn_lbl.setText(f"Connected • {resolved_batt.connection_mode}{charge_txt}")
            volt_str = f"{volt:.2f}V" if resolved_batt.voltage_mv else "BT"
            if pct is None:
                self.batt_bar.setRange(0, 0)
                self.batt_detail_lbl.setText(f"Charging • {volt_str}")
                batt_summary = f"Charging ({volt_str})"
                tray_pct_str = "Charging"
            else:
                self.batt_bar.setRange(0, 100)
                self.batt_bar.setValue(pct)
                pct_prefix = "~" if is_estimated else ""
                self.batt_detail_lbl.setText(f"{pct_prefix}{pct}% • {volt_str}{charge_txt}")
                batt_summary = f"{pct_prefix}{pct}% ({volt_str}){charge_txt}"
                tray_pct_str = f"{pct_prefix}{pct}%"
            chunk_color = "#38BDF8" if resolved_batt.charging else ("#22C55E" if (pct or 0) >= 50 else ("#F59E0B" if (pct or 0) >= 20 else "#EF4444"))
            self.batt_bar.setStyleSheet(f"QProgressBar::chunk {{ background-color: {chunk_color}; border-radius: 5px; }}")

            active_dpi = self.dpi_spins[self._current_active_dpi_stage()].value()
            tooltip = f"{APP_NAME}\nBattery: {batt_summary}\nMode: {resolved_batt.connection_mode}\nActive DPI: {active_dpi}"
            self.tray_status_act.setText(f"Battery: {tray_pct_str} ({resolved_batt.connection_mode}){' ⚡' if resolved_batt.charging else ''}")

            self._check_low_battery_notification(resolved_batt, pct)
        else:
            self.conn_lbl.setText("Disconnected — plug in USB cable or 2.4GHz dongle")
            self.batt_bar.setRange(0, 100)
            self.batt_bar.setValue(0)
            self.batt_detail_lbl.setText("Disconnected")
            tooltip = f"{APP_NAME} — Disconnected"
            self.tray_status_act.setText("Mouse Disconnected")

        self._update_battery_poll_interval()

        self.tray.setIcon(render_battery_tray_icon(resolved_batt, connected))
        self.tray.setToolTip(tooltip)

        self._refresh_tray_dpi_actions()

    def _on_low_batt_prefs_changed(self, *_args: Any) -> None:
        self.low_batt_spin.setEnabled(self.low_batt_chk.isChecked())
        if self._syncing_ui:
            return
        self._low_batt_notified = False
        self._save_local_config()
        if self.device.is_connected or self.battery.connection_mode == "Bluetooth":
            pct = self.battery.percent if self.battery.percent_reliable else None
            self._check_low_battery_notification(self.battery, pct)

    def _send_desktop_notification(self, title: str, body: str) -> None:
        """Send via notify-send (org.freedesktop.Notifications), falling back to Qt tray."""
        notify_bin = shutil.which("notify-send")
        if notify_bin:
            cmd = [notify_bin, "-a", APP_NAME, "-u", "normal", "-t", "10000"]
            icon_path = ASSETS_DIR / "app_icon.png"
            if icon_path.exists():
                cmd.extend(["-i", str(icon_path)])
            cmd.extend([title, body])
            try:
                res = subprocess.run(cmd, capture_output=True, timeout=3, check=False)
                if res.returncode == 0:
                    return
            except OSError:
                pass
        if hasattr(self, "tray") and self.tray is not None:
            self.tray.showMessage(title, body, QSystemTrayIcon.MessageIcon.Warning, 10000)

    def _check_low_battery_notification(self, battery: BatteryInfo, pct: Optional[int]) -> None:
        if battery.charging or pct is None or not battery.wireless_connected:
            self._low_batt_notified = False
            return
        thresh = self.low_batt_spin.value()
        if pct > thresh:
            self._low_batt_notified = False
            return
        if not self.low_batt_chk.isChecked() or self._low_batt_notified:
            return
        self._low_batt_notified = True
        self._send_desktop_notification(
            f"{APP_NAME} Low Battery",
            f"Mouse battery is at {pct}%.",
        )

    def _update_battery_poll_interval(self) -> None:
        """Use 15s wired/charging, 60s when UI is open, and 5min when minimized wireless."""
        is_wired = self.current_pid in (0x6136, 0x6133)
        if is_wired or self.battery.charging or time.time() < self._post_charge_until:
            desired_ms = 15000
        elif self.isVisible():
            desired_ms = 60000
        else:
            desired_ms = 300000
        if self._battery_timer.interval() != desired_ms:
            self._battery_timer.setInterval(desired_ms)

    def _enqueue_battery_poll(self) -> None:
        self._battery_idle_timer.stop()
        self._pending_batt_urb = None
        self._last_batt_req_ts = time.monotonic()
        self.worker.enqueue("battery")

    def _request_battery_now(self) -> None:
        """Immediate user-triggered refresh (opening window or tray menu), throttled to 5s."""
        if time.monotonic() - self._last_batt_req_ts >= 5.0:
            self._enqueue_battery_poll()

    def _on_battery_timer(self) -> None:
        is_wired = self.current_pid in (0x6136, 0x6133)
        if is_wired or self.battery.charging or self.isVisible() or not self.device.is_connected:
            self._enqueue_battery_poll()
            return

        # Wireless + minimized: wait for a brief 1.5s mouse pause before sending 0x0B
        cur_urb = self.device.get_usb_urb_count()
        if cur_urb is None:
            self._enqueue_battery_poll()
            return
        self._pending_batt_urb = cur_urb
        self._pending_batt_deadline = time.monotonic() + 180.0
        self._battery_idle_timer.start()

    def _on_battery_idle_check(self) -> None:
        if self.isVisible() or not self.device.is_connected or self._pending_batt_urb is None:
            self._enqueue_battery_poll()
            return
        now_urb = self.device.get_usb_urb_count()
        if (
            now_urb is None
            or now_urb == self._pending_batt_urb
            or time.monotonic() >= self._pending_batt_deadline
        ):
            self._enqueue_battery_poll()
            return
        self._pending_batt_urb = now_urb
        self._battery_idle_timer.start()

    def _current_active_dpi_stage(self) -> int:
        if self._remembered_dpi_stage is not None:
            return max(0, min(3, self._remembered_dpi_stage))
        if self.profile is not None:
            return max(0, min(3, self.profile.active_dpi_stage))
        return 0

    def _refresh_tray_dpi_actions(self) -> None:
        if not hasattr(self, "tray_dpi_actions"):
            return
        active = self._current_active_dpi_stage()
        for i in range(4):
            val = self.dpi_spins[i].value()
            marker = "● " if active == i else "   "
            self.tray_dpi_actions[i].setText(f"{marker}Stage {i + 1}: {val} DPI")

    def _apply_active_stage_change(self, stage: int, send_to_mouse: bool) -> None:
        stage = max(0, min(3, int(stage)))
        self._remembered_dpi_stage = stage
        if self.profile:
            self.profile.active_dpi_stage = stage
        self._highlight_active_stage(stage)
        self._refresh_tray_dpi_actions()
        self._save_local_config()
        if send_to_mouse:
            self.worker.enqueue("active_dpi", stage)

    def _on_hw_dpi_event(self, stage: int) -> None:
        self._apply_active_stage_change(stage, send_to_mouse=False)
        self.status_lbl.setText(f"Hardware DPI button → Stage {stage + 1} ({self.dpi_spins[stage].value()} DPI)")

    # --------------------------------------------------------- UI Actions --
    def _highlight_active_stage(self, active: int) -> None:
        for i, btn in enumerate(self.stage_buttons):
            btn.setObjectName("StageActive" if i == active else "")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _select_dpi_stage(self, stage: int) -> None:
        self._apply_active_stage_change(stage, send_to_mouse=True)

    def _on_dpi_slider_move(self, idx: int, dpi: int) -> None:
        if self._syncing_ui:
            return
        self.dpi_spins[idx].blockSignals(True)
        self.dpi_spins[idx].setValue(dpi)
        self.dpi_spins[idx].blockSignals(False)

    def _on_dpi_slider_release(self, idx: int) -> None:
        if self._syncing_ui:
            return
        self._schedule_dpi(idx, self.dpi_spins[idx].value())

    def _on_dpi_spin(self, idx: int, dpi: int) -> None:
        if self._syncing_ui:
            return
        self.dpi_sliders[idx].blockSignals(True)
        self.dpi_sliders[idx].setValue(dpi // 100)
        self.dpi_sliders[idx].blockSignals(False)
        self._schedule_dpi(idx, dpi)

    def _schedule_dpi(self, idx: int, dpi: int) -> None:
        if self.profile:
            self.profile.dpi_stages[idx] = dpi
        self._dpi_pending = (idx, dpi)
        self._dpi_debounce.start()

    def _send_dpi_now(self) -> None:
        if self._dpi_pending is not None:
            self.worker.enqueue("dpi_val", self._dpi_pending)
            self._dpi_pending = None

    def _on_enabled_stages_changed(self, count: int) -> None:
        if self._syncing_ui:
            return
        if self.profile:
            self.profile.enabled_dpi_stages = count
        self.worker.enqueue("enabled_stages", count)

    def _on_polling_changed(self, text: str) -> None:
        if self._syncing_ui:
            return
        hz = int(text.split()[0])
        if self.profile:
            self.profile.polling_rate_hz = hz
        self.worker.enqueue("polling", hz)

    def _on_accel_toggled(self, enabled: bool) -> None:
        self.worker.enqueue("kde_accel", (enabled, self.current_pid))

    def _on_bright_move(self, val: int) -> None:
        self.bright_lbl.setText(f"{val}%")
        self._update_lighting_preview()

    def _on_speed_move(self, val: int) -> None:
        self.speed_lbl.setText({1: "Slow", 2: "Medium", 3: "Fast"}.get(val, str(val)))
        self._update_lighting_preview()

    def _pick_color1(self) -> None:
        c = QColorDialog.getColor(self.color1, self, "Choose Primary RGB Color")
        if c.isValid():
            self.color1 = c
            self._refresh_color_buttons()
            self._schedule_lighting()

    def _pick_color2(self) -> None:
        c = QColorDialog.getColor(self.color2, self, "Choose Secondary RGB Color")
        if c.isValid():
            self.color2 = c
            self._refresh_color_buttons()
            self._schedule_lighting()

    def _apply_swatch(self, hex_c: str) -> None:
        self.color1 = QColor(hex_c)
        self._refresh_color_buttons()
        if self.effect_combo.currentText() in ("Rainbow", "Random", "Off"):
            self.effect_combo.setCurrentText("Static")
        else:
            self._schedule_lighting()

    def _refresh_color_buttons(self) -> None:
        self.c1_btn.setStyleSheet(f"background-color: {self.color1.name()}; color: #0B0E14; font-weight: 700;")
        self.c2_btn.setStyleSheet(f"background-color: {self.color2.name()}; color: #0B0E14; font-weight: 700;")
        self._update_lighting_preview()

    def _update_lighting_preview(self) -> None:
        eff = self.effect_combo.currentText().lower()
        supports_br = eff in ("static", "breathing")
        supports_spd = eff in ("rainbow", "breathing", "random")
        for w in (self.bright_title_lbl, self.bright_slider, self.bright_lbl):
            w.setVisible(supports_br)
        for w in (self.speed_title_lbl, self.speed_slider, self.speed_lbl):
            w.setVisible(supports_spd)
        c2 = self.color2 if self.dual_color_chk.isChecked() else None
        br = self.bright_slider.value() if supports_br else (0 if eff == "off" else 100)
        self.light_preview.set_preview(eff, self.color1, c2, br, self.speed_slider.value())

    def _current_lighting_config(self) -> LightingConfig:
        c1 = (self.color1.red(), self.color1.green(), self.color1.blue())
        c2 = (self.color2.red(), self.color2.green(), self.color2.blue()) if self.dual_color_chk.isChecked() else None
        return LightingConfig(
            effect=self.effect_combo.currentText().lower(),
            brightness=self.bright_slider.value(),
            speed=self.speed_slider.value(),
            color1=c1,
            color2=c2,
        )

    def _schedule_lighting(self) -> None:
        self._update_lighting_preview()
        if not self._syncing_ui:
            self._lighting_debounce.start()

    def _send_lighting_now(self) -> None:
        cfg = self._current_lighting_config()
        if self.profile:
            self.profile.lighting = cfg
        self.worker.enqueue("lighting", cfg)

    def _save_to_flash(self) -> None:
        if not self.device.is_connected:
            QMessageBox.warning(self, APP_NAME, "Mouse is not connected.")
            return
        if self.profile is None:
            self.profile = MouseProfile.from_raw(bytes(142))
        self.profile.dpi_stages = [s.value() for s in self.dpi_spins]
        self.profile.active_dpi_stage = self._current_active_dpi_stage()
        self.profile.enabled_dpi_stages = self.enabled_stages_spin.value()
        self.profile.polling_rate_hz = int(self.poll_combo.currentText().split()[0])
        self.profile.lod_high = self.lod_combo.currentIndex() == 1
        self.profile.sleep_minutes = self.sleep_spin.value()
        self.profile.lighting = self._current_lighting_config()
        self.profile.buttons = dict(self._button_codes)
        self.profile.macros = dict(self._button_macros)
        self.profile.macro_labels = dict(self._button_labels)
        self._save_local_config()
        self.worker.enqueue("save_flash", self.profile)

    def _save_local_config(self) -> None:
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "dpi_stages": [s.value() for s in self.dpi_spins],
                "active_dpi_stage": self._current_active_dpi_stage(),
                "enabled_dpi_stages": self.enabled_stages_spin.value(),
                "polling_rate_hz": int(self.poll_combo.currentText().split()[0]),
                "lod_high": self.lod_combo.currentIndex() == 1,
                "sleep_minutes": self.sleep_spin.value(),
                "low_battery_enabled": self.low_batt_chk.isChecked(),
                "low_battery_threshold": self.low_batt_spin.value(),
                "lighting": {
                    "effect": self.effect_combo.currentText().lower(),
                    "brightness": self.bright_slider.value(),
                    "speed": self.speed_slider.value(),
                    "color1": [self.color1.red(), self.color1.green(), self.color1.blue()],
                    "color2": [self.color2.red(), self.color2.green(), self.color2.blue()] if self.dual_color_chk.isChecked() else None,
                },
                "buttons": {str(k): v for k, v in self._button_codes.items()},
                "macros": {str(k): v for k, v in self._button_macros.items()},
                "macro_labels": {str(k): v for k, v in self._button_labels.items()},
                "battery_tracking": {
                    "last_wireless_pct": self._last_wireless_pct,
                    "last_wireless_ts": self._last_wireless_ts,
                    "charge_start_pct": self._charge_start_pct,
                    "charge_start_ts": self._charge_start_ts,
                },
            }
            CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _load_local_config(self) -> None:
        if not CONFIG_PATH.exists():
            return
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            self._syncing_ui = True
            for i, v in enumerate(data.get("dpi_stages", [])[:4]):
                self.dpi_spins[i].setValue(int(v))
                self.dpi_sliders[i].setValue(int(v) // 100)
            if "active_dpi_stage" in data:
                self._remembered_dpi_stage = max(0, min(3, int(data["active_dpi_stage"])))
                self._highlight_active_stage(self._remembered_dpi_stage)
            self.enabled_stages_spin.setValue(int(data.get("enabled_dpi_stages", 4)))
            self.poll_combo.setCurrentText(f"{int(data.get('polling_rate_hz', 1000))} Hz")
            self.lod_combo.setCurrentIndex(1 if data.get("lod_high") else 0)
            self.sleep_spin.setValue(int(data.get("sleep_minutes", 3)))
            if "low_battery_enabled" in data:
                self.low_batt_chk.setChecked(bool(data["low_battery_enabled"]))
                self.low_batt_spin.setEnabled(self.low_batt_chk.isChecked())
            if "low_battery_threshold" in data:
                self.low_batt_spin.setValue(int(data["low_battery_threshold"]))
            lt = data.get("lighting", {})
            self.effect_combo.setCurrentText(str(lt.get("effect", "rainbow")).title())
            self.bright_slider.setValue(int(lt.get("brightness", 100)))
            self.bright_lbl.setText(f"{self.bright_slider.value()}%")
            spd = max(1, min(3, int(lt.get("speed", 2))))
            self.speed_slider.setValue(spd)
            self.speed_lbl.setText({1: "Slow", 2: "Medium", 3: "Fast"}[spd])
            if "color1" in lt:
                self.color1 = QColor(*lt["color1"])
            if lt.get("color2"):
                self.color2 = QColor(*lt["color2"])
                self.dual_color_chk.setChecked(True)
            for k, v in data.get("buttons", {}).items():
                self._button_codes[int(k)] = int(v)
            for k, v in data.get("macros", {}).items():
                self._button_macros[int(k)] = v
            for k, v in data.get("macro_labels", {}).items():
                self._button_labels[int(k)] = str(v)
            bt = data.get("battery_tracking", {})
            if isinstance(bt, dict):
                self._last_wireless_pct = bt.get("last_wireless_pct")
                self._last_wireless_ts = bt.get("last_wireless_ts")
                self._charge_start_pct = bt.get("charge_start_pct")
                self._charge_start_ts = bt.get("charge_start_ts")
            self._refresh_color_buttons()
            self._refresh_button_map_labels()
        except Exception:
            pass
        finally:
            self._syncing_ui = False

    def _toggle_autostart(self, enabled: bool) -> None:
        AUTOSTART_PATH.parent.mkdir(parents=True, exist_ok=True)
        if enabled:
            AUTOSTART_PATH.write_text(
                "[Desktop Entry]\n"
                "Type=Application\n"
                f"Name={APP_NAME}\n"
                f"Exec={LAUNCHER_PATH} --minimized\n"
                f"Icon={ASSETS_DIR / 'app_icon.png'}\n"
                "X-GNOME-Autostart-enabled=true\n",
                encoding="utf-8",
            )
            self.status_lbl.setText("Autostart enabled (starts minimized in tray).")
        else:
            if AUTOSTART_PATH.exists():
                AUTOSTART_PATH.unlink()
            self.status_lbl.setText("Autostart disabled.")

    def _export_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export Profile", str(Path.home() / "m600s-profile.json"), "JSON (*.json)")
        if not path:
            return
        data = {
            "dpi_stages": [s.value() for s in self.dpi_spins],
            "enabled_dpi_stages": self.enabled_stages_spin.value(),
            "polling_rate_hz": int(self.poll_combo.currentText().split()[0]),
            "lod_high": self.lod_combo.currentIndex() == 1,
            "sleep_minutes": self.sleep_spin.value(),
            "lighting": {
                "effect": self.effect_combo.currentText().lower(),
                "brightness": self.bright_slider.value(),
                "speed": self.speed_slider.value(),
                "color1": [self.color1.red(), self.color1.green(), self.color1.blue()],
                "color2": [self.color2.red(), self.color2.green(), self.color2.blue()] if self.dual_color_chk.isChecked() else None,
            },
        }
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
        self.status_lbl.setText(f"Exported profile to {path}")

    def _import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Profile", str(Path.home()), "JSON (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            self._syncing_ui = True
            for i, v in enumerate(data.get("dpi_stages", [])[:4]):
                self.dpi_spins[i].setValue(int(v))
                self.dpi_sliders[i].setValue(int(v) // 100)
            if "active_dpi_stage" in data:
                self._remembered_dpi_stage = max(0, min(3, int(data["active_dpi_stage"])))
                self._highlight_active_stage(self._remembered_dpi_stage)
            self.enabled_stages_spin.setValue(int(data.get("enabled_dpi_stages", 4)))
            self.poll_combo.setCurrentText(f"{int(data.get('polling_rate_hz', 1000))} Hz")
            self.lod_combo.setCurrentIndex(1 if data.get("lod_high") else 0)
            self.sleep_spin.setValue(int(data.get("sleep_minutes", 3)))
            if "low_battery_enabled" in data:
                self.low_batt_chk.setChecked(bool(data["low_battery_enabled"]))
                self.low_batt_spin.setEnabled(self.low_batt_chk.isChecked())
            if "low_battery_threshold" in data:
                self.low_batt_spin.setValue(int(data["low_battery_threshold"]))
            lt = data.get("lighting", {})
            self.effect_combo.setCurrentText(str(lt.get("effect", "rainbow")).title())
            self.bright_slider.setValue(int(lt.get("brightness", 100)))
            self.speed_slider.setValue(int(lt.get("speed", 5)))
            if "color1" in lt:
                self.color1 = QColor(*lt["color1"])
            if lt.get("color2"):
                self.color2 = QColor(*lt["color2"])
                self.dual_color_chk.setChecked(True)
            self._refresh_color_buttons()
            self._syncing_ui = False
            self._schedule_lighting()
            self.status_lbl.setText(f"Imported profile from {path} — click 'Save to Mouse' to flash.")
        except Exception as exc:
            self._syncing_ui = False
            QMessageBox.critical(self, APP_NAME, f"Failed to import profile: {exc}")


def main() -> int:
    import fcntl

    lock_file = open("/tmp/lenovo-m600s-qi.lock", "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("lenovo-m600s-qi")
    icon_path = ASSETS_DIR / "app_icon.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(STYLESHEET)

    start_minimized = "--minimized" in sys.argv
    win = M600sWindow(start_minimized=start_minimized)
    _ = (win, lock_file)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
