#!/bin/bash
# Script Filter에서 선택한 항목 처리: "register"면 sessionKey 등록, 그 밖에는 URL 열기.
DIR="$(dirname "$0")"
VENV="${AAL_VENV:-$HOME/.local/share/alfred-ai-launcher/venv}"
case "$1" in
  register) exec "$DIR/register.sh" ;;
  "") exit 0 ;;
  */cowork/cse_*)
    open "$1"
    # 연 세션은 캐시에서 바로 읽음 처리
    [ -x "$VENV/bin/python" ] && "$VENV/bin/python" "$DIR/conversations.py" --mark-read "${1##*/}" ;;
  *) open "$1" ;;
esac
