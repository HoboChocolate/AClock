#!/usr/bin/env bash
# Adds AClock to the Cinnamon app menu. Run once: ./install.sh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/aclock.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=AClock
Comment=24-hour analog clock widget
Exec=/usr/bin/env python3 $DIR/aclock.py
Icon=clock
Categories=Utility;
DESKTOP
echo "AClock added to your menu. Right-click the clock and tick 'Start at login' to run it at startup."
