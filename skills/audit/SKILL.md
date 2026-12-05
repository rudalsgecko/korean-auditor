---
name: audit
description: Check and correct Korean text the user points to (a file path, pasted text, or the Korean text just written in this conversation) with the korean-auditor agent, following the team's guideline tree. Run only when the user types /korean-auditor:audit; Claude calls the korean-auditor agent on its own when it is needed.
argument-hint: "[파일 경로 또는 글] [문서 유형]"
disable-model-invocation: true
allowed-tools:
  - Bash(python -I "${CLAUDE_PLUGIN_ROOT}/korean/scripts/kdb.py" *)
  - Bash(python -I "${CLAUDE_PLUGIN_ROOT}/korean/scripts/ko_lint.py" *)
  - Bash(python -I "${CLAUDE_PLUGIN_ROOT}/korean/scripts/html_text.py" *)
---

# Audit Korean text on request

The user asked for a check by hand. The procedure lives in the korean-auditor agent; this skill only hands the text over.

1. Find the text:
   - A file path in `$ARGUMENTS`: pass the path, not the content.
   - Text in `$ARGUMENTS`: pass it verbatim.
   - Nothing in `$ARGUMENTS`: take the Korean text for other readers that was written most recently in this conversation. If it is not clear which text the user means, ask.
2. Work out the document type (pr, commit, design, review, defect, test, weekly, exec, mail, chat, answer, doc) from the arguments or the context, and note any target the user named (register, audience, length, "A/B로").
3. Call the agent with the Agent tool, `subagent_type: "korean-auditor:korean-auditor"`, and give it the text or path, the document type and the target.
4. Show the agent's output as it is. If it ends with a `제보 후보` line, keep that line.
