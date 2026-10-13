#!/bin/sh
# Startet die GUI als Vollbild-Kiosk auf dem lokalen Bildschirm (Rescue-System).
export HOME=/root XDG_RUNTIME_DIR=/tmp/xdg MOZ_ENABLE_WAYLAND=0
mkdir -p "$XDG_RUNTIME_DIR" && chmod 700 "$XDG_RUNTIME_DIR"
PORT="${UB_PORT:-8787}"
i=0
until python3 -c "import urllib.request as u; u.urlopen('http://127.0.0.1:$PORT/api/status', timeout=3)" 2>/dev/null; do
  sleep 1; i=$((i+1)); [ "$i" -gt 90 ] && break
done
cat > /tmp/xinitrc <<RC
#!/bin/sh
xset s off; xset -dpms; xset s noblank
setxkbmap de 2>/dev/null
openbox &
P=/tmp/ffprofile; mkdir -p \$P
cat > \$P/user.js <<'UJS'
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("browser.aboutwelcome.enabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);
user_pref("app.update.auto", false);
user_pref("browser.tabs.warnOnClose", false);
UJS
while true; do
  firefox --kiosk --no-remote --profile \$P "http://127.0.0.1:$PORT"
  sleep 2
done
RC
chmod +x /tmp/xinitrc
exec startx /tmp/xinitrc -- :0 vt7 -nolisten tcp
