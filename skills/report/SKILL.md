---
name: report
description: Report an awkward Korean expression (a phrase that should be fixed, or one the agent should have left alone) to the team as a GitHub issue in the korean-auditor repository, after showing the user the draft and getting an explicit OK. The team reviews the issue, and an accepted case becomes a change to the guideline tree that reaches everyone through the plugin update. Run only when the user types /korean-auditor:report, for example after korean-auditor's "제보 후보" line.
argument-hint: "[무엇을 제보할지 한 줄]"
disable-model-invocation: true
allowed-tools:
  - Bash(python -I "${CLAUDE_PLUGIN_ROOT}/korean/scripts/kdb.py" issue - --dry-run *)
---

# Report a slop case

A report is published to a shared GitHub repository, so it goes out only after the user has seen the exact text and said yes in this turn. Never file it on your own initiative, and never from a subagent.

The scripts are in `${CLAUDE_PLUGIN_ROOT}/korean/scripts/`. Claude Code writes the installed version's real path there each time it loads this file, so the commands stay right after every plugin update. The variable is not set in the shell: run the commands as written, never with `$CLAUDE_PLUGIN_ROOT`.

## Steps

1. **Collect the case** from the conversation and from `$ARGUMENTS` (what the user wants to report, if they said):
   - `doctype`: pr, commit, design, review, defect, test, weekly, exec, mail, chat, answer, or doc
   - `heading`: the section heading the sentence was under, if any
   - `original`: the sentence before correction, only the sentences involved
   - `corrected`: what the agent made of it (leave out if there was no correction)
   - `final`: the wording the user wants. For "원문 유지" it is the original
   - `choice`: 직접 수정, A, B, or 원문 유지
   - `reason`: the user's own words on why, if any
   - `symptom`: the symptom name from the checker's findings (e.g. `purpose-frame`, `through`), if one applies
   - `action` and `method`, only when the user suggested a rule: `고침` or `그대로`, and how in one line

   If the original sentence is not in the conversation, ask the user for it instead of guessing. Trim the texts to the sentences involved, and replace names of people, products, customers and internal figures that do not matter to the point with generic ones.

2. **Build the draft** without sending it:

   ```bash
   python -I "${CLAUDE_PLUGIN_ROOT}/korean/scripts/kdb.py" issue - --dry-run <<'KO_REPORT_EOF'
   {"doctype": "pr", "heading": "변경 사항", "original": "...", "corrected": "...", "final": "...", "choice": "직접 수정", "reason": "...", "symptom": "purpose-frame"}
   KO_REPORT_EOF
   ```

   The script replaces e-mail addresses, URLs, IP addresses, user paths and the user's account name with placeholders, and refuses a case that looks like it holds a secret. If it refuses, tell the user what to remove and stop.

3. **Ask before sending.** Show the title and the body the script printed, as they are, then ask with AskUserQuestion: "이 내용으로 `<repository>`에 이슈를 올릴까요?" with the options 올리기, 고친 뒤 올리기, 올리지 않기. If the user wants changes, apply them, run step 2 again and ask again. If the user declines, stop and say nothing was sent.

4. **Send** only after 올리기, with the same JSON and without `--dry-run`. The script uses the GitHub CLI (`gh`) with the user's own login and adds the `slop` label when the repository has one.

5. **Report** in one or two lines: the issue URL. If sending failed, the script kept the report in `~/.humanizer-ko/outbox/`; give that path and the reason (most often `gh auth login` has not been run).
