# 에이전트 평가

`tests/korean/`의 테스트는 스크립트를 봅니다. 이 폴더는 에이전트를 봅니다. 고칠 곳은 고치고 둘 곳은 두는지 사례로 잽니다. 지침이나 에이전트 본문을 바꾼 PR은 이 평가로 전후를 비교합니다.

## 돌리기

```bash
python -I tests/eval/run.py                  # 모든 사례
python -I tests/eval/run.py --cases 02 08    # 폴더 이름에 02나 08이 든 사례만
python -I tests/eval/run.py --judge          # 모델이 매긴 자연스러움 점수도 함께
python -I tests/eval/run.py --save-baseline  # 이번 결과를 baseline.json으로 기록
```

- 사례마다 `claude -p` 세션을 하나씩 엽니다. API 비용이 들어서 CI에서는 돌리지 않습니다.
- 에이전트는 이 작업 사본에서 불러옵니다(`--plugin-dir`). 설치한 플러그인 버전과 상관없습니다.
- `HUMANIZER_KO_HOME`을 빈 폴더로 바꿔서 돌립니다. 개인 규칙과 제보 안내는 결과에 섞이지 않습니다.
- 결과는 `tests/eval/runs/<시각>/`에 남습니다(git이 무시함). 사례마다 에이전트의 마지막 답(`output.txt`), 뽑아낸 교정본(`corrected.txt`), 채점 결과(`result.json`)가 있습니다.
- `baseline.json`이 있으면 사례별 통과 여부와 입력 토큰을 그 기록과 견줘 보여 줍니다.
- 에이전트 본문, 스크립트 출력, 지침을 바꾼 PR은 평가를 돌려 전후 결과를 PR 설명에 적고, `--save-baseline`으로 `baseline.json`도 함께 바꿉니다. 다음 PR은 그 기록과 견줍니다.

## 채점

코드로만 채점합니다(`grade.py`). 셋 다 맞아야 통과입니다.

- `ko_lint.py`의 pair 검사에 오류가 없음
- `fix`에 적은 구절이 교정본에서 사라짐
- `keep`에 적은 구절이 교정본에 글자 그대로 남음

pair 검사의 경고(`meaning-marker`, `over-edit` 등)는 기록만 하고 통과 여부에는 넣지 않습니다. `--judge`로 받은 자연스러움 점수도 따로 둡니다.

## 사례 더하기

`cases/<번호>_<이름>/`에 두 파일을 둡니다.

- `input.txt`: 에이전트에게 줄 글
- `case.json`:

```json
{
  "doctype": "defect",
  "fix": [],
  "keep": ["해당 LBA에서만 읽기 오류가 발생함."],
  "stage": "capability",
  "note": "'해당'이 특정 대상을 가리킨다. 불량 보고에서는 둔다"
}
```

- `fix`와 `keep`의 구절은 `input.txt`에 있어야 합니다. `keep` 구절 안에 `fix` 구절이 들어가면 안 됩니다. `python -m pytest tests/korean/test_eval.py`가 확인합니다.
- 따옴표 안의 글을 `keep`에 넣을 때는 따옴표를 빼고 안의 글자만 적습니다. `quote-span` 검사는 따옴표 모양만 바뀐 것을 허용하므로 채점도 그래야 합니다. 이것도 위 테스트가 확인합니다.
- `stage`는 처음에 `capability`로 둡니다. 에이전트가 아직 못 하는 일입니다. 평가에서 통과하면 `regression`으로 옮깁니다. `regression` 사례가 실패하면 그 PR이 무언가를 망가뜨린 것입니다.
- 고칠 글과 그대로 둘 글을 섞습니다. 과교정이 가장 흔한 실패입니다.
- 채택한 slop 제보는 처방 PR에 사례도 한 건 더합니다(`guidelines/README.md`의 "바꾸는 방법").
