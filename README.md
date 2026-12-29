# Lenovo Legion M600s Qi for Linux

![Lenovo Legion M600s Qi Linux configurator](docs/preview.png)

Unofficial native Linux configurator and system tray battery monitor for the **Lenovo Legion M600s Qi** wireless gaming mouse (PyQt6). Communicates directly through Linux `hidraw` without Wine or Windows drivers.

Supported USB Vendor/Product IDs (`17ef`):
- **M600s Qi:** `6136` (Wired USB), `6138` (2.4 GHz Wireless), `6141` (Wireless)
- **M600s variants:** `6133` (Wired USB), `6135` (2.4 GHz Wireless), `6140` (Wireless)

Extracted mouse photography and branding assets belong to their respective owners. No Windows installer executable is included in this repository.

## Setup

### 1. Install udev permissions (one-time)

Grant your desktop user access to the mouse and 2.4 GHz receiver without running the app as `sudo`:

```sh
bash install-udev.sh
```

Or manually:

```sh
sudo install -Dm644 99-lenovo-m600s-qi.rules /etc/udev/rules.d/99-lenovo-m600s-qi.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=hidraw
```

Unplug and replug the mouse or 2.4 GHz dongle if permissions do not update immediately.

### 2. Run the AppImage

This lightweight AppImage uses your system Python 3 and PyQt6 (`python-pyqt6` on Arch, `python3-pyqt6` on Debian/Ubuntu):

```sh
chmod +x Lenovo-M600s-Qi-x86_64.AppImage
./Lenovo-M600s-Qi-x86_64.AppImage
```

To launch minimized in the system tray:

```sh
./Lenovo-M600s-Qi-x86_64.AppImage --minimized
```

If FUSE is unavailable on your system, pass `--appimage-extract-and-run` (or set `APPIMAGE_EXTRACT_AND_RUN=1`).

### 3. Run from source

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python m600s_app.py
```

## Features

- **Buttons:** Interactive clickable mouse photo to remap all 6 buttons to mouse actions, keyboard keys/shortcuts (with modifiers), or multi-step onboard macros.
- **Sensor & DPI:** Configure DPI stages, polling rate (125 / 250 / 500 / 1000 Hz), lift-off distance (LOD), and KDE mouse acceleration integration.
- **Lighting:** RGB lighting modes and colors with a live glow preview over the mouse hero image.
- **Power & notifications:** Live battery percentage and voltage telemetry, wireless sleep timer, and configurable desktop notification when battery drops to or below a chosen threshold.
- **System tray:** Dynamic battery icon, quick DPI switching, and optional **Start minimized in system tray on login**.
- **Profiles:** Import/export settings and save directly to onboard mouse memory.

## Build the AppImage

Requires `appimagetool` on your `PATH` (or set `APPIMAGETOOL=/path/to/appimagetool`):

```sh
chmod +x build-appimage.sh AppRun
./build-appimage.sh
```

Output: `dist/Lenovo-M600s-Qi-x86_64.AppImage`
