#!/usr/bin/env bash
set -euo pipefail
dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
sudo install -Dm644 "$dir/99-lenovo-m600s-qi.rules" /etc/udev/rules.d/99-lenovo-m600s-qi.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=hidraw
echo "udev rules installed! Replug your mouse or 2.4GHz dongle if permissions don't update immediately."
