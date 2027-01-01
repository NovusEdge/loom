---
name: brief
description: "Use before dispatching parallel subagents: the brief lines loom reads and the two rules for splitting work into waves."
---

# loom briefs

loom reads `Key: value` lines from an Agent prompt or a resume message.

## Brief lines

| Line | Value | Example |
|---|---|---|
| `Owns:` | Comma-separated globs relative to the repo root. `*` stays within one path segment, `**` spans segments | `Owns: src/board/**, tests/test_board.py` |
| `Changes exports:` | Comma-separated names whose signature, shape or meaning the task changes | `Changes exports: briefs.parse, State.wave` |
| `Reads:` | Comma-separated names the task depends on | `Reads: briefs.parse` |
| `Board:` | `on` or `off`; absent means `off` | `Board: on` |
| `Result file:` | Absolute path or `~/` path. The agent must write it before it stops | `Result file: ~/notes/t3.md` |
| `Deadline:` | Read by sundial's time-panel; loom does not act on it | `Deadline: +20m` |

- Each line starts with the exact key, outside code fences. The first occurrence of a key wins.
- Backticks, a leading `./` or trailing `/` on a glob, and a trailing `()` on a name are normalised away (`src/board/` means `src/board/**`). Names match when equal or one is a dotted suffix of the other (`parse` matches `briefs.parse`).
- A write outside `Owns:` gets a warning. loom does not block it.
- A non-empty `Owns:` makes a coding agent. Without one it is a research agent, unless a coding agent spawned it (it inherits the globs).
- loom warns about near-misses: `- Owns:`, `**Owns:**`, a lower-case key, an empty value, a relative `Result file:`. A broken `Owns:` line turns a coding agent into a research agent.

## Splitting work into waves

1. Fan out only when the work is long or splits into disjoint modules. Keep an issue fix or a one-module change in one agent. Evidence (Claude Code dynamic concurrency): -24 pp on SWE-bench Verified, +14.3 pp on long-horizon LoopsBench.
2. A task with `Changes exports:` runs in its own wave. Evidence (Lamplit): all 7 post-merge breaks in 66 green PR pairs came from a changed signature, export or input meaning.

The first coding agent dispatched while none is running opens a wave. The last one to stop closes it. If an agent joins after another coding agent stopped, loom warns that the stopped agent's work is not merged or tested.

## The gate

Once a coding agent has stopped in the session, a new wave opens only if `loom test` has passed on the current tree. Otherwise the spawn is denied.

- `loom test` runs the `test` command in `.claude/loom.toml` (`test = "just test"`). Without that file the gate is off.
- A suite can outlast the Bash tool's default 2-minute timeout: pass `timeout` on the call.
- A run during which the tree changes is not a pass.
- `loom override "<reason>"` lets the next wave open without a pass, for example to dispatch a fixer on a red tree. The reason is logged.

## The board

`Board: on` delivers other agents' posts to an agent after its tool calls. Agents post with `LOOM_SESSION=<id> LOOM_AGENT=<id> loom post <FACT|FAIL|CLAIM> "<text>"` or the `board_post` tool: one line, at most 500 characters. An agent receives only posts made after it spawned. Main gets no pushed posts; it reads with `board_read` or `loom status`.

Every `loom` command takes that `LOOM_SESSION=<id> LOOM_AGENT=<id>` prefix, `loom test` and `loom override` included, and the MCP tools take the same values as `session_id` and `agent_id`. loom gives each agent its ids at start; main's agent id is empty. A call with wrong or missing ids is refused with the right values.

## One-time setup

Set this in the project's `.claude/settings.json`:

```json
{"worktree": {"baseRef": "head"}}
```

Without it, subagent worktrees branch from the remote default branch instead of the current commit. A plugin cannot ship this setting.
