#!/usr/bin/env bash
set -euo pipefail

# Install or uninstall a macOS LaunchAgent that checks whether today's
# Morning Briefing edition is live on GitHub Pages and dispatches the
# cloud GitHub Actions workflow when missing (09:10, 09:45, 10:30 + RunAtLoad).

LABEL="com.shaken.morning-briefing-cloud-dispatch"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPT="$ROOT_DIR/scripts/trigger_cloud_edition.sh"
LOG_DIR="$ROOT_DIR/logs"
UID_NUM="$(id -u)"

if [ "${1:-}" = "--uninstall" ]; then
  launchctl bootout "gui/${UID_NUM}" "$PLIST" 2>/dev/null || launchctl unload "$PLIST" 2>/dev/null || true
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
  <array>
    <dict>
      <key>Hour</key>
      <integer>9</integer>
      <key>Minute</key>
      <integer>10</integer>
    </dict>
    <dict>
      <key>Hour</key>
      <integer>9</integer>
      <key>Minute</key>
      <integer>45</integer>
    </dict>
    <dict>
      <key>Hour</key>
      <integer>10</integer>
      <key>Minute</key>
      <integer>30</integer>
    </dict>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/cloud_dispatch.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/cloud_dispatch.err.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/${UID_NUM}" "$PLIST" 2>/dev/null || launchctl unload "$PLIST" 2>/dev/null || true
if ! launchctl bootstrap "gui/${UID_NUM}" "$PLIST" 2>/dev/null; then
  launchctl load "$PLIST"
fi

echo "Installed cloud-dispatch LaunchAgent: $PLIST"
echo "Test manually anytime: bash \"$SCRIPT\""
echo "Uninstall anytime:     bash \"$ROOT_DIR/scripts/install_cloud_trigger_launchd.sh\" --uninstall"
