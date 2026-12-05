"""claude.ai 대화 목록 API 접근 가능 여부 확인용 스크립트.

Keychain(service=alfred-ai-launcher, account=sessionKey)의 쿠키 값으로
요청 방식을 몇 가지 바꿔 가며 조직 목록 API를 호출하고, 통과한 방식으로
대화 목록 API를 호출한다. 응답 코드와 개수만 출력하며 키 값과 대화 제목은
출력하지 않는다.

실행:
    python3 -m venv /tmp/aal-venv && /tmp/aal-venv/bin/pip -q install curl_cffi
    ~/.local/share/alfred-ai-launcher/venv/bin/python scripts/probe.py
    # 특정 세션·대화를 추적하려면: AAL_TARGET_SESSION=cse_… AAL_TARGET_CONV=<uuid> 를 앞에 붙인다
"""
from __future__ import annotations

import os
import subprocess

from curl_cffi import requests

BASE = "https://claude.ai"
WEB_HEADERS = {
    "Origin": BASE,
    "Referer": f"{BASE}/recents",
    "Accept": "application/json",
    "anthropic-client-platform": "web_claude_ai",
}


def read_keychain(account: str) -> str | None:
    r = subprocess.run(
        ["security", "find-generic-password", "-s", "alfred-ai-launcher", "-a", account, "-w"],
        capture_output=True, text=True,
    )
    return r.stdout.strip() if r.returncode == 0 else None


def main() -> None:
    key = read_keychain("sessionKey")
    if not key:
        print("sessionKey not stored")
        return
    print("sessionKey format ok:", key.startswith("sk-ant-sid"), "| length:", len(key))

    variants = {
        "A cookie jar": ({}, {"sessionKey": key}),
        "B Cookie header": ({"Cookie": f"sessionKey={key}"}, None),
        "C Cookie header + V3": ({"Cookie": f"sessionKey={key}; sessionKeyV3={key}"}, None),
        "D C + web headers": ({"Cookie": f"sessionKey={key}; sessionKeyV3={key}", **WEB_HEADERS}, None),
    }

    winner = None
    for label, (headers, jar) in variants.items():
        s = requests.Session(impersonate="chrome")
        if jar:
            for name, value in jar.items():
                s.cookies.set(name, value, domain=".claude.ai")
        r = s.get(f"{BASE}/api/organizations", headers=headers, timeout=15)
        sent = "cookie" in {k.lower() for k in r.request.headers}
        msg = "" if r.status_code == 200 else r.text[:60].replace("\n", " ")
        print(f"{label}: {r.status_code} cookie_sent={sent} {msg}")
        if r.status_code == 200 and winner is None:
            winner = (s, headers, r.json())

    if not winner:
        return
    s, headers, orgs = winner
    for o in orgs:
        probe_code_sessions(s, headers, o)
    print("org count:", len(orgs))
    for org in orgs:
        print(f"--- org: {org.get('name')!r} | capabilities={sorted(org.get('capabilities') or [])}"
              f" | billing={org.get('billing_type')} | raven={org.get('raven_type')}")
        r2 = s.get(f"{BASE}/api/organizations/{org['uuid']}/chat_conversations",
                   params={"limit": 5}, headers=headers, timeout=15)
        print("chat_conversations:", r2.status_code)
        if r2.status_code == 200:
            data = r2.json()
            items = data if isinstance(data, list) else data.get("data", [])
            print("  count:", len(items), "| fields:", sorted(items[0]) if items else None)
            probe_workspace_links(s, headers, org["uuid"])
            if TARGET_CONV:
                probe_conversation(s, headers, org["uuid"], TARGET_CONV)
            probe_projects(s, headers, org["uuid"])
        probe_cowork(s, headers, org["uuid"])


CCR_HEADERS = {
    "anthropic-version": "2023-06-01",
    "anthropic-beta": "ccr-byoc-2025-07-29",
    "anthropic-client-feature": "ccr",
}


