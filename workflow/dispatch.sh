#!/bin/bash
# Script Filter에서 선택한 항목 처리: "register"면 sessionKey 등록, 그 밖에는 URL 열기.
case "$1" in
  register) exec "$(dirname "$0")/register.sh" ;;
  "") exit 0 ;;
  *) open "$1" ;;
esac
