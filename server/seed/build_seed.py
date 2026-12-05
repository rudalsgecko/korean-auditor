#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the first commit of the guideline repository from the seed rules.

    python seed/build_seed.py OUT_DIR [--approver LOGIN ...]

Sources
  seed/rules.jsonl      63 seed rules taken from check_report.py: 35 banned words, 28 writing tics.
                        Three of the banned words (~를 통해, 제고, 도모) were moved to symptoms so
                        that they can be voted on; 가운뎃점 stays banned by the owner's decision.
  this file             how the 28 tics group into symptoms, the root prescriptions (from the
                        Fix section of korean-editor.md), the guards (its Keep section), and
                        the document type and paragraph role branches

The root gets every prescription. Branch prescriptions that korean-editor.md already knew are
not written here: BRANCH_SEEDS lists them, and `python -m kdbsrv seed-proposals` raises them as
pull requests so they pass the same review as everything that follows.

All example sentences are made up.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

# symptom slug: (이름, 설명, [seed rule ids], 길이 or None)
SYMPTOMS = {
    "contrast-frame": ("대조 틀", "아무도 하지 않은 주장을 세워 놓고 부정하는 '단순히 A가 아니라 B' 틀", ["R-0036"], None),
    "announce": ("예고와 당위 문구", "내용을 말하기 전에 중요하다고 예고하거나 '~하는 것이 중요합니다'로 끝내는 문구",
                 ["R-0037", "R-0038"], None),
    "empty-frame": ("빈 틀", "'이는 ~를 의미합니다', '~다는 점에서 의미가 있다'처럼 내용 없이 감싸는 틀", ["R-0039", "R-0058"], None),
    "recap": ("반복 요약", "앞에서 한 말을 '정리하면', '결론적으로'로 되풀이하는 문장", ["R-0040"], None),
    "empty-modifier": ("빈 수식어", "뜻을 더하지 않는 수식어: 다양한, 효과적으로, 성공적으로, 획기적", ["R-0041"], None),
    "light-verb": ("기능 동사", "실제 동작 대신 쓰는 '진행하다, 수행하다, 이루어지다'", ["R-0042", "R-0052", "R-0053"], None),
    "filler-noun": ("군말", "가리키는 것 없이 붙는 '해당, 부분, ~의 경우, 본 ~'", ["R-0043", "R-0044", "R-0045", "R-0050"], None),
    "padded-predicate": ("늘어진 서술어", "'~이 가능합니다', '~하게 되었습니다'처럼 늘여 쓴 서술어", ["R-0046", "R-0047"], None),
    "padded-status": ("늘어진 상태 표현", "'~하고 있는 상황임', '~ 중에 있다'처럼 늘여 쓴 진행 상태", ["R-0054", "R-0055"], None),
    "punctuation": ("문장부호와 서식", "줄표, 문장마다 붙은 굵은 라벨, 영어식 쌍점 '~다: ~'", ["R-0048", "R-0049", "R-0062"], None),
    "purpose-frame": ("목적 설명 틀", "무엇이 바뀌는지 대신 '~하기 위한 것입니다'로 목적만 말하는 틀", ["R-0051"], None),
    "effect-summary": ("효과 요약", "'안정성 향상, 복원력 강화'처럼 무엇이 달라지는지 없이 효과만 요약한 말", ["R-0063"], None),
    "translationese": ("번역투 구문", "'-시키다', 독자를 가리키는 '당신', 사물 주어 '~를 가능하게 하다', '~함으로써'",
                       ["R-0056", "R-0057", "R-0059", "R-0061"], None),
    "redundancy": ("중복 표현", "같은 뜻을 두 번 쓴 말: 약 30여 명, 매년마다, 가장 최적의", ["R-0060"], None),
    # Demoted from the banned words on 2026-12-05: outside data (im-not-ai) found these as often
    # in human writing, so the team votes on them. Rules used here are left out of words.md.
    "through": ("~를 통해", "수단이나 방법을 '~를 통해', '~를 통한'으로 쓴 말", ["R-0028"], None),
    "stiff-word": ("한자어투 낱말", "'제고', '도모'처럼 공문서에서 온 한자어", ["R-0015", "R-0018"], None),
    "long-sentence": ("긴 문장", "두 사실 이상을 담았거나 '~하며, ~하면서'로 이어져 논리가 가려진 문장 (80자 초과)", [], 80),
    "noun-chain": ("명사 나열", "'신규 캐시 도입을 통한 DB 부하 경감'처럼 누가 무엇을 하는지 가려진 명사 연쇄", [], None),
}