def probe_code_sessions(s, headers: dict, org: dict) -> None:
    """데스크톱 앱과 같은 헤더로 /v1/code/sessions 를 호출한다 (제목 제외)."""
    h = {**headers, **CCR_HEADERS, "x-organization-uuid": org["uuid"]}
    r = s.get(f"{BASE}/v1/code/sessions", params={"limit": 20}, headers=h, timeout=15)
    print(f"code/sessions [{org.get('name')}]: {r.status_code}",
          "" if r.status_code == 200 else r.text[:80].replace("\n", " "))
    if r.status_code != 200:
        return
    data = r.json()
    items = _items(data)
    print(f"  top keys={sorted(data) if isinstance(data, dict) else 'list'} n={len(items)}")
    if items:
        print("  fields:", sorted(items[0]))
    # 대상 세션 직접 조회: 목록에서 빠지는 이유를 보기 위해 분류 필드를 출력 (title 제외)
    r1 = s.get(f"{BASE}/v1/code/sessions/{TARGET}", headers=h, timeout=15) if TARGET else None
    if r1 is not None:
        print(f"  GET sessions/{TARGET[:14]}…: {r1.status_code}")
    if r1 is not None and r1.status_code == 200:
        t = r1.json()
        print("    top keys:", sorted(t) if isinstance(t, dict) else type(t).__name__)
        if isinstance(t, dict) and set(t) == {"response_shape"}:
            print("    response_shape value:", str(t["response_shape"])[:200])
            for shape in ("full", "default", "session", "detail"):
                rs = s.get(f"{BASE}/v1/code/sessions/{TARGET}", params={"response_shape": shape},
                           headers=h, timeout=15)
                body = rs.json() if "json" in (rs.headers.get("content-type") or "") else {}
                print(f"    response_shape={shape}: {rs.status_code} keys={sorted(body) if isinstance(body, dict) else '-'}")
                if rs.status_code == 200 and isinstance(body, dict) and set(body) != {"response_shape"}:
                    t = body
                    break
        for wrap in ("data", "session", "item"):
            if isinstance(t, dict) and isinstance(t.get(wrap), dict):
                t = t[wrap]
                print(f"    unwrapped '{wrap}' keys:", sorted(t))
                break
        for k in ("status", "status_bucket", "environment_kind", "environment_id", "tags", "relations",
                  "external_metadata", "participants", "conversation_service_available", "created_at", "updated_at"):
            v = t.get(k)
            if k in ("external_metadata", "relations", "participants") and isinstance(v, (dict, list)):
                v = {kk: (str(vv)[:40]) for kk, vv in v.items()} if isinstance(v, dict) else [str(x)[:60] for x in v][:3]
            print(f"    {k}: {v}")
    # 목록 조회 조건 변형
    variants = [
        {"limit": 100},
        {"limit": 100, "include_trigger_sessions": "true"},
        {"limit": 100, "statuses": ["active", "paused", "idle", "running"]},
        {"limit": 100, "environment_kind": "conversation"},
        {"limit": 100, "include_conversation_sessions": "true"},
    ]
    for v in variants:
        rv = s.get(f"{BASE}/v1/code/sessions", params=v, headers=h, timeout=15)
        ids = [str(x.get("id")) for x in _items(rv.json())] if rv.status_code == 200 else []
        print(f"  list {v}: {rv.status_code} n={len(ids)} target={TARGET in ids}")
    for it in items[:20]:
        flat = {k: v for k, v in it.items() if isinstance(v, (str, int, bool)) or v is None}
        ids = {k: str(v)[:16] for k, v in flat.items()
               if k.endswith("id") or k.endswith("uuid") or k in ("status", "updated_at", "created_at")}
        mark = " <== TARGET" if TARGET in map(str, flat.values()) or TARGET_CONV in map(str, flat.values()) else ""
        print("   ", ids, mark)


