import { expect, test } from 'claude-code/testing'
import {
  agentSpawn as spawnFx, postToolBatch as batchFx, postToolUseAgent as postUseFx, sessionStart as sessionStartFx,
  sessionStartMain as sessionStartMainFx, stop as stopFx, subagentStart as subagentStartFx,
  subagentStop as subStopFx, toolCall as bashFx, toolCallHandback as handbackFx,
  toolCallMcp as mcpFx, turnComplete as turnFx, turnCompleteMain as mainTurnFx,
} from '../tests/fixtures/recorded/payloads.ts'

// Payloads are recorded from a live run (scripts/live_run.sh); each test overrides only what it is about.
const SID = batchFx.session_id
type Call = { op: string; stdin: any }
type Agent = { id: string; status: string }

// An op whose reply is the string 'timeout' makes process.run throw, as a killed client does.
// `listed: null` makes the agent list unreadable; `stopBlock` is what another plugin answers SubagentStop with.
function engine(on: any, replies: Record<string, unknown> = {}, listed: Agent[] | null = [], stopBlock?: string) {
  const calls: Call[] = []
  on('process.run', (_: unknown, e: any) => {
    const op = String(e.argv.at(-1)); const stdin = JSON.parse(e.init?.stdin ?? '{}')
    calls.push({ op, stdin })
    if (replies[op] === 'timeout') throw new Error('timed out')
    return { value: { exitCode: 0, stdout: JSON.stringify(replies[op] ?? {}), stderr: '' } }
  })
  on('session.id', () => ({ value: SID }))
  on('session.cwd', () => ({ value: '/r' }))
  on('clock.now', () => ({ value: 1000 }))
  on('env.get', () => ({ value: undefined }))
  on('agent.list', () => {
    if (!listed) throw new Error('unavailable')
    return { value: listed.map(a => ({ ...a, description: a.id, type: 'general-purpose' })) }
  })
  on('session.start', (_: unknown, e: any) => ({ cwd: e.cwd }))
  on('turn.complete', () => ({ text: '' }))
  const classic = ['PostToolUse', 'PostToolBatch', 'Stop', 'SubagentStop', 'SessionStart', 'SubagentStart']
  for (const ev of classic) on(`classic.${ev}`, () => (ev === 'SubagentStop' && stopBlock ? { block: stopBlock } : {}))
  return calls
}
const start = ($: any) => $.session.start({ ...sessionStartFx, cwd: '/r' })
const spawn = ($: any, over: object = {}) =>
  $.agent.spawn({ ...spawnFx, tool_use_id: undefined, prompt: 'Owns: src/**', ...over })
// The recorded payload is main's, so a subagent's call adds agent_id.
const used = ($: any, over: object) =>
  $.classic.PostToolUse({ ...postUseFx, tool_name: 'Read', tool_use_id: 'u1', tool_input: {}, ...over })
const batch = ($: any) => $.classic.PostToolBatch(batchFx)
const turnEnd = ($: any, over: object = {}) =>
  $.turn.complete({ ...('agentId' in over ? turnFx : mainTurnFx), ...over })

test('a gate deny refuses the spawn before it starts and records nothing', async ($, on) => {
  const calls = engine(on, { spawn_check: { deny: 'loom: wave 2 is not opened.', warnings: [] } })
  let started = false
  on('agent.spawn', () => { started = true; return { model: 'm', agentId: 'a1' } })
  const r = await spawn($)
  expect(r.deny).toContain('wave 2')
  expect(started).toBe(false)
  expect(calls.some(c => c.op === 'spawn_record')).toBe(false)
})

