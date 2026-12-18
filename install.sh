#!/usr/bin/env bash
# Adds AClock to the Cinnamon app menu. Run once: ./install.sh
# Remove it again with: ./install.sh --uninstall
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
APPS="$HOME/.local/share/applications"
DESKTOP="$APPS/aclock.desktop"
AUTOSTART="$HOME/.config/autostart/aclock.desktop"

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$DESKTOP"
    # Leaving this behind would keep starting the clock at every login.
    rm -f "$AUTOSTART"
    command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" || true
    echo "AClock removed from your menu and from startup."
    echo "Your settings are still in ~/.config/aclock/ if you want them gone too."
    exit 0
fi

if [ ! -f "$DIR/aclock.py" ]; then
    echo "Can't find aclock.py next to this script. Run it from the AClock folder." >&2
    exit 1
fi

mkdir -p "$APPS"
cat > "$DESKTOP" <<DESKTOP_ENTRY
[Desktop Entry]
Type=Application
Name=AClock
Comment=24-hour analog clock widget
Exec=/usr/bin/env python3 $DIR/aclock.py
Icon=$DIR/icon.svg
Categories=Utility;
Keywords=clock;time;widget;24-hour;moon;
StartupNotify=false
DESKTOP_ENTRY
chmod 644 "$DESKTOP"

# Cinnamon reads the menu from this cache; without it the entry can take a
# while to appear. Not fatal if the tool isn't installed.
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" || true

echo "AClock is in your menu, under Accessories."
echo
echo "  - Click it to start the clock."
echo "  - Click it again while it's running and the clock lifts above your"
echo "    windows for a few seconds, so you can find it. It won't start a"
echo "    second one."
echo "  - Right-click the clock and tick 'Start at login' to have it there"
echo "    every time you log in."
echo
echo "To remove it later: $DIR/install.sh --uninstall"
