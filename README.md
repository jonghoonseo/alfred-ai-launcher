# alfred-ai-launcher

Alfred에서 claude.ai 대화, Cowork 세션(프로젝트·로컬), Claude Code 프로젝트 스레드, ChatGPT 대화를 검색하고 바로 여는 workflow.

## 사용 방법

### 1. 설치 (최초 1회)

준비물: Alfred 5 + Powerpack, Claude 데스크톱 앱, 브라우저에서 claude.ai 로그인

```bash
cd ~/repos/alfred-ai-launcher
scripts/install.sh                              # ~/.local/share/alfred-ai-launcher/venv 에 curl_cffi 설치
scripts/build.sh                                # dist/alfred-ai-launcher.alfredworkflow 생성
open dist/alfred-ai-launcher.alfredworkflow     # Alfred로 가져오기
```

- 다시 빌드해 가져오면 기존 workflow를 덮어쓴다. Configure에서 바꾼 값은 유지된다.
- 빌드하지 않고 쓰려면 GitHub Releases에서 최신 `alfred-ai-launcher-vX.Y.Z.alfredworkflow`를 받아 연다. 이 경우에도 `scripts/install.sh`(curl_cffi 설치)는 필요하다.
- GitHub Actions(Build)가 푸시마다 패키지를 빌드한다. 실행 결과 화면의 Artifacts에서 `.alfredworkflow`를 받아 바로 가져올 수도 있다.

### 2. Claude 인증 (자동)

- Claude 데스크톱 앱에 로그인돼 있으면 별도 등록 없이 동작한다. 앱의 쿠키 DB에서 claude.ai `sessionKey`를 읽어 쓴다.
- 최초 1회 macOS가 `security`의 "Claude Safe Storage" 접근 허용을 묻는다 → "항상 허용"
  - 이때 만든 복호화 키는 workflow의 Keychain 항목(account `claude-app-cookie-key`)에 보관해 이후에는 즉시 읽는다.
- 앱의 로그인은 앱을 쓰는 동안 자동으로 연장되므로 다시 등록할 필요가 없다.

#### 직접 등록 (앱을 쓰지 않을 때)

1. Configure에서 "Claude sessionKey 출처"를 "직접 등록 (Keychain)"으로 바꾼다.
2. Alfred에서 `ff :key` 입력 → Enter
3. 입력 창에 아래 순서로 sessionKey 값을 복사해 붙여넣고 "저장"
   - 브라우저에서 claude.ai 로그인
   - 개발자도구 → Application → Cookies → `https://claude.ai`
   - `sessionKey` 행의 Value 칸 더블클릭 → ⌘A → ⌘C (`sk-ant-sid…`, 131자 내외)

- 값은 화면에 가려지며 Keychain(service `alfred-ai-launcher`, account `sessionKey`)에 저장된다.
- 앱에서 읽지 못할 때도 이 값을 쓴다. 터미널에서는 `scripts/set-session-key.sh`로 등록한다.
- 브라우저 로그인은 브라우저 세션이 끝나면 무효가 되므로 자주 다시 등록해야 할 수 있다.

### 2-1. ChatGPT 세션 토큰 등록 (선택)

1. 브라우저에서 chatgpt.com 로그인 후 같은 브라우저 주소창에 `https://chatgpt.com/api/auth/session` 열기
2. `"sessionToken":"` 뒤의 값(`eyJ…`)만 복사 — 이 페이지의 값은 비밀번호와 같으므로 다른 곳에 붙여넣지 않는다
3. Alfred에서 `gg :key` → Enter → 입력 창에 붙여넣고 "저장"

- Keychain(service `alfred-ai-launcher`, account `chatgpt-session-token`)에 저장된다. 만료 시 같은 방법으로 다시 등록한다.

### 3. 검색하고 열기

```
┌────────────────────────────────────────────────────────────┐
│ ff bella                                                   │
├────────────────────────────────────────────────────────────┤
│ ★ BELLA 배포 계획                                          │
│   #1 · 12분 전 · 📁 BELLA v2                               │
│ BELLA 인증 구조 정리                                        │
│   #4 · 3시간 전                                            │
│ BELLA 로그 수집 점검                                        │
│   #9 · 🛠 Cowork · 2일 전                                  │
└────────────────────────────────────────────────────────────┘
```