test('dispatch warnings toast before the agent starts and reach main once, on its next batch', async ($, on) => {
  engine(on, {
    spawn_check: { pending_key: 'k1', warnings: ['loom: overlap', 'loom: contract'], notice: true },
    spawn_record: { coding: true, board: false },
    claim_notice: { texts: ['loom: overlap'] },
  })
  const toasts: string[] = []
  let toastedBeforeStart = 0
  on('ui.toast', (_: unknown, e: any) => { toasts.push(e.text); return { value: undefined } })
  on('agent.spawn', () => { toastedBeforeStart = toasts.length; return { model: 'm', agentId: 'a1' } })
  await spawn($, { tool_use_id: 'tu1' })
  expect(toastedBeforeStart).toBe(2)
  expect(toasts).toEqual(['loom: overlap', 'loom: contract'])
  expect((await batch($)).additionalContext).toEqual(['loom: overlap'])
  const agentCall = await used($, { tool_name: 'Agent', tool_use_id: 'tu1' })
  expect(agentCall.additionalContext ?? []).toEqual([])
})

test('a notice with no warning, such as gate-off, reaches main on its next batch', async ($, on) => {
  engine(on, {
    spawn_check: { pending_key: 'k1', warnings: [], notice: true },
    claim_notice: { texts: ['loom: the gate is off.'] },
  })
  on('agent.spawn', () => ({ model: 'm', agentId: 'a1' }))
  await spawn($)
  expect((await batch($)).additionalContext).toEqual(['loom: the gate is off.'])
})

test('a core deny after the check drops the pending entry', async ($, on) => {
  const calls = engine(on, { spawn_check: { pending_key: 'k1', warnings: [] } })
  on('agent.spawn', () => ({ deny: 'unknown agent type' }))
  await spawn($, { subagentType: 'nope' })
  expect(calls.find(c => c.op === 'spawn_abort')!.stdin).toMatchObject({ pending_key: 'k1' })
})

test('a spawn that starts no local agent drops the pending entry', async ($, on) => {
  const calls = engine(on, { spawn_check: { pending_key: 'k1', warnings: [] } })
  on('agent.spawn', () => ({ model: 'm' }))
  await spawn($)
  expect(calls.map(c => c.op)).toEqual(['spawn_check', 'spawn_abort'])
})

test('a spawn that throws drops the pending entry', async ($, on) => {
  const calls = engine(on, { spawn_check: { pending_key: 'k1', warnings: [] } })
  on('agent.spawn', () => { throw new Error('boom') })
  await spawn($).catch(() => {})
  expect(calls.map(c => c.op)).toEqual(['spawn_check', 'spawn_abort'])
})

test('an agent recorded at spawn has its writes checked and the board delivered to it', async ($, on) => {
  const calls = engine(on, {
    spawn_check: { pending_key: 'k1', warnings: [] },
    spawn_record: { coding: true, board: true },
    write: { warning: 'loom: outside Owns' },
    deliver: { text: 'note from peer' },
  })
  on('agent.spawn', () => ({ model: 'm', agentId: 'a1' }))
  await spawn($)
  const r = await used($, { agent_id: 'a1', tool_name: 'NotebookEdit', tool_input: { notebook_path: '/r/n.ipynb' } })
  const read = await used($, { agent_id: 'a1' })
  expect(r.additionalContext).toEqual(['loom: outside Owns', 'note from peer'])
  expect(read.additionalContext).toEqual(['note from peer'])
  expect(calls.filter(c => c.op === 'write').map(c => c.stdin.path)).toEqual(['/r/n.ipynb'])
})

test('a finished research agent without the board is completed', async ($, on) => {
  const calls = engine(on, { spawn_check: { warnings: [] }, spawn_record: { coding: false, board: false } })
  on('agent.spawn', () => ({ model: 'm', agentId: 'r1' }))
  await spawn($, { prompt: 'look around' })
  await turnEnd($, { agentId: 'r1' })
  expect(calls.find(c => c.op === 'complete')!.stdin.agent_id).toBe('r1')
})

test('after a reload a live research agent without the board is still completed', async ($, on) => {
  // The client names it in neither set, so only the agent list can.
  const calls = engine(on, { session_start: { coding: [], board: [], notice: false } }, [{ id: 'r1', status: 'running' }])
  await start($)
  await turnEnd($, { agentId: 'r1' })
  expect(calls.find(c => c.op === 'complete')?.stdin.agent_id).toBe('r1')
})