# Candidate symptoms: detection only, no prescription. The votes decide what to do with them.
# comma: LLM Korean puts commas after connective endings and conjunctive adverbs far more often
# than people do (KatFishNet, arXiv:2503.00032, Table 2 and App. G.1; pattern C-11 of
# epoko77-ai/im-not-ai, MIT). Measured on essays and abstracts, not on short technical text.
CANDIDATES = {
    "comma": ("연결 어미와 접속 부사 뒤 쉼표", "'~하고, ~하며,'나 '그리고, 따라서,'처럼 연결 어미나 접속 부사 뒤에 찍은 쉼표 (후보: 처방은 투표로 정함)", [
        (r"(?:하고|되고|이고|하며|되며|이며|지만|면서|는데|아서|어서|해서|하여|[았었였했]고|[았었였했]으며),\s",
         "연결 어미 뒤 쉼표: 쉼표를 지우거나 문장을 나누기"),
        (r"(?:^|[.!?]\s+)(?:그리고|그러나|그런데|그러므로|하지만|따라서|또한),", "접속 부사 뒤 쉼표: 쉼표 지우기"),
    ]),
}

# Root prescriptions: symptom -> (방법, AS-IS, TO-BE)
ROOT_RX = {
    "contrast-frame": ("아무도 그렇게 주장하지 않았으면 앞부분을 지우고 뒤의 주장만 쓴다. 글이 실제로 그 주장을 반박하고 있으면 둔다",
                       "단순한 도구가 아니라 업무 방식을 바꾸는 플랫폼입니다", "업무 방식을 바꾸는 플랫폼입니다"),
    "announce": ("예고하거나 중요하다고만 말하지 말고 내용을 바로 쓴다. 당위는 '~해야 합니다'나 할 일로 쓴다",
                 "주목할 점은 응답 시간이 절반으로 줄었다는 것입니다", "응답 시간이 절반으로 줄었습니다"),
    "empty-frame": ("감싸는 틀을 벗기고 내용만 남긴다", "이는 배포 시간이 절반으로 줄었음을 의미합니다", "배포 시간이 절반으로 줄었습니다"),
    "recap": ("새 내용이 없는 요약 문장과 맺음 인사는 지운다. 새 내용이 있으면 '정리하면' 같은 표지만 지운다",
              "결론적으로 캐시를 도입해 응답 시간을 줄였습니다", "캐시를 도입해 응답 시간을 줄였습니다"),
    "empty-modifier": ("뜻을 더하지 않는 수식어는 지우고, 본문에 수치가 있으면 그 수치로 바꾼다. '다양한'이 실제로 여러 종류를 가리키면 둔다",
                       "복구를 성공적으로 완료했습니다", "복구를 완료했습니다"),
    "light-verb": ("실제 동작을 나타내는 동사로 쓴다 (테스트하다, 검증하다, 실행하다). 누가 무엇을 하는지 드러나게 '~한다'로 쓴다",
                   "입력값에 대한 검증을 수행하도록 변경했습니다", "입력값을 검증하도록 변경했습니다"),
    "filler-noun": ("'해당'은 '이', '그'나 대상 이름으로, '~의 경우'는 '~는'으로, '부분'은 지우거나 대상 이름으로, '본 ~'은 '이 ~'로 쓴다. 특정 대상을 가리키는 '해당'은 둔다",
                    "신규 사용자의 경우 해당 기능을 쓸 수 없습니다", "신규 사용자는 이 기능을 쓸 수 없습니다"),
    "padded-predicate": ("'~이 가능합니다'는 '~할 수 있습니다'로, '~하게 되었습니다'는 '~했습니다'로 쓴다",
                         "서비스를 출시하게 되었습니다", "서비스를 출시했습니다"),
    "padded-status": ("진행 상태는 '~하고 있다'나 '~ 중이다'로 짧게 쓴다", "현재 로그를 분석하고 있는 상황임", "현재 로그를 분석하고 있음"),
    "punctuation": ("줄표와 영어식 쌍점은 쉼표, 마침표, 괄호나 문장으로 푼다. 문장마다 붙은 굵은 라벨은 평문으로 쓴다. 보고서의 구조용 [태그]는 둔다",
                    "원인은 하나다: 캐시 만료 시간이 짧다", "원인은 캐시 만료 시간이 짧은 것 하나다"),
    "purpose-frame": ("목적을 설명하는 틀을 버리고 무엇이 어떻게 되는지를 바로 쓴다",
                      "이 스크립트는 오래된 로그를 지우기 위한 것입니다", "이 스크립트는 오래된 로그를 지웁니다"),
    "effect-summary": ("효과를 요약하는 명사 대신 본문에 있는 사실로 무엇이 달라지는지 쓴다. 본문에 없는 사실은 지어내지 않는다",
                       "재시도 메커니즘을 도입해 일시적 오류에 대한 복원력을 강화함", "일시적 오류가 나면 다시 시도하도록 함"),
    "translationese": ("'-시키다'는 '-하다'로, 사물 주어 '~를 가능하게 하다'는 '~로 ~할 수 있다'로, '~함으로써'는 '~해서'로 쓴다. 독자를 가리키는 '당신'은 지운다",
                       "이 기술은 빠른 처리를 가능하게 한다", "이 기술로 빠르게 처리할 수 있다"),
    "redundancy": ("겹친 말 가운데 하나만 남긴다", "약 30여 명이 매년마다 참여한다", "30여 명이 매년 참여한다"),
    "through": ("'~를 통해'는 '~로', '~해서'로 쓴다", "재시도 로직 도입을 통해 일시적 오류에 대응했습니다",
                "재시도 로직을 도입해 일시적 오류에 대응했습니다"),
    "stiff-word": ("'제고'는 '높이다'로, '도모'는 뜻에 맞는 동사(하다, 늘리다)로 쓴다", "검색 품질 제고를 도모했습니다",
                   "검색 품질을 높이려 했습니다"),
    "long-sentence": ("한 문장에 사실 하나를 담는다. 두 사실을 담은 문장은 나누고 '그래서, 하지만, 다만'으로 잇는다",
                      "배포 스크립트가 설정 파일을 읽을 때 환경 변수가 비어 있어도 기본값을 쓰지 않고 그대로 넘어가면서 이후 단계에서 연결 오류가 나고 이 때문에 전체 배포가 중단되는 문제가 있었습니다",
                      "배포 스크립트는 환경 변수가 비어 있어도 기본값을 쓰지 않고 넘어갔습니다. 그래서 이후 단계에서 연결 오류가 났고 전체 배포가 중단됐습니다"),
    "noun-chain": ("명사를 잇지 말고 누가 무엇을 하는지 보이게 동사로 푼다. 개조식 항목은 명사형 어미(~함, ~음)로 끝내도 된다",
                   "신규 캐시 도입에 따른 DB 부하 경감", "신규 캐시를 도입해 DB 부하를 줄였습니다"),
}