| 입력 | 결과 |
|---|---|
| `ff` | 최근 대화·Cowork 세션 전체 (최신순) |
| `ff 검색어` | 제목·프로젝트명·조직명에 검색어가 모두 들어간 항목 |
| `ff 2` | 최신순 2번째 항목이 맨 위 → Enter로 바로 열기 |
| `ff :key` | sessionKey·ChatGPT 세션 토큰 등록·갱신 |
| `gg` / `gg 검색어` / `gg 2` | ChatGPT 대화만 |

- 한글 입력 상태에서는 `ㄹㄹ`, `ㅎㅎ`가 각각 `ff`, `gg`와 같은 역할을 한다.
- `ff`에는 Claude와 ChatGPT 대화가 함께 나온다 (ChatGPT 세션 토큰을 등록한 경우).
- 항목 읽는 법
  - 제목 앞 `★`: 즐겨찾기한 대화
  - 부제목 `#N`: 최신순 번호 (`ff N`으로 선택할 때 쓰는 번호)
  - 부제목 `📁 이름`: 속한 프로젝트
  - 부제목 `🧵 채널명`: Claude Code 프로젝트 채널의 스레드 (제목은 첫 메시지의 첫 줄). `⏳ 입력 필요`·`⚙️ 작업 중`·`❌ 실패`로 상태 표시
  - ChatGPT 아이콘: ChatGPT 대화 (ChatGPT 앱에서 열림)
  - 부제목 `🛠 Cowork`: Cowork 작업 (프로젝트의 Cowork 세션, Cowork 세션과 연결된 대화, 로컬 Cowork 세션)
  - 제목 앞 `🆕`: 읽지 않은 응답이 있는 Cowork 세션
  - 소속 조직이 여러 개면 부제목 끝에 조직명이 붙는다.

| 키 | 동작 |
|---|---|
| Enter | Claude 데스크톱 앱에서 열기 |
| ⌘ Enter | 브라우저에서 열기 (대화만) |
| ⌘ C | 대화 URL 복사 |
| ⌘ L | 제목 크게 보기 |

### 4. 문제 해결

| 목록에 보이는 안내 | 조치 |
|---|---|
| 설치가 필요합니다 | `scripts/install.sh` 실행 |
| sessionKey가 등록되지 않았습니다 | 항목에서 Enter → sessionKey 등록 |
| sessionKey가 만료되었거나 올바르지 않습니다 | Claude 데스크톱 앱에 다시 로그인. 직접 등록 방식이면 브라우저에서 재로그인 → 항목에서 Enter → 새 값 등록 |
| 대화 목록을 가져오지 못했습니다 | 네트워크 확인. 반복되면 `scripts/probe.py`로 API 접근 진단 |

- sessionKey 문제로 대화 목록을 못 가져와도 Cowork 세션은 계속 표시된다.
- 최근 대화가 계속 안 보이면 캐시 폴더(`~/Library/Caches/com.runningwithcrayons.Alfred/Workflow Data/com.jonghoon.alfred-ai-launcher/`)의 `refresh.log`에서 갱신 오류를 확인한다.
- 방금 만든 대화가 안 보이면 `CACHE_TTL`(기본 15초)이 지난 뒤 다시 검색한다. 새 프로젝트는 `META_TTL`(기본 1시간)이 지나야 반영된다.
- 진단 스크립트 실행 (키 값과 대화 제목은 출력하지 않음)

  ```bash
  ~/.local/share/alfred-ai-launcher/venv/bin/python scripts/probe.py
  ```

## 설정 (Alfred workflow Configure)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `keyword` | `ff` | Alfred 키워드 |
| `CLAUDE_KEY_SOURCE` | `app` | Claude sessionKey 출처. `app`: 데스크톱 앱 쿠키, `keychain`: 직접 등록값 |
| `keyword2` | `ㄹㄹ` | 한글 입력 상태용 키워드 |
| `CONVERSATION_LIMIT` | `50` | 표시할 항목 수 |
| `CACHE_TTL` | `15` | 이 시간이 지나면 백그라운드에서 목록 갱신(초). 표시는 항상 즉시 |
| `keyword3` / `keyword4` | `gg` / `ㅎㅎ` | ChatGPT 대화만 보는 키워드 |
| `CHATGPT_APP` | `ChatGPT` | ChatGPT 대화를 열 앱. 비우면 기본 브라우저 |
| `OPEN_URL_TEMPLATE` | `claude://claude.ai/chat/{uuid}` | 대화를 Enter로 열 URL |
| `UNREAD_MARK` | `🆕` | 읽지 않은 응답이 있는 세션의 제목 앞 표시 |
| `SESSION_URL_TEMPLATE` | `claude://claude.ai/cowork/{uuid}` | 프로젝트 Cowork 세션(`cse_…`)을 Enter로 열 URL |
| `COWORK_URL_TEMPLATE` | `claude://claude.ai/task/{uuid}` | 로컬 Cowork 세션(`local_…`)을 Enter로 열 URL |