test('research-only tool calls start no process', async ($, on) => {
  const calls = engine(on, { session_start: { coding: [], board: [], notice: false } })
  await start($)
  const before = calls.length
  await used($, { agent_id: 'r1', tool_name: 'Write', tool_input: { file_path: '/r/x' } })
  await batch($)
  await turnEnd($, { agentId: 'r1' })
  expect(calls.length).toBe(before)
})

test('an unreadable agent list still reseeds the tracked agents, marking none lost', async ($, on) => {
  const calls = engine(on, { session_start: { coding: ['a1'], board: [], notice: false } }, null)
  await start($)
  await used($, { agent_id: 'a1', tool_name: 'Write', tool_input: { file_path: '/r/x' } })
  expect(calls.find(c => c.op === 'session_start')!.stdin.listed).toBe(null)
  expect(calls.find(c => c.op === 'write')!.stdin.agent_id).toBe('a1')
})

test('the last coding stop makes the next batch claim the notice, once', async ($, on) => {
  const calls = engine(on, {
    session_start: { coding: ['a1'], board: [], notice: false },
    complete: { closed: true, coding: [], board: [] },
    claim_notice: { texts: ['loom: wave 1 closed.'] },
  })
  await start($)
  await turnEnd($, { agentId: 'a1' })
  const b1 = await batch($)
  const b2 = await batch($)
  expect(b1.additionalContext).toEqual(['loom: wave 1 closed.'])
  expect(b2.additionalContext ?? []).toEqual([])
  expect(calls.filter(c => c.op === 'claim_notice').length).toBe(1)
})

test('reconcile lists every live agent, a waiting one included', async ($, on) => {
  const calls = engine(on, { session_start: { coding: ['a1'], board: [], notice: false } }, [
    { id: 'a1', status: 'waiting' }, { id: 'a2', status: 'running' }, { id: 'a3', status: 'completed' },
  ])
  await start($)
  await turnEnd($)
  expect(calls.find(c => c.op === 'reconcile')!.stdin.listed).toEqual(['a1', 'a2'])
})

test('main ending its turn with a notice pending is blocked once', async ($, on) => {
  engine(on, { session_start: { coding: [], board: [], notice: true }, claim_notice: { texts: ['loom: wave 2 closed.'] } })
  await start($)
  const s1 = await $.classic.Stop(stopFx as any)
  const s2 = await $.classic.Stop({ ...stopFx, stop_hook_active: true } as any)
  expect(s1.block).toBe('loom: wave 2 closed.')
  expect(s2.block).toBeUndefined()
})

// Returns the inputs that reached the tool.
function tools(on: any) {
  engine(on)
  const seen: any[] = []
  on('tool.call', (_: unknown, e: any) => { seen.push(e); return { result: {} } })
  return seen
}
const prefix = (agentId: string) => `LOOM_SESSION=${SID} LOOM_AGENT=${agentId}`
const denial = (r: any): string => r.deny ?? (r.isError ? r.text : '')
const run = async ($: any, command: string, agentId?: string) =>
  denial(await $.tool.call({ ...bashFx, command, agentId }))

test('matching ids pass and the tool gets the input unchanged', async ($, on) => {
  const seen = tools(on)
  const command = `cd /r && ${prefix('a3')} /p/bin/loom test 2>&1 | tail; out=$(${prefix('a3')} timeout 60 loom status)`
  await $.tool.call({ ...mcpFx, session_id: SID, agent_id: 'a3', agentId: 'a3' } as any)
  expect(await run($, command, 'a3')).toBe('')
  expect(await run($, `LOOM_SESSION="${SID}" LOOM_AGENT='' loom override "red tree"`)).toBe('')
  expect(seen[0]).toMatchObject({ session_id: SID, agent_id: 'a3', type: mcpFx.type, text: mcpFx.text })
  expect(seen[1].command).toBe(command)
})

