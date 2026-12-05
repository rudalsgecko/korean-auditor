"""Make voting problems from collected excerpts.

Evidence problem: a minimal contrast for one symptom. The options are the original, a fix A and
a different fix B, and only one sentence differs. The model writes A and B; check_option()
decides mechanically whether they may be used:

  * the symptom's detection matches the original sentence and neither rewrite
  * numbers, ASCII tokens, negation, possibility, certainty and status words are unchanged
  * no other symptom and no banned word appears that the original sentence did not have
  * everything outside the sentence is identical (the server does the substitution itself)

Measure problem (10-20%): the original against a full correction, as the agent would make it.
It is no evidence for any prescription; it tracks how often people prefer the agent's text.
"""
import json
import os
import random
import re

from . import config, db, llm

EVIDENCE_SCHEMA = {
    "type": "object",
    "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
    "required": ["a", "b"], "additionalProperties": False,
}
MEASURE_SCHEMA = {
    "type": "object",
    "properties": {"corrected": {"type": "string"}},
    "required": ["corrected"], "additionalProperties": False,
}
EVIDENCE_SYSTEM = """너는 한국어 교정 보기를 만드는 도구다. 사람들이 원문과 네가 고친 문장을 나란히 놓고 어느 쪽이 나은지 투표한다.

할 일: 주어진 [대상 문장] 하나만 고쳐 쓴 문장 두 개를 낸다.
- a: 지정된 증상만 없앤 최소 수정. 나머지 낱말은 그대로 둔다.
- b: 같은 증상을 a와 다른 방법으로 없앤 문장. 어순이나 서술어를 달리해도 되지만 뜻은 같아야 한다.

지킬 것:
- 지정된 증상만 고친다. 다른 곳은 손대지 않는다.
- 숫자, 단위, 영어 낱말, 식별자, 백틱 안의 글자는 그대로 둔다.
- 부정(않, 못, 없), 가능(~할 수 있다), 추정과 확인, 예정과 완료, 조건(~하면, ~때만)을 바꾸지 않는다.
- 없는 내용을 보태지 않고 있는 내용을 빼지 않는다.
- 원문의 문체(~합니다, ~다, ~함)를 지킨다.
- 한국인 동료가 그 문서에 쓸 법한 자연스러운 문장으로 쓴다. 다른 말버릇(진행하다, 수행하다, 해당, ~를 통해, 다양한)을 새로 넣지 않는다.
- 문장만 낸다. 설명, 따옴표, 줄바꿈을 붙이지 않는다."""
MEASURE_SYSTEM_HEAD = """너는 한국어 교정자다. 코딩 에이전트가 쓴 글에서 번역투, 한자어투, LLM 말버릇을 고친 교정본을 낸다.
고칠 곳만 고치고 자연스러운 문장은 글자 그대로 둔다. 숫자, 영어 낱말, 식별자, 백틱 안의 글자, 부정과 추정과 예정 같은 뜻을 지닌 말, 문체, 줄 배치는 바꾸지 않는다.
교정본 전문만 낸다. 설명을 붙이지 않는다.
"""


def normalize(s):
    return re.sub(r"\s+", " ", s or "").strip()


def target_sentence(kdb, g, text, symptom):
    """The first sentence of the excerpt that shows the symptom, or '' (also when the sentence
    occurs twice, because the substitution would then be ambiguous)."""
    sdef = g["symptoms"].get(symptom)
    if not sdef:
        return ""
    for s in kdb.split_sentences(text):
        body = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", s)
        if (kdb.detect(sdef, body) or kdb.is_long(sdef, body)) and text.count(body) == 1:
            return body
    return ""