## 동작 원리

```mermaid
flowchart LR
  A[Alfred: ff · ㄹㄹ 검색어] --> B[run.sh]
  B --> C[conversations.py]
  C -->|Keychain sessionKey| D[claude.ai 비공개 API<br/>organizations / chat_conversations]
  D --> C
  C -->|"CCR 헤더 + sessionKey"| S["세션 API<br/>/v1/code/sessions?chat_project_id=…"]
  S --> C
  C -->|로컬 파일| G[local-agent-mode-sessions<br/>Cowork 세션 메타데이터]
  C -->|Alfred JSON| A
  A -->|Enter| H[dispatch.sh]
  H -->|URL| E["claude://claude.ai/chat/&lt;uuid&gt;<br/>claude://claude.ai/cowork/&lt;cse_id&gt;<br/>claude://claude.ai/task/&lt;local_id&gt;<br/>Claude 데스크톱 앱"]
  H -->|register| R[register.sh<br/>입력 창 → Keychain]
  A -->|⌘Enter| F[브라우저 claude.ai/chat/&lt;uuid&gt;]
```

- 조직(organization)별 최근 대화를 가져와 최신순으로 합친다.
- ChatGPT는 세션 토큰으로 `/api/auth/session`에서 액세스 토큰을 받아 `/backend-api/conversations?order=updated`를 조회한다. 액세스 토큰은 디스크에 저장하지 않는다. Claude 쪽 조회와 동시에 실행한다. 대화 기능이 없는 조직은 건너뛴다.
- 프로젝트에서 만든 Cowork 세션은 세션 API에서 프로젝트별로 조회한다.
  - 프로젝트 목록(`/api/organizations/{org}/projects`)의 UUID를 `claude_proj_01` + Base58(UUID, 22자) 형식으로 바꿔 `chat_project_id`로 넘긴다.
  - 요청에 데스크톱 앱과 같은 헤더(`anthropic-beta: ccr-byoc-2025-07-29`, `anthropic-client-feature: ccr`, `x-organization-uuid`)를 붙인다.
  - 보관·실패 상태 세션은 제외한다.
- Claude Code 프로젝트 스레드는 참여 중인 채널(`/v1/code/channels?scope=joined`, `META_TTL` 동안 캐시)마다 `/v1/code/channels/{id}/threads`를 조회한다. 보관된 스레드는 제외하고, `claude://claude.ai/code/project/<chan_id>?thread=<cmsg_id>`로 연다.
- 일부 Cowork 작업은 claude.ai 대화로 저장되며 `workspace_session_id`(`cse_…`)로 세션과 연결된다. 이 필드가 있는 대화에 `🛠 Cowork`를 붙이고, 대화 링크로 연다.
- 데스크톱 앱의 `~/Library/Application Support/Claude/local-agent-mode-sessions/*/*/local_*.json`에서 이전 방식의 로컬 Cowork 세션을 읽어 대화와 함께 정렬한다.
- 임시 대화와 보관된 대화·세션은 제외한다.
- 검색은 스크립트가 수행하고, Alfred의 사용 빈도 기반 재정렬은 끈다(`skipknowledge`). 번호 순서가 항상 최신순으로 유지된다.
- 캐시
  - 대화·세션 목록은 `CACHE_TTL`초(기본 15), 조직·프로젝트 목록은 `META_TTL`초(기본 3600) 동안 재사용한다. 글자를 입력할 때마다 API를 호출하지 않는다.
  - 목록 캐시가 만료되면 이전 목록을 즉시 보여주고 백그라운드에서 갱신한다. 갱신이 끝나면 Alfred가 목록을 다시 그린다(`rerun`).
  - 일부 요청이 실패해도 받아온 결과는 반영하고, 실패한 부분은 이전 캐시의 항목으로 채운다. 갱신 전체가 실패하면 30초 뒤 다시 시도한다.
  - 갱신 중 발생한 오류는 캐시 폴더(`~/Library/Caches/com.runningwithcrayons.Alfred/Workflow Data/com.jonghoon.alfred-ai-launcher/`)의 `refresh.log`에 남는다.
  - Alfred에서 연 Cowork 세션은 캐시에서 바로 읽음 처리해 `🆕`를 지운다.