test('an MCP call with another agent id, none, or an empty one from a subagent is denied', async ($, on) => {
  const seen = tools(on)
  for (const ids of [{ session_id: SID, agent_id: 'peer' }, { session_id: SID, agent_id: '' }, {},
    { session_id: 'other', agent_id: 'a3' }]) {
    const r = await $.tool.call({ ...mcpFx, ...ids, agentId: 'a3' } as any)
    expect(denial(r)).toContain(`session_id=${SID} and agent_id=a3`)
  }
  const main = await $.tool.call({ ...mcpFx, session_id: SID, agentId: undefined } as any)
  expect(denial(main)).toContain('agent_id=""')
  expect(seen.length).toBe(0)
})

test('every loom command in a shell line has to carry the caller\'s own ids', async ($, on) => {
  const seen = tools(on)
  const ok = prefix('a3')
  for (const command of [
    'loom test', `${ok} loom test; loom status`, `${ok} loom test && echo $(loom status)`, `${ok} loom test\nloom status`,
    `${prefix('peer')} loom post FACT x`, `${prefix('')} loom post FACT x`, `LOOM_SESSION=${SID} loom post FACT x`,
    'env LOOM_AGENT=peer loom post FACT x', `${ok} env -u LOOM_AGENT loom post FACT x`, 'X="a b" /abs/bin/loom status',
    `${ok} LOOM_AGENT=peer loom status`,
  ]) {
    expect(await run($, command, 'a3')).toContain(ok)
  }
  expect(seen.length).toBe(0)
})

test('commands that only mention loom are untouched', async ($, on) => {
  const seen = tools(on)
  const commands = ['loomis run', 'cd /r/loom && ls', 'command -v loom', 'git log --grep loom', 'uv run python -m loom.cli']
  for (const command of commands) expect(await run($, command, 'a3')).toBe('')
  expect(seen.map(e => e.command)).toEqual(commands)
})

test('a subagent may not override the gate', async ($, on) => {
  const seen = tools(on)
  expect(await run($, `${prefix('a3')} loom override "go"`, 'a3')).toContain('only the main session')
  expect(seen.length).toBe(0)
})

test('each agent is told its own ids when it starts', async ($, on) => {
  engine(on)
  const main = await $.classic.SessionStart({ ...sessionStartMainFx, session_id: 's-new', source: 'clear' } as any)
  const sub = await $.classic.SubagentStart({ ...subagentStartFx, agent_id: 'a7' } as any)
  expect(main.additionalContext![0]).toContain('LOOM_SESSION=s-new LOOM_AGENT= loom')
  expect(sub.additionalContext![0]).toContain(`${prefix('a7')} loom`)
})

test('a handback the client refuses does not reach the tool', async ($, on) => {
  engine(on, { handback: { deny: 'Write your result to /n/r.md before you finish.' } })
  let ran = false
  on('tool.call', () => { ran = true; return { result: {} } })
  const r = await $.tool.call({ ...handbackFx, agentId: 'a1' } as any)
  expect((r as any).deny ?? (r as any).text).toContain('/n/r.md')
  expect(ran).toBe(false)
})

test('a failed stop check blocks with the reason', async ($, on) => {
  engine(on, { subagent_stop: { block: 'Write your result to /n/r.md before you finish.' } })
  const r = await $.classic.SubagentStop({ ...subStopFx, agent_id: 'a1', cwd: '/r' } as any)
  expect(r.block).toContain('/n/r.md')
})

test('a stop block keeps the reason another plugin gave', async ($, on) => {
  engine(on, { subagent_stop: { block: 'Write your result file.' } }, [], 'lint failed')
  const r = await $.classic.SubagentStop({ ...subStopFx, agent_id: 'a1', cwd: '/r' } as any)
  expect(r.block).toBe('lint failed\n\nWrite your result file.')
})

test('a timed-out stop check never blocks, is logged, and gives main the error notice', async ($, on) => {
  const calls = engine(on, { subagent_stop: 'timeout', claim_notice: { texts: ['loom: a check failed.'] } })
  const r = await $.classic.SubagentStop({ ...subStopFx, agent_id: 'a1', cwd: '/r' } as any)
  expect(r.block).toBeUndefined()
  expect(calls.find(c => c.op === 'log')!.stdin).toMatchObject({ session_id: SID, op: 'subagent_stop' })
  expect((await batch($)).additionalContext).toEqual(['loom: a check failed.'])
})
