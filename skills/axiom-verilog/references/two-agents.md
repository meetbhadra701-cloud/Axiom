# Starting the Verifier

`axiom handoff MODULE` prints a folder. The Verifier must start with a fresh context
and work there. In each case the instruction is the same:

> Work only in FOLDER. Read RULES.md and follow it. Don't read anything outside FOLDER.

| Tool | Command or method |
|---|---|
| Codex CLI | `codex exec -C FOLDER "Read RULES.md and follow it."` |
| Claude Code CLI | `cd FOLDER && claude -p "Read RULES.md and follow it." --allowedTools "Read,Write,Edit"` |
| Claude Code subagent | Start a new subagent, not a fork of this conversation, with the instruction above |
| Cursor, others | Open FOLDER in a new window and a new chat |

A different model as Verifier is best, because two models rarely misread a spec the same
way. A fresh context of the same model still helps. A continued chat that has seen the
RTL does not: its tests are not independent, even if it is told to forget.

The folder keeps the RTL out of view. It is not a security wall: an agent with free file
access could still go and look. A separate process started in the folder, with access
limited to it, is the strongest form.

After `GAPS.md` appears, the same Verifier may continue, since it still hasn't seen the RTL.

## What the Architect may see

Test results and failure messages, yes. The test source, no, until the module is done.
Otherwise the design drifts toward passing those tests and not toward the spec.