def check_option(kdb, ko_lint, g, symptom, target, option):
    """'' when the rewrite may be used, else the reason it is refused."""
    option = (option or "").strip()
    if not option:
        return "empty"
    if normalize(option) == normalize(target):
        return "same as the original"
    if "\n" in option and "\n" not in target:
        return "line break added"
    if not (0.4 * len(target) <= len(option) <= 2.0 * len(target) + 10):
        return "length out of range"
    if kdb.has_symptom(g, symptom, option):
        return "symptom still detected"
    if not g["symptoms"][symptom].get("max_len") and len(kdb.split_sentences(option)) > len(kdb.split_sentences(target)):
        return "sentence added"  # only a long-sentence fix may split; elsewhere an extra sentence adds content
    fact, marker = ko_lint.pair_diff(target, option)
    if fact:
        return "facts changed: " + fact
    if marker:
        return "meaning markers changed: " + marker
    for sym, sdef in g["symptoms"].items():
        if sym != symptom and len(kdb.detect(sdef, option)) > len(kdb.detect(sdef, target)):
            return "introduces symptom " + sym
    for w in g["words"]:
        rx = kdb.rx_compile(w["detect"])
        if len(rx.findall(option)) > len(rx.findall(target)):
            return "introduces banned word " + w["title"]
    if ko_lint.register_of(target) and ko_lint.register_of(option) and ko_lint.register_of(target) != ko_lint.register_of(option):
        return "register changed"
    return ""


def evidence_prompt(kdb, g, seg, symptom, target):
    sdef = g["symptoms"][symptom]
    branch = seg["branch"] or ""
    rx = kdb.effective(g, branch).get(symptom)
    hints = [d["hint"] for d in sdef.get("detect", []) if d.get("hint") and re.search(d["re"], target)]
    lines = ["[문서 유형] %s" % (" > ".join(kdb.path_names(g, branch)) or "모름")]
    if seg["heading"]:
        lines.append("[단락 제목] %s" % seg["heading"])
    if seg["prev"]:
        lines.append("[앞 문장] %s" % seg["prev"])
    lines += ["[글 전체]", seg["text"], "", "[대상 문장] %s" % target, "",
              "[증상] %s: %s" % (sdef["name"], sdef.get("desc", ""))]
    for h in hints:
        lines.append("[점검 결과] %s" % h)
    if rx and rx.get("action") == "고침":
        lines.append("[처방] %s" % rx.get("method", ""))
        if rx.get("as_is") and rx.get("to_be"):
            lines.append("[처방 예] %s -> %s" % (rx["as_is"], rx["to_be"]))
    elif rx:
        lines.append("[참고] 이 가지의 현재 처방은 '그대로'다. 그래도 고친다면 어떻게 쓸지를 낸다.")
    if sdef.get("max_len"):
        lines.append("[조건] 고친 결과의 각 문장은 %d자 이하여야 한다. 문장을 나눠도 된다." % sdef["max_len"])
    lines.append("\na와 b를 JSON으로 낸다.")
    return "\n".join(lines)


def make_options(original, target, a, b):
    return [
        {"key": "orig", "text": original, "side": "keep", "sentence": target},
        {"key": "a", "text": original.replace(target, a.strip(), 1), "side": "fix", "sentence": a.strip()},
        {"key": "b", "text": original.replace(target, b.strip(), 1), "side": "fix", "sentence": b.strip()},
    ]


def cell_priority(conn, g):
    """{(branch, symptom): score}: cells seen often in ready excerpts and still without a
    conclusion come first; cells marked as a matter of taste are not asked any more."""
    seen = {}
    for s in conn.execute("SELECT branch, hits FROM segments WHERE status IN ('ready','used') AND source='harvest'"):
        for sym in json.loads(s["hits"] or "[]"):
            seen[(s["branch"] or "", sym)] = seen.get((s["branch"] or "", sym), 0) + 1
    cells = {(c["branch"], c["symptom"]): c for c in conn.execute("SELECT * FROM cells")}
    open_n = {}
    for p in conn.execute("SELECT branch, symptom, COUNT(*) n FROM problems WHERE kind='evidence' AND status='open' GROUP BY 1,2"):
        open_n[(p["branch"], p["symptom"])] = p["n"]
    score = {}
    for key, freq in seen.items():
        c = cells.get(key)
        if c and c["split"] == "taste":
            continue
        decided = bool(c and c["state"])
        have = (c["n"] if c else 0) + open_n.get(key, 0)
        score[key] = freq * (0.2 if decided else 1.0) / (1.0 + have)
    return score


