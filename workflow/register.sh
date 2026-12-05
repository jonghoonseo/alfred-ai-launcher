#!/bin/bash
# 세션 값을 macOS 입력 창(가림 처리)으로 받아 Keychain에 저장하고 Alfred 목록을 다시 연다.
#   register.sh          → claude.ai sessionKey
#   register.sh chatgpt  → chatgpt.com 세션 토큰
set -u
PROVIDER="${1:-claude}"
TITLE="Claude Conversations"
if [ "$PROVIDER" = "chatgpt" ]; then
  ACCOUNT="chatgpt-session-token"; SITE="https://chatgpt.com"; PREFIX="eyJ"; KW="${keyword3:-gg}"
  LABEL="ChatGPT 세션 토큰"
  PROMPT="브라우저에서 chatgpt.com에 로그인한 뒤
개발자도구 > Application > Cookies > https://chatgpt.com
__Secure-next-auth.session-token 의 Value를 붙여넣으세요.
(.0 / .1 로 나뉘어 있으면 .0 값 뒤에 .1 값을 이어서 붙여넣기)"
else
  ACCOUNT="sessionKey"; SITE="https://claude.ai"; PREFIX="sk-ant-sid"; KW="${keyword:-ff}"
  LABEL="sessionKey"
  PROMPT="브라우저에서 claude.ai에 로그인한 뒤
개발자도구 > Application > Cookies > https://claude.ai
sessionKey 행의 Value를 붙여넣으세요."
fi

while :; do
  RESULT=$(osascript <<OSA 2>/dev/null
set r to display dialog "$PROMPT" default answer "" with hidden answer with title "$TITLE" buttons {"사이트 열기", "취소", "저장"} default button "저장" cancel button "취소"
(button returned of r) & linefeed & (text returned of r)
OSA
) || exit 0   # 취소
  BUTTON=${RESULT%%$'\n'*}
  KEY=${RESULT#*$'\n'}
  [ "$BUTTON" = "사이트 열기" ] || break
  open "$SITE"   # 로그인·쿠키 확인 후 다시 입력 창으로
done
unset RESULT
KEY=$(printf '%s' "$KEY" | tr -d '[:space:]')   # 나뉜 토큰을 이어 붙일 때 생긴 공백·줄바꿈 제거

notify() { osascript -e "display notification \"$1\" with title \"$TITLE\""; }

if [[ "$KEY" != "$PREFIX"* ]]; then
  notify "$LABEL 형식이 올바르지 않습니다 ($PREFIX 로 시작해야 함, 길이 ${#KEY})"
  exit 1
fi
security add-generic-password -U -s alfred-ai-launcher -a "$ACCOUNT" -w "$KEY"
# 새 ChatGPT 세션 토큰이면 보관 중인 액세스 토큰도 버린다
[ "$PROVIDER" = "chatgpt" ] && security delete-generic-password -s alfred-ai-launcher -a chatgpt-access-token >/dev/null 2>&1
unset KEY
rm -f "${alfred_workflow_cache:-$HOME/Library/Caches/alfred-ai-launcher}/conversations.json"
notify "$LABEL 을(를) 저장했습니다"
osascript -e "tell application id \"com.runningwithcrayons.Alfred\" to search \"$KW \""
