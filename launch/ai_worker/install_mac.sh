#!/usr/bin/env bash
# Sets up the live AI worker on an Apple Silicon Mac (backend/vision/ai_worker.py, port 8100, CoreML):
#   .venv with the worker's packages, weights/<model>.pt and its CoreML export, AI_WORKER_TOKEN in .env,
#   and a LaunchAgent that starts the worker at login and keeps the Mac awake while it is on AC power.
# Usage:  bash launch/ai_worker/install_mac.sh <IP allowed to call it>[,<IP>...]    (--remove: stop and drop the LaunchAgent)
# Model:  AI_LIVE_MODEL (default yolo26m.pt). The token is never printed: the server's AI_LIVE_WORKER_TOKEN needs the same value.
set -euo pipefail
cd "$(dirname "$0")/../.."
ROOT=$PWD
LABEL=com.bkkstreetsmart.ai-worker
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
[ "$(uname -sm)" = "Darwin arm64" ] || { echo "[ERROR] Apple Silicon Mac only"; exit 1; }

if [ "${1:-}" = "--remove" ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "[OK] stopped and removed $LABEL"
  exit 0
fi
ALLOW=${1:?"give the IPs that may call the worker, e.g. 100.72.148.85"}
[[ "$ALLOW" =~ ^[0-9.,]+$ ]] || { echo "[ERROR] IPs only, separated by commas"; exit 1; }
MODEL=${AI_LIVE_MODEL:-yolo26m.pt}
[[ "$MODEL" =~ ^[A-Za-z0-9_-]+\.pt$ ]] || { echo "[ERROR] AI_LIVE_MODEL must be a plain .pt name"; exit 1; }

[ -x .venv/bin/python ] || python3.11 -m venv .venv
# numpy 2.4 breaks the CoreML export ("only 0-dimensional arrays can be converted to Python scalars")
.venv/bin/pip install -q --disable-pip-version-check "numpy<2.4" "coremltools>=9.0" ultralytics lap fastapi uvicorn \
  python-multipart python-dotenv requests opencv-python
mkdir -p weights launch/logs
if [ ! -d "weights/${MODEL%.pt}.mlpackage" ]; then
  # imgsz 640 is fixed in the export: the live pictures are sent at that size
  .venv/bin/python -c "import sys; from ultralytics import YOLO; YOLO('weights/' + sys.argv[1]).export(format='coreml', imgsz=640, half=True)" "$MODEL"
fi

umask 077
touch .env
chmod 600 .env
[ -z "$(tail -c1 .env)" ] || echo >> .env     # a last line without a newline would swallow the token line
grep -q '^AI_WORKER_TOKEN=.' .env || echo "AI_WORKER_TOKEN=$(openssl rand -hex 32)" >> .env
sed -i '' '/^AI_WORKER_ALLOW=/d' .env
echo "AI_WORKER_ALLOW=127.0.0.1,$ALLOW" >> .env

umask 022
mkdir -p "$(dirname "$PLIST")"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/caffeinate</string><string>-s</string>
    <string>$ROOT/.venv/bin/python</string><string>-m</string><string>backend.vision.ai_worker</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$ROOT/launch/logs/ai_worker.log</string>
  <key>StandardErrorPath</key><string>$ROOT/launch/logs/ai_worker.log</string>
</dict></plist>
EOF
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
sleep 1
launchctl bootstrap "gui/$(id -u)" "$PLIST"
for _ in $(seq 30); do
  curl -fs -m 2 http://127.0.0.1:8100/ >/dev/null && { echo "[OK] worker answers on :8100, log: launch/logs/ai_worker.log"; exit 0; }
  sleep 1
done
echo "[ERROR] the worker does not answer, see launch/logs/ai_worker.log"
exit 1