def pick_targets(conn, g, limit, rng):
    """[(segment row, symptom, target sentence)] for the next evidence problems. Each pick lowers
    its cell's priority, so one frequent cell does not take the whole batch while others wait."""
    kdb, _ = config.client()
    score = cell_priority(conn, g)
    rows = conn.execute("SELECT * FROM segments WHERE status='ready' AND source='harvest' AND hits NOT IN ('[]','') "
                        "ORDER BY id").fetchall()
    by_cell = {}
    for s in rows:
        for sym in json.loads(s["hits"] or "[]"):
            key = (s["branch"] or "", sym)
            if score.get(key):
                by_cell.setdefault(key, []).append(s)
    for segs in by_cell.values():
        rng.shuffle(segs)
    out, used_seg, taken = [], set(), {}
    while len(out) < limit and by_cell:
        key = max(by_cell, key=lambda k: (score[k] / (1 + taken.get(k, 0)), k))
        segs = by_cell[key]
        picked = None
        while segs and picked is None:
            s = segs.pop()
            if s["id"] in used_seg:
                continue
            target = target_sentence(kdb, g, s["text"], key[1])
            if target:
                picked = (s, key[1], target)
        if not segs:
            del by_cell[key]
        if picked:
            out.append(picked)
            used_seg.add(picked[0]["id"])
            taken[key] = taken.get(key, 0) + 1
    return out


def measure_system(cfg, kdb, g, branch):
    """System prompt for a full correction: the agent's own Keep and Fix sections plus the
    prescriptions in force at the branch."""
    agent = os.path.join(os.path.dirname(cfg["paths"]["client"]), "agents", "korean-auditor.md")
    body = ""
    if os.path.exists(agent):
        with open(agent, encoding="utf-8") as f:
            text = f.read()
        m = re.search(r"^## Keep\n.*?(?=^## Output)", text, re.S | re.M)
        body = m.group(0) if m else ""
    lines = [MEASURE_SYSTEM_HEAD, body, "## 이 글에 적용할 처방 (위 규칙보다 우선)"]
    for item in sorted(kdb.effective(g, branch).values(), key=lambda v: v["id"]):
        name = g["symptoms"].get(item["id"].rsplit("/", 1)[-1], {}).get("name", "")
        lines.append("- %s [%s] %s: %s" % (item["id"], item.get("action"), name, item.get("method", "")))
    return "\n".join(lines)


