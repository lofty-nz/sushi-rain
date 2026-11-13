#!/bin/sh
# Sushi Rain: set it up for this user on Linux.
#
#   ./install.sh                 server at login (http://127.0.0.1:8777/) + a "Sushi Rain" app launcher
#   ./install.sh --screensaver   ...and the screensaver (X11 desktops: needs firefox, wmctrl, xprop, python3-gi)
#   ./install.sh --uninstall     remove all of that again (your notes.txt is kept)
#
# Nothing is copied: the services run the files in this folder, so keep it where it is.
set -e
DIR=$(cd "$(dirname "$0")" && pwd)
UNITS="$HOME/.config/systemd/user"
APPS="$HOME/.local/share/applications"
AUTO="$HOME/.config/autostart"

if [ "$1" = "--uninstall" ]; then
  systemctl --user disable --now sushi-rain-screensaver.service sushi-rain.service 2>/dev/null || true
  rm -f "$UNITS/sushi-rain.service" "$UNITS/sushi-rain-screensaver.service" \
        "$APPS/sushi-rain.desktop" "$AUTO/sushi-rain-screensaver.desktop"
  systemctl --user daemon-reload
  echo "Sushi Rain removed (your notes are still in $DIR/notes.txt)."
  exit 0
fi

command -v python3 >/dev/null || { echo "Sushi Rain needs python3." >&2; exit 1; }
mkdir -p "$UNITS" "$APPS"

cat > "$UNITS/sushi-rain.service" <<EOF
[Unit]
Description=Sushi Rain (writing in the rain) on http://127.0.0.1:8777, notes in notes.txt

[Service]
ExecStart=/usr/bin/env python3 $DIR/server.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

cat > "$APPS/sushi-rain.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Sushi Rain
Comment=Write inside the digital rain
Exec=xdg-open http://127.0.0.1:8777/
Icon=$DIR/icon.svg
Terminal=false
Categories=Utility;TextEditor;
EOF

systemctl --user daemon-reload
systemctl --user enable --now sushi-rain.service
echo "Sushi Rain is running: http://127.0.0.1:8777/ (also in your app menu)."

if [ "$1" = "--screensaver" ]; then
  for t in firefox wmctrl xprop; do
    command -v "$t" >/dev/null || echo "Warning: the screensaver needs '$t' (not found)." >&2
  done
  python3 -c "import gi; gi.require_version('Gtk', '3.0')" 2>/dev/null || echo "Warning: the screensaver needs python3-gi (GTK 3)." >&2
  mkdir -p "$AUTO"
  cat > "$UNITS/sushi-rain-screensaver.service" <<EOF
[Unit]
Description=Sushi Rain screensaver (the rain fills your screens after a few idle minutes)
Wants=sushi-rain.service
After=sushi-rain.service

[Service]
ExecStart=/usr/bin/env python3 $DIR/screensaver.py
Restart=on-failure
RestartSec=5
EOF
  # started with the desktop session, so it can see the screen
  cat > "$AUTO/sushi-rain-screensaver.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Sushi Rain screensaver
Comment=Starts the Sushi Rain screensaver watcher (settings: Sushi Rain's Esc menu)
Exec=sh -c 'systemctl --user import-environment DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS; systemctl --user restart sushi-rain-screensaver.service'
X-GNOME-Autostart-enabled=true
NoDisplay=true
EOF
  systemctl --user daemon-reload
  if [ -n "$DISPLAY" ]; then
    systemctl --user import-environment DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS 2>/dev/null || true
    systemctl --user restart sushi-rain-screensaver.service
  fi
  echo "Screensaver on: after 5 idle minutes. Change it in Sushi Rain's Esc menu (Screensaver)."
fi
