#!/bin/bash
# workflow/ 디렉토리를 dist/alfred-ai-launcher.alfredworkflow 로 패키징한다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/workflow"
OUT="$ROOT/dist/alfred-ai-launcher.alfredworkflow"
ICNS="$(ls /Applications/Claude.app/Contents/Resources/*.icns 2>/dev/null | head -1 || true)"
if [ ! -f "$SRC/icon.png" ] && [ -n "$ICNS" ]; then
  sips -s format png -Z 256 "$ICNS" --out "$SRC/icon.png" >/dev/null
fi
GPT_ICNS="/Applications/ChatGPT.app/Contents/Resources/icon-chatgpt.icns"
[ -f "$GPT_ICNS" ] || GPT_ICNS="/Applications/ChatGPT.app/Contents/Resources/app.icns"
if [ ! -f "$SRC/icon-chatgpt.png" ] && [ -f "$GPT_ICNS" ]; then
  sips -s format png -Z 256 "$GPT_ICNS" --out "$SRC/icon-chatgpt.png" >/dev/null
fi
plutil -lint "$SRC/info.plist"
mkdir -p "$ROOT/dist"
rm -f "$OUT"
(cd "$SRC" && zip -q -r "$OUT" . -x '*.pyc' -x '__pycache__/*')
echo "built: $OUT"