# Guards (locked): id -> (이름, 방법, [예])
GUARDS = {
    "guard-facts": ("사실", "숫자, 단위, 날짜, 이름, 영어 용어는 그대로 둔다", []),
    "guard-condition": ("조건과 한정", "'~하면', '~때만', '~에서만' 같은 조건과 한정을 빼거나 넓히지 않는다", []),
    "guard-negation": ("부정", "부정을 지우거나 바꾸지 않는다. '않'(안 함)과 '못'(할 수 없었음)을 서로 바꾸지 않는다",
                       ["'검증하지 않았다'를 '검증하지 못했다'로 바꾸지 않는다"]),
    "guard-certainty": ("확실성", "추정을 확인으로, 가능을 단정으로 바꾸지 않는다",
                        ["'원인으로 추정함'을 '원인으로 확인함'으로 바꾸지 않는다", "'~할 수 있다'를 '~한다'로 바꾸지 않는다"]),
    "guard-status": ("상태", "예정, 진행 중, 완료를 서로 바꾸지 않는다", ["'검토할 예정'을 '검토했습니다'로 바꾸지 않는다"]),
    "guard-cause": ("인과", "앞뒤 순서를 원인으로 바꾸지 않는다", ["'A 이후 B가 늘었다'를 'A 때문에 B가 늘었다'로 바꾸지 않는다"]),
    "guard-actor": ("약속하거나 요청하는 주체", "누가 약속하고 누가 요청하는지를 바꾸지 않는다",
                    ["'함께 노력해 나가겠습니다'를 '노력해 주시기 바랍니다'로 바꾸지 않는다"]),
    "guard-content": ("내용 보태기와 빼기", "없는 내용을 보태지 않고 정보가 있는 말을 빼지 않는다. 흐린 주장은 글에 있는 사실로만 더 분명하게 쓴다",
                      ["'안정성 향상'이 무엇인지 글에 없으면 구체 내용을 지어내지 않는다"]),
    "guard-tokens": ("보호 토큰", "코드, 경로, 식별자, 명령, 로그, 오류 메시지, 화면 문구, 백틱과 따옴표 안의 글자는 띄어쓰기와 대소문자까지 그대로 둔다", []),
    "guard-register": ("문체", "글쓴이의 문체(~합니다, ~해요, ~다, 개조식 ~함)를 지킨다. 섞여 있으면 가장 많이 쓴 쪽으로 맞춘다. 부르는 쪽이 문체를 정했으면 그것을 따른다", []),
    "guard-layout": ("배치", "문단, 줄바꿈, 글머리표, 번호, 제목, 표, 마크다운은 그대로 둔다. 요약, 제목, 맺음말, 주석을 보태지 않는다. 코드 블록과 인용한 원문은 건드리지 않는다", []),
    "guard-subject": ("생략된 주어", "읽는 사람이 알 수 있어 생략한 주어(저는, 우리 팀은, 이 시스템은)를 되살리지 않는다", []),
    "guard-fine": ("이미 자연스러운 문장", "문제가 있는 곳만 고치고 자연스러운 문장은 글자 그대로 둔다",
                   ["설계 문서의 '캐시는 10초마다 갱신된다'는 누가 갱신하는지가 중요하지 않으므로 피동 그대로 둔다"]),
}