- 대화 목록(조직별)과 세션 목록(프로젝트별) 요청은 한꺼번에 병렬로 보낸다. 대화 기능이 없는 조직(Console)은 요청하지 않는다.
- 서버가 sessionKey를 새 값으로 내려주면 Keychain을 갱신한다.

## 제약

- claude.ai의 비공개 API에 의존하므로 응답 형식이 바뀌면 동작하지 않을 수 있다.
- claude.ai는 Cloudflare로 보호되어 일반 HTTP 클라이언트 요청을 차단한다. Chrome TLS 지문을 재현하는 `curl_cffi`로 요청한다.
- Cloudflare가 간헐적으로 요청을 막으면(HTML 403·429·503) Safari 지문으로 한 번 더 시도하고, 그래도 막히면 이전 목록을 유지한다. 401 또는 JSON 권한 오류만 인증 실패로 판단하며, 이때도 이전 목록은 유지한 채 안내를 띄운다.
- sessionKey는 마지막 갱신 시점부터 약 30일 뒤 만료되고, 로그아웃하면 즉시 무효가 된다. 데스크톱 앱은 사용 중 자동으로 갱신한다.
- 앱 쿠키 복호화는 Chromium 방식(Keychain "Claude Safe Storage" → PBKDF2-SHA1 → AES-128-CBC)을 따른다. 앱의 쿠키 저장 방식이 바뀌면 읽지 못할 수 있고, 그때는 직접 등록값을 쓴다.
- workflow는 앱의 로그인 세션을 함께 쓰며, 앱의 쿠키를 변경하지 않는다.
- `security add-generic-password -w`의 대화형 프롬프트는 입력을 128자에서 자르므로 sessionKey 저장에 쓰지 않는다. `set-session-key.sh`는 `read`로, Alfred 등록 창은 AppleScript 입력 창으로 값을 받는다.
- 프로젝트에 속하지 않고 대화와도 연결되지 않은 Cowork 세션은 표시하지 않는다.
- 캐시가 전혀 없는 첫 조회는 1~2초 걸린다.
- 로컬 Cowork 세션을 딥링크로 열면 데스크톱 앱에 "다시 로그인" 경고가 표시될 수 있다. 세션은 정상적으로 열린다.
- ChatGPT 대화 목록은 chatgpt.com의 비공개 API(`/api/auth/session` → `/backend-api/conversations`)에 의존한다. Cloudflare 차단은 일시적 실패로 보고 이전 목록을 유지한다.
- ChatGPT 대화는 `open -a ChatGPT https://chatgpt.com/c/<id>`로 ChatGPT 앱(26.1215 이상)에서 연다. 앱이 없으면 기본 브라우저로 연다.

## 릴리스

1. `workflow/info.plist`의 `version`을 올리고 커밋한다.
2. 같은 버전으로 태그를 만들어 푸시한다.

   ```bash
   git tag -a v0.1.0 -m "v0.1.0"
   git push origin main:master v0.1.0
   ```

3. GitHub Actions가 빌드 후 Release를 만들고 `alfred-ai-launcher-v0.1.0.alfredworkflow`를 첨부한다. 태그와 `info.plist` 버전이 다르면 실패한다.

## 구조

```
workflow/            Alfred workflow 본체 (패키징 대상)
  info.plist         Script Filter(ff, ㄹㄹ, gg, ㅎㅎ) → Run Script(dispatch.sh)
  run.sh             venv 확인 후 conversations.py 실행
  conversations.py   API 호출, Cowork 세션 읽기, 검색, 캐시, Alfred JSON 출력
  dispatch.sh        선택 항목 처리: URL 열기, ChatGPT 대화 열기, 세션 값 등록
  register.sh        세션 값 입력 창(Claude / ChatGPT) → Keychain 저장 → 목록 다시 열기
scripts/
  install.sh         venv + curl_cffi 설치
  set-session-key.sh 터미널에서 sessionKey를 Keychain에 저장
  build.sh           .alfredworkflow 패키징 (아이콘은 Claude.app·ChatGPT.app에서 추출)
  probe.py           API 접근 진단
requirements.txt     curl_cffi
.github/workflows/
  build.yml          푸시·PR마다 문법 검사와 패키지 빌드(.alfredworkflow 아티팩트), v* 태그 푸시 시 GitHub Release 생성
```
