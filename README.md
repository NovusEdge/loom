# loom

A Claude Code plugin for sessions that run several subagents in parallel. It does four things:

- Warns when two agents in one wave may write the same files or change an interface the other reads, and when a coding agent writes outside the files it claimed.
- Denies the next wave of coding agents until the test command has passed on the current tree.
- Asks an agent that was told to write a result file to write it before it stops.
- Gives agents a shared board for short notes.

A *coding agent* is a subagent whose brief claims files with an `Owns:` line, or one spawned by a coding agent. A *wave* is the set of coding agents running together: it opens with the first and closes when the last one stops. The warnings never block anything.

## Requirements

- Claude Code with plugin hook modules (tested on 2.1.355)
- `git`
- `python3` 3.11 or later on `PATH`, for the hooks
- [uv](https://docs.astral.sh/uv/), which installs the environment for the `loom` command on first use

## Install

In Claude Code 2.1.275 or later:

```
/plugin install loom --marketplace NovusEdge/loom
```

On older versions, add the marketplace first:

```
/plugin marketplace add NovusEdge/loom
/plugin install loom@loom
```

## Set up a repository

Add the test command to `.claude/loom.toml`:

```toml
test = "just test"
```

Without this file the test gate is off. The other checks still run.

Then add this to the project's `.claude/settings.json` by hand, since a plugin cannot ship it:

```json
{"worktree": {"baseRef": "head"}}
```

Without it, subagent worktrees branch from the remote default branch instead of your current commit.

No safe permission allow rule exists for the `loom` command. `Bash(loom *)` does not match it, because every call starts with the identity prefix described below, and a wildcard rule such as `Bash(LOOM_SESSION=* loom *)` also approves other commands that contain `loom`. In default mode, approve `loom` commands at the prompt; auto mode accepts them.

## Brief lines

loom reads `Key: value` lines from an Agent prompt or a resume message.

| Line | Value | Example |
|---|---|---|
| `Owns:` | Comma-separated globs relative to the repo root. `*` stays within one path segment, `**` spans segments, a directory covers everything under it | `Owns: src/board/**, tests/test_board.py` |
| `Changes exports:` | Names whose signature, shape or meaning the task changes | `Changes exports: briefs.parse` |
| `Reads:` | Names the task depends on | `Reads: briefs.parse` |
| `Board:` | `on` delivers other agents' notes to this agent. Default `off` | `Board: on` |
| `Result file:` | Absolute or `~/` path the agent must write before it stops | `Result file: ~/notes/t3.md` |

Each line starts with the exact key, outside code fences. The first occurrence of a key wins.

The plugin's `loom:brief` skill gives Claude these lines and two rules for splitting work into waves.

## The gate

After the first coding agent of a session has stopped, a new wave opens only if `loom test` passed on the tree as it is now. A run during which files change does not count. To open a wave without a pass, for example to send an agent to fix a failing test, run `loom override "<reason>"`. The reason is logged.

## Commands

Claude runs these with its Bash tool.

| Command | Effect |
|---|---|
| `loom test` | Runs the test command and records the result for the gate. A long suite needs a higher Bash `timeout` than the 2-minute default |
| `loom override "<reason>"` | Lets the next wave open without a pass |
| `loom post <FACT\|FAIL\|CLAIM> "<text>"` | Posts one line, at most 500 characters, to the board |
| `loom status` | Shows the wave, running agents, warnings, writes outside `Owns:`, the latest test, the error count and recent board notes |

MCP tools:

| Tool | Arguments | Effect |
|---|---|---|
| `board_post` | `type`, `text`, `session_id`, `agent_id` | Same as `loom post` |
| `board_read` | `session_id`, `agent_id` | A subagent gets unread notes, the main session the latest 20 |
| `wave_status` | `session_id`, `agent_id` | Wave, gate verdict, running agents, warnings, latest test |

An agent sees only board notes posted after it started. Notes are unverified text from other agents.

## How loom knows who is calling

The main session and each subagent are told their session id and agent id when they start. They pass both on every call:

```sh
LOOM_SESSION=<session id> LOOM_AGENT=<agent id> loom status
```

The MCP tools take them as `session_id` and `agent_id`. The main session's agent id is empty. Every `loom` command in a compound shell line needs its own prefix.

A hook compares the ids with the caller's real ones and refuses a call with wrong or missing ids. The refusal states the right values, so the agent can retry. loom never changes a tool call's input, because auto mode refuses calls that a hook has changed.

The hook reads the Bash command text. It cannot see a `loom` run through `bash -c`, a script or `xargs`, so those calls are not verified.

## State and failures

Session state lives in `~/.local/state/loom` (override with `LOOM_STATE`) and is deleted after 14 days without use. If a hook fails, the tool call goes ahead without the check and loom tells the main session once. `loom status` shows the error count.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
