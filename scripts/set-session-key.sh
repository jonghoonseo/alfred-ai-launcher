#!/bin/bash
# claude.ai sessionKey 쿠키 값을 Keychain에 저장한다.
# 대화형 `security -w` 프롬프트는 128자에서 잘리므로 read로 입력받아 인자로 넘긴다.
set -euo pipefail
echo "claude.ai 개발자도구 > Application > Cookies > sessionKey 의 Value를 붙여넣고 Enter (화면에 표시되지 않음):"
read -rs KEY
echo
if [[ "$KEY" != sk-ant-sid* ]]; then
  echo "형식이 올바르지 않습니다 (sk-ant-sid 로 시작해야 함). 길이=${#KEY}" >&2
  exit 1
fi
security add-generic-password -U -s alfred-ai-launcher -a sessionKey -w "$KEY"
unset KEY
rm -f "$HOME/Library/Caches/com.runningwithcrayons.Alfred/Workflow Data/com.jonghoon.alfred-ai-launcher/conversations.json"
echo "저장했습니다."
