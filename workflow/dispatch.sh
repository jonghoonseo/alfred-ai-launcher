#!/bin/bash
# Script Filter에서 선택한 항목 처리: 세션 값 등록, ChatGPT 앱 열기, 그 밖에는 URL 열기.
DIR="$(dirname "$0")"
VENV="${AAL_VENV:-$HOME/.local/share/alfred-ai-launcher/venv}"
case "$1" in
  register) exec "$DIR/register.sh" claude ;;
  register:chatgpt) exec "$DIR/register.sh" chatgpt ;;
  "") exit 0 ;;
  chatgpt:*)
    URL="https://chatgpt.com/c/${1#chatgpt:}"
    # 기본은 ChatGPT 앱(26.12 이후 대화 URL을 받아 해당 대화를 연다). 앱이 없거나 CHATGPT_APP을 비우면 기본 브라우저
    APP="${CHATGPT_APP-ChatGPT}"
    if [ -n "$APP" ]; then open -a "$APP" "$URL" 2>/dev/null || open "$URL"; else open "$URL"; fi ;;
  claude://claude.ai/code/project/*\?thread=*)
    open "$1"
    # 연 스레드는 캐시에서 바로 읽음 처리
    [ -x "$VENV/bin/python" ] && "$VENV/bin/python" "$DIR/conversations.py" --mark-read "${1##*thread=}" ;;
  */cowork/cse_*)
    open "$1"
    # 연 세션은 캐시에서 바로 읽음 처리
    [ -x "$VENV/bin/python" ] && "$VENV/bin/python" "$DIR/conversations.py" --mark-read "${1##*/}" ;;
  *) open "$1" ;;
esac
