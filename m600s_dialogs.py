"""
Dialogs for Lenovo Legion M600s Qi Control Center:
- KeyboardKeyDialog: Bind a mouse button to any keyboard key or shortcut (e.g. Ctrl+C)
- MacroEditorDialog: Build multi-step keyboard + mouse + delay onboard macros
- AllButtonsDialog: View and remap all 6 mouse buttons in a single list
"""

from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from m600s_hid import BUTTON_SLOTS, USB_HID_KEYS


class KeyboardKeyDialog(QDialog):
    """Pick a keyboard key + optional modifiers to bind to a mouse button."""

    def __init__(self, button_name: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Bind Keyboard Key — {button_name}")
        self.setMinimumWidth(380)
        self.result_steps: Optional[list[dict]] = None
        self.result_label: str = ""

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        layout.addWidget(QLabel(f"Choose a keyboard key or shortcut for <b>{button_name}</b>:"))

        mod_row = QHBoxLayout()
        self.chk_ctrl = QCheckBox("Ctrl")
        self.chk_shift = QCheckBox("Shift")
        self.chk_alt = QCheckBox("Alt")
        self.chk_super = QCheckBox("Super")
        for c in (self.chk_ctrl, self.chk_shift, self.chk_alt, self.chk_super):
            mod_row.addWidget(c)
        layout.addLayout(mod_row)

        key_row = QHBoxLayout()
        key_row.addWidget(QLabel("Key:"))
        self.key_combo = QComboBox()
        # Exclude raw modifier keys from main dropdown
        for k in USB_HID_KEYS:
            if not k.startswith(("Left ", "Right ")):
                self.key_combo.addItem(k)
        self.key_combo.setCurrentText("C")
        key_row.addWidget(self.key_combo, 1)
        layout.addLayout(key_row)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("Bind Key")
        ok_btn.setObjectName("Primary")
        ok_btn.clicked.connect(self._accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

    def _accept(self) -> None:
        mods: list[tuple[str, int]] = []
        if self.chk_ctrl.isChecked():
            mods.append(("Ctrl", USB_HID_KEYS["Left Ctrl"]))
        if self.chk_shift.isChecked():
            mods.append(("Shift", USB_HID_KEYS["Left Shift"]))
        if self.chk_alt.isChecked():
            mods.append(("Alt", USB_HID_KEYS["Left Alt"]))
        if self.chk_super.isChecked():
            mods.append(("Super", USB_HID_KEYS["Left Super"]))

        key_name = self.key_combo.currentText()
        usage = USB_HID_KEYS[key_name]

        steps: list[dict] = []
        for _, m_usage in mods:
            steps.append({"type": "key_down", "usage": m_usage})
        steps.append({"type": "key_tap", "usage": usage, "delay_ms": 20})
        for _, m_usage in reversed(mods):
            steps.append({"type": "key_up", "usage": m_usage})

        prefix = "+".join(m for m, _ in mods)
        self.result_label = f"Key: {prefix}+{key_name}" if prefix else f"Key: {key_name}"
        self.result_steps = steps
        self.accept()


class MacroEditorDialog(QDialog):
    """Build a multi-step keyboard & mouse macro stored in onboard mouse flash."""

    MOUSE_BTNS = [
        ("Left Click", 1),
        ("Right Click", 2),
        ("Middle Click", 3),
        ("Back (Btn 4)", 4),
        ("Forward (Btn 5)", 5),
    ]

    def __init__(self, button_name: str, initial_steps: Optional[list[dict]] = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Macro Editor — {button_name}")
        self.setMinimumSize(480, 420)
        self.steps: list[dict] = list(initial_steps) if initial_steps else []
        self.result_steps: Optional[list[dict]] = None
        self.result_label: str = ""

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addWidget(QLabel(f"Build a keyboard/mouse macro for <b>{button_name}</b>:"))

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, 1)

        # Add Keyboard Key Tap
        k_row = QHBoxLayout()
        self.key_combo = QComboBox()
        for k in USB_HID_KEYS:
            self.key_combo.addItem(k)
        add_key_btn = QPushButton("+ Key Tap")
        add_key_btn.clicked.connect(self._add_key_tap)
        k_row.addWidget(self.key_combo, 1)
        k_row.addWidget(add_key_btn)
        layout.addLayout(k_row)

        # Add Mouse Click / Wheel
        m_row = QHBoxLayout()
        self.mouse_combo = QComboBox()
        for label, num in self.MOUSE_BTNS:
            self.mouse_combo.addItem(label, num)
        add_m_btn = QPushButton("+ Mouse Click")
        add_m_btn.clicked.connect(self._add_mouse_click)
        w_up_btn = QPushButton("+ Wheel Up")
        w_up_btn.clicked.connect(lambda: self._append_step({"type": "wheel_up"}))
        w_dn_btn = QPushButton("+ Wheel Down")
        w_dn_btn.clicked.connect(lambda: self._append_step({"type": "wheel_down"}))
        m_row.addWidget(self.mouse_combo, 1)
        m_row.addWidget(add_m_btn)
        m_row.addWidget(w_up_btn)
        m_row.addWidget(w_dn_btn)
        layout.addLayout(m_row)

        # Add Delay + Remove/Clear
        d_row = QHBoxLayout()
        d_row.addWidget(QLabel("Delay:"))
        self.delay_spin = QSpinBox()
        self.delay_spin.setRange(5, 5000)
        self.delay_spin.setValue(50)
        self.delay_spin.setSuffix(" ms")
        add_d_btn = QPushButton("+ Delay")
        add_d_btn.clicked.connect(lambda: self._append_step({"type": "delay", "ms": self.delay_spin.value()}))
        del_btn = QPushButton("Remove Selected")
        del_btn.clicked.connect(self._remove_selected)
        clr_btn = QPushButton("Clear")
        clr_btn.clicked.connect(self._clear_all)
        d_row.addWidget(self.delay_spin)
        d_row.addWidget(add_d_btn)
        d_row.addStretch()
        d_row.addWidget(del_btn)
        d_row.addWidget(clr_btn)
        layout.addLayout(d_row)

        # OK / Cancel
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("Save Macro")
        ok_btn.setObjectName("Primary")
        ok_btn.clicked.connect(self._accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

        self._refresh_list()

    def _add_key_tap(self) -> None:
        k = self.key_combo.currentText()
        self._append_step({"type": "key_tap", "usage": USB_HID_KEYS[k], "delay_ms": 20, "name": k})

    def _add_mouse_click(self) -> None:
        b = int(self.mouse_combo.currentData())
        name = self.mouse_combo.currentText()
        self._append_step({"type": "mouse_click", "button": b, "delay_ms": 20, "name": name})

    def _append_step(self, step: dict) -> None:
        self.steps.append(step)
        self._refresh_list()

    def _remove_selected(self) -> None:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self.steps):
            self.steps.pop(row)
            self._refresh_list()

    def _clear_all(self) -> None:
        self.steps.clear()
        self._refresh_list()

    def _format_step(self, step: dict) -> str:
        t = step.get("type")
        if t == "key_tap":
            return f"Key Tap: {step.get('name', hex(step.get('usage', 0)))}"
        if t == "key_down":
            return f"Key Down: {step.get('name', hex(step.get('usage', 0)))}"
        if t == "key_up":
            return f"Key Up: {step.get('name', hex(step.get('usage', 0)))}"
        if t == "mouse_click":
            return f"Mouse Click: {step.get('name', step.get('button'))}"
        if t == "wheel_up":
            return "Scroll Wheel Up"
        if t == "wheel_down":
            return "Scroll Wheel Down"
        if t == "delay":
            return f"Delay: {step.get('ms', 50)} ms"
        return str(step)

    def _refresh_list(self) -> None:
        self.list_widget.clear()
        for i, s in enumerate(self.steps, start=1):
            self.list_widget.addItem(f"{i}. {self._format_step(s)}")

    def _accept(self) -> None:
        if not self.steps:
            self.reject()
            return
        self.result_steps = list(self.steps)
        self.result_label = f"Macro ({len(self.steps)} steps)"
        self.accept()


class AllButtonsDialog(QDialog):
    """Shows all 6 mouse buttons in a clean vertical list with individual Remap buttons."""

    def __init__(
        self,
        get_label: Callable[[int], str],
        on_remap_clicked: Callable[[int, QPushButton], None],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("All Mouse Buttons — Remap List")
        self.setMinimumWidth(460)
        self._get_label = get_label
        self._on_remap = on_remap_clicked
        self._value_labels: dict[int, QLabel] = {}

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addWidget(QLabel("Click <b>Remap…</b> next to any button to assign a Mouse action, Keyboard key, or Macro:"))

        num_map = {0: "1", 1: "2", 2: "3", 6: "4", 5: "5", 9: "6"}
        for offset, name in BUTTON_SLOTS:
            row = QHBoxLayout()
            title = QLabel(f"<b>{num_map.get(offset, '•')}. {name}</b>")
            title.setFixedWidth(160)
            val_lbl = QLabel(self._get_label(offset))
            val_lbl.setStyleSheet("color: #0095FF; font-weight: 600;")
            self._value_labels[offset] = val_lbl
            btn = QPushButton("Remap…")
            btn.clicked.connect(lambda _, o=offset, b=btn: self._trigger(o, b))
            row.addWidget(title)
            row.addWidget(val_lbl, 1)
            row.addWidget(btn)
            layout.addLayout(row)

        close_row = QHBoxLayout()
        close_row.addStretch()
        close_btn = QPushButton("Done")
        close_btn.setObjectName("Primary")
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        layout.addLayout(close_row)

    def _trigger(self, offset: int, anchor_btn: QPushButton) -> None:
        self._on_remap(offset, anchor_btn)
        self.refresh_labels()

    def refresh_labels(self) -> None:
        for offset, lbl in self._value_labels.items():
            lbl.setText(self._get_label(offset))
