#!/bin/bash
# workflow 전용 Python venv를 만들고 curl_cffi를 설치한다.
set -euo pipefail
VENV="${AAL_VENV:-$HOME/.local/share/alfred-ai-launcher/venv}"
python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r "$(dirname "$0")/../requirements.txt"
echo "installed: $VENV"
