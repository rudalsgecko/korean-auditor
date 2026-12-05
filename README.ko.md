# korean-auditor: 한국어 점검 교정 에이전트

코딩 에이전트가 쓴 한국어 글(PR 설명, 커밋 메시지, 설계 문서, 리뷰와 불량 보고)에서 번역투, 한자어투, LLM 말버릇을 찾아 고치는 Claude Code 서브에이전트입니다. [blader/humanizer](https://github.com/blader/humanizer)(MIT)에서 출발했고, 지금은 원래 있던 Humanizer 파일을 모두 걷어내고 `korean/`과 `agents/korean-auditor.md`만 남겼습니다.

무엇을 고칠지는 에이전트가 혼자 정하지 않습니다. 팀이 투표로 키우는 지침 트리를 부를 때마다 받아서 따릅니다. 트리는 문서 유형을 먼저 묻고, 단락이 하는 일을 묻고, 마지막에 증상을 봅니다. 그래서 같은 말버릇이라도 PR 설명에서는 고치고 불량 보고의 재현 조건에서는 그대로 둘 수 있습니다.

## 설치

Python 3.8 이상과 git이 있으면 됩니다. 스크립트는 표준 라이브러리만 씁니다.

```bash
git clone https://github.com/rudalsgecko/korean-auditor
cd korean-auditor
python korean/install.py --guidelines <지침 저장소 주소>
```

지침 저장소는 평소 쓰는 git 인증으로 받습니다. 주소를 주지 않으면 함께 들어 있는 시드 지침으로 동작합니다. 설치가 끝나면 Claude Code를 다시 시작하세요.

| 옵션 | 하는 일 |
| :--- | :--- |
| `--server http://<호스트>:8765 --token <토큰>` | 투표와 수집에 참여. 토큰은 개인 링크의 마지막 부분 |
| `--harvest off` | 자정 수집을 끔 (예약 작업도 지움) |
| `--harvest-dry-run on` | 수집 작업이 보내지 않고 무엇을 보낼지만 기록 |
| `--model opus` | 에이전트가 쓸 모델. 기본값 `inherit`는 부른 세션의 모델 |
| `--personal-rules <파일>` | 내 교정 규칙 파일. 팀 지침보다 우선 |
| `--codex` | Codex용 에이전트(`~/.codex/agents/korean-auditor.toml`)도 만듦 |
| `--claude-md` | 전역 CLAUDE.md에 "한국어 글을 쓴 뒤 korean-auditor에게 맡긴다" 한 줄 추가 |
| `--uninstall` | 모두 지움. `--keep-data`를 붙이면 설정과 기록은 남김 |

설치기가 건드리는 곳은 네 군데입니다.

- `~/.humanizer-ko/`: 스크립트 사본, `config.json`, 지침 캐시, 수집 위치 기록, 로그
- `~/.claude/agents/korean-auditor.md`: 스크립트 경로를 이 PC에 맞게 채운 에이전트 파일
- `~/.claude/settings.json`: 에이전트가 스크립트 세 개를 실행하도록 허용하는 규칙 3개. 고치기 전에 백업을 남깁니다
- 예약 작업 `HumanizerKo-Harvest`: 수집을 켰을 때만

## 쓰는 법

- Claude가 다른 사람이 읽을 한국어 글을 쓰고 나면 스스로 부릅니다.
- 직접 부르려면 "이 PR 설명 점검해줘", "교정해줘"라고 하거나 `@korean-auditor`로 지목합니다.

긴 글이면 점검 결과를 먼저, 교정본 전문을 마지막에 줍니다. 한두 문장이면 교정본만 줍니다.

```
점검 결과 (지침: 원격 14af918, 문서 유형: pr)
1. 3행 pr/change/purpose-frame: "문제를 해결하기 위한 것입니다" -> "기존에는 빌드가 실패해도 테스트를 실행했습니다"
2. 4행 through: "도입을 통해" -> "도입해"
3. 8행 light-verb: "검증을 진행했습니다" -> "검증했습니다"

교정본
...
```

`pr/change/purpose-frame`은 그 줄에 적용한 처방의 위치입니다. PR 설명(`pr`)의 변경 내용 단락(`change`)에서 목적 설명 틀(`purpose-frame`)을 어떻게 할지 적은 처방이라는 뜻입니다.

긴 문서나 HTML 페이지는 파일로 다룹니다. 페이지에서 글만 뽑고, 에이전트가 교정본을 파일로 쓰게 한 다음, 둘을 나란히 놓은 비교 보고서를 만듭니다.

```bash
python ~/.humanizer-ko/scripts/html_text.py page.html > before.md
python ~/.humanizer-ko/scripts/html_text.py page.html --json > blocks.json
# korean-auditor에게: "before.md를 점검하고 교정본을 after.md에 써 줘. [B001] 식별자는 그대로 두고 줄을 합치거나 나누지 마."
python ~/.humanizer-ko/scripts/audit_report.py before.md after.md --blocks blocks.json -o report.html
python ~/.humanizer-ko/scripts/html_apply.py page.html after.md -o page.new.html      # 교정안을 페이지에 반영
```

점검한 뒤에 페이지가 바뀌었으면 `rebase_lines.py before.md after.md now.md -o after_now.md --todo todo.md`로 교정을 옮기고, `todo.md`에 나온 줄만 다시 점검합니다. 에이전트에게 글을 넘길 때는 옮겨 적지 말고 파일 경로를 주세요. `html_apply.py`는 다시 뽑은 글이 교정본과 다르면 쓰지 않습니다.

보고서는 고친 문장(지운 말과 넣은 말 표시), 같은 금지어만 고친 줄, 점검기에 걸렸지만 그대로 둔 곳, 원문과 교정본의 기계 비교를 차례로 보여 줍니다.

## 에이전트가 하는 일

1. `kdb.py show --doctype pr --heading "변경 사항"`으로 지침을 받습니다. `git fetch`를 15초 안에 못 끝내면 캐시를 쓰고, 캐시도 없으면 시드를 씁니다. 10분 안에 받은 적이 있으면 다시 받지 않습니다. 제한 시간은 `config.json`의 `fetch_timeout`으로 바꿉니다.
2. `ko_lint.py`로 원문을 점검합니다. 금지어는 오류, 증상은 그 가지의 처방(고침, 그대로)과 함께 나옵니다.
3. 교정한 뒤 `ko_lint.py --pair`로 원문과 견줍니다.

`--pair`가 잡는 것:

| 검사 | 내용 |
| :--- | :--- |
| `fact-mismatch` | 숫자, 영어 낱말, 식별자가 달라짐 |
| `code-span`, `code-block` | 백틱 안의 글자나 코드 블록이 달라짐 |
| `commit-prefix`, `commit-trailer` | 커밋 메시지의 `type(scope):`나 `Fixes #12` 같은 줄이 달라짐 |
| `meaning-marker` | 부정(않, 못), 당위, 가능, 추정과 확인, 예정과 완료가 줄 단위로 달라짐 |
| `injected` | 교정이 원문에 없던 말버릇을 새로 넣음 |
| `over-edit` | 글의 30% 이상을 바꿈 |
| `layout`, `register-changed` | 제목이나 글머리표 수, 문체가 달라짐 |

## 지침 트리

지침은 별도 저장소에 있습니다. 에이전트는 그 저장소의 `dist` 브랜치에 있는 `guidelines.json` 하나만 읽습니다.

- 금지어: 어느 문서에서나 쓰지 않는 말. 가지의 처방이 덮지 못합니다. 가운뎃점(·)이 여기 있어서 예외 없이 고칩니다. `~를 통해`와 제고, 도모는 금지어였다가 투표할 수 있는 증상(`through`, `stiff-word`)으로 내렸습니다.
- 지킬 것: 사실, 부정, 확실성, 상태, 보호 토큰, 문체, 배치. 잠금이라 어떤 처방도 덮지 못합니다.
- 처방: 증상마다 `고침` 또는 `그대로`. 아래 가지는 위 처방을 물려받고 같은 증상만 덮어씁니다.
- 개인 규칙: `--personal-rules`로 준 파일. 가장 우선합니다.

가지는 기계적으로 정합니다. 문서 유형은 부르는 쪽이 알려 주고, 단락 역할은 가장 가까운 제목을 트리의 키워드 표에 대조합니다. 맞는 것이 없으면 그 위 단계의 처방을 씁니다. 서버도 같은 코드(`kdb.py`)로 문제에 가지를 붙이므로, 투표한 가지와 에이전트가 고르는 가지가 어긋나지 않습니다.

## 수집과 동의

서버 주소와 토큰을 주고 설치하면 자정 무렵 수집 작업이 돕니다. **개인 페이지에서 동의하기 전에는 서버가 문장을 받지 않습니다.**

- 가져가는 것: Claude Code가 쓴 한국어. 답변, `.md` 문서, PR 설명, 커밋 메시지에서 1~4문장씩, 하루 30개까지. 제목과 앞 문장 하나를 문맥으로 붙입니다.
- 가져가지 않는 것: 내가 입력한 글, 코드와 표, 모델의 생각 기록, 서브에이전트 기록, `claude -p` 실행 기록, korean-auditor로 연 세션.
- 지우는 것: API 키, 토큰, 비밀번호가 보이는 발췌는 통째로 버립니다. 메일 주소, IP, 사용자 경로, URL, 내 계정 이름은 자리표시자로 바꿉니다.
- 제외: `~/.humanizer-ko/config.json`의 `harvest.exclude_cwd`에 폴더를 적으면 그 폴더에서 한 작업은 가져가지 않습니다. `C:/clients/*`처럼 `*`를 쓸 수 있습니다.
- 확인과 삭제: 보낸 문장은 `~/.humanizer-ko/sent/<날짜>.jsonl`과 개인 페이지에 있고, 개인 페이지에서 지울 수 있습니다.
- 미리 보기: `python ~/.humanizer-ko/scripts/harvest.py --dry-run --show 10`은 보내지 않고 건수와 예시만 보여 줍니다.

## 파일

| 경로 | 내용 |
| :--- | :--- |
| `agents/korean-auditor.md` | 서브에이전트. 스크립트 경로는 `${CLAUDE_PLUGIN_ROOT}`로 적혀 있고 설치기가 절대 경로로 바꿉니다 |
| `korean/scripts/kdb.py` | 지침 받기, 가지 판별, 처방 합치기 (`show`, `resolve`, `status`, `fetch`, `submit-feedback`) |
| `korean/scripts/ko_lint.py` | 점검기. 금지어와 증상 정규식은 지침에서 읽습니다 |
| `korean/scripts/html_text.py` | HTML 페이지에서 글만 뽑아 한 문단을 한 줄로 만듦. 점검기와 에이전트가 페이지를 문서처럼 점검할 때 씀 |
| `korean/scripts/audit_report.py` | 원문과 교정본을 나란히 보여 주는 HTML 비교 보고서를 만듦 |
| `korean/scripts/html_apply.py` | 교정한 줄을 HTML 페이지에 되돌려 넣음. 글자만 바꾸고 태그는 그대로 두며, 다시 뽑아 교정본과 같은지 검증함 |
| `korean/scripts/rebase_lines.py` | 점검한 뒤에 문서가 바뀌었을 때 교정을 지금 문서로 옮김. 새로 쓰인 줄은 다시 점검할 목록으로 냄 |
| `korean/scripts/harvest.py` | 자정 수집 |
| `korean/seed-guidelines.json` | 저장소에 닿기 전 기본 지침. 예문은 모두 지어낸 것입니다 |
| `korean/install.py` | 설치, 갱신, 제거 |
| `tests/korean/` | `python -m pytest tests/korean` |
| `server/` | 지침 투표 서버(수집, 문제 생성, 투표, 증류, 지침 저장소 PR). 같은 저장소의 `korean/scripts`를 그대로 불러 가지를 판별합니다. 자세한 내용은 [server/README.md](server/README.md) |

## 출처

- Keep과 Fix의 규칙 일부는 [choconyam/humanizer-ko](https://github.com/choconyam/humanizer-ko)(MIT, Copyright (c) 2025 Siqi Chen)에서 가져왔습니다.
- 교정 전후 검사 가운데 코드 스팬, 커밋 접두어와 트레일러, 문체, 과교정, 새로 생긴 증상 검사와 golden 테스트 구조는 [epoko77-ai/im-not-ai](https://github.com/epoko77-ai/im-not-ai)(MIT, Copyright (c) 2026 epoko77-ai)를 따랐습니다.
- 증상 후보 `comma`(연결 어미와 접속 부사 뒤 쉼표)는 Park 외, "KatFishNet: Detecting LLM-Generated Korean Text through Linguistic Feature Analysis"(ACL 2025, arXiv:2503.00032)와 im-not-ai의 C-11에 근거합니다. 에세이와 논문 초록에서 잰 결과라 짧은 기술 문서에도 맞는지는 투표로 확인합니다. 그래서 처방 없이 탐지만 넣었습니다.