# Document types (root branches): slug, 이름, keywords for refining a '.md' document by file name or title
DOCTYPES = [
    ("pr", "PR 설명", ["pull request", "PR", "풀 리퀘스트"]),
    ("commit", "커밋 메시지", ["commit", "커밋"]),
    ("design", "설계 문서", ["설계", "design", "RFC", "ADR", "아키텍처"]),
    ("review", "리뷰 보고", ["리뷰", "review", "검토 결과"]),
    ("defect", "불량 보고", ["불량", "결함", "장애", "defect", "bug report", "postmortem"]),
    ("test", "시험 결과", ["시험 결과", "테스트 결과", "검증 결과", "test report", "test result"]),
    ("weekly", "주간보고", ["주간", "weekly"]),
    ("exec", "임원 보고", ["임원", "경영진"]),
    ("mail", "메일", ["메일", "email"]),
    ("chat", "메신저", ["메신저", "slack", "슬랙"]),
    ("answer", "에이전트 답변", ["답변", "answer"]),
    ("doc", "그 밖의 문서", ["README", "가이드", "문서"]),
]

# Paragraph roles known from the start: doctype -> [(slug, 이름, heading keywords)]
ROLES = {
    "pr": [("change", "변경 내용", ["변경", "수정 내용", "수정 사항", "바뀐 점", "changes", "what"]),
           ("background", "배경", ["배경", "문제", "원인", "동기", "why", "motivation", "context", "background"]),
           ("test", "시험", ["테스트", "시험", "검증", "확인 방법", "test", "testing", "test plan", "verification"])],
    "defect": [("repro", "재현 조건", ["재현", "조건", "환경", "절차", "repro", "steps"]),
               ("cause", "원인", ["원인", "분석", "cause", "root cause"])],
    "weekly": [("status", "진행 상태", ["진행", "현황", "상태", "금주", "이번 주", "status", "progress"])],
    "test": [("conditions", "시험 조건", ["조건", "환경", "방법", "절차", "setup"])],
}

