"""Alfred Script Filter: claude.ai 대화 목록을 Alfred 결과 항목(JSON)으로 출력한다.

- 인증: claude.ai sessionKey는 Claude 데스크톱 앱 쿠키에서 읽고(CLAUDE_KEY_SOURCE=app, 기본),
  읽지 못하면 macOS Keychain(service=alfred-ai-launcher, account=sessionKey)의 수동 등록값을 쓴다.
  chatgpt.com 세션 토큰(account=chatgpt-session-token)
- ChatGPT: /api/auth/session 으로 액세스 토큰을 받아 /backend-api/conversations 를 조회. 환경변수
  SOURCE=chatgpt 이면 ChatGPT 대화만 표시
- 목록: 비공개 API /api/organizations/{org}/chat_conversations (조직별 최근 대화를 합쳐 최신순 정렬)
- Cowork 대화: workspace_session_id가 있는 대화는 Cowork 세션과 연결된 대화로 표시한다.
- 프로젝트 Cowork 세션: 프로젝트마다 /v1/code/sessions?chat_project_id=claude_proj_… 를 조회해 함께 표시
  (claude_proj_ ID = "claude_proj_01" + Base58(프로젝트 UUID)). 대화 목록에 이미 연결된 세션은 중복 제외
- Claude Code 프로젝트 스레드: 참여 중인 채널(/v1/code/channels?scope=joined)의 스레드를 함께 표시,
  claude://claude.ai/code/project/<chan_id>?thread=<cmsg_id> 로 연다
- 로컬 Cowork 세션: 데스크톱 앱의 local-agent-mode-sessions/*/*/local_*.json 을 읽어 함께 표시
- 열기: 대화는 claude://claude.ai/chat/<uuid>, 프로젝트 Cowork 세션은 claude://claude.ai/cowork/<cse_id>,
  로컬 Cowork 세션은 claude://claude.ai/task/<local_id>
  (Claude 데스크톱 앱), 대화는 ⌘ 누르면 브라우저
- 검색: 검색어의 모든 단어가 제목·프로젝트·조직명에 포함된 대화만 남긴다.
  검색어가 ":key"이면 sessionKey 등록 항목만 보여준다.
  검색어가 숫자 N이면 최신순 N번째 대화를 맨 위에 둔다 (예: "ff 2").
- 캐시: 목록은 CACHE_TTL초, 조직·프로젝트 목록은 META_TTL초 동안 재사용한다.
  캐시가 만료되면 이전 목록을 즉시 보여주고 백그라운드에서 갱신한 뒤 Alfred가 다시 그린다(rerun).
- 서버가 sessionKey를 새 값으로 내려주면 Keychain을 갱신한다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://claude.ai"
KEYCHAIN_SERVICE = "alfred-ai-launcher"
KEYCHAIN_ACCOUNT = "sessionKey"
CHATGPT_ACCOUNT = "chatgpt-session-token"  # chatgpt.com __Secure-next-auth.session-token
CHATGPT_BASE = "https://chatgpt.com"
CHATGPT_COOKIE = "__Secure-next-auth.session-token"
CHATGPT_ICON = "icon-chatgpt.png"  # build.sh가 ChatGPT.app 아이콘에서 추출
SOURCE = os.environ.get("SOURCE", "all")  # all: Claude + ChatGPT, chatgpt: ChatGPT만

LIMIT = int(os.environ.get("CONVERSATION_LIMIT", "50"))
CACHE_TTL = int(os.environ.get("CACHE_TTL", "15"))
OPEN_URL = os.environ.get("OPEN_URL_TEMPLATE", "claude://claude.ai/chat/{uuid}")
WEB_URL = "https://claude.ai/chat/{uuid}"
COWORK_URL = os.environ.get("COWORK_URL_TEMPLATE", "claude://claude.ai/task/{uuid}")
UNREAD_MARK = os.environ.get("UNREAD_MARK", "🆕")  # 읽지 않은 응답이 있는 세션의 제목 앞 표시
SESSION_URL = os.environ.get("SESSION_URL_TEMPLATE", "claude://claude.ai/cowork/{uuid}")
CCR_HEADERS = {  # 데스크톱 앱이 세션 API를 쿠키 인증으로 호출할 때 쓰는 헤더
    "anthropic-version": "2023-06-01",
    "anthropic-beta": "ccr-byoc-2025-07-29",
    "anthropic-client-feature": "ccr",
}
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
COWORK_DIR = Path(os.environ.get("COWORK_SESSIONS_DIR")
                  or Path.home() / "Library/Application Support/Claude/local-agent-mode-sessions")
CACHE_DIR = Path(os.environ.get("alfred_workflow_cache")
                 or Path.home() / "Library/Caches/alfred-ai-launcher")
CACHE_FILE = CACHE_DIR / "conversations.json"
META_FILE = CACHE_DIR / "meta.json"          # 조직·프로젝트 목록 (잘 바뀌지 않음)
LOCK_FILE = CACHE_DIR / "refresh.lock"       # 백그라운드 갱신 프로세스 PID
META_TTL = int(os.environ.get("META_TTL", "3600"))
REFRESH_RETRY = 30  # 갱신 실패 후 다시 시도하기까지 대기(초)


class AuthError(Exception):
    pass


FETCH_ERRORS: list[str] = []  # 일부 조회 실패 기록: 있으면 결과를 캐시하지 않는다


def log(msg: str) -> None:
    """Alfred 디버거(stderr)와 캐시 폴더의 refresh.log(최근 200줄)에 남긴다."""
    line = f"{datetime.now().isoformat(timespec='seconds')} [{os.getpid()}] {msg}"
    print(f"[alfred-ai-launcher] {msg}", file=sys.stderr)
    try:
        path = CACHE_DIR / "refresh.log"
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        lines = path.read_text().splitlines()[-199:] if path.exists() else []
        path.write_text("\n".join(lines + [line]) + "\n")
    except OSError:
        pass


# ---------- Keychain ----------

def read_secret(account: str) -> str | None:
    r = subprocess.run(
        ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account, "-w"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        return None
    return r.stdout.strip() or None


def write_secret(account: str, value: str) -> None:
    subprocess.run(
        ["security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE, "-a", account, "-w", value],
        capture_output=True, check=False,
    )


CLAUDE_KEY_SOURCE = os.environ.get("CLAUDE_KEY_SOURCE", "app")  # app: Claude 데스크톱 앱 쿠키, keychain: 수동 등록값
CLAUDE_APP_COOKIES = Path.home() / "Library/Application Support/Claude/Cookies"
_app_key_cache: list[str | None] = []


APP_KEY_ACCOUNT = "claude-app-cookie-key"  # Claude 앱 쿠키 복호화 키(AES, hex) 보관용


def _decrypt_cookie(enc: bytes, key_hex: str, skip: int) -> str | None:
    plain = subprocess.run(["openssl", "enc", "-d", "-aes-128-cbc", "-nosalt", "-K", key_hex, "-iv", "20" * 16],
                           input=enc, capture_output=True).stdout[skip:]
    text = plain.decode("utf-8", "ignore")
    i = text.find("sk-ant-")
    return text[i:].strip() if i >= 0 else None


def read_claude_app_key() -> str | None:
    """Claude 데스크톱 앱(Electron)의 쿠키 DB에서 claude.ai sessionKey를 복호화해 읽는다.

    Chromium 쿠키 암호화(macOS): Keychain "Claude Safe Storage" 비밀번호 → PBKDF2-SHA1(saltysalt, 1003회, 16B)
    → AES-128-CBC(IV=공백 16개). 쿠키 DB meta.version >= 24 이면 평문 앞 32바이트는 도메인 해시다.
    """
    if _app_key_cache:
        return _app_key_cache[0]
    import hashlib, shutil, sqlite3, tempfile

    value = None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "Cookies"
            shutil.copy2(CLAUDE_APP_COOKIES, db)  # 앱이 DB를 잠그고 있으므로 복사본을 읽는다
            con = sqlite3.connect(db)
            row = con.execute("select encrypted_value from cookies where host_key='.claude.ai' "
                              "and name='sessionKey' order by last_update_utc desc limit 1").fetchone()
            ver = con.execute("select value from meta where key='version'").fetchone()
            con.close()
        if row and row[0]:
            enc = row[0][3:] if row[0][:3] in (b"v10", b"v11") else row[0]
            skip = 32 if ver and int(ver[0]) >= 24 else 0
            # 복호화 키는 workflow 자신의 Keychain 항목에 보관한다 (앱 항목 조회는 매번 수 초 걸림)
            for fresh in (False, True):
                key_hex = None if fresh else read_secret(APP_KEY_ACCOUNT)
                derived = not key_hex
                if derived:
                    pw = subprocess.run(["security", "find-generic-password", "-w", "-s", "Claude Safe Storage"],
                                        capture_output=True, text=True).stdout.strip()
                    if not pw:
                        break
                    key_hex = hashlib.pbkdf2_hmac("sha1", pw.encode(), b"saltysalt", 1003, 16).hex()
                value = _decrypt_cookie(enc, key_hex, skip)
                if value:
                    if derived:
                        write_secret(APP_KEY_ACCOUNT, key_hex)
                    break
                if derived:
                    break  # 새로 만든 키로도 실패: 더 시도하지 않음
    except Exception as e:
        log(f"claude app key read failed: {type(e).__name__}")
    _app_key_cache.append(value)
    return value


def read_session_key() -> str | None:
    """CLAUDE_KEY_SOURCE=app 이면 Claude 앱에서 읽고, 실패하면 수동 등록값(Keychain)을 쓴다."""
    if CLAUDE_KEY_SOURCE == "app":
        k = read_claude_app_key()
        if k:
            return k
    return read_secret(KEYCHAIN_ACCOUNT)


def write_session_key(value: str) -> None:
    write_secret(KEYCHAIN_ACCOUNT, value)


# ---------- API ----------

def claude_project_id(project_uuid: str) -> str:
    """프로젝트 UUID → 세션 API가 쓰는 claude_proj_ 태그 ID."""
    n = int(project_uuid.replace("-", ""), 16)
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return "claude_proj_01" + out.rjust(22, "1")  # 22자 고정, 앞자리는 Base58의 0("1")로 채움


class ClaudeTransient(Exception):
    """Cloudflare 차단 등 claude.ai 쪽 일시적 실패. 이전 목록을 유지한다."""


def _is_blocked(r) -> bool:
    """Cloudflare 차단·속도 제한: HTML로 온 403/429/503."""
    return r.status_code in (403, 429, 503) and "html" in (r.headers.get("content-type") or "")


def _is_auth_error(r) -> bool:
    """진짜 인증 실패: 401, 또는 JSON으로 온 403(permission_error)."""
    return r.status_code == 401 or (r.status_code == 403 and not _is_blocked(r))


def _get(url: str, key: str, params: dict | None = None, headers: dict | None = None):
    """claude.ai 요청. Cloudflare에 막히면 다른 브라우저 지문으로 한 번 더 시도한다."""
    from curl_cffi import requests  # 설치 확인 이후에만 import
    r = None
    for imp in ("chrome", "safari17_0"):
        r = requests.get(url, params=params, headers=headers, cookies={"sessionKey": key},
                         impersonate=imp, timeout=15)
        if not _is_blocked(r):
            break
    return r


def load_meta(key: str) -> dict:
    """조직 목록과 (대화 기능이 있는 조직의) 프로젝트 목록. META_TTL초 동안 캐시한다."""
    try:
        meta = json.loads(META_FILE.read_text())
        if time.time() - meta.get("fetched_at", 0) < META_TTL and "channels" in meta:
            return meta
    except (OSError, ValueError):
        pass
    from concurrent.futures import ThreadPoolExecutor

    r = _get(f"{BASE}/api/organizations", key)
    if _is_auth_error(r):
        raise AuthError(r.status_code)
    if _is_blocked(r) or r.status_code != 200:
        raise ClaudeTransient(f"organizations {r.status_code}")
    orgs = [{"uuid": o["uuid"], "name": o.get("name") or "",
             "chat": "chat" in (o.get("capabilities") or [])} for o in r.json()]

    def projects(org: dict) -> list[dict]:
        rp = _get(f"{BASE}/api/organizations/{org['uuid']}/projects", key, {"limit": 100})
        if rp.status_code != 200:
            FETCH_ERRORS.append(f"projects {rp.status_code}")
            return []
        data = rp.json()
        return [{"uuid": p["uuid"], "name": p.get("name")}
                for p in (data if isinstance(data, list) else data.get("data", []))
                if p.get("uuid") and not p.get("archived_at")]

    def channels(org: dict) -> list[dict]:
        """Claude Code 프로젝트 채널(참여 중, 보관 제외)."""
        headers = {**CCR_HEADERS, "x-organization-uuid": org["uuid"]}
        rc = _get(f"{BASE}/v1/code/channels", key, {"limit": 100, "scope": "joined"}, headers)
        if rc.status_code != 200:
            if rc.status_code not in (403, 404):  # 채널 기능이 없는 조직은 조용히 건너뛴다
                FETCH_ERRORS.append(f"channels {rc.status_code}")
            return []
        return [{"id": ch["id"], "name": ch.get("name") or ""}
                for ch in rc.json().get("data", []) if ch.get("id") and not ch.get("archived_at")]

    chat_orgs = [o for o in orgs if o["chat"]]
    with ThreadPoolExecutor(max_workers=4) as pool:
        project_lists = list(pool.map(projects, chat_orgs))
        channel_lists = list(pool.map(channels, chat_orgs))
    meta = {"fetched_at": time.time(), "orgs": orgs,
            "projects": {o["uuid"]: pl for o, pl in zip(chat_orgs, project_lists)},
            "channels": {o["uuid"]: cl for o, cl in zip(chat_orgs, channel_lists)}}
    if not FETCH_ERRORS:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        META_FILE.write_text(json.dumps(meta, ensure_ascii=False))
    return meta


def fetch_conversations(key: str) -> list[dict]:
    """대화 목록(조직별)과 Cowork 세션 목록(프로젝트별)을 한꺼번에 병렬로 가져와 최신순으로 합친다."""
    from concurrent.futures import ThreadPoolExecutor

    meta = load_meta(key)
    chat_orgs = [o for o in meta["orgs"] if o["chat"]]
    rotated: list[str] = []

    def chats(org: dict) -> list[dict]:
        r = _get(f"{BASE}/api/organizations/{org['uuid']}/chat_conversations", key, {"limit": LIMIT})
        if _is_auth_error(r):
            raise AuthError(r.status_code)
        if r.status_code != 200:
            FETCH_ERRORS.append(f"chats {r.status_code}")
            return []
        if r.cookies.get("sessionKey") not in (None, key):
            rotated.append(r.cookies.get("sessionKey"))
        out = []
        data = r.json()
        for c in data if isinstance(data, list) else data.get("data", []):
            if c.get("is_temporary") or c.get("is_archived"):
                continue
            project = c.get("project") or {}
            out.append({
                "uuid": c["uuid"],
                "name": c.get("name") or "(제목 없음)",
                "updated_at": c.get("updated_at") or c.get("created_at") or "",
                "created_at": c.get("created_at") or "",
                "starred": bool(c.get("is_starred")),
                "project": project.get("name") if isinstance(project, dict) else None,
                "org": org["name"],
                "cowork_linked": bool(c.get("workspace_session_id")),
                "workspace_session_id": c.get("workspace_session_id"),
            })
        return out

    def sessions(job: tuple[dict, dict]) -> list[dict]:
        org, project = job
        headers = {**CCR_HEADERS, "x-organization-uuid": org["uuid"]}
        try:
            r = _get(f"{BASE}/v1/code/sessions", key,
                     {"limit": 50, "chat_project_id": claude_project_id(project["uuid"])}, headers)
        except Exception as e:
            FETCH_ERRORS.append(f"sessions {type(e).__name__}")
            return []
        if r.status_code != 200:
            FETCH_ERRORS.append(f"sessions {r.status_code}")
            return []
        out = []
        for it in r.json().get("data", []):
            sess = it.get("response_shape", it)
            sid = sess.get("id")
            if not sid or sess.get("status") in ("archived", "failed"):
                continue
            out.append({
                "uuid": sid,
                "name": sess.get("title") or "(제목 없음)",
                "updated_at": sess.get("last_event_at") or sess.get("updated_at") or sess.get("created_at") or "",
                "created_at": sess.get("created_at") or "",
                "starred": False,
                "project": project.get("name"),
                "org": org["name"],
                "kind": "session",
                "unread": bool(sess.get("unread")),
            })
        return out

    def threads(job: tuple[dict, dict]) -> list[dict]:
        """Claude Code 프로젝트 채널의 스레드(보관 제외). 제목은 첫 메시지의 첫 줄."""
        org, channel = job
        headers = {**CCR_HEADERS, "x-organization-uuid": org["uuid"]}
        try:
            r = _get(f"{BASE}/v1/code/channels/{channel['id']}/threads", key, {"limit": 50}, headers)
        except Exception as e:
            FETCH_ERRORS.append(f"threads {type(e).__name__}")
            return []
        if r.status_code != 200:
            FETCH_ERRORS.append(f"threads {r.status_code}")
            return []
        out = []
        for sec in r.json().get("sections", []):
            status = sec.get("status")
            if status == "archived":
                continue
            for t in sec.get("data") or []:
                body = (t.get("body") or "").strip()
                first = next((ln.strip().lstrip("#>*- ").strip() for ln in body.splitlines() if ln.strip()), "")
                out.append({
                    "uuid": t["id"],
                    "name": (first[:80] + ("…" if len(first) > 80 else "")) or "(내용 없음)",
                    "updated_at": t.get("last_reply_at") or t.get("created_at") or "",
                    "created_at": t.get("created_at") or "",
                    "starred": False,
                    "project": None,
                    "org": org["name"],
                    "kind": "thread",
                    "channel_id": channel["id"],
                    "channel": channel["name"],
                    "status": status,
                    "unread": bool(t.get("has_unread")),
                })
        return out

    jobs = [(o, p) for o in chat_orgs for p in meta["projects"].get(o["uuid"], [])]
    thread_jobs = [(o, ch) for o in chat_orgs for ch in meta.get("channels", {}).get(o["uuid"], [])]
    with ThreadPoolExecutor(max_workers=24) as pool:
        chat_futs = [pool.submit(chats, o) for o in chat_orgs]
        sess_futs = [pool.submit(sessions, j) for j in jobs]
        thread_futs = [pool.submit(threads, j) for j in thread_jobs]
        items = [x for f in chat_futs for x in f.result()]
        session_items = [x for f in sess_futs for x in f.result()]
        items += [x for f in thread_futs for x in f.result()]

    linked = {c["workspace_session_id"] for c in items if c.get("workspace_session_id")}
    items += [x for x in session_items if x["uuid"] not in linked]  # 대화로 이미 보이는 세션은 제외

    if rotated and not (CLAUDE_KEY_SOURCE == "app" and read_claude_app_key()):
        write_session_key(rotated[0])  # 앱에서 읽은 키는 앱이 관리하므로 수동 등록값만 갱신
    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return items[:LIMIT]


class ChatGPTAuthError(Exception):
    pass


def _iso(ts) -> str:
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts, timezone.utc).isoformat()
    return str(ts or "")


CHATGPT_ACCESS_ACCOUNT = "chatgpt-access-token"  # 액세스 토큰(약 10일 유효) 재사용용, Keychain에만 저장


class ChatGPTTransient(Exception):
    """Cloudflare 차단·속도 제한 등 일시적 실패. 이전 목록을 유지한다."""


def _jwt_exp(token: str) -> float:
    import base64
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload)).get("exp", 0))
    except Exception:
        return 0.0


def _chatgpt_access_token(session_token: str, force: bool = False) -> str:
    """Keychain에 보관한 액세스 토큰을 쓰고, 만료가 5분 이내면 /api/auth/session 으로 새로 받는다."""
    from curl_cffi import requests

    if not force:
        cached = read_secret(CHATGPT_ACCESS_ACCOUNT)
        if cached and _jwt_exp(cached) - time.time() > 300:
            return cached
    r = requests.get(f"{CHATGPT_BASE}/api/auth/session", cookies={CHATGPT_COOKIE: session_token},
                     impersonate="chrome", timeout=15)
    if r.status_code == 401:
        raise ChatGPTAuthError(401)
    try:
        data = r.json()
    except ValueError:  # Cloudflare 챌린지 등 HTML 응답
        raise ChatGPTTransient(f"auth/session {r.status_code} non-json")
    if r.status_code != 200:
        raise ChatGPTTransient(f"auth/session {r.status_code}")
    access = data.get("accessToken")
    if not access:  # 200 + 빈 세션: 세션 토큰 만료·로그아웃
        raise ChatGPTAuthError(200)
    write_secret(CHATGPT_ACCESS_ACCOUNT, access)
    new_token = data.get("sessionToken") or r.cookies.get(CHATGPT_COOKIE)
    if new_token and new_token != session_token and new_token.startswith("eyJ"):
        write_secret(CHATGPT_ACCOUNT, new_token)  # 세션 토큰이 갱신되면 저장
    return access


def fetch_chatgpt(token: str) -> list[dict]:
    """chatgpt.com 최근 대화 목록. 액세스 토큰이 거부되면 한 번 새로 받아 재시도한다."""
    from curl_cffi import requests

    access = _chatgpt_access_token(token)
    for attempt in range(2):
        r2 = requests.get(f"{CHATGPT_BASE}/backend-api/conversations",
                          params={"offset": 0, "limit": min(LIMIT, 100), "order": "updated"},
                          headers={"Authorization": f"Bearer {access}"}, impersonate="chrome", timeout=15)
        if r2.status_code == 401 and attempt == 0:
            access = _chatgpt_access_token(token, force=True)
            continue
        break
    if r2.status_code == 401:
        raise ChatGPTAuthError(401)
    try:
        data = r2.json()
    except ValueError:
        raise ChatGPTTransient(f"conversations {r2.status_code} non-json")
    if r2.status_code != 200:
        raise ChatGPTTransient(f"conversations {r2.status_code}")
    out = []
    for c in data.get("items", []):
        if c.get("is_archived"):
            continue
        out.append({
            "uuid": c["id"],
            "name": c.get("title") or "(제목 없음)",
            "updated_at": _iso(c.get("update_time") or c.get("create_time")),
            "created_at": _iso(c.get("create_time")),
            "starred": bool(c.get("is_starred")),
            "project": None,
            "org": "",
            "kind": "chatgpt",
        })
    return out


def fetch_all() -> tuple[list[dict], list[str]]:
    """등록된 출처(Claude, ChatGPT)를 동시에 가져온다. (항목, 인증 실패한 출처 목록)"""
    from concurrent.futures import ThreadPoolExecutor

    claude_key, gpt_token = read_session_key(), read_secret(CHATGPT_ACCOUNT)
    auth_failed: list[str] = []

    def previous_claude() -> list[dict]:
        return [x for x in (_read_cache()[0] or []) if x.get("kind") != "chatgpt"]

    def claude() -> list[dict]:
        if not claude_key:
            return []
        try:
            return fetch_conversations(claude_key)
        except AuthError:  # 인증 실패: 안내를 띄우되 이전 목록은 유지
            auth_failed.append("claude")
            return previous_claude()
        except ClaudeTransient as e:  # 일시적 실패: 이전 목록 유지
            log(f"claude transient: {e}")
            return previous_claude()

    def chatgpt() -> list[dict]:
        if not gpt_token:
            return []
        try:
            return fetch_chatgpt(gpt_token)
        except ChatGPTAuthError:
            auth_failed.append("chatgpt")
            return []
        except ChatGPTTransient as e:  # 일시적 실패: 직전 캐시의 ChatGPT 목록을 그대로 쓴다
            log(f"chatgpt transient: {e}")
            return [x for x in (_read_cache()[0] or []) if x.get("kind") == "chatgpt"]
        except Exception as e:
            FETCH_ERRORS.append(f"chatgpt {type(e).__name__}")
            return []

    with ThreadPoolExecutor(max_workers=2) as pool:
        fc, fg = pool.submit(claude), pool.submit(chatgpt)
        items = fc.result() + fg.result()
    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return items, auth_failed


def load_cowork_sessions() -> list[dict]:
    """데스크톱 앱이 로컬에 저장한 Cowork 세션 메타데이터를 읽는다 (보관된 세션 제외)."""
    items = []
    for path in COWORK_DIR.glob("*/*/local_*.json"):
        try:
            d = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        sid = d.get("sessionId")
        if not sid or d.get("isArchived"):
            continue
        ts = d.get("lastActivityAt") or d.get("createdAt")
        updated = (datetime.fromtimestamp(ts / 1000, timezone.utc).isoformat()
                   if isinstance(ts, (int, float)) else str(ts or ""))
        cts = d.get("createdAt")
        created = (datetime.fromtimestamp(cts / 1000, timezone.utc).isoformat()
                   if isinstance(cts, (int, float)) else str(cts or ""))
        items.append({
            "uuid": sid,
            "name": d.get("title") or "(제목 없음)",
            "updated_at": updated,
            "created_at": created,
            "starred": False,
            "project": None,
            "org": "",
            "kind": "cowork",
        })
    return items


def _read_cache_full() -> dict:
    try:
        data = json.loads(CACHE_FILE.read_text())
    except (OSError, ValueError):
        return {}
    if isinstance(data, list):  # 이전 형식(목록만 저장): 만료된 것으로 취급
        return {"items": data, "fetched_at": 0.0}
    return data


def _read_cache() -> tuple[list[dict] | None, float]:
    data = _read_cache_full()
    return data.get("items"), data.get("fetched_at", 0.0)


def _write_cache(items: list[dict], auth_failed: list[str] | None = None, fetched_at: float | None = None) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CACHE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"fetched_at": time.time() if fetched_at is None else fetched_at,
                               "items": items, "auth_failed": auth_failed or []}, ensure_ascii=False))
    tmp.replace(CACHE_FILE)


def _refresh_running() -> bool:
    try:
        pid = int(LOCK_FILE.read_text())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def _start_background_refresh() -> None:
    """갱신 프로세스를 띄운다. 실행 중이거나 최근(REFRESH_RETRY초 이내)에 실패했으면 띄우지 않는다."""
    if _refresh_running():
        return
    try:
        if time.time() - LOCK_FILE.stat().st_mtime < REFRESH_RETRY:
            return
    except OSError:
        pass
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--refresh"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    LOCK_FILE.write_text(str(p.pid))


def _merge_partial(items: list[dict]) -> list[dict]:
    """일부 요청이 실패했을 때: 새로 받은 항목에 이전 캐시에만 있던 항목을 이어 붙여 목록이 비지 않게 한다."""
    seen = {x["uuid"] for x in items}
    old = [x for x in (_read_cache()[0] or []) if x.get("uuid") not in seen]
    merged = items + old
    merged.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return merged


def refresh() -> None:
    """백그라운드 갱신 본체. 일부 요청이 실패해도 받아온 만큼은 반영하고, 실패 내용은 refresh.log에 남긴다."""
    LOCK_FILE.write_text(str(os.getpid()))
    try:
        items, auth_failed = fetch_all()
        if FETCH_ERRORS:
            log("partial fetch, merged with previous cache: " + ", ".join(sorted(set(FETCH_ERRORS))))
            items = _merge_partial(items)
        _write_cache(items, auth_failed)
        LOCK_FILE.unlink(missing_ok=True)  # 성공: 다음 만료 때 바로 다시 갱신 가능
    except Exception as e:
        import traceback
        log(f"refresh failed: {type(e).__name__}: {e} | " + traceback.format_exc(limit=3).replace("\n", " / "))
    finally:
        if LOCK_FILE.exists():
            LOCK_FILE.write_text("0")  # 실패: PID를 지워 실행 중이 아님을 표시, mtime으로 재시도 간격 유지


def mark_read(session_id: str) -> None:
    """Alfred에서 연 세션의 읽지 않음 표시를 캐시에서 바로 지운다 (서버 반영은 다음 갱신 때 확인)."""
    items, fetched_at = _read_cache()
    if not items:
        return
    changed = False
    for x in items:
        if x.get("uuid") == session_id and x.get("unread"):
            x["unread"] = False
            changed = True
    if changed:
        _write_cache(items, _read_cache_full().get("auth_failed"), fetched_at)


def load_conversations() -> tuple[list[dict], bool, list[str]]:
    """(목록, 갱신 중 여부, 인증 실패 출처). 캐시가 있으면 만료됐어도 즉시 돌려주고 뒤에서 갱신한다."""
    data = _read_cache_full()
    if data.get("items") is not None:
        if time.time() - data.get("fetched_at", 0.0) >= CACHE_TTL:
            _start_background_refresh()
        return data["items"], _refresh_running(), data.get("auth_failed", [])
    items, auth_failed = fetch_all()  # 캐시가 없을 때만 기다린다
    if FETCH_ERRORS:
        log("partial fetch (no previous cache): " + ", ".join(sorted(set(FETCH_ERRORS))))
    _write_cache(items, auth_failed)
    return items, False, auth_failed


# ---------- Alfred 출력 ----------

def relative_time(iso: str, now: datetime | None = None) -> str:
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return ""
    now = now or datetime.now(timezone.utc)
    sec = int((now - t).total_seconds())
    if sec < 60:
        return "방금"
    if sec < 3600:
        return f"{sec // 60}분 전"
    if sec < 86400:
        return f"{sec // 3600}시간 전"
    if sec < 86400 * 7:
        return f"{sec // 86400}일 전"
    return t.astimezone().strftime("%Y-%m-%d")


def search(convs: list[dict], query: str) -> list[tuple[int, dict]]:
    """(최신순 번호, 대화) 목록을 돌려준다. 번호는 1부터 시작한다."""
    numbered = list(enumerate(convs, start=1))
    q = query.strip().lower()
    if not q:
        return numbered
    words = q.split()
    hits = [(i, c) for i, c in numbered
            if all(w in " ".join(filter(None, [c["name"], c.get("project"), c.get("org")])).lower()
                   for w in words)]
    if q.isdigit() and 1 <= int(q) <= len(convs):
        n = int(q)
        hits = [numbered[n - 1]] + [h for h in hits if h[0] != n]
    return hits


def to_alfred_items(convs: list[tuple[int, dict]], show_org: bool) -> list[dict]:
    out = []
    for no, c in convs:
        kind = c.get("kind")
        cowork = kind in ("cowork", "session")  # 대화 링크가 아닌 세션 링크로 여는 항목
        if kind == "chatgpt":
            open_url = f"chatgpt:{c['uuid']}"  # dispatch.sh가 ChatGPT 앱으로 연다
            web_url = f"{CHATGPT_BASE}/c/{c['uuid']}"
        elif kind == "thread":
            path = f"code/project/{c['channel_id']}?thread={c['uuid']}"
            open_url = f"claude://claude.ai/{path}"
            web_url = f"{BASE}/{path}"
        else:
            template = {"cowork": COWORK_URL, "session": SESSION_URL}.get(kind, OPEN_URL)
            open_url = template.format(uuid=c["uuid"])
            web_url = open_url if cowork else WEB_URL.format(uuid=c["uuid"])
        is_cowork = cowork or c.get("cowork_linked")
        label = "🛠 Cowork" if is_cowork else ""  # ChatGPT 대화는 아이콘으로 구분
        if kind == "thread":
            label = f"🧵 {c.get('channel') or '스레드'}"
            label += {"needs_input": " · ⏳ 입력 필요", "working": " · ⚙️ 작업 중", "failed": " · ❌ 실패"}.get(
                c.get("status"), "")
        meta = [f"#{no}", label, relative_time(c["updated_at"])]
        if c.get("project"):
            meta.append(f"📁 {c['project']}")
        if show_org and c.get("org"):
            meta.append(c["org"])
        out.append({
            "uid": c["uuid"],
            "title": ("★ " if c["starred"] else "") + (UNREAD_MARK + " " if c.get("unread") and UNREAD_MARK else "") + c["name"],
            "subtitle": " · ".join(m for m in meta if m),
            "arg": open_url,
            "text": {"copy": web_url, "largetype": c["name"]},
        })
        if kind == "chatgpt":
            out[-1]["icon"] = {"path": CHATGPT_ICON}
        if kind == "thread":
            out[-1]["mods"] = {"cmd": {"arg": web_url, "subtitle": "브라우저에서 열기"}}
        if not cowork and kind != "thread":
            out[-1]["quicklookurl"] = web_url
            out[-1]["mods"] = {"cmd": {"arg": web_url, "subtitle": "브라우저에서 열기"}}
    return out


def message_item(title: str, subtitle: str, arg: str | None = None) -> dict:
    item = {"title": title, "subtitle": subtitle, "valid": arg is not None}
    if arg:
        item["arg"] = arg
    return item


CLAUDE_REGISTER = ("sessionKey 등록 (Claude)", "Enter: 입력 창에서 claude.ai sessionKey를 등록합니다", "register")
CHATGPT_REGISTER = ("ChatGPT 세션 토큰 등록", "Enter: 입력 창에서 chatgpt.com 세션 토큰을 등록합니다", "register:chatgpt")


def main(query: str = "") -> dict:
    gpt_only = SOURCE == "chatgpt"
    if query.strip() == ":key":
        regs = [CHATGPT_REGISTER] if gpt_only else [CLAUDE_REGISTER, CHATGPT_REGISTER]
        return {"items": [message_item(*r) for r in regs]}

    notices: list[dict] = []  # 한 출처에 문제가 있어도 나머지는 보여준다
    has_claude = bool(read_session_key())
    has_gpt = bool(read_secret(CHATGPT_ACCOUNT))
    if not gpt_only and not has_claude:
        notices.append(message_item("sessionKey가 등록되지 않았습니다", "Enter: Claude sessionKey 등록", "register"))
    if gpt_only and not has_gpt:
        notices.append(message_item("ChatGPT 세션 토큰이 등록되지 않았습니다", "Enter: ChatGPT 세션 토큰 등록",
                                    "register:chatgpt"))

    convs: list[dict] = []
    refreshing = False
    if has_claude or has_gpt:
        try:
            convs, refreshing, auth_failed = load_conversations()
        except Exception as e:  # 네트워크 오류 등
            auth_failed = []
            notices.append(message_item("대화 목록을 가져오지 못했습니다", f"{type(e).__name__}: {e}"))
        if "claude" in auth_failed and not gpt_only:
            sub = ("Claude 데스크톱 앱에서 다시 로그인하거나, Enter: sessionKey 직접 등록"
                   if CLAUDE_KEY_SOURCE == "app" else "Enter: Claude sessionKey 다시 등록")
            notices.append(message_item("sessionKey가 만료되었거나 올바르지 않습니다", sub, "register"))
        if "chatgpt" in auth_failed:
            notices.append(message_item("ChatGPT 세션 토큰이 만료되었거나 올바르지 않습니다",
                                        "Enter: ChatGPT 세션 토큰 다시 등록", "register:chatgpt"))

    if gpt_only:
        pool = [c for c in convs if c.get("kind") == "chatgpt"]
    else:
        pool = convs + load_cowork_sessions()
    show_org = len({c.get("org") for c in pool if c.get("org")}) > 1
    merged = sorted(pool, key=lambda x: x["updated_at"], reverse=True)[:LIMIT]
    hits = search(merged, query)
    if not hits and not notices:
        notices.append(message_item(
            f"'{query}'와 일치하는 대화가 없습니다" if query.strip() else "대화가 없습니다", ""))
    # skipknowledge: Alfred가 사용 빈도로 순서를 바꾸지 않도록 최신순/번호 순서를 유지
    out = {"skipknowledge": True, "items": notices + to_alfred_items(hits, show_org)}
    if refreshing:
        out["rerun"] = 0.5  # 백그라운드 갱신이 끝나면 새 목록으로 다시 그린다
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["--mark-read"] and len(sys.argv) > 2:
        mark_read(sys.argv[2])
    elif sys.argv[1:2] == ["--refresh"]:
        refresh()
    else:
        json.dump(main(" ".join(sys.argv[1:])), sys.stdout, ensure_ascii=False)
