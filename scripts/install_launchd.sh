#!/usr/bin/env bash
set -euo pipefail

# Install or uninstall a macOS LaunchAgent that publishes the morning broadsheet
# every day at 09:45 Asia/Shanghai time (ready before 10:00 publication).
LABEL="com.shaken.morning-brief-broadsheet"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPT="$ROOT_DIR/scripts/run_daily_edition.sh"
LOG_DIR="$ROOT_DIR/logs"

if [ "${1:-}" = "--uninstall" ]; then
  launchctl unload "$PLIST" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Uninstalled LaunchAgent: $LABEL"
  exit 0
fi

chmod +x "$SCRIPT"
mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${SCRIPT}</string>
  </array>
  <key>WorkingDirectory</key>
  <string>${ROOT_DIR}</string>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>9</integer>
    <key>Minute</key>
    <integer>45</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/daily.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/daily.err.log</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
EOF

launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "Installed daily 09:45 LaunchAgent: $PLIST"
echo "Test manually anytime: bash \"$SCRIPT\" --preview"
echo "Uninstall anytime:     bash \"$ROOT_DIR/scripts/install_launchd.sh\" --uninstall"
