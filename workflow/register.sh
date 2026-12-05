#!/bin/bash
# sessionKey를 macOS 입력 창(가림 처리)으로 받아 Keychain에 저장하고 Alfred 목록을 다시 연다.
set -u
TITLE="Claude Conversations"
PROMPT="브라우저에서 claude.ai에 로그인한 뒤
개발자도구 > Application > Cookies > https://claude.ai
sessionKey 행의 Value를 붙여넣으세요."

while :; do
  RESULT=$(osascript <<OSA 2>/dev/null
set r to display dialog "$PROMPT" default answer "" with hidden answer with title "$TITLE" buttons {"claude.ai 열기", "취소", "저장"} default button "저장" cancel button "취소"
(button returned of r) & linefeed & (text returned of r)
OSA
) || exit 0   # 취소
  BUTTON=${RESULT%%$'\n'*}
  KEY=${RESULT#*$'\n'}
  [ "$BUTTON" = "claude.ai 열기" ] || break
  open "https://claude.ai"   # 로그인·쿠키 확인 후 다시 입력 창으로
done
unset RESULT

notify() { osascript -e "display notification \"$1\" with title \"$TITLE\""; }

if [[ "$KEY" != sk-ant-sid* ]]; then
  notify "형식이 올바르지 않습니다 (sk-ant-sid로 시작해야 함, 길이 ${#KEY})"
  exit 1
fi
security add-generic-password -U -s alfred-ai-launcher -a sessionKey -w "$KEY"
unset KEY
rm -f "${alfred_workflow_cache:-$HOME/Library/Caches/alfred-ai-launcher}/conversations.json"
notify "sessionKey를 저장했습니다"
osascript -e "tell application id \"com.runningwithcrayons.Alfred\" to search \"${keyword:-ff} \""
