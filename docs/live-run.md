# Live headless run

One `claude -p` session driven by `scripts/live_run.sh` and `scripts/live_prompt.md`, 2027-01-01: Claude Code 2.1.355, Sonnet 5.6, `--permission-mode auto`, user settings and plugins excluded. Eight agents plus one resume, 235 s of wall time. `claude` exited 1 because auto mode refused some of loom's calls (first finding below).

**loom does not work as designed in auto mode.** Every rewritten MCP call was refused, and so was one rewritten `loom` command.

## Assertions

| Assertion | Result | Evidence |
|---|---|---|
| Every hook in Task 4's table fired with the fields the code reads | Pass | All eight events were recorded. Main's `agent.spawn` has no `parentAgentId`, `isTeammate` or `cwd` (the code defaults all three). Nested dispatch and NotebookEdit were not exercised. |
| The result-file block reached the agent and it then wrote the file | Pass | Handback denied, second handback blocked by SubagentStop, file written, third handback delivered. |
| Wave 2 denied with cause and override command, allowed after `loom test` | Pass | Deny: "No `loom test` record exists for this tree ... or `loom override "<reason>"`". The same brief was accepted after the test, verdict `pass`. |
| Board entries carry the poster's agent id for MCP and CLI posts | **Fail** | CLI posts carry it. No MCP post happened: auto mode refused all four `board_post` and `board_read` calls. |
| No agent received its own post | Pass | Each reader was delivered only the other's note. |
| MCP tools are available inside subagents | Pass | Both readers loaded and called them (the calls were then refused). |
| The `tool.call` identity rewrite passes schema validation | **Fail** | No rewritten MCP call reached the server. |
| Hidden identity keys would pass | No | The run could not show it (auto mode refused the probe call). Checked offline: the server rejects an unknown key (`unexpected_keyword_argument`, `additionalProperties: false`). |
| Background overlap: warning in main's context before the second agent's first write | Pass | Warning at 02:16:11, delta's first write about 50 s later. |
| Foreground overlap: warning reaches main after the agent finished | Pass | echo wrote at 02:16:15, main got the warning at 02:16:18 with the Agent result. |

## Findings for the fix wave

1. **Auto mode refuses calls whose input a hook changed.** The message is "a hook changed this call's input after auto mode reviewed it". It hit 5 of 5 rewritten MCP calls (4 board calls, 1 `wave_status`) and 1 of 5 rewritten `loom` Bash commands. The `wave_status` call was also changed by the test's own probe mod; the four board calls were changed by loom alone. For the Bash refusal, Claude Code told the model to reissue the command with the `LOOM_SESSION=... LOOM_AGENT=` prefix typed out. loom does not match an already prefixed command, so the model's own values are then trusted.
2. **The env prefix covers only the first command.** `loom test; ...; loom status` failed on the second with "LOOM_SESSION is not set".
3. **Finished research agents without `Board: on` stay `running` in `loom status`.** `complete` is sent only for coding and board agents, so the killed agent and the finished named agent were still listed.
4. **Main sees each Agent dispatch warning twice**, once on the Agent result and once in the next batch's notice.
5. **A resumed agent keeps its old strays.** The wave 2 close notice listed alpha's wave 1 write to `docs/stray.md` again.
6. A resume dispatches through SendMessage, so its `pendingWarnings` entry is never read (main still gets the notice).

## Open questions

| Question | Observation |
|---|---|
| SubagentStop for killed agents | Does not fire. `turn.complete` fires with `reason: "aborted"`, and `$.agent.list()` reports `killed`. |
| SubagentStop for teammates | Not answered. A named agent in headless mode did not set `isTeammate`; it stopped like any subagent and was listed `idle` afterwards. |
| A block after SubagentHandback | SubagentStop runs inside the handback call. A block means the report is not delivered, the agent continues, and the next stop has `stop_hook_active: true`. |
| Hook `cwd` in a worktree | SubagentStop carries the worktree path. `agent.spawn` carries no `cwd`, even with `isolation: "worktree"`. |
| `agent.spawn` hooks for one message | Concurrent: four hooks entered in the same millisecond. One wave opened with both coding agents. |
| `turn.complete` and `SubagentStop` order | `turn.complete` came after `SubagentStop` for every agent that had both, by about 0.2 s. |

