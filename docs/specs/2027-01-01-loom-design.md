# loom: design

Date: 2027-01-01. Status: draft for owner review, revised after a design review.

loom is a Claude Code plugin that makes parallel subagent work safe to run. It checks each wave of agents for collisions as they are dispatched, refuses to open the next coding wave until the merged tree passes its tests, refuses to let a subagent finish without its result file, warns an agent that writes outside its files, and runs a shared board for research rounds.

Each mechanism was checked against the Claude Code hook and mod documentation before it was adopted.

## Why each part exists

| Part | Problem | Evidence |
|---|---|---|
| Dispatch check | Parallel tasks collide | Concurrent writes were 26.5% of 804 failures; every Lamplit post-merge break (7 of 66 green PR pairs) came from a changed signature, export or input meaning, not from shared files |
| Merged-tree gate | Green branches break once merged | Lamplit, as above |
| Result-file gate | About 4% of subagent runs end with no report | Owner forensics, 2026-11-11; the gate's effect on this rate is untested |
| Ownership warning | Agents write outside their scope | Claim Plane: blocking writes serialized 96.7% of runs with no gain over serial, so loom warns and never blocks |
| Research board | Research workers repeat each other's dead ends | DeLM: removing peer status dropped speedup to 0.82-0.87x (n=2, 10 tasks) |

## Vocabulary