def probe_session_apis(s, headers: dict, org_uuids: list[str]) -> None:
    """세션 목록 API 후보: 응답 코드, 형태, 개수, ID 접두어만 출력한다."""
    candidates = ["/v1/sessions", "/v1/code/sessions", "/api/sessions"]
    candidates += [f"/api/organizations/{u}/sessions" for u in org_uuids]
    for path in candidates:
        r = s.get(f"{BASE}{path}", params={"limit": 5}, headers=headers, timeout=15)
        label = path if "/organizations/" not in path else "/api/organizations/<org>/sessions"
        line = f"{label}: {r.status_code}"
        if r.status_code == 200 and "json" in (r.headers.get("content-type") or ""):
            data = r.json()
            items = data if isinstance(data, list) else next(
                (v for v in data.values() if isinstance(v, list)), [])
            ids = [str(i.get("id") or i.get("uuid") or "")[:14] for i in items if isinstance(i, dict)]
            line += f" keys={sorted(data) if isinstance(data, dict) else 'list'} n={len(items)} ids={ids}"
            if items and isinstance(items[0], dict):
                line += f" fields={sorted(items[0])}"
        else:
            line += " " + r.text[:70].replace("\n", " ")
        print(line)


TARGET = os.environ.get("AAL_TARGET_SESSION", "")  # 찾을 Cowork 세션 ID (cse_…), 선택
TARGET_CONV = os.environ.get("AAL_TARGET_CONV", "")  # 찾을 대화 UUID, 선택


def probe_conversation(s, headers: dict, org_uuid: str, conv: str) -> None:
    """특정 대화의 메타데이터와 최근 목록 포함 여부를 출력한다 (제목·내용 제외)."""
    base = f"{BASE}/api/organizations/{org_uuid}"
    r = s.get(f"{base}/chat_conversations/{conv}", params={"tree": "False", "rendering_mode": "messages"},
              headers=headers, timeout=15)
    print(f"  target conv: {r.status_code}")
    if r.status_code != 200:
        return
    c = r.json()
    proj = c.get("project") or {}
    print(f"    workspace={c.get('workspace_session_id')} session_id={c.get('session_id')}"
          f" project={'yes' if proj or c.get('project_uuid') else 'no'}"
          f" temp={c.get('is_temporary')} archived={c.get('is_archived')}"
          f" platform={c.get('platform')} updated={c.get('updated_at')}")
    for params in ({"limit": 100}, {"limit": 100, "starred": "false"}):
        r2 = s.get(f"{base}/chat_conversations", params=params, headers=headers, timeout=15)
        if r2.status_code == 200:
            ids = [x.get("uuid") for x in _items(r2.json())]
            print(f"    in chat_conversations{params}: {conv in ids} (n={len(ids)})")


