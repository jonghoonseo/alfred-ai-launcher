#!/bin/bash
# Alfred Script Filter 진입점: 전용 venv의 Python으로 conversations.py를 실행한다.
VENV="${AAL_VENV:-$HOME/.local/share/alfred-ai-launcher/venv}"
if [ ! -x "$VENV/bin/python" ]; then
  cat <<'JSON'
{"items":[{"title":"설치가 필요합니다","subtitle":"저장소의 scripts/install.sh 를 실행하세요 (curl_cffi 설치)","valid":false}]}
JSON
  exit 0
fi
exec "$VENV/bin/python" "$(dirname "$0")/conversations.py" "$@"