# Branch prescriptions korean-editor.md already had. Raised as pull requests, not committed here.
BRANCH_SEEDS = [
    {"branch": "pr/change", "symptom": "purpose-frame", "action": "고침",
     "method": "기존 동작을 먼저, 바뀐 동작을 다음에 쓴다",
     "as_is": "본 변경 사항은 빌드 실패가 발생하는 경우에도 후속 테스트 단계가 수행되는 문제를 해결하기 위한 것입니다",
     "to_be": "기존에는 빌드가 실패해도 테스트를 실행했습니다. 이번 변경으로 빌드가 실패하면 테스트를 건너뜁니다"},
    {"branch": "pr", "symptom": "effect-summary", "action": "고침",
     "method": "효과를 요약하는 명사 대신 병합한 뒤 실제로 달라지는 동작을 쓴다",
     "as_is": "재시도 메커니즘 도입을 통해 일시적 오류에 대한 복원력을 강화함",
     "to_be": "일시적 오류가 나면 다시 시도하도록 함"},
    {"branch": "defect/repro", "symptom": "long-sentence", "action": "그대로",
     "method": "재현 조건과 시험 횟수를 적은 문장은 길어도 줄이거나 나누지 않는다. 조건이 빠지면 재현할 수 없다",
     "as_is": "전원을 켠 뒤 30초 안에 4KB 임의 쓰기를 QD32로 10분간 실행하고 곧바로 전원을 차단하는 절차를 동일 조건에서 10회 반복했으나 불량이 재현되지 않았음",
     "to_be": ""},
    {"branch": "weekly/status", "symptom": "padded-status", "action": "고침",
     "method": "주간보고의 진행 상태는 '~ 중임'으로 짧게 쓴다",
     "as_is": "현재 로그를 분석하고 있는 상황임", "to_be": "현재 로그 분석 중임"},
    {"branch": "defect", "symptom": "filler-noun", "action": "그대로",
     "method": "불량 보고의 '해당'은 특정 대상을 가리키는 일이 많으므로 대상이 분명하면 둔다",
     "as_is": "해당 LBA에서만 읽기 오류가 발생함", "to_be": ""},
]

SEED_EVIDENCE = "시드 (투표 전)"


