# korean-auditor: 한국어 점검 교정 에이전트

코딩 에이전트가 쓴 한국어 글(PR 설명, 커밋 메시지, 설계 문서, 리뷰와 불량 보고)에서 번역투, 한자어투, LLM 말버릇을 찾아 고치는 Claude Code 플러그인입니다. [blader/humanizer](https://github.com/blader/humanizer)(MIT)의 포크로 시작했고, 지금은 원래 파일을 모두 걷어냈습니다.

무엇을 고칠지는 에이전트가 혼자 정하지 않고, 이 저장소의 `guidelines/`에 있는 팀 지침 트리를 따릅니다. 트리는 문서 유형을 먼저 묻고, 단락이 하는 일을 묻고, 마지막에 증상을 봅니다. 그래서 같은 말버릇이라도 PR 설명에서는 고치고 불량 보고의 재현 조건에서는 그대로 둘 수 있습니다.

에이전트, 스크립트, 지침이 플러그인 하나에 같이 들어 있습니다. 지침이 바뀌어 Merge되면 그 커밋이 새 플러그인 버전이 되고, 자동 업데이트로 모두에게 퍼집니다. 서버는 없습니다.

```
에이전트(자동) / /korean-auditor:audit(직접) ──> 어색한 한국어 교정
   │  가끔 "제보 후보" 안내
   ▼
/korean-auditor:report(직접) ──> 초안 확인 ──> GitHub 이슈 ──> 팀 리뷰(반응, 댓글)
   ▲                                                                  │
   └──── 플러그인 자동 업데이트 <── main Merge <── guidelines/ 수정 PR ─┘
```

## 설치

Python 3.8 이상이 필요합니다. 스크립트는 표준 라이브러리만 씁니다. 제보까지 하려면 GitHub CLI(`gh`)도 필요합니다.

Claude Code에서:

```
/plugin marketplace add rudalsgecko/korean-auditor
/plugin install korean-auditor@korean-auditor
```

**자동 업데이트를 켜세요.** 공식 마켓플레이스가 아니라서 기본은 꺼져 있고, 플러그인이 스스로 켤 수는 없습니다. 켜 두면 세션에서 첫 메시지를 보낸 뒤 10분 안에 새 버전을 받고, 다음에 Claude Code를 켤 때부터 적용됩니다. 지침이 바뀌어 Merge된 내용이 모두에게 퍼지려면 이 설정이 켜져 있어야 합니다.

켜는 방법은 넷입니다.

| 방법 | 누구에게 | 하는 일 |
| :--- | :--- | :--- |
| `/plugin` → Marketplaces → korean-auditor → 자동 업데이트 | 나 | 직접 켭니다 |
| 개인 설정 `~/.claude/settings.json` | 나 | 아래 내용을 넣으면 설치와 자동 업데이트가 한 번에 됩니다 |
| 팀 저장소의 `.claude/settings.json` | 그 저장소를 여는 팀원 | 아래 내용을 커밋해 두면, 팀원이 그 폴더를 신뢰할 때 마켓플레이스가 등록됩니다. 플러그인은 설치되지 않으니 팀원마다 `claude plugin install korean-auditor@korean-auditor --scope project`를 한 번 실행합니다 |
| 관리 설정(managed settings) | 조직 전체 | 관리자가 배포합니다. 이렇게 넣은 값은 사용자가 끌 수 없습니다 |

세 설정 파일에 넣는 내용은 같습니다.

```json
{
  "extraKnownMarketplaces": {
    "korean-auditor": {
      "source": { "source": "github", "repo": "rudalsgecko/korean-auditor" },
      "autoUpdate": true
    }
  },
  "enabledPlugins": { "korean-auditor@korean-auditor": true }
}
```

`autoUpdate`가 적용된다고 Claude Code 문서에 나와 있는 곳은 관리 설정입니다. 개인 설정에서는 `/plugin`에서 켠 결과가 같은 자리(`extraKnownMarketplaces.korean-auditor.autoUpdate`)에 저장되는 것을 확인했습니다. 팀 저장소 설정에 넣은 값이 적용되는지는 아직 확인하지 못했으니, 팀원 PC에서 `/plugin` 화면으로 한 번 확인해 주세요.

**비공개 저장소라면** 백그라운드 업데이트가 평소 git 인증을 씁니다. `gh auth login` 뒤에 `gh auth setup-git`을 한 번 해 두세요. `GITHUB_TOKEN` 환경 변수만으로는 인증되지 않습니다.

**권한 확인.** 에이전트는 `python -I "<플러그인 폴더>/korean/scripts/kdb.py" ...` 형태로 스크립트를 부릅니다. 플러그인 폴더는 업데이트마다 바뀌지만(`~/.claude/plugins/cache/korean-auditor/korean-auditor/<커밋>/`), 에이전트와 스킬 본문의 `${CLAUDE_PLUGIN_ROOT}`를 Claude Code가 불러올 때마다 현재 경로로 채우므로 명령이 깨지지 않습니다. 훅이나 별도 설치는 쓰지 않습니다.

- `/korean-auditor:audit`, `/korean-auditor:report`는 스킬의 `allowed-tools`로 자기 스크립트를 미리 허용합니다. 제보 스킬은 초안 만들기(`--dry-run`)만 허용하고, 실제 등록은 확인을 한 번 더 받습니다.
- Claude가 스스로 부른 에이전트가 스크립트를 실행할 때는 확인 창이 뜰 수 있습니다. "항상 허용"을 고르면 그 버전 동안은 다시 묻지 않습니다.

### 설정 (선택)

`~/.humanizer-ko/config.json`에 둡니다. 없어도 됩니다.

| 키 | 뜻 |
| :--- | :--- |
| `personal_rules` | 내 교정 규칙 파일(`learned-rules.md`) 경로. 팀 지침보다 우선합니다 |
| `ask_every_hours` | 에이전트가 "제보할까요?"를 묻는 간격. 기본 24, 0이면 매번, -1이면 묻지 않음 |
| `guidelines_dir` | 플러그인에 든 트리 대신 쓸 트리. 지침을 고치면서 시험할 때 씁니다 |
| `issue_repo` | 제보를 받을 저장소. 기본 `rudalsgecko/korean-auditor` |

## 쓰는 법

| 구성 | 누가 부르나 | 하는 일 |
| :--- | :--- | :--- |
| 에이전트 `korean-auditor` | Claude Code가 상황에 맞게 | 다른 사람이 읽을 한국어 글을 쓰고 나면 스스로 불러 교정합니다. "교정해줘", "점검해줘"라고 하거나 입력창에서 `@`를 치고 골라 지목해도 됩니다(`@agent-korean-auditor:korean-auditor`) |
| 스킬 `/korean-auditor:audit [파일 또는 글] [문서 유형]` | 사람이 직접 | 지정한 글을 에이전트에게 넘겨 교정합니다. 아무것도 주지 않으면 방금 쓴 한국어 글을 교정합니다 |
| 스킬 `/korean-auditor:report [무엇을]` | 사람이 직접 | 어색한 표현을 GitHub 이슈로 제보합니다. 초안을 보여 주고 확인을 받은 뒤에만 등록합니다 |

두 스킬은 Claude가 스스로 부르지 않도록 막아 두었습니다(`disable-model-invocation`).

긴 글이면 점검 결과를 먼저, 교정본 전문을 마지막에 줍니다. 한두 문장이면 교정본만 줍니다.

```
점검 결과 (지침: 플러그인 f58e988, 문서 유형: pr)
1. 3행 purpose-frame: "문제를 해결하기 위한 것입니다" -> "기존에는 빌드가 실패해도 테스트를 실행했습니다"
2. 4행 through: "도입을 통해" -> "도입해"
3. 8행 light-verb: "검증을 진행했습니다" -> "검증했습니다"

교정본
...
```

- `f58e988`은 지침 버전입니다. 트리 내용의 해시라서 같은 지침이면 어느 PC에서나 같습니다.
- `purpose-frame`은 그 줄에 적용한 처방의 ID입니다. 앞에 붙는 경로가 그 처방이 정해진 가지입니다.
  - `purpose-frame`: 뿌리의 처방. 모든 문서에 적용합니다.
  - `defect/filler-noun`: 불량 보고(`defect`)에서만 다른 처방. 불량 보고의 '해당'은 특정 대상을 가리키는 일이 많아 그대로 둡니다.
  - `pr/change/...`: PR 설명의 변경 내용 단락에서만 다른 처방. 아직은 없고, 제보가 채택되면 생깁니다.

긴 문서나 HTML 페이지는 파일로 다룹니다. 아래 명령은 이 저장소를 받은 폴더에서 실행합니다.

```bash
python korean/scripts/html_text.py page.html > before.md
python korean/scripts/html_text.py page.html --json > blocks.json
# korean-auditor에게: "before.md를 점검하고 교정본을 after.md에 써 줘. [B001] 식별자는 그대로 두고 줄을 합치거나 나누지 마."
python korean/scripts/audit_report.py before.md after.md --blocks blocks.json -o report.html
python korean/scripts/html_apply.py page.html after.md -o page.new.html      # 교정안을 페이지에 반영
```

점검한 뒤에 페이지가 바뀌었으면 `python korean/scripts/rebase_lines.py before.md after.md now.md -o after_now.md --todo todo.md`로 교정을 옮기고, `todo.md`에 나온 줄만 다시 점검합니다. 에이전트에게 글을 넘길 때는 옮겨 적지 말고 파일 경로를 주세요. `html_apply.py`는 다시 뽑은 글이 교정본과 다르면 쓰지 않습니다.

보고서는 다음을 차례로 보여 줍니다.
- 고친 문장(지운 말과 넣은 말 표시)
- 같은 금지어만 고친 줄
- 점검기에 걸렸지만 그대로 둔 곳
- 원문과 교정본의 기계 비교

## 제보와 지침이 자라는 방식

1. **제보 후보.** 교정하다가 팀이 볼 만한 사례가 나오면 에이전트가 답변 끝에 한 줄을 덧붙입니다: `제보 후보: 4행 '도입을 통해' ... 팀 지침에 제보하려면 /korean-auditor:report 를 입력하세요.` 그런 사례는 다음 셋입니다.
   - 처방이 없는 증상을 판단해야 했을 때
   - 처방이 이 문맥에서 틀린 결과를 냈을 때
   - 사용자가 교정에 의견을 줬을 때

   이 줄은 하루 한 번까지만 나옵니다.
2. **확인 후 발행.** `/korean-auditor:report`를 입력하면 `report` 스킬이 이슈 초안을 만들어 보여 주고 "이 내용으로 이슈를 올릴까요?"라고 묻습니다. 올리기를 고른 뒤에만 `gh issue create`로 `slop` 라벨을 붙여 올립니다. 아래 정보는 자동으로 가려지고, 비밀값처럼 보이는 내용이 있으면 아예 올리지 않습니다.
   - 메일 주소, URL, IP
   - 사용자 경로, 내 계정 이름
3. **사람이 직접 제보.** GitHub의 New issue에서 "한국어 slop 제보" 양식을 씁니다. 양식의 칸 이름이 스킬이 쓰는 형식과 같아서, 누가 올려도 같은 모양입니다.
4. **리뷰.** 이슈에 👍/👎 반응과 댓글로 의견을 남깁니다. 지침 담당(`.github/CODEOWNERS`)이 반응과 댓글을 보고 채택을 정합니다.
5. **반영.** 채택한 사례는 `guidelines/`의 처방 파일을 고치는 PR이 됩니다. PR은 CODEOWNERS 리뷰를 받고 CI(`tree.py --check`와 테스트)를 통과해야 Merge됩니다. 트리가 컴파일되지 않으면 모든 사람의 점검기가 멈추고 에이전트가 지침 없이 교정하게 되므로 CI가 이를 막습니다.
6. **적용.** Merge 커밋이 새 플러그인 버전이 되어 자동 업데이트로 퍼집니다.

## 에이전트가 하는 일

1. `ko_lint.py --guide --doctype pr`로 원문을 점검하면서 지침도 함께 받습니다. 플러그인에 든 `guidelines/`를 그 자리에서 컴파일하므로 받아 올 것도, 캐시도 없습니다.
   - 금지어는 오류로(`수준: warn`인 것은 경고로) 나오고, 증상은 그 가지의 처방(고침, 그대로)과 함께 나옵니다.
   - 지킬 것은 모두 나옵니다. 처방은 걸린 증상만 예시까지 나오고, 나머지는 한 줄씩 나옵니다.
   - 낱말 빈도 목록은 빈 줄을 빼고 20줄 이상인 글에서만 나옵니다(`--words`로 늘 볼 수 있음).
2. 교정한 뒤 `ko_lint.py --pair`로 원문과 견줍니다.
   - 원문과 교정본의 문장을 짝짓습니다. 문장을 합치거나 나눠도 짝을 찾습니다(세 문장까지).
   - 의미 표지가 달라진 짝은 번호를 단 후보로 보고합니다. 원문 문장, 교정 문장, 달라진 표지를 나란히 적습니다.
     - 표지: 부정(않, 안, 없, 아니, 불가능), 못, 당위(해야, 필요합니다), 가능(수 있다), 추정(것 같다, 예상됩니다), 예정, 아직은 수가 달라지면 후보입니다. 확인과 완료는 생기거나 사라질 때만 후보입니다.
     - 같은 부류 안에서 말만 바꾼 것(가능성이 있다 -> 수 있다, 계획입니다 -> 예정입니다)은 후보가 아닙니다.
   - 스크립트는 글을 고치지 않습니다. 정규식은 낱말의 뜻을 모르기 때문입니다(`잘못`의 `못`, `함수가 있다`의 `수가 있`). 에이전트가 후보마다 뜻이 바뀌었으면 원문 문장으로 되돌리고 다른 교정을 다시 하고, 같으면 이유를 한 줄로 적습니다. 결정은 점검 결과의 `의미 표지` 줄에 남아 사람이 확인할 수 있습니다.
   - 백틱, 따옴표, `>` 인용 줄 안의 글자에는 금지어나 증상을 보고하지 않습니다. 지킬 것이 그대로 두라고 하는 글이라서입니다.

트리 전체를 보려면 `kdb.py show --doctype pr`를 씁니다.

`--pair`가 잡는 것:

| 검사 | 내용 |
| :--- | :--- |
| `fact-mismatch` | 숫자, 영어 낱말, 식별자가 달라짐 |
| `code-span`, `code-block` | 백틱 안의 글자나 코드 블록이 달라짐 |
| `quote-span` | 따옴표(" ' “ ” ‘ ’ 「 」 『 』) 안의 한국어나 `>` 인용 줄이 달라짐. 따옴표 모양만 바뀐 것은 괜찮음 |
| `commit-prefix`, `commit-trailer` | 커밋 메시지의 `type(scope):`나 `Fixes #12` 같은 줄이 달라짐 |
| `meaning-marker` | 부정, 못, 당위, 가능, 추정, 예정, 아직, 확인, 완료가 문장 짝 단위로 달라짐. 후보마다 에이전트가 되돌릴지 정함 |
| `injected` | 교정이 원문에 없던 말버릇을 새로 넣음 |
| `over-edit` | 150자 이상인 글의 30% 이상을 바꿈 |
| `layout`, `register-changed` | 제목이나 글머리표 수, 문체가 달라짐 |

## 지침 트리

`guidelines/`에 있고, 파일 형식은 [guidelines/README.md](guidelines/README.md)에 있습니다.

- 금지어(`words.md`): 어느 문서에서나 쓰지 않는 말. 가지의 처방이 덮지 못합니다. 가운뎃점(·)이 여기 있어서 예외 없이 고칩니다.
- 지킬 것(`nodes/guard-*.md`): 사실, 부정, 확실성, 상태, 보호 토큰, 문체, 배치. 잠금이라 어떤 처방도 덮지 못합니다.
- 처방(`nodes/**/<증상>.md`): 증상마다 `고침` 또는 `그대로`. 아래 가지는 위 처방을 물려받고 같은 증상만 덮어씁니다.
- 개인 규칙: `config.json`의 `personal_rules` 파일. 가장 우선합니다.

가지는 기계적으로 정합니다. 문서 유형은 부르는 쪽이 알려 줍니다. 단락 역할은 가장 가까운 제목부터 위 제목 순서로 트리의 키워드 표에 대조해 처음 맞는 가지로 정합니다. 어느 제목도 맞지 않으면 그 위 단계의 처방을 씁니다.

## 파일

| 경로 | 내용 |
| :--- | :--- |
| `.claude-plugin/` | 플러그인과 마켓플레이스 정의. `version`을 일부러 두지 않아 커밋마다 새 버전이 됩니다 |
| `agents/korean-auditor.md` | 서브에이전트 |
| `skills/audit/` | 직접 부르는 교정 스킬: 지정한 글을 에이전트에게 넘김 |
| `skills/report/` | 직접 부르는 제보 스킬: 초안을 보여 주고 확인을 받은 뒤 GitHub 이슈로 올림 |
| `guidelines/` | 팀 지침 트리 |
| `korean/scripts/tree.py` | 트리 컴파일과 검사 (`--check`, `--json`, `--md`) |
| `korean/scripts/kdb.py` | 가지 판별, 처방 합치기, 제보 (`show`, `resolve`, `status`, `ask`, `issue`) |
| `korean/scripts/ko_lint.py` | 점검기. 금지어와 증상 정규식은 트리에서 읽습니다 |
| `korean/scripts/html_text.py` | HTML 페이지에서 글만 뽑아 한 문단을 한 줄로 만듦 |
| `korean/scripts/audit_report.py` | 원문과 교정본을 나란히 보여 주는 HTML 비교 보고서를 만듦 |
| `korean/scripts/html_apply.py` | 교정한 줄을 HTML 페이지에 되돌려 넣음. 글자만 바꾸고 태그는 그대로 두며, 다시 뽑아 교정본과 같은지 검증함 |
| `korean/scripts/rebase_lines.py` | 점검한 뒤에 문서가 바뀌었을 때 교정을 지금 문서로 옮김. 새로 쓰인 줄은 다시 점검할 목록으로 냄 |
| `.github/` | 제보 이슈 양식, CODEOWNERS, CI |
| `tests/korean/` | `python -m pytest tests/korean` |
| `tests/eval/` | 에이전트 평가 사례와 실행기. API 비용이 들어 손으로 돌립니다 ([tests/eval/README.md](tests/eval/README.md)) |

## 출처

- Keep과 Fix의 규칙 일부와 인용 보존 검사는 [choconyam/humanizer-ko](https://github.com/choconyam/humanizer-ko)(MIT, Copyright (c) 2025 Siqi Chen)에서 가져왔습니다.
- 다음 검사와 golden 테스트 구조는 [epoko77-ai/im-not-ai](https://github.com/epoko77-ai/im-not-ai)(MIT, Copyright (c) 2026 epoko77-ai)를 따랐습니다.
  - 코드 스팬
  - 커밋 접두어와 트레일러
  - 문체
  - 과교정
  - 문장 정렬과 문장 짝의 의미 표지 비교. 세 문장까지 합치거나 나눈 짝, 흔한 어미의 가중치를 낮춘 유사도는 이 저장소에서 더했습니다. im-not-ai는 표지가 바뀐 문장을 스크립트가 되돌리지만, 여기서는 후보로만 보고하고 에이전트가 정합니다.
  - 새로 생긴 증상
- 증상 후보 `comma`(연결 어미와 접속 부사 뒤 쉼표)는 두 곳에 근거합니다.
  - Park 외, "KatFishNet: Detecting LLM-Generated Korean Text through Linguistic Feature Analysis"(ACL 2025, arXiv:2503.00032)
  - im-not-ai의 C-11

  두 곳 모두 에세이와 논문 초록에서 잰 결과라, 짧은 기술 문서에도 맞는지는 제보로 확인합니다. 그래서 처방 없이 탐지만 넣었습니다.