def generate(conn, cfg, g, max_n, day, now=None, runner=None, rng=None):
    """Create up to max_n problems within the daily budget. Returns counts."""
    kdb, ko_lint = config.client()
    runner = runner or llm.run_json
    rng = rng or random.Random(day)
    stats = {"evidence": 0, "measure": 0, "refused": 0, "failed": 0, "cost_usd": 0.0, "stopped": ""}
    n_measure = int(round(max_n * cfg["daily"]["measure_share"])) if max_n >= 4 else 0
    targets = pick_targets(conn, g, (max_n - n_measure) * 2, rng)  # spare targets for refused rewrites
    for seg, sym, target in targets:
        if stats["evidence"] >= max_n - n_measure:
            break
        if llm.budget_left(cfg, conn, day) <= 0:
            stats["stopped"] = "daily budget reached"
            break
        data, info = runner(cfg, conn, day, "evidence", EVIDENCE_SYSTEM, evidence_prompt(kdb, g, seg, sym, target),
                            EVIDENCE_SCHEMA, now=now)
        stats["cost_usd"] += info["cost_usd"]
        if not data:
            stats["failed"] += 1
            continue
        a, b = str(data.get("a", "")).strip(), str(data.get("b", "")).strip()
        why = check_option(kdb, ko_lint, g, sym, target, a) or check_option(kdb, ko_lint, g, sym, target, b)
        if not why and normalize(a) == normalize(b):
            why = "a and b are the same"
        if why:
            stats["refused"] += 1
            conn.execute("UPDATE ledger SET note=? WHERE id=(SELECT MAX(id) FROM ledger)", ("refused: " + why[:200],))
            continue
        with db.tx(conn):
            conn.execute(
                "INSERT INTO problems(kind, segment_id, owner_id, doctype, branch, symptom, heading, prev, original, target, "
                "options, votes_needed, cost_usd, model, created_at) VALUES ('evidence',?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (seg["id"], seg["person_id"], seg["doctype"], seg["branch"] or "", sym, seg["heading"], seg["prev"],
                 seg["text"], target, json.dumps(make_options(seg["text"], target, a, b), ensure_ascii=False),
                 cfg["votes"]["first_round"], info["cost_usd"], info["model"], db.stamp(now)))
            conn.execute("UPDATE segments SET status='used' WHERE id=?", (seg["id"],))
        stats["evidence"] += 1

    measure_rows = conn.execute("SELECT * FROM segments WHERE status='ready' AND source='harvest' AND hits NOT IN ('[]','') "
                                "ORDER BY LENGTH(text) DESC LIMIT ?", (n_measure * 3,)).fetchall()
    for seg in measure_rows:
        if stats["measure"] >= n_measure:
            break
        if llm.budget_left(cfg, conn, day) <= 0:
            stats["stopped"] = "daily budget reached"
            break
        lint = ko_lint.lint(seg["text"], g, seg["doctype"], heading=seg["heading"] or "")
        found = "\n".join("- %s" % i["message"] for i in lint["errors"] + lint["warnings"])
        prompt = "[문서 유형] %s\n[단락 제목] %s\n[점검 결과]\n%s\n\n[원문]\n%s\n\n교정본을 JSON의 corrected에 낸다." % (
            " > ".join(kdb.path_names(g, seg["branch"] or "")) or "모름", seg["heading"] or "-", found or "(없음)", seg["text"])
        data, info = runner(cfg, conn, day, "measure", measure_system(cfg, kdb, g, seg["branch"] or ""), prompt, MEASURE_SCHEMA,
                            model=cfg["llm"].get("measure_model") or None, effort=cfg["llm"].get("measure_effort") or None, now=now)
        stats["cost_usd"] += info["cost_usd"]
        corrected = str((data or {}).get("corrected", "")).strip()
        if not corrected:
            stats["failed"] += 1
            continue
        checked = ko_lint.lint(corrected, g, seg["doctype"], before=seg["text"], heading=seg["heading"] or "")
        if normalize(corrected) == normalize(seg["text"]) or checked["errors"]:
            stats["refused"] += 1
            continue
        options = [{"key": "orig", "text": seg["text"], "side": "keep"}, {"key": "a", "text": corrected, "side": "fix"}]
        with db.tx(conn):
            conn.execute(
                "INSERT INTO problems(kind, segment_id, owner_id, doctype, branch, heading, prev, original, options, "
                "votes_needed, cost_usd, model, created_at) VALUES ('measure',?,?,?,?,?,?,?,?,?,?,?,?)",
                (seg["id"], seg["person_id"], seg["doctype"], seg["branch"] or "", seg["heading"], seg["prev"], seg["text"],
                 json.dumps(options, ensure_ascii=False), cfg["votes"]["first_round"], info["cost_usd"], info["model"], db.stamp(now)))
            conn.execute("UPDATE segments SET status='used' WHERE id=?", (seg["id"],))
        stats["measure"] += 1
    stats["cost_usd"] = round(stats["cost_usd"], 4)
    return stats


def open_pool(conn):
    """Open problems that still need votes."""
    return conn.execute("SELECT COUNT(*) FROM problems WHERE status='open'").fetchone()[0]
