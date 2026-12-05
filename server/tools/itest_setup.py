#!/usr/bin/env python3
"""Prepare a local integration run: fake participants and a made-up transcript to harvest.

    set KDB_DATA_DIR=data-itest
    python tools/itest_setup.py people            one sender and five voters; tokens -> <data>/tokens.json
    python tools/itest_setup.py transcript DIR    a Claude Code transcript with made-up Korean agent output
    python tools/itest_setup.py client-home DIR   a ~/.humanizer-ko for the sender, pointing at this server

Every sentence here is invented for the test.
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kdbsrv import config, db  # noqa: E402

CHANGES = [
    "로그 수집기 설정을 새 형식으로 옮기는 작업을 진행했습니다.",
    "캐시 키 이름을 바꾸는 리팩터링을 진행했습니다.",
    "재시도 횟수를 3회로 제한하는 변경을 진행했습니다.",
    "CI 파이프라인에서 린트 단계를 먼저 실행하도록 수정을 진행했습니다.",
    "사용하지 않는 플래그 4개를 제거하는 정리를 진행했습니다.",
    "업로드 API의 타임아웃을 30초로 늘리는 수정을 진행했습니다.",
    "배포 스크립트에 환경 변수 검사를 추가하는 작업을 진행했습니다.",
    "테스트 픽스처를 공용 모듈로 옮기는 정리를 진행했습니다.",
    "에러 메시지에 요청 ID를 넣는 변경을 진행했습니다.",
    "세션 만료 시간을 설정 파일에서 읽도록 수정을 진행했습니다.",
    "빌드 캐시 경로를 프로젝트별로 나누는 작업을 진행했습니다.",
    "문서 생성기를 최신 버전으로 올리는 업데이트를 진행했습니다.",
    "알림 발송을 큐로 옮기는 변경을 진행했습니다.",
    "설정 로더의 중복 코드를 합치는 리팩터링을 진행했습니다.",
]
ANSWERS = [
    "원인은 캐시 만료 시간이 짧은 것으로 추정됩니다. 해당 설정은 `config/cache.yaml`에서 변경이 가능합니다.",
    "핵심은 재시도 간격입니다. 간격을 2초로 늘리면 실패율이 줄어듭니다.",
    "결론적으로 큐를 도입해 알림 발송을 분리했습니다. 다양한 채널을 지원하게 되었습니다.",
    "테스트는 모두 통과했습니다. 느린 테스트 3개는 따로 표시해 두었습니다.",
]
DESIGN = ("# 알림 큐 설계\n\n## 배경\n\n본 문서는 알림 발송 지연 문제를 해결하기 위한 것입니다. "
          "현재 알림은 요청 스레드에서 바로 보냅니다.\n\n## 설계\n\n큐는 10초마다 비워진다. 실패한 알림은 3회까지 다시 보낸다.\n")


def record(content, when):
    return {"type": "assistant", "entrypoint": "cli", "cwd": "C:/work/sample-app", "isSidechain": False,
            "timestamp": when.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "sessionId": "itest",
            "message": {"role": "assistant", "content": content}}


def cmd_people(cfg):
    conn = db.connect(config.db_path(cfg))
    tokens = {}
    _, tokens["sender"] = db.add_person(conn, "수집 PC", consent=True)
    for i in range(1, 6):
        _, tokens["voter%d" % i] = db.add_person(conn, "투표자 %d" % i, n_daily=10)
    path = os.path.join(cfg["paths"]["data"], "tokens.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(tokens, f, indent=1)
    print("6 people; tokens in %s" % path)
    for name, t in tokens.items():
        print("  %-7s %s/p/%s" % (name, cfg["server"]["public_url"], t))


def cmd_transcript(out):
    now = datetime.datetime.now(datetime.timezone.utc)
    recs = []
    for i, sentence in enumerate(CHANGES):
        body = "## 변경 사항\n\n%s\n\n## 테스트\n\n`pytest tests/unit`으로 %d번 케이스까지 확인했습니다.\n" % (sentence, i + 1)
        cmd = "gh pr create --title \"변경 %d\" --body \"$(cat <<'EOF'\n%sEOF\n)\"" % (i + 1, body)
        recs.append(record([{"type": "tool_use", "name": "Bash", "input": {"command": cmd}}], now))
    for text in ANSWERS:
        recs.append(record([{"type": "text", "text": text}], now))
    recs.append(record([{"type": "tool_use", "name": "Write", "input": {"file_path": "C:/work/sample-app/docs/design.md", "content": DESIGN}}], now))
    recs.append({"type": "user", "entrypoint": "cli", "cwd": "C:/work/sample-app", "timestamp": now.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                 "message": {"role": "user", "content": [{"type": "text", "text": "사람이 쓴 문장은 가져가지 않습니다."}]}})
    proj = os.path.join(out, "C--work-sample-app")
    os.makedirs(proj, exist_ok=True)
    with open(os.path.join(proj, "itest-session.jsonl"), "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("%d records in %s" % (len(recs), proj))


def cmd_client_home(cfg, out):
    with open(os.path.join(cfg["paths"]["data"], "tokens.json"), encoding="utf-8") as f:
        token = json.load(f)["sender"]
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"guidelines": cfg["github"].get("git_url", ""), "server": "http://127.0.0.1:%d" % cfg["server"]["port"],
                   "token": token, "harvest": {"enabled": True}}, f, indent=1)
    print("client home at %s" % out)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = config.load()
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "people":
        cmd_people(cfg)
    elif what == "transcript" and len(sys.argv) > 2:
        cmd_transcript(sys.argv[2])
    elif what == "client-home" and len(sys.argv) > 2:
        cmd_client_home(cfg, sys.argv[2])
    else:
        sys.exit(__doc__)
