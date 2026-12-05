"""Alfred Script Filter: claude.ai 대화 목록을 Alfred 결과 항목(JSON)으로 출력한다.

- 인증: macOS Keychain(service=alfred-ai-launcher, account=sessionKey)의 claude.ai 세션 쿠키
- 목록: 비공개 API /api/organizations/{org}/chat_conversations (조직별 최근 대화를 합쳐 최신순 정렬)
- Cowork 대화: workspace_session_id가 있는 대화는 Cowork 세션과 연결된 대화로 표시한다.
- 프로젝트 Cowork 세션: 프로젝트마다 /v1/code/sessions?chat_project_id=claude_proj_… 를 조회해 함께 표시
  (claude_proj_ ID = "claude_proj_01" + Base58(프로젝트 UUID)). 대화 목록에 이미 연결된 세션은 중복 제외
- 로컬 Cowork 세션: 데스크톱 앱의 local-agent-mode-sessions/*/*/local_*.json 을 읽어 함께 표시
- 열기: 대화는 claude://claude.ai/chat/<uuid>, 프로젝트 Cowork 세션은 claude://claude.ai/cowork/<cse_id>,
  로컬 Cowork 세션은 claude://claude.ai/task/<local_id>
  (Claude 데스크톱 앱), 대화는 ⌘ 누르면 브라우저
- 검색: 검색어의 모든 단어가 제목·프로젝트·조직명에 포함된 대화만 남긴다.
  검색어가 ":key"이면 sessionKey 등록 항목만 보여준다.
  검색어가 숫자 N이면 최신순 N번째 대화를 맨 위에 둔다 (예: "ff 2").
- 캐시: CACHE_TTL초 동안 결과를 재사용한다.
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

LIMIT = int(os.environ.get("CONVERSATION_LIMIT", "50"))
CACHE_TTL = int(os.environ.get("CACHE_TTL", "60"))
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


class AuthError(Exception):
    pass


FETCH_ERRORS: list[str] = []  # 일부 조회 실패 기록: 있으면 결과를 캐시하지 않는다


def log(msg: str) -> None:
    """Alfred 디버거(stderr)에 출력."""
    print(f"[alfred-ai-launcher] {msg}", file=sys.stderr)


# ---------- Keychain ----------

def read_session_key() -> str | None:
    r = subprocess.run(
        ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", KEYCHAIN_ACCOUNT, "-w"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        return None
    return r.stdout.strip() or None


def write_session_key(value: str) -> None:
    subprocess.run(
        ["security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE, "-a", KEYCHAIN_ACCOUNT, "-w", value],
        capture_output=True, check=False,
    )


# ---------- API ----------

def claude_project_id(project_uuid: str) -> str:
    """프로젝트 UUID → 세션 API가 쓰는 claude_proj_ 태그 ID."""
    n = int(project_uuid.replace("-", ""), 16)
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return "claude_proj_01" + out.rjust(22, "1")  # 22자 고정, 앞자리는 Base58의 0("1")로 채움


def fetch_project_sessions(key: str, org: dict, skip_ids: set[str]) -> list[dict]:
    """조직의 프로젝트별 Cowork 세션(보관 제외)을 모은다. 프로젝트마다 요청하므로 병렬로 호출한다."""
    from concurrent.futures import ThreadPoolExecutor
    from curl_cffi import requests

    cookies = {"sessionKey": key}
    r = requests.get(f"{BASE}/api/organizations/{org['uuid']}/projects", params={"limit": 100},
                     cookies=cookies, impersonate="chrome", timeout=15)
    if r.status_code != 200:
        FETCH_ERRORS.append(f"projects {r.status_code}")
        return []
    data = r.json()
    projects = [p for p in (data if isinstance(data, list) else data.get("data", []))
                if p.get("uuid") and not p.get("archived_at")]
    headers = {**CCR_HEADERS, "x-organization-uuid": org["uuid"]}

    def one(project: dict) -> list[dict]:
        try:
            rs = requests.get(f"{BASE}/v1/code/sessions",
                              params={"limit": 50, "chat_project_id": claude_project_id(project["uuid"])},
                              headers=headers, cookies=cookies, impersonate="chrome", timeout=15)
        except Exception as e:
            FETCH_ERRORS.append(f"sessions {type(e).__name__}")
            return []
        if rs.status_code != 200:
            FETCH_ERRORS.append(f"sessions {rs.status_code}")
            return []
        out = []
        for it in rs.json().get("data", []):
            sess = it.get("response_shape", it)
            sid = sess.get("id")
            if not sid or sid in skip_ids or sess.get("status") in ("archived", "failed"):
                continue
            out.append({
                "uuid": sid,
                "name": sess.get("title") or "(제목 없음)",
                "updated_at": sess.get("last_event_at") or sess.get("updated_at") or sess.get("created_at") or "",
                "starred": False,
                "project": project.get("name"),
                "org": org.get("name") or "",
                "kind": "session",
                "unread": bool(sess.get("unread")),
            })
        return out

    with ThreadPoolExecutor(max_workers=8) as pool:
        return [x for chunk in pool.map(one, projects) for x in chunk]


def fetch_conversations(key: str) -> list[dict]:
    from curl_cffi import requests  # 설치 확인 이후에만 import

    s = requests.Session(impersonate="chrome")
    s.cookies.set("sessionKey", key, domain=".claude.ai")

    r = s.get(f"{BASE}/api/organizations", timeout=15)
    if r.status_code in (401, 403):
        raise AuthError(r.status_code)
    r.raise_for_status()
    orgs = r.json()

    items: list[dict] = []
    for org in orgs:
        r2 = s.get(f"{BASE}/api/organizations/{org['uuid']}/chat_conversations",
                   params={"limit": LIMIT}, timeout=15)
        if r2.status_code != 200:  # 대화 기능이 없는 조직(API 전용 등)은 건너뛴다
            continue
        data = r2.json()
        for c in data if isinstance(data, list) else data.get("data", []):
            if c.get("is_temporary") or c.get("is_archived"):
                continue
            project = c.get("project") or {}
            items.append({
                "uuid": c["uuid"],
                "name": c.get("name") or "(제목 없음)",
                "updated_at": c.get("updated_at") or c.get("created_at") or "",
                "starred": bool(c.get("is_starred")),
                "project": project.get("name") if isinstance(project, dict) else None,
                "org": org.get("name") or "",
                "cowork_linked": bool(c.get("workspace_session_id")),
                "workspace_session_id": c.get("workspace_session_id"),
            })
        linked = {c.get("workspace_session_id") for c in items if c.get("workspace_session_id")}
        items.extend(fetch_project_sessions(key, org, linked))

    rotated = s.cookies.get("sessionKey", domain=".claude.ai")
    if rotated and rotated != key:
        write_session_key(rotated)

    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return items[:LIMIT]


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
        items.append({
            "uuid": sid,
            "name": d.get("title") or "(제목 없음)",
            "updated_at": updated,
            "starred": False,
            "project": None,
            "org": "",
            "kind": "cowork",
        })
    return items


def load_conversations(key: str) -> list[dict]:
    try:
        if time.time() - CACHE_FILE.stat().st_mtime < CACHE_TTL:
            return json.loads(CACHE_FILE.read_text())
    except (OSError, ValueError):
        pass
    items = fetch_conversations(key)
    if FETCH_ERRORS:  # 일부만 받아온 결과는 캐시하지 않고 다음 검색 때 다시 조회
        log("partial fetch, not cached: " + ", ".join(sorted(set(FETCH_ERRORS))))
        return items
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(items, ensure_ascii=False))
    return items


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
        template = {"cowork": COWORK_URL, "session": SESSION_URL}.get(kind, OPEN_URL)
        open_url = template.format(uuid=c["uuid"])
        web_url = open_url if cowork else WEB_URL.format(uuid=c["uuid"])
        is_cowork = cowork or c.get("cowork_linked")
        meta = [f"#{no}", "🛠 Cowork" if is_cowork else "", relative_time(c["updated_at"])]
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
        if not cowork:
            out[-1]["quicklookurl"] = web_url
            out[-1]["mods"] = {"cmd": {"arg": web_url, "subtitle": "브라우저에서 열기"}}
    return out


def message_item(title: str, subtitle: str, arg: str | None = None) -> dict:
    item = {"title": title, "subtitle": subtitle, "valid": arg is not None}
    if arg:
        item["arg"] = arg
    return item


def main(query: str = "") -> dict:
    if query.strip() == ":key":
        return {"items": [message_item(
            "sessionKey 등록", "Enter: 입력 창에서 claude.ai sessionKey를 등록합니다", "register")]}
    notices: list[dict] = []  # API 오류가 있어도 Cowork 세션은 보여준다
    convs: list[dict] = []
    key = read_session_key()
    if not key:
        notices.append(message_item(
            "sessionKey가 등록되지 않았습니다", "Enter: sessionKey 등록", "register"))
    else:
        try:
            convs = load_conversations(key)
        except AuthError:
            notices.append(message_item(
                "sessionKey가 만료되었거나 올바르지 않습니다", "Enter: sessionKey 다시 등록", "register"))
        except Exception as e:  # 네트워크 오류 등
            notices.append(message_item("대화 목록을 가져오지 못했습니다", f"{type(e).__name__}: {e}"))

    show_org = len({c.get("org") for c in convs}) > 1
    merged = sorted(convs + load_cowork_sessions(), key=lambda x: x["updated_at"], reverse=True)[:LIMIT]
    hits = search(merged, query)
    if not hits and not notices:
        notices.append(message_item(
            f"'{query}'와 일치하는 대화가 없습니다" if query.strip() else "대화가 없습니다", ""))
    # skipknowledge: Alfred가 사용 빈도로 순서를 바꾸지 않도록 최신순/번호 순서를 유지
    return {"skipknowledge": True, "items": notices + to_alfred_items(hits, show_org)}


if __name__ == "__main__":
    json.dump(main(" ".join(sys.argv[1:])), sys.stdout, ensure_ascii=False)