def load_rules():
    with open(os.path.join(HERE, "rules.jsonl"), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def build(approvers=None):
    """Return {path: text} of the initial tree."""
    from kdbsrv.compile import format_rx
    rules = {r["id"]: r for r in load_rules()}
    files = {}
    files["approvers.json"] = json.dumps({"default": list(approvers or [])}, ensure_ascii=False, indent=2) + "\n"

    lines = ["# 금지어와 바꿔 쓸 말", "",
             "어느 문서에서나 쓰지 않는 말입니다. 점검기가 오류로 표시하고, 가지의 처방이 덮지 못합니다.",
             "항목 형식: `### 말`, `- 탐지: 정규식`, `- 대신: 바꿔 쓸 말`, `- 수준: error 또는 warn`.", ""]
    demoted = {rid for _, _, ids, _ in SYMPTOMS.values() for rid in ids}
    for r in rules.values():
        if r["kind"] != "avoid" or r["id"] in demoted:
            continue
        instead = r["principle"].split("→", 1)[-1].strip()
        lines += ["### " + r["title"], "- 탐지: `%s`" % r["detect"], "- 대신: " + instead, "- 수준: " + r["severity"], ""]
    lines += ["### 가운뎃점", "- 탐지: `[·ㆍ]`", "- 대신: 쉼표나 '~하고'로 풀어 쓰기", "- 수준: error", ""]
    files["words.md"] = "\n".join(lines)

    for slug, (name, desc, ids, max_len) in SYMPTOMS.items():
        body = ["# " + name, "", "- 설명: " + desc]
        for rid in ids:
            body.append("- 탐지: `%s` %s: %s" % (rules[rid]["detect"], rules[rid]["title"], rules[rid]["principle"]))
        if max_len:
            body.append("- 길이: %d" % max_len)
        files["symptoms/%s.md" % slug] = "\n".join(body) + "\n"
    for slug, (name, desc, detects) in CANDIDATES.items():
        body = ["# " + name, "", "- 설명: " + desc]
        body += ["- 탐지: `%s` %s" % (rx, hint) for rx, hint in detects]
        files["symptoms/%s.md" % slug] = "\n".join(body) + "\n"

    root = ["# 뿌리", "", "- 질문: 어떤 문서인가?", "- 판별: 문서 유형"]
    root += ["- 가지: %s | %s | %s" % (slug, name, ", ".join(kws)) for slug, name, kws in DOCTYPES]
    files["nodes/_node.md"] = "\n".join(root) + "\n"
    for slug, name, _ in DOCTYPES:
        node = ["# " + name, ""]
        if slug in ROLES:
            node += ["- 질문: 이 단락은 무슨 일을 하나?", "- 판별: 제목"]
            node += ["- 가지: %s | %s | %s" % (s, n, ", ".join(k)) for s, n, k in ROLES[slug]]
            for s, n, _ in ROLES[slug]:
                files["nodes/%s/%s/_node.md" % (slug, s)] = "# %s\n" % n
        files["nodes/%s/_node.md" % slug] = "\n".join(node) + "\n"

    for gid, (name, method, examples) in GUARDS.items():
        body = ["# " + name, "", "- 처방: 지킴", "- 방법: " + method] + ["- 예: " + e for e in examples]
        files["nodes/%s.md" % gid] = "\n".join(body) + "\n"
    for sym, (method, as_is, to_be) in ROOT_RX.items():
        files["nodes/%s.md" % sym] = format_rx(SYMPTOMS[sym][0], "고침", method, as_is, to_be, SEED_EVIDENCE)

    files["README.md"] = README
    return files


README = """# ko-guidelines

코딩 에이전트가 쓰는 한국어 글을 점검하고 교정할 때 따르는 지침입니다.
korean-auditor 에이전트가 `dist` 브랜치의 `guidelines.json`을 받아서 씁니다.

- `main`: 사람이 읽고 고치는 지침 트리. 처방 하나가 파일 하나입니다.
- `dist`: 서버가 main을 컴파일해 올리는 브랜치. `guidelines.json`(에이전트용)과 `TREE.md`(한눈에 보기)가 있습니다. 직접 고치지 않습니다.

## 구조

| 경로 | 내용 |
| :--- | :--- |
| `approvers.json` | 문서 유형별 승인 그룹 (GitHub 계정). `default`는 꼭 있어야 합니다 |
| `words.md` | 금지어와 바꿔 쓸 말. 가지의 처방이 덮지 못합니다 |
| `symptoms/<증상>.md` | 증상 사전: 이름, 설명, 탐지 정규식 |
| `nodes/_node.md` | 뿌리. 첫 질문 "어떤 문서인가?"와 문서 유형 목록 |
| `nodes/guard-*.md` | 의미를 지키는 처방. 잠금이라 가지가 덮지 못합니다 |
| `nodes/<증상>.md` | 모든 문서에 적용하는 처방 |
| `nodes/<문서 유형>/_node.md` | 문서 유형. 다음 질문과 단락 역할별 제목 키워드 |
| `nodes/<문서 유형>/<증상>.md` | 그 문서 유형에서만 다른 처방 |
| `nodes/<문서 유형>/<단락 역할>/<증상>.md` | 그 단락에서만 다른 처방 |

아래 가지는 위 처방을 물려받고, 같은 증상의 파일이 있을 때만 그 증상을 덮어씁니다.

## 처방 파일

```
# 목적 설명 틀

- 처방: 고침
- 방법: 기존 동작을 먼저, 바뀐 동작을 다음에 쓴다
- AS-IS: 고치기 전 문장
- TO-BE: 고친 문장
- 근거: 문제 9개, 5명, 고침 78%
```

- `처방`은 `고침` 또는 `그대로`입니다. `그대로`는 그 증상이 보여도 고치지 말라는 뜻이고 TO-BE를 쓰지 않습니다.
- 파일 이름은 `symptoms/`에 있는 증상 이름과 같아야 합니다.
- 그 증상의 탐지 정규식은 AS-IS에 걸리고 TO-BE에는 걸리지 않아야 합니다. 병합 전에 서버가 검사합니다.

## 바꾸는 방법

지침은 PR로만 바꿉니다. 투표 결과에서 나온 처방은 서버가 PR로 올리고, 그 문서 유형의 승인 그룹 과반이 승인하면 서버가 병합합니다.
문구를 고치고 싶으면 PR 브랜치에 직접 커밋하세요. 고친 사람은 찬성으로 세고, 다른 승인자의 이전 찬성은 다시 받아야 합니다.
가지를 새로 만들거나(`_node.md`) 승인 그룹을 바꾸는(`approvers.json`) PR은 서버가 병합하지 않으니 사람이 병합합니다.
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("--approver", action="append", default=[], help="GitHub login for the default approver group")
    a = ap.parse_args()
    files = build(a.approver)
    for rel, text in files.items():
        path = os.path.join(a.out, rel)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    print("wrote %d files to %s" % (len(files), a.out))


if __name__ == "__main__":
    main()