## Review-list checks

| Check | Observation |
|---|---|
| Does `Bash(loom *)` still match after the env-prefix rewrite | No. Tested in the identity rerun below. |
| Does the collision warning reach the owner as a toast | The toast was emitted (`ui_toast` events from loom in the stream). A headless run cannot show whether it is seen on screen. |
| First-install `uv sync` within the MCP startup timeout | Yes. The server connected in 6.7 s of a 30 s limit with a fresh venv and a warm uv cache. A separate sync with an empty cache took 5.6 s. |

## Fixtures

`tests/fixtures/recorded/payloads.ts` is written by `scripts/scrub.py <record dir> <fixture repo>`. It is a `.ts` module because `claude plugin test` cannot import JSON. Every string outside a short list of structural keys is replaced, and `tool_response` is emptied.

The recorded payloads replaced the hand-written ones in `hooks/register.test.ts`, with no shape bug and no module change. The payloads in `tests/test_waves.py` and `tests/test_integration.py` are client requests that `register.ts` builds, not hook events, so they stay hand-written.

## Identity rerun

Run after the fix wave (loom checks the ids the model passes and never changes a call's input), 2027-01-01, same Claude Code, model and flags, 82 s, exit 0:

    LIVE_NAME=idrun LIVE_PROMPT=live_prompt_identity.md LIVE_TIMEOUT=1500 scripts/live_run.sh

Main plus two board-on research agents. The evidence is in `idrun-out.jsonl`, `idrun-record/` and `idrun-state/` under the worktrees directory.

| Assertion | Result | Evidence |
|---|---|---|
| The id note reached main and the subagents at start | Pass | `classic.SessionStart` and both `classic.SubagentStart` were recorded. Neither the prompt nor the briefs contain an id, and all three agents passed the right ids on their first call. Each quoted the note. |
| All MCP loom calls succeed in auto mode | Pass | `wave_status`, 2 `board_post` and 1 `board_read` returned results with no deny and no retry. |
| Every `loom` Bash call succeeds in auto mode | Pass | 2 `loom post` and 1 `loom status`, each typed with the prefix by the model. |
| Board entries carry the real poster ids | Pass | The 4 entries in `board.jsonl` carry the two agents' ids, MCP and CLI posts alike. |
| A wrong id is denied with the right one | Pass | `board_read` with `agent_id: "wrong-agent-id"`: `loom: pass session_id=<sid> and agent_id=""`. |
| No call input was changed | Pass | For all 7 loom calls that ran, the `PostToolUse` `tool_input` equals the input the model sent. The run has no "a hook changed this call's input" message. |

The prompt pointed the agents at "the command form loom gave you at start", so the run does not show whether an agent that is only told to run `loom post` adds the prefix unprompted. Without it the call is denied and the deny states the form.

### Allow rules in default mode

`claude -p --permission-mode default --setting-sources project,local`, one rule per session through `--settings`, with a stub `loom` on PATH.

| Allow rule | `LOOM_SESSION=abc LOOM_AGENT= loom status` | same with `LOOM_AGENT=a1b2` | `loom status` | `LOOM_SESSION=abc LOOM_AGENT= touch f loom x` | `LOOM_SESSION=abc touch f loom x` |
|---|---|---|---|---|---|
| none | asks | asks | asks | not run | not run |
| `Bash(loom *)` | asks | asks | runs | not run | not run |
| `Bash(LOOM_SESSION=* loom *)` | runs | runs | asks | **runs** | **runs** |
| `Bash(LOOM_SESSION=* LOOM_AGENT=* loom *)` | runs | runs | asks | **runs** | asks |

Both wildcard rules match loom's commands, but `*` also spans spaces, so each one lets any command through if `loom` appears later in it. loom's hook does not deny those, because the command word is not `loom`. Neither rule is safe to recommend. With `Bash(loom *)` alone, default mode asks for each prefixed `loom` command.