- **Brief**: the prompt main passes to the Agent tool, or the message that resumes an agent.
- **Brief lines**: `Key: value` lines in a brief, outside code fences. loom reads `Owns:`, `Changes exports:`, `Reads:`, `Board:`, `Result file:` and `Deadline:`. The first occurrence of a key wins.
- **Coding agent**: an agent whose brief has a non-empty `Owns:` line, or a nested agent without one whose parent is a coding agent (it inherits the parent's globs). Any other agent is a **research agent**.
- **Wave**: the coding agents running in one session. The first coding agent dispatched by main while no coding agent is running opens wave N; the last running coding agent to stop closes it. Research agents never open, hold or close a wave.
- **Tree digest**: SHA-256 over the `HEAD` commit id, the output of `git diff HEAD --binary`, and the path and content of every untracked, non-ignored file (`git ls-files -o --exclude-standard`). It changes whenever the working tree's content changes, committed or not.

## Brief lines

| Line | Value | Example |
|---|---|---|
| `Owns:` | Comma-separated globs relative to the repo root, in the dialect of Python's `PurePath.full_match` (3.13+): `*` stays within one path segment, `**` spans segments | `Owns: src/board/**, tests/test_board.py` |
| `Changes exports:` | Comma-separated names whose signature, shape or meaning the task changes | `Changes exports: briefs.parse, State.wave` |
| `Reads:` | Comma-separated names the task depends on | `Reads: briefs.parse` |
| `Board:` | `on` or `off`; absent means `off` | `Board: on` |
| `Result file:` | An absolute path or one starting `~/`, backticks allowed, as time-panel accepts | `Result file: ~/notes/t3.md` |
| `Deadline:` | Read by sundial's time-panel; loom only parses it, for the shared fixture | `Deadline: +20m` |

Values are normalised before use: backticks and surrounding whitespace stripped, a leading `./` and a trailing `/` removed from globs, a trailing `()` removed from names. Two names match if they are equal or one is a dotted suffix of the other (`parse` matches `briefs.parse`).

A **near-miss line** is one that looks like a brief line but does not parse: a bullet or bold prefix (`- Owns:`, `**Owns:**`), a lower-case key, or an empty value. loom warns main about each near-miss at dispatch, because a broken `Owns:` line silently turns a coding agent into a research agent.

## Architecture

loom is a mod, like sundial's time-panel: a small TypeScript register module subscribes to Claude Code's mod events and calls a stdlib Python client for anything that touches state. The mod is needed because `agent.spawn` is the only documented event that carries both a new agent's id and its brief, and it also reports resumes, teammates and denied spawns.

| Part | Runs as | Job |
|---|---|---|
| `hooks/register.ts` | Mod module, in process | Subscribes to events, keeps in-memory flags (board active, notice pending, error marker) so most events start no process, and calls the client with a 1.5 s timeout |
| `hooks/client.py` | `python3 -I`, one call per event that has work | Entry point for every state operation; inserts its own directory into `sys.path` so the modules below import under `-I` |
| `loom/briefs.py` | Stdlib module | Brief line reader, value normalisation, near-miss detection, `normalise_path` |
| `loom/state.py` | Stdlib module | Session state, the lock, agent records, waves, test records, board and cursors |
| `loom/git.py` | Stdlib module | Tree digest, worktree toplevel, changed files in a worktree, reachability of an agent's commits |
| `bin/loom` | Shell wrapper on the Bash tool's `PATH` | Runs the uv project for the CLI: `test`, `post`, `status`, `override` |
| MCP server | `uv run`, FastMCP 4.x, stdio | `board_post`, `board_read`, `wave_status` |
| `loom:brief` skill | Skill | Brief template lines, the concurrency rule, the one-time `worktree.baseRef` step |

The client, the CLI and the MCP server all call `state.py`, so validation lives in one place. The uv environment lives under the state root (`UV_PROJECT_ENVIRONMENT`), so a plugin update does not reinstall it. One FastMCP process runs per session; that costs memory on the laptop and is accepted.

### Mod events used

| Event | What loom does |
|---|---|
| `session.start` | Marks agents still `running` from an earlier process as `lost`; prunes session directories older than 14 days |
| `agent.spawn`, before `next` | For a main dispatch that would open a coding wave: evaluates the gate and returns `{deny}` if it fails, so a denied agent leaves no record. Runs the dispatch check and near-miss check and queues their warnings |
| `agent.spawn`, after `next` | Writes the agent record (`running`) with its id, parent, brief lines and start time; on a resume, sets the record back to `running` and replaces `Result file:` if the new message has one |
| `turn.complete` with `agentId` | Marks the agent `stopped` if loom's stop gate has allowed it, otherwise `ended`; closes the wave if it was the last running coding agent |
| `turn.complete` for main | Reconciles with `$.agent.list()`: a `running` agent absent from the list becomes `lost` and may close the wave |
| `classic.SubagentStop` | Result-file gate (below) |
| `tool.call` for `SubagentHandback` | Denies once if the result file is missing or stale |
| `tool.call` for loom's MCP tools and Bash lines that run `loom` | Identity check (below) |
| `classic.SessionStart` in main, `classic.SubagentStart` | Tells the agent its session and agent ids as `additionalContext` |
| `classic.PostToolUse` in a subagent | Ownership warning for Write, Edit and NotebookEdit; board delivery when the board is active |
| `classic.PostToolUse` for `Agent` in main | Delivers queued dispatch warnings to main once; the user sees each warning as a `$.ui.toast` at dispatch |
| `classic.PostToolBatch` in main | Delivers the wave-closed notice and the first-error notice |
| `classic.Stop` in main | Blocks once with a pending wave-closed notice |

A stop or end event for an agent id with no record is ignored: SubagentStop also fires for internal agents and for workflow agents that never passed through `agent.spawn`.

### State

State lives under `LOOM_STATE`, default `~/.local/state/loom`, in `sessions/<session_id>/`. Every part computes this path the same way without Claude Code's help; `CLAUDE_PLUGIN_DATA` is not used, because it is absent from the Bash tool's environment. The session id must be a canonical UUID before it becomes a path component, and an agent id must match `[A-Za-z0-9_@-][A-Za-z0-9_@.-]{0,199}`, the same rules time-panel uses. Directories are created mode 0700, because state holds brief text. Every state and board record carries `"v": 1`; a record with an unknown version is treated as absent and reported as an error.

An agent record keeps its state after it stops: `running`, `stopped` (allowed stop), `ended` (turn ended without an allowed stop) or `lost` (disappeared). Records are never deleted within a session, so a resume finds its agent.

### The lock

All writes to a session take an `fcntl` lock on the session's lock file, polled non-blocking for at most one second. On timeout the operation fails open: it logs the error and does nothing. No subprocess runs while the lock is held; git commands run before the lock is taken. Each mod call to the client has a 1.5 s timeout, as in time-panel.

### Identity for the CLI and MCP server

Only hooks know the session and agent ids, and the MCP server's own session id goes stale after `/clear`. loom checks the ids the model passes and never changes a call's input, because auto mode refuses a call whose input a hook changed after auto mode reviewed it.

- At start, `classic.SessionStart` (main) and `classic.SubagentStart` (each subagent) tell the agent its session id and agent id, empty for main.
- `board_post`, `board_read` and `wave_status` take required `session_id` and `agent_id` arguments. The `tool.call` handler compares them with the ids it knows for the call: a match passes unchanged; a mismatch or a missing value is denied, and the deny reason gives the correct values.
- Every `loom` command in a Bash line must carry `LOOM_SESSION=<id> LOOM_AGENT=<id>` before it, checked the same way. A CLI reached through `bash -c`, a script, `xargs` or an alias is not visible to the hook and runs unverified.
- `loom override` from a subagent is denied.

The server and CLI trust the ids they receive; the hook is the only check.

### The brief reader

`briefs.py` copies time-panel's `brief_lines` and `normalise_path` (`sundial/mods/time-panel/hooks/spawn.py`), widened to loom's keys. loom does not import or call sundial: time-panel may be off, and sundial stays unchanged while its EXP-011 baseline runs. The shared fixture test is described under Tests.

### Cost per event

Measured on the owner's laptop (Python 3.14, median of 30, a quiet machine): bare `python3 -I` takes 17 ms, and with `json`, `re`, `tempfile`, `pathlib` and `fcntl` imported it takes 61 ms. The review measured 33 ms and 47 ms with about 20 agents running.

The register module decides in process whether an event has work, so most tool calls start no Python process at all. A process starts for spawns, stops, writes by coding agents, board delivery while the board is active, and main's batch or stop when a notice is pending. Coding sessions therefore pay about 60 ms per spawn, stop and write; research rounds with the board on also pay it after each tool call.

## How a wave flows

1. **Dispatch.** Main sends a wave's agents in one message. `agent.spawn` runs for each under the session lock. A coding agent's brief is checked against every running coding agent in the wave:
   - **Write overlap**: two globs overlap if a tracked file (`git ls-files`, run before the lock) matches both, or if the literal part before each glob's first wildcard is comparable (one is a prefix of the other) and the literal part after each glob's last wildcard is comparable (one is a suffix of the other). The second rule catches files that do not exist yet without flagging `src/**/*.py` against `src/**/*.ts`.
   - **Contract conflict**: the wave would hold more than one coding agent and at least one has `Changes exports:`. If another agent's `Reads:` names a changed export, the warning names that reader.
   - **Rolling join**: a coding agent joins a wave in which a coding agent has already stopped. The warning says that agent's work is not merged or tested.

   A nested agent that inherits its parent's globs is not checked against its parent. Warnings name both agents and the overlap, are queued, and reach main when the Agent call returns. For a background dispatch that is immediate; for a foreground dispatch it is when the agent finishes, which is a stated limit. The dispatch always proceeds.
2. **Gate.** The gate is evaluated once, when a main dispatch would open a coding wave, and its verdict is stored on the wave. Joins to an open wave are never gated, and nested dispatches are never gated. Once any coding agent has stopped in the session, a new wave opens only if a `loom test` record with exit 0 exists for the current tree digest. Otherwise the spawn is denied with a reason that states the cause (no record, a failing record, or a record for another tree), the wave number, and the exact command: `loom override "<reason>"`. An override writes a token that the next wave-opening dispatch consumes; it covers that whole wave and its reason is logged. The override is also the path for dispatching a fixer when the tree is red. The gated repo is the one holding main's working directory if it has a test command; otherwise it is the repo of the last gated wave that opened (`gate_root`), because main's shell directory moves with `cd` and must not switch the gate off. A denied dispatch does not move it. Main is told which repo the gate applies to on the dispatch that opens a wave and in a deny. Agents dispatched by main record that repo as theirs; a nested agent records its parent's.
3. **During the wave.**
   - After a Write, Edit or NotebookEdit by a coding agent, the path is made relative to the git toplevel of the directory containing it (so worktree paths work) and matched against the agent's globs. A miss returns a warning to that agent and appends a stray-write record.
   - `loom post <FACT|FAIL|CLAIM> "<text>"` or `board_post` appends one entry to `board.jsonl` under the lock. An entry is one line of at most 500 characters; a longer post is refused with the limit in the error.
   - `board-active` is set while any running agent has `Board: on`. Each such agent's cursor is a byte offset into `board.jsonl`, starting at the file's size when the agent spawned. After each of its tool calls, loom reads from the cursor and advances it in one lock hold, skips the agent's own posts, and delivers the oldest 10 unread entries with a count of how many are still waiting. The whole delivery is capped at 8,000 characters. Each entry is framed as an unverified note from a named peer, with the peer's label and scope: its `Owns:` globs, or its task description for a research agent, truncated to 80 characters.
   - Main is a reader only: it gets no pushed entries and reads the board with `board_read` or `loom status`.
4. **Stop.** On `classic.SubagentStop`, loom checks the agent's result file: it must exist, be non-empty, and have been modified after the agent started. If it fails and loom has not yet blocked this agent, loom prints `{"decision": "block", "reason": "Write your result to <path> before you finish."}`, exits 0, and counts the block. Exit 2 is not used: it does not block when its stderr reads like a missing file. loom's own count decides the second attempt, not `stop_hook_active`, which another plugin's stop hook can set first; a second failure is allowed and logged. An agent leaves the running set only on an allowed stop or a `lost` reconciliation. The same check runs as a one-time deny on `SubagentHandback`, because in auto mode the report goes out before SubagentStop fires.
5. **Close.** When the last running coding agent leaves, loom closes the wave and builds a notice: the wave number, each coding agent with its state, any agent whose result file is missing or stale, stray writes (from the write hook, plus a comparison of each agent's worktree changes, `git status --porcelain` and `git diff --name-only` from the merge base of its base and `HEAD`, with its globs (the base is the worktree's HEAD at the agent's spawn, read from its reflog when loom first sees the worktree, and again at close if that read failed, so commits the branch already had are not the agent's; without a reflog it is main's HEAD at spawn), which catches writes made through Bash), and agents whose commits are not reachable from `HEAD` or whose worktree is dirty. The last part is information only, because a squash merge looks like no merge. The notice states facts and what the gate now requires; it does not give orders.
6. **Handback.** SubagentStop output reaches the subagent, not main. The notice reaches main on its next `PostToolBatch`, once, claimed with an atomic rename so parallel handlers cannot both print it. If main ends its turn first, `classic.Stop` blocks once with the notice, which covers the last wave of a session.
7. **Test.** `loom test` runs the `test` command from `.claude/loom.toml` at the repo root and records the wave, the tree digest taken before and after the run, the exit code, the duration and the last 40 lines of output. A run whose digest changed during the run is recorded as not a pass. The repo root is `git rev-parse --show-toplevel` from the working directory, for hooks and CLI alike. The command can point at a remote runner (E2B, Daytona) for heavy suites.

```toml
# .claude/loom.toml
test = "just test"
```

## Errors

- Every handler fails open: on any exception it lets the event proceed, and appends the error type and location, never brief text, to `errors.jsonl` in the state root.
- The first error in a session sets a marker, and main gets one notice on its next batch. `loom status` and `wave_status` show the error count.
- Without `.claude/loom.toml`, the gate is off and main gets one notice per session saying so.
- Unreadable state, or state with an unknown version, is treated as empty and reported as an error. loom loses its checks for that session; it never blocks on bad state.
- A `Result file:` value that `normalise_path` rejects is ignored and reported as a near-miss.

## Limits

- Two sessions in one repo do not see each other's waves.
- If coding agents keep overlapping in time, the wave never closes and the gate never runs; the rolling-join warning is the only signal.
- Dispatch warnings for a foreground agent arrive when it finishes.
- The result-file gate cannot catch a run that produces no stop event; the close notice lists those agents as `lost` or `ended` with their file state.

## MCP tools

| Tool | Input | Returns |
|---|---|---|
| `board_post` | `type` (`FACT`, `FAIL`, `CLAIM`), `text` | The entry id, or the validation error |
| `board_read` | none | For a subagent, its oldest unread entries within the delivery limits (10 entries, 8,000 characters) and how many more wait, advancing its cursor; for main, the latest 20 entries |
| `wave_status` | none | Wave number and gate verdict, running agents with labels, globs and exports, queued warnings, stray writes per agent, the latest test record, the error count |

Every tool also takes the required `session_id` and `agent_id` described under Identity. Subagents inherit MCP tools when their `tools` list is omitted; the live run checks this, and the CLI remains the fallback.

## The `loom:brief` skill

The skill gives main the brief lines and two rules:

- Fan out only when the work is long or splits into disjoint modules. Keep an issue fix or a one-module change in one agent (Claude Code dynamic concurrency: -24 pp on SWE-bench Verified, +14.3 pp on long-horizon LoopsBench).
- A task with `Changes exports:` runs in its own wave.

It also tells main to set `"worktree": {"baseRef": "head"}` in the project's `.claude/settings.json` once, because the default branches worktrees from the remote default branch instead of the current commit. If the build finds that a plugin can ship this setting itself, the plugin does that instead.

## Tests

Unit tests use hook and event payloads recorded by the live run (scrubbed, committed as fixtures), not payloads written from the docs.

| Test | Bug it catches |
|---|---|
| Brief fixture: for each vector in sundial's `brief-vectors.json` (copied, pinned by SHA-256), assert the raw value of each shared key and the normalised result path. When a sundial checkout is present, compare the pinned SHA with sundial's current fixture and fail on a difference | loom and time-panel reading shared keys differently, including after sundial changes |
| Near-miss lines: bullet, bold, lower case, empty `Owns:` | A broken line silently making a coding agent a research agent |
| Glob overlap on a fixture repo: `src/**/*.py` against `src/**/*.ts` (no warning), `src/board/**` against `src/board/new.py` for a file not yet created (warning), a worktree path inside the globs (no stray warning) | Missed collisions, false alarms, worktree paths flagged |
| Lock race, deterministic: the test holds the lock, starts five spawn calls, asserts state is unchanged, releases, asserts five agents in one wave | Lost agents or two waves opened |
| Lock timeout: hold the lock for two seconds, assert the call returns in about one second, logs, and changes nothing | A stalled holder freezing every tool call |
| Wave boundaries: a research agent outliving a coding wave; a denied dispatch; a stop for an unknown id; an agent that goes missing from `$.agent.list()` | A wave held open forever |
| Gate: pass on digest A, edit a file without committing, open a wave (denied); override, then three coding dispatches in one message (all allowed); join after `HEAD` moves (allowed); digest changed during `loom test` (not a pass) | Stale passes, per-dispatch overrides, gated joins |
| Stop gate: no file, stub file older than the agent, another plugin set `stop_hook_active` first | A missed block, a stale file accepted, an endless loop |
| Resume: stopped coding agent resumed after a pass, then writes outside its globs | Resumed agents going untracked |
| Board: three agents, one `Board: off`, 25 unread entries, two concurrent deliveries to one agent | Redelivery, dropped entries, own posts echoed, delivery with the board off |
| Notice: two concurrent batch handlers; main ends its turn with a notice pending | A duplicate or missing notice |
| Live headless run: `claude -p` in a fixture repo runs wave 1 (two coding agents, one with no result file), a board-on research pair, wave 2 denied, `loom test`, wave 2 allowed, one resume, one foreground dispatch, one post through MCP and one through the CLI from a subagent | Event and hook input shapes, MCP tools missing in subagents, identity stamping, the poster receiving its own post. It also records what the docs leave open: SubagentStop for teammates and killed agents, a block after `SubagentHandback`, the hook `cwd` in a worktree, concurrency of PreToolUse within one message |

The live run is required before release and is not part of the per-change suite; it saves each hook's raw input for the fixtures. A benchmark script records per-event cost; it is not an assertion.

## Shipping

- Repo `NovusEdge/loom`, at `~/Projects/loom`, published in the owner's plugin marketplace.
- Enabled per project: `claude plugin enable loom --scope local`.
- v0.1.0 is tagged once the live run passes.
