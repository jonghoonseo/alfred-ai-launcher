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


def _get(url: str, key: str, params: dict | None = None, headers: dict | None = None):
    from curl_cffi import requests  # 설치 확인 이후에만 import
    return requests.get(url, params=params, headers=headers, cookies={"sessionKey": key},
                        impersonate="chrome", timeout=15)


def load_meta(key: str) -> dict:
    """조직 목록과 (대화 기능이 있는 조직의) 프로젝트 목록. META_TTL초 동안 캐시한다."""
    try:
        meta = json.loads(META_FILE.read_text())
        if time.time() - meta.get("fetched_at", 0) < META_TTL:
            return meta
    except (OSError, ValueError):
        pass
    from concurrent.futures import ThreadPoolExecutor

    r = _get(f"{BASE}/api/organizations", key)
    if r.status_code in (401, 403):
        raise AuthError(r.status_code)
    r.raise_for_status()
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

    chat_orgs = [o for o in orgs if o["chat"]]
    with ThreadPoolExecutor(max_workers=4) as pool:
        project_lists = list(pool.map(projects, chat_orgs))
    meta = {"fetched_at": time.time(), "orgs": orgs,
            "projects": {o["uuid"]: pl for o, pl in zip(chat_orgs, project_lists)}}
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
        if r.status_code in (401, 403):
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
                "starred": False,
                "project": project.get("name"),
                "org": org["name"],
                "kind": "session",
                "unread": bool(sess.get("unread")),
            })
        return out

    jobs = [(o, p) for o in chat_orgs for p in meta["projects"].get(o["uuid"], [])]
    with ThreadPoolExecutor(max_workers=24) as pool:
        chat_futs = [pool.submit(chats, o) for o in chat_orgs]
        sess_futs = [pool.submit(sessions, j) for j in jobs]
        items = [x for f in chat_futs for x in f.result()]
        session_items = [x for f in sess_futs for x in f.result()]

    linked = {c["workspace_session_id"] for c in items if c.get("workspace_session_id")}
    items += [x for x in session_items if x["uuid"] not in linked]  # 대화로 이미 보이는 세션은 제외

    if rotated:
        write_session_key(rotated[0])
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


def _read_cache() -> tuple[list[dict] | None, float]:
    try:
        data = json.loads(CACHE_FILE.read_text())
    except (OSError, ValueError):
        return None, 0.0
    if isinstance(data, dict):
        return data.get("items"), data.get("fetched_at", 0.0)
    return data, 0.0  # 이전 형식(목록만 저장): 만료된 것으로 취급


def _write_cache(items: list[dict]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CACHE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"fetched_at": time.time(), "items": items}, ensure_ascii=False))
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


def refresh(key: str) -> None:
    """백그라운드 갱신 본체: 전부 받아오면 캐시를 교체하고, 실패하면 이전 캐시를 그대로 둔다."""
    LOCK_FILE.write_text(str(os.getpid()))
    try:
        items = fetch_conversations(key)
        if FETCH_ERRORS:
            log("partial fetch, cache kept: " + ", ".join(sorted(set(FETCH_ERRORS))))
            return
        _write_cache(items)
        LOCK_FILE.unlink(missing_ok=True)  # 성공: 다음 만료 때 바로 다시 갱신 가능
    except Exception as e:
        log(f"refresh failed: {type(e).__name__}: {e}")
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
        tmp = CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"fetched_at": fetched_at, "items": items}, ensure_ascii=False))
        tmp.replace(CACHE_FILE)


def load_conversations(key: str) -> tuple[list[dict], bool]:
    """(목록, 갱신 중 여부). 캐시가 있으면 만료됐어도 즉시 돌려주고 뒤에서 갱신한다."""
    items, fetched_at = _read_cache()
    if items is not None:
        if time.time() - fetched_at >= CACHE_TTL:
            _start_background_refresh()
        return items, _refresh_running()
    items = fetch_conversations(key)  # 캐시가 없을 때만 기다린다
    if FETCH_ERRORS:  # 일부만 받아온 결과는 캐시하지 않고 다음 검색 때 다시 조회
        log("partial fetch, not cached: " + ", ".join(sorted(set(FETCH_ERRORS))))
    else:
        _write_cache(items)
    return items, False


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
    refreshing = False
    key = read_session_key()
    if not key:
        notices.append(message_item(
            "sessionKey가 등록되지 않았습니다", "Enter: sessionKey 등록", "register"))
    else:
        try:
            convs, refreshing = load_conversations(key)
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
    out = {"skipknowledge": True, "items": notices + to_alfred_items(hits, show_org)}
    if refreshing:
        out["rerun"] = 0.5  # 백그라운드 갱신이 끝나면 새 목록으로 다시 그린다
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["--mark-read"] and len(sys.argv) > 2:
        mark_read(sys.argv[2])
    elif sys.argv[1:2] == ["--refresh"]:
        k = read_session_key()
        if k:
            refresh(k)
    else:
        json.dump(main(" ".join(sys.argv[1:])), sys.stdout, ensure_ascii=False)
