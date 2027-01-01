import type { EngineInterface, Register } from 'claude-code'

// session.start runs again on a reload and reseeds these from the client and the agent list.
let recordedAgents = new Set<string>()
let coding = new Set<string>()
let board = new Set<string>()
let noticePending = false
let recordSeq = 0

// This plugin's own server: another server may have "loom" in its name.
const LOOM_TOOL = /^mcp__plugin_loom_loom__/
const ASSIGNMENT = /^(\w+)=(.*)$/
// Words that may stand before a command without changing the environment it gets.
const SAFE_WORD = /^(env|command|exec|nohup|time|timeout|if|then|elif|else|while|until|do|!|\{|\d+(\.\d+)?[smhd]?|\d*[<>].*)$/
// Words that still run `loom` but can change or strip its environment, so the ids cannot be checked.
const UNSAFE_WORD = /^(-.*|sudo|LOOM_\w+)$/
const WRITE_TOOLS = ['Write', 'Edit', 'NotebookEdit']

// The module loader follows `$` only into top-level function declarations, so these cannot live inside register().
async function client($: EngineInterface, op: string, body: Record<string, unknown>): Promise<any> {
  const argv = ['python3', '-I', `${$.plugin.root}/hooks/client.py`, op]
  try {
    const reply = JSON.parse((await $.process.run(argv, { stdin: JSON.stringify(body), timeoutMs: 1500 })).stdout)
    if (reply?.error) noticePending = true
    return reply
  } catch (err) {
    // The client was killed or printed nothing, so it could not log this itself.
    const entry = { session_id: body.session_id, op, error: (err as Error)?.name ?? 'Error', where: 'register.ts' }
    await $.process.run([...argv.slice(0, -1), 'log'], { stdin: JSON.stringify(entry), timeoutMs: 1500 })
      .then(() => { noticePending = true }, () => {})
    return undefined
  }
}

// For LOOM_RECORD: saves raw event inputs, which become the test fixtures.
async function record($: EngineInterface, event: string, e: unknown): Promise<void> {
  const dir = await $.env.get('LOOM_RECORD')
  if (!dir) return
  void $.fs.write(`${dir}/${event}-${await $.clock.now()}-${recordSeq++}.json`, JSON.stringify(e)).catch(() => {})
}

function adopt(reply: any): void {
  if (Array.isArray(reply?.coding)) coding = new Set(reply.coding)
  if (Array.isArray(reply?.board)) board = new Set(reply.board)
  for (const id of [...coding, ...board]) recordedAgents.add(id)
  if (reply?.closed || reply?.notice) noticePending = true
}

// undefined when the list cannot be read: the client marks every unlisted agent lost, so an empty list would close the wave.
async function listedRunning($: EngineInterface): Promise<string[] | undefined> {
  try {
    // A `waiting` agent is still alive: it holds for its own background work or a plan approval.
    return (await $.agent.list()).filter(a => ['pending', 'running', 'waiting'].includes(a.status)).map(a => a.id)
  } catch {
    return undefined
  }
}

async function claimNotices($: EngineInterface, sid: string): Promise<string[]> {
  // Cleared before the call so that a failed claim can set it again.
  noticePending = false
  return (await client($, 'claim_notice', { session_id: sid }))?.texts ?? []
}

const withContext = <R extends { additionalContext?: string[] }>(r: R, lines: string[]): R =>
  lines.length ? { ...r, additionalContext: [...(r.additionalContext ?? []), ...lines] } : r

const unquote = (word: string) => word.replace(/["'\\]/g, '')

type LoomCall = { env: Record<string, string>; args: string[]; isOpaque: boolean }

// Every `loom` command in a shell line. `bash -c`, scripts, `xargs` and aliases are not seen, so they run unchecked.
// Quotes do not protect a separator: a false deny costs one retype, a false pass forges identity.
function loomCalls(command: string): LoomCall[] {
  const calls: LoomCall[] = []
  for (const segment of command.replace(/\\\n/g, '').split(/[;&|\n`()]/)) {
    const words: string[] = segment.match(/(?:[^\s"']|"[^"]*"|'[^']*')+/g) ?? []
    const env: Record<string, string> = {}
    let isOpaque = false
    for (const [i, word] of words.entries()) {
      const assigned = ASSIGNMENT.exec(word)
      if (assigned) {
        env[assigned[1]!] = unquote(assigned[2]!)
      } else if (/(^|\/)loom$/.test(unquote(word))) {
        calls.push({ env, isOpaque, args: words.slice(i + 1).map(unquote) })
        break
      } else if (word === '-v' && words[i - 1] === 'command') {
        break // `command -v loom` only looks the name up.
      } else if (UNSAFE_WORD.test(word)) {
        isOpaque = true
      } else if (!SAFE_WORD.test(word)) {
        break
      }
    }
  }
  return calls
}

// `agentId` is undefined on the main loop, whose LOOM_AGENT is empty.
function shellDeny(command: string, sid: string, agentId: string | undefined): string | undefined {
  for (const call of loomCalls(command)) {
    if (agentId !== undefined && call.args.find(a => !a.startsWith('-')) === 'override') {
      return 'loom: only the main session may run `loom override`.'
    }
    if (call.isOpaque || call.env.LOOM_SESSION !== sid || call.env.LOOM_AGENT !== (agentId ?? '')) {
      return `loom: start each loom command with \`LOOM_SESSION=${sid} LOOM_AGENT=${agentId ?? ''} loom\`. ` +
        'Every `loom` in the line needs it (quoted text after ; & | ( or a newline counts), with no flags or sudo before it.'
    }
  }
  return undefined
}

const identityNote = (sid: string, agentId: string) =>
  `loom: your session_id is ${sid} and your agent_id is ${agentId || 'empty (you are the main session)'}. ` +
  `Pass session_id="${sid}" and agent_id="${agentId}" to every loom MCP tool, and start every loom shell command with ` +
  `\`LOOM_SESSION=${sid} LOOM_AGENT=${agentId} loom\`.`

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await record($, 'session.start', e)
    const listed = await listedRunning($)
    // A research agent without the board is in neither of the client's sets, so a reload remembers every live id.
    recordedAgents = new Set(listed)
    // null: the client returns its sets and marks nothing lost.
    adopt(await client($, 'session_start', { session_id: await $.session.id(), cwd: e.cwd, listed: listed ?? null }))
    return next(e)
  })

  // The model has to pass these ids itself: tool.call checks them and never rewrites the input.
  on('classic.SessionStart', async ($, e, next) => {
    await record($, 'classic.SessionStart', e)
    return withContext(await next(e), [identityNote(e.session_id, e.agent_id ?? '')])
  })

  on('classic.SubagentStart', async ($, e, next) => {
    await record($, 'classic.SubagentStart', e)
    return withContext(await next(e), [identityNote(e.session_id, e.agent_id)])
  })

  on('agent.spawn', async ($, e, next) => {
    await record($, 'agent.spawn', e)
    const sid = await $.session.id()
    const base = {
      session_id: sid, cwd: e.cwd ?? (await $.session.cwd()), parent_agent_id: e.parentAgentId ?? null,
      resume_agent_id: e.resume?.agentId ?? null, prompt: e.prompt, description: e.description, is_teammate: e.isTeammate === true,
    }
    const check = await client($, 'spawn_check', base)
    // `notice: true` means the client filed something for main, which its next batch claims.
    adopt(check)
    if (check?.deny) return { deny: check.deny }
    // Toast here, not at PostToolUse: that runs only when a foreground agent has already finished.
    for (const warning of check?.warnings ?? []) $.ui.toast(warning, { timeoutMs: 30_000 })
    const spawnedMs = await $.clock.now()
    let agentId: string | undefined
    let r
    try {
      r = await next(e)
      if (r.deny === undefined) agentId = r.agentId ?? e.resume?.agentId
    } finally {
      // No local agent started (denied, threw, or a remote workflow agent), and a leftover entry holds the wave open.
      if (!agentId && check?.pending_key) {
        await client($, 'spawn_abort', { session_id: sid, pending_key: check.pending_key })
        // The abort can close the wave, which files the close notice.
        noticePending = true
      }
    }
    if (!agentId) return r
    const rec = await client($, 'spawn_record', { ...base, pending_key: check?.pending_key, agent_id: agentId, spawned_ms: spawnedMs })
    if (typeof rec?.coding === 'boolean') recordedAgents.add(agentId)
    if (rec?.coding) coding.add(agentId)
    if (rec?.board) board.add(agentId)
    return r
  })

  on('turn.complete', async ($, e, next) => {
    await record($, 'turn.complete', e)
    const r = await next(e)
    if (e.agentId) {
      if (recordedAgents.has(e.agentId)) {
        adopt(await client($, 'complete', { session_id: await $.session.id(), agent_id: e.agentId, reason: e.reason }))
      }
    } else if (coding.size) {
      const listed = await listedRunning($)
      if (listed) adopt(await client($, 'reconcile', { session_id: await $.session.id(), listed }))
    }
    return r
  })

  on('classic.SubagentStop', async ($, e, next) => {
    await record($, 'classic.SubagentStop', e)
    const r = await next(e)
    const reply = await client($, 'subagent_stop', { session_id: e.session_id, agent_id: e.agent_id, cwd: e.cwd })
    return reply?.block ? { ...r, block: [r.block, reply.block].filter(Boolean).join('\n\n') } : r
  })

  on('tool.call', async ($, e, next) => {
    await record($, 'tool.call', e)
    if (e.agentId && String(e.tool) === 'SubagentHandback') {
      const reply = await client($, 'handback', { session_id: await $.session.id(), agent_id: e.agentId })
      return reply?.deny ? { deny: reply.deny } : next(e)
    }
    // Only this event names the calling agent; classic.PreToolUse has no agent id.
    // The input is never rewritten: auto mode refuses a call a hook changed.
    if (LOOM_TOOL.test(e.tool)) {
      const sid = await $.session.id()
      const agentId = e.agentId ?? ''
      const claimed = e as { session_id?: unknown; agent_id?: unknown }
      if (claimed.session_id !== sid || claimed.agent_id !== agentId) {
        return { deny: `loom: pass session_id=${sid} and agent_id=${agentId || '""'}` }
      }
    } else if ((e.tool === 'Bash' || e.tool === 'Monitor') && e.command) {
      const deny = shellDeny(e.command, await $.session.id(), e.agentId)
      if (deny) return { deny }
    }
    return next(e)
  })

  on('classic.PostToolUse', async ($, e, next) => {
    await record($, 'classic.PostToolUse', e)
    const r = await next(e)
    const lines: string[] = []
    const aid = e.agent_id
    if (aid) {
      if (coding.has(aid) && WRITE_TOOLS.includes(e.tool_name)) {
        const input = e.tool_input as { file_path?: string; notebook_path?: string }
        const reply = await client($, 'write', { session_id: e.session_id, agent_id: aid, path: input.file_path ?? input.notebook_path })
        if (reply?.warning) lines.push(reply.warning)
      }
      if (board.has(aid)) {
        const reply = await client($, 'deliver', { session_id: e.session_id, agent_id: aid })
        if (reply?.text) lines.push(reply.text)
      }
    }
    return withContext(r, lines)
  })

  on('classic.PostToolBatch', async ($, e, next) => {
    await record($, 'classic.PostToolBatch', e)
    const r = await next(e)
    if (e.agent_id || !noticePending) return r
    return withContext(r, await claimNotices($, e.session_id))
  })

  on('classic.Stop', async ($, e, next) => {
    await record($, 'classic.Stop', e)
    const r = await next(e)
    if (e.agent_id || !noticePending) return r
    const texts = await claimNotices($, e.session_id)
    return texts.length ? { ...r, block: texts.join('\n\n') } : r
  })
}