def _items(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return next((v for v in data.values() if isinstance(v, list)), [])
    return []


def probe_projects(s, headers: dict, org_uuid: str) -> None:
    """프로젝트(및 spaces) 목록과 프로젝트별 대화에서 TARGET 세션과 연결된 대화를 찾는다."""
    base = f"{BASE}/api/organizations/{org_uuid}"
    for path in ("/projects", "/spaces"):
        r = s.get(base + path, params={"limit": 50}, headers=headers, timeout=15)
        print(f"  {path}: {r.status_code}", "" if r.status_code == 200 else r.text[:60].replace("\n", " "))
        if r.status_code != 200:
            continue
        projects = _items(r.json())
        print(f"    n={len(projects)} fields={sorted(projects[0]) if projects else None}")
        import collections
        kinds = collections.Counter((pr.get("type"), pr.get("subtype"), pr.get("is_harmony_project"),
                                     bool(pr.get("archived_at"))) for pr in projects)
        print("    (type, subtype, harmony, archived):", dict(kinds))
        found = linked_total = 0
        shown_fields = False
        for pr in projects:
            pid = pr.get("uuid") or pr.get("id")
            for sub in ("/conversations", "/chat_conversations"):
                r2 = s.get(f"{base}{path}/{pid}{sub}", params={"limit": 50}, headers=headers, timeout=15)
                if r2.status_code == 200:
                    convs = _items(r2.json())
                    print(f"    project {str(pid)[:8]} type={pr.get('type')}/{pr.get('subtype')}"
                          f" harmony={pr.get('is_harmony_project')} {sub} n={len(convs)}")
                    for c in convs:
                        print(f"      conv session_id={str(c.get('session_id'))[:14]}"
                              f" workspace={str(c.get('workspace_session_id'))[:14]}"
                              f" live={c.get('live_status')} temp={c.get('is_temporary')}"
                              f" archived={c.get('is_archived')}")
                        if TARGET in (c.get("session_id"), c.get("workspace_session_id")):
                            print("      ^^^ TARGET")
                    if not convs and not shown_fields:
                        shown_fields = True  # 빈 프로젝트 하나에 쿼리 옵션을 바꿔 재시도
                        for extra in ({"include_sessions": "true"}, {"include_cowork": "true"},
                                      {"include_archived": "true"}, {"kind": "all"},
                                      {"include_local": "true"}):
                            r3 = s.get(f"{base}{path}/{pid}{sub}", params={"limit": 50, **extra},
                                       headers=headers, timeout=15)
                            n3 = len(_items(r3.json())) if r3.status_code == 200 else None
                            print(f"      retry {extra}: {r3.status_code} n={n3}")
                    linked = [c for c in convs if isinstance(c, dict) and c.get("workspace_session_id")]
                    linked_total += len(linked)
                    if any(c.get("workspace_session_id") == TARGET for c in linked):
                        found += 1
                        print(f"    TARGET found via {path}/<id>{sub} | project uuid head={str(pid)[:8]}"
                              f" | conv fields={sorted(convs[0])}")
                    break
            else:
                print(f"    {path}/<id>/(conversations|chat_conversations): {r2.status_code}")
                break
        print(f"    project convs workspace-linked={linked_total} target_found={bool(found)}")


def probe_workspace_links(s, headers: dict, org_uuid: str) -> None:
    """최근 대화 100개 중 Cowork 세션(workspace_session_id)과 연결된 대화가 있는지 집계한다."""
    import collections
    r = s.get(f"{BASE}/api/organizations/{org_uuid}/chat_conversations",
              params={"limit": 100}, headers=headers, timeout=15)
    if r.status_code != 200:
        return
    data = r.json()
    items = data if isinstance(data, list) else data.get("data", [])
    linked = [c for c in items if c.get("workspace_session_id")]
    prefixes = collections.Counter(str(c["workspace_session_id"]).split("_")[0] for c in linked)
    platforms = collections.Counter(str(c.get("platform")) for c in items)
    print(f"  recent {len(items)}: workspace-linked={len(linked)} prefixes={dict(prefixes)} platforms={dict(platforms)}")
    print("  linked ids (head):", [str(c["workspace_session_id"])[:14] for c in linked])
    target = TARGET
    hit = [c for c in items if c.get("workspace_session_id") == target]
    if target:
        print(f"  {target} linked conversation found: {bool(hit)}",
          f"(is_temporary={hit[0].get('is_temporary')}, is_archived={hit[0].get('is_archived')})" if hit else "")


def probe_cowork(s, headers: dict, org_uuid: str) -> None:
    """Cowork 세션 API: 응답 형태, 개수, 필드 이름, ID 접두어만 출력한다."""
    r = s.get(f"{BASE}/api/organizations/{org_uuid}/cowork/sessions",
              params={"limit": 5}, headers=headers, timeout=15)
    print("cowork/sessions:", r.status_code, r.headers.get("content-type"))
    if r.status_code != 200:
        print("  body head:", r.text[:80].replace("\n", " "))
        return
    data = r.json()
    if isinstance(data, dict):
        print("  top-level keys:", sorted(data))
        items = next((v for v in data.values() if isinstance(v, list)), [])
    else:
        items = data
    print("  count:", len(items))
    if items and isinstance(items[0], dict):
        first = items[0]
        print("  fields:", sorted(first))
        for k in ("id", "uuid", "session_id", "sessionId"):
            if k in first:
                print(f"  {k} prefix:", str(first[k]).split("_")[0] + "_…" if "_" in str(first[k]) else "(uuid)")


if __name__ == "__main__":
    main()
