#!/usr/bin/env bash
# Live headless run: builds a fixture repo and drives one `claude -p` session through live_prompt.md.
# Spends the Claude subscription. Artifacts land under the gitignored worktrees/ directory.
# LIVE_NAME, LIVE_PROMPT and LIVE_TIMEOUT select a second run that keeps the first one's artifacts.
set -euo pipefail

plugin=$(cd "$(dirname "$0")/.." && pwd)
w=$(dirname "$plugin")   # the repo's worktrees directory
run=$w/${LIVE_NAME:-live}
fixture=$run-fixture
results=$run-results
probe=$run-probe
export LOOM_STATE=$run-state LOOM_RECORD=$run-record

[[ -e $fixture ]] && { echo "$fixture exists; remove the $run-* directories first" >&2; exit 1; }
mkdir -p "$fixture"/{src/a,src/b,docs,tests,.claude} "$results" "$LOOM_RECORD/probe" "$probe"/{.claude-plugin,hooks}

cd "$fixture"
printf 'A = 1\n' > src/a/x.py
printf 'B = 1\n' > src/b/y.py
printf '# fixture\n' > docs/notes.md
: > tests/__init__.py
printf 'import unittest\n\n\nclass T(unittest.TestCase):\n    def test_sum(self):\n        self.assertEqual(1 + 1, 2)\n' > tests/test_trivial.py
printf '__pycache__/\n' > .gitignore
printf 'test = "python3 -m unittest -q"\n' > .claude/loom.toml
printf '{"worktree": {"baseRef": "head"}, "permissions": {"allow": ["Bash(loom *)"]}}\n' > .claude/settings.json
git init -q
git add -A
git -c user.name=fixture -c user.email=fixture@example.invalid commit -qm fixture

# A second mod, for questions loom's own hooks cannot answer: do toasts reach the engine, and which
# agents does $.agent.list() report. It must not change a tool call: auto mode would refuse it.
printf '{"name": "loomprobe", "version": "0.0.0"}\n' > "$probe/.claude-plugin/plugin.json"
printf '{"modules": ["./register.ts"]}\n' > "$probe/hooks/hooks.json"
cat > "$probe/hooks/register.ts" <<'TS'
import type { EngineInterface, Register } from 'claude-code'

let n = 0

async function note($: EngineInterface, kind: string, data: unknown): Promise<void> {
  const dir = await $.env.get('LOOM_RECORD')
  if (dir) await $.fs.write(`${dir}/probe/${kind}-${await $.clock.now()}-${n++}.json`, JSON.stringify(data))
}

export const register: Register = on => {
  on('ui.toast', async ($, e, next) => {
    await note($, 'toast', e)
    return next(e)
  })
  on('turn.complete', async ($, e, next) => {
    await note($, 'agents', { agentId: e.agentId ?? null, list: await $.agent.list() })
    return next(e)
  })
}
TS

prompt=$(sed "s|@FIXTURE@|$fixture|g; s|@RESULTS@|$results|g" "$plugin/scripts/${LIVE_PROMPT:-live_prompt.md}")

# Drop the caller's Claude Code environment so a run started from inside a session is a fresh one.
# --setting-sources keeps the user's own plugins and hooks out of the recorded payloads.
unset $(compgen -e | grep -E '^(CLAUDE|LOOM_SESSION|LOOM_AGENT)') 2>/dev/null || true
export CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1 CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=1800000
date +%s > "$run-times"
rc=0
timeout "${LIVE_TIMEOUT:-2700}" claude -p --model sonnet --permission-mode auto --setting-sources project,local \
  --plugin-dir "$plugin" --plugin-dir "$probe" --add-dir "$results" \
  --output-format stream-json --verbose --debug-file "$run-debug.log" \
  "$prompt" < /dev/null > "$run-out.jsonl" 2> "$run-err.log" || rc=$?
date +%s >> "$run-times"
echo "$rc" > "$run-exit"
