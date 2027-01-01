"""Dispatch check, merged-tree gate, agent lifecycle and close notice. Standard library only."""

import json
import os
import time
import uuid
from collections.abc import Callable

from loom import briefs, git, overlap, state

# A spawn's client can be killed or register.ts can fail before it records or aborts the spawn.
PENDING_TTL_MS = 60_000
# All git work of one hook op. The client is killed at 1.5 s, which also covers Python startup and the lock.
HOOK_GIT_S = 0.8


def _now_ms() -> int:
    return int(time.time() * 1000)


def _has_test(root: str | None, session_id: str) -> bool:
    if not root:
        return False
    try:
        config = state.repo_config(root)
    except (OSError, ValueError) as e:
        # A broken config turns the gate off; it must not take the dispatch check or the notice with it.
        state.log_error(e, "repo_config", session_id)
        return False
    return bool(config and config.get("test"))


def _main_root(cwd: str, gate_root: str | None, session_id: str) -> tuple[str | None, bool, str | None]:
    """(root, has_test, cwd_root) for a main dispatch. Main's cwd is wherever its shell last `cd`-ed, so a
    cwd without a test command must not switch off a gate the session already applies."""
    cwd_root = git.toplevel(cwd)
    if _has_test(cwd_root, session_id):
        return cwd_root, True, cwd_root
    if _has_test(gate_root, session_id):
        return gate_root, True, cwd_root
    return cwd_root, False, cwd_root


def _nested_root(cwd: str, parent: dict | None) -> str | None:
    """A nested agent works where its parent does; its cwd is main's, which may be another repo."""
    return parent["repo_root"] if parent else git.toplevel(cwd)


def _open_wave(doc: dict) -> dict | None:
    return doc["waves"][-1] if doc["waves"] and doc["waves"][-1]["closed_ms"] is None else None


def _drop_stale_pending(doc: dict) -> None:
    cutoff = _now_ms() - PENDING_TTL_MS
    doc["pending"] = {k: p for k, p in doc["pending"].items() if p.get("ms", 0) > cutoff}


def _wave_done(doc: dict, wave: dict) -> bool:
    _drop_stale_pending(doc)
    members_running = any(doc["agents"].get(a, {}).get("state") == "running" for a in wave["members"])
    pending = any(p["wave"] == wave["n"] for p in doc["pending"].values())
    return not members_running and not pending


def _finished_wave(doc: dict) -> dict | None:
    """The open wave, if nothing holds it. A wave that nobody joined is removed: it must not burn an override."""
    wave = _open_wave(doc)
    if not wave or not _wave_done(doc, wave):
        return None
    if wave["members"]:
        return wave
    doc["waves"].pop()
    doc["warnings"] = [w for w in doc["warnings"] if w["wave"] != wave["n"]]
    if wave["override_reason"] is not None:
        doc["override"] = wave["override_reason"]
    return None


def _running_ids(doc: dict, flag: str) -> list[str]:
    return [r["agent_id"] for r in state.running(doc) if r[flag]]


def gate_verdict(doc: dict, digest: str | None, has_config: bool) -> tuple[bool, str]:
    """(True, verdict word) or (False, deny text). A None digest (git could not read the tree) never passes."""
    if not has_config:
        return True, "off"
    if not doc["coding_stopped"]:
        return True, "first"
    if doc["override"]:
        return True, "override"
    record = next((t for t in reversed(doc["tests"]) if digest and t["digest_before"] == digest), None)
    if record and record["exit"] == 0 and record["digest_after"] == digest:
        return True, "pass"
    if digest is None:
        cause = "Git could not read the tree"
    elif record and record["exit"] != 0:
        cause = f"The latest `loom test` on this tree did not pass (exit {record['exit']})"
    elif record:
        cause = "The latest `loom test` on this tree changed files while it ran"
    elif doc["tests"]:
        cause = "The last `loom test` ran on another tree; files changed since"
    else:
        cause = "No `loom test` record exists for this tree"
    n = len(doc["waves"]) + 1
    return False, (f"loom: wave {n} is not opened. {cause}. Run `loom test` on the merged tree, "
                   f"or `loom override \"<reason>\"` to open wave {n} without a pass.")


def _near_miss_warnings(prompt: str, description: str, lines: dict[str, str]) -> list[str]:
    found = briefs.near_misses(prompt)
    result_file = lines.get("Result file")
    if result_file and briefs.normalise_path(result_file) is None:
        found.append(f"Result file: {result_file}")
    warnings = []
    for line in found:
        if line.lower().lstrip("-*+_ ").startswith("result file"):
            effect = "loom ignores this result file."
        else:
            effect = "Without a valid Owns: line the agent is a research agent and loom does not check its writes."
        warnings.append(f'loom: the brief for "{description}" has a line that looks like a brief line '
                        f'but does not parse: "{line}". {effect}')
    return warnings


def _claim(lines: dict[str, str], prior: dict | None, parent: dict | None) -> dict | None:
    """What a coding agent claims: its own lines, else its earlier record's, else its parent's globs. None: research."""
    prior = prior if prior and prior["coding"] else None
    globs = briefs.split_globs(lines.get("Owns", ""))
    inherited = False
    if not globs and prior:
        globs, inherited = prior["globs"], prior["inherited"]
    elif not globs and parent and parent["coding"]:
        globs, inherited = parent["globs"], True
    if not globs:
        return None
    names = {}
    for field, key in (("exports", "Changes exports"), ("reads", "Reads")):
        names[field] = briefs.split_names(lines[key]) if key in lines else (prior or {}).get(field, [])
    return {"globs": globs, "inherited": inherited, **names}


def _collisions(new: dict, other: dict, tracked: list[str]) -> list[str]:
    out = []
    hit = overlap.first_overlap(new["globs"], other["globs"], tracked)
    if hit:
        out.append(f'loom: "{new["label"]}" and "{other["label"]}" may write the same files: '
                   f"{hit[0]} overlaps {hit[1]}.")
    for changer, peer in ((new, other), (other, new)):
        if not changer["exports"]:
            continue
        text = (f'loom: "{changer["label"]}" changes exports {", ".join(changer["exports"])} '
                f'while "{peer["label"]}" runs in the same wave.')
        read = [r for r in peer["reads"] if any(briefs.names_match(r, x) for x in changer["exports"])]
        if read:
            text += f' "{peer["label"]}" reads {", ".join(read)}.'
        out.append(text)
    return out


def _wave_warnings(doc: dict, wave: dict | None, entry: dict, tracked: list[str]) -> list[str]:
    """Check `entry` against every other coding agent running or pending, before it is added to pending."""
    own_ids = {entry["resume_agent_id"]}
    if entry["inherited"]:
        own_ids.add(entry["parent_agent_id"])
    own_ids.discard(None)
    peers = [r for r in state.running(doc)
             if r["coding"] and r["wave"] == entry["wave"] and r["agent_id"] not in own_ids]
    _drop_stale_pending(doc)
    peers += [p for p in doc["pending"].values()
              if p["wave"] == entry["wave"] and p["resume_agent_id"] not in own_ids]
    warnings = [text for peer in peers for text in _collisions(entry, peer, tracked)]
    if not wave:
        return warnings
    stopped = [doc["agents"][a] for a in wave["members"]
               if a != entry["resume_agent_id"] and doc["agents"][a]["state"] != "running"]
    if stopped:
        wave["stopped_before_join"] = sorted({*wave["stopped_before_join"], *(r["agent_id"] for r in stopped)})
        names = ", ".join(f'"{r["label"]}"' for r in stopped)
        warnings.append(f'loom: "{entry["label"]}" joins wave {wave["n"]} after {names} stopped; '
                        "that work is not merged or tested.")
    return warnings


def _tell_main(session_id: str, warnings: list[str]) -> None:
    if warnings:
        # One file per spawn: a shared name would keep only the last spawn's warnings.
        state.put_notice(session_id, f"warn-{uuid.uuid4().hex}", "\n".join(warnings))


def spawn_check(req: dict) -> dict:
    sid, resume_id, parent_id = req["session_id"], req.get("resume_agent_id"), req.get("parent_agent_id")
    description = req.get("description") or ""
    lines = briefs.brief_lines(req["prompt"])
    warnings = _near_miss_warnings(req["prompt"], description, lines)
    snapshot = state.read(sid)
    claim = _claim(lines, snapshot["agents"].get(resume_id), snapshot["agents"].get(parent_id))
    if not claim:
        _tell_main(sid, warnings)
        return {"warnings": warnings, "notice": bool(warnings)}

    # Only a leaked pending entry leaves a finished wave open. Close it here, or this dispatch joins it ungated.
    wave = _open_wave(snapshot)
    closed = False
    if wave and _wave_done(snapshot, wave):
        closed, snapshot = _change_and_close(sid, lambda doc: None)

    # git runs here because no subprocess may run while the lock is held.
    is_main = parent_id is None
    moved = None
    if is_main:
        root, has_test, cwd_root = _main_root(req["cwd"], snapshot["gate_root"], sid)
        if has_test and root != cwd_root:
            moved = f"loom: main's directory is {cwd_root or req['cwd']}; the gate still applies to {root}."
    else:
        root, has_test = _nested_root(req["cwd"], snapshot["agents"].get(parent_id)), False
    # The digest is read only to open a wave: it hashes the whole diff and every untracked file.
    needs_digest = bool(root) and is_main and not _open_wave(snapshot)
    digest = git.tree_digest(root) if needs_digest else None
    tracked = git.tracked_files(root) if root else []

    key = uuid.uuid4().hex
    gate_off = False
    while True:
        with state.locked(sid) as doc:
            wave = _open_wave(doc)
            # The wave in the snapshot closed in the meantime: read the digest without the lock, then retry.
            if wave or not (root and is_main) or needs_digest:
                if not wave and is_main:
                    allowed, verdict = gate_verdict(doc, digest, has_test)
                    if not allowed:
                        # Without the repo, main would run `loom test` in the directory it is in now.
                        deny = f"{verdict}\n{moved}" if moved else verdict
                        return {"deny": deny, "warnings": [], "notice": closed}
                    wave = {"n": len(doc["waves"]) + 1, "opened_ms": _now_ms(), "closed_ms": None,
                            "verdict": verdict,
                            "override_reason": doc["override"] if verdict == "override" else None,
                            "members": [], "stopped_before_join": []}
                    doc["waves"].append(wave)
                    if has_test:
                        doc["gate_root"] = root
                    # Once per wave: joins would repeat it for every agent.
                    if moved:
                        warnings.append(moved)
                    if verdict == "override":
                        doc["override"] = None
                    if not has_test and not doc["gate_off_noticed"]:
                        state.put_notice(sid, "gate-off", "loom: .claude/loom.toml has no test command, "
                                                          "so the gate is off for this repo.")
                        doc["gate_off_noticed"] = gate_off = True
                # A nested dispatch with no open wave stays outside any wave: opening one here would skip the gate.
                entry = {"wave": wave["n"] if wave else None, "label": description, **claim,
                         "parent_agent_id": parent_id, "resume_agent_id": resume_id, "ms": _now_ms(),
                         "repo_root": root}
                found = _wave_warnings(doc, wave, entry, tracked)
                doc["warnings"] += [{"wave": entry["wave"], "text": text} for text in found]
                doc["pending"][key] = entry
                break
        needs_digest = True
        digest = git.tree_digest(root)
    warnings += found
    _tell_main(sid, warnings)
    return {"pending_key": key, "warnings": warnings, "notice": bool(warnings) or gate_off or closed}


def spawn_record(req: dict) -> dict:
    sid = req["session_id"]
    agent_id = state.check_agent_id(req["agent_id"])
    resume_id, parent_id = req.get("resume_agent_id"), req.get("parent_agent_id")
    lines = briefs.brief_lines(req["prompt"])
    result_file = briefs.normalise_path(lines.get("Result file", ""))
    snapshot = state.read(sid)
    prior = snapshot["agents"].get(resume_id)
    # The repo the wave was gated and collision-checked on; resolved again only if spawn_check left nothing.
    checked = snapshot["pending"].get(req.get("pending_key"))
    if prior:
        root = prior["repo_root"]
    elif checked:
        root = checked["repo_root"]
    elif parent_id is None:
        root = _main_root(req["cwd"], snapshot["gate_root"], sid)[0]
    else:
        root = _nested_root(req["cwd"], snapshot["agents"].get(parent_id))
    base_head = git.head(root) if root else None
    with state.locked(sid) as doc:
        claim = doc["pending"].pop(req.get("pending_key"), None)
        rec = doc["agents"].get(agent_id) if resume_id else None
        wave = _open_wave(doc)
        if not claim:
            # spawn_check timed out or was killed, and the brief still says what this agent owns.
            claim = _claim(lines, doc["agents"].get(resume_id), doc["agents"].get(parent_id))
            if claim:
                claim["wave"] = wave["n"] if wave else None
        if rec:
            rec.update(state="running", started_ms=req["spawned_ms"], blocks=0, stop_allowed=False,
                       handback_denied=False, result_file=result_file or rec["result_file"])
            if "Board" in lines:
                rec["board"] = briefs.board_on(lines["Board"])
            if claim:
                if claim["wave"] != rec["wave"]:
                    # Strays and worktree belong to the earlier wave's notice.
                    rec.update(strays=[], worktree=None, worktree_base=None, base_head=base_head)
                rec.update(coding=True, globs=claim["globs"], inherited=claim["inherited"],
                           exports=claim["exports"], reads=claim["reads"], wave=claim["wave"])
        else:
            claimed = claim or {"globs": [], "inherited": False, "exports": [], "reads": [], "wave": None}
            board_log = state.session_dir(sid) / "board.jsonl"
            rec = state.new_agent(
                agent_id=agent_id, parent_agent_id=parent_id, label=req.get("description") or "",
                coding=bool(claim), globs=claimed["globs"], inherited=claimed["inherited"],
                exports=claimed["exports"], reads=claimed["reads"], wave=claimed["wave"],
                board=briefs.board_on(lines.get("Board")), result_file=result_file,
                started_ms=req["spawned_ms"], repo_root=root, base_head=base_head,
                is_teammate=bool(req.get("is_teammate")),
                cursor=board_log.stat().st_size if board_log.exists() else 0)
            doc["agents"][agent_id] = rec
        if claim and wave and claim["wave"] == wave["n"] and agent_id not in wave["members"]:
            wave["members"].append(agent_id)
    return {"coding": rec["coding"], "board": rec["board"]}


def spawn_abort(req: dict) -> dict:
    # Members that all stopped while this spawn was pending still get their notice.
    _change_and_close(req["session_id"], lambda doc: doc["pending"].pop(req.get("pending_key"), None))
    return {}


def _agent_line(rec: dict) -> str:
    line = f'- {rec["agent_id"]} "{rec["label"]}" ({", ".join(rec["globs"])}): {rec["state"]}'
    file_state = state.result_file_state(rec)
    if file_state not in (None, "ok"):
        line += f"; result file {rec['result_file']} is {file_state}"
    return line


def _diff_base(rec: dict) -> str | None:
    """Runs git: call with the lock released."""
    # base_head is main's HEAD, so on a branch with earlier commits it blames them on this agent.
    # It stands in only without a reflog. The lookup is retried because it can have timed out at adoption.
    return (rec.get("worktree_base")
            or git.head_at(rec["worktree"], rec["started_ms"])
            or rec["base_head"])


def _fact_key(rec: dict) -> tuple:
    return rec["agent_id"], rec["worktree"], rec.get("worktree_base"), rec["base_head"]


def _worktree_facts(members: list[dict]) -> dict[tuple, dict]:
    """What git says about each member's worktree. Runs git: call with the lock released."""
    facts = {}
    for rec in members:
        worktree = rec["worktree"]
        if worktree:
            facts[_fact_key(rec)] = {
                "changed": git.changed_files(worktree, _diff_base(rec)),
                "unreached": git.reachable(rec["repo_root"], worktree) is False,
                "dirty": git.is_dirty(worktree),
                "partial": git.out_of_time(),
            }
    return facts


def _stray_text(rec: dict, changed: list[str]) -> str | None:
    parts = [f"{path} (write hook)" for path in rec["strays"]]
    # Catches writes made through Bash, which the write hook never sees.
    for path in changed:
        expected = (path in rec["strays"]
                    # The brief requires this write, wherever it lands.
                    or os.path.join(rec["worktree"], path) == rec["result_file"]
                    or any(overlap.matches(path, g) for g in rec["globs"]))
        if not expected:
            parts.append(f"{path} (worktree changes)")
    return f"{rec['agent_id']}: {', '.join(parts)}" if parts else None


def _close_notice(session_id: str, n: int, members: list[dict], facts: dict[tuple, dict]) -> str:
    text = [f"loom: wave {n} closed.", *map(_agent_line, members)]
    found = [(r, facts.get(_fact_key(r), {})) for r in members]
    strays = [s for s in (_stray_text(r, f.get("changed", [])) for r, f in found) if s]
    if strays:
        text.append(f"Writes outside Owns: {'; '.join(strays)}")
    unreached = [f"{r['agent_id']} (worktree {r['worktree']})" for r, f in found if f.get("unreached")]
    dirty = [r["agent_id"] for r, f in found if f.get("dirty")]
    info = []
    if unreached:
        info.append(f"Not reachable from HEAD: {', '.join(unreached)}.")
    if dirty:
        info.append(f"Dirty worktree: {', '.join(dirty)}.")
    partial = [r["agent_id"] for r, f in found if f.get("partial")]
    if partial:
        info.append(f"Git timed out, so check these worktrees by hand: {', '.join(partial)}.")
    if info:
        text.append(" ".join(info))
    root = next((r["repo_root"] for r in members if r["repo_root"]), None)
    if _has_test(root, session_id):
        text.append("The next coding wave opens once `loom test` passes on the tree as it is then, "
                    'or with `loom override "<reason>"`.')
    else:
        text.append("The gate is off: .claude/loom.toml has no test command.")
    return "\n".join(text)


def _members(doc: dict, wave: dict | None) -> list[dict]:
    return [doc["agents"][a] for a in wave["members"] if a in doc["agents"]] if wave else []


def _change_and_close(session_id: str, change: Callable[[dict], object]) -> tuple[bool, dict]:
    """Apply `change` under the lock and close the wave if nothing holds it then. Returns (closed, doc).

    The notice is written before closed_ms is saved, so a killed client cannot lose it. Its git calls run
    with the lock released: ahead of it, from a dry run of `change` on a snapshot, or, when another agent
    stopped in between, between two passes. `change` therefore has to be idempotent."""
    preview = state.read(session_id)
    change(preview)
    facts = _worktree_facts(_members(preview, _finished_wave(preview)))
    while True:
        with state.locked(session_id) as doc:
            change(doc)
            wave = _finished_wave(doc)
            members = _members(doc, wave)
            missing = [r for r in members if r["worktree"] and _fact_key(r) not in facts]
            if not missing:
                if wave:
                    wave["closed_ms"] = _now_ms()
                    text = _close_notice(session_id, wave["n"], members, facts)
                    state.put_notice(session_id, f"wave-{wave['n']}", text)
                return wave is not None, doc
        facts.update(_worktree_facts(missing))


def _leave(doc: dict, rec: dict, new_state: str) -> None:
    rec["state"] = new_state
    if rec["coding"]:
        doc["coding_stopped"] = True


def _lifecycle_reply(doc: dict, closed_wave: bool) -> dict:
    return {"closed": closed_wave, "coding": _running_ids(doc, "coding"), "board": _running_ids(doc, "board")}


def complete(req: dict) -> dict:
    def leave(doc: dict) -> None:
        rec = doc["agents"].get(req["agent_id"])
        if rec:
            _leave(doc, rec, "stopped" if rec["stop_allowed"] else "ended")

    closed, doc = _change_and_close(req["session_id"], leave)
    return _lifecycle_reply(doc, closed)


def reconcile(req: dict) -> dict:
    # None: register.ts could not list the agents, so nothing can be called lost.
    listed = None if req["listed"] is None else set(req["listed"])

    def mark_lost(doc: dict) -> None:
        if listed is None:
            return
        for rec in state.running(doc):
            if rec["agent_id"] not in listed:
                _leave(doc, rec, "lost")

    closed, doc = _change_and_close(req["session_id"], mark_lost)
    return _lifecycle_reply(doc, closed)


def session_start(req: dict) -> dict:
    reply = reconcile(req)
    state.prune(14)  # after reconcile, whose save refreshes this session's mtime
    d = state.session_dir(req["session_id"])
    notice = (d / "error-marker").exists() or any(d.glob("notice-*.txt"))
    return {"coding": reply["coding"], "board": reply["board"], "notice": notice}


def claim_notice(req: dict) -> dict:
    return {"texts": state.claim_notices(req["session_id"])}


def override(session_id: str, reason: str) -> None:
    with state.locked(session_id) as doc:
        doc["override"] = reason
    state.log_event("override", session_id, reason=reason)


def record_test(session_id: str, rec: dict) -> None:
    with state.locked(session_id) as doc:
        doc["tests"].append({**rec, "wave": len(doc["waves"])})


def _error_count(session_id: str) -> int:
    try:
        lines = (state.state_root() / "errors.jsonl").read_text().splitlines()
    except FileNotFoundError:
        return 0
    count = 0
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        # log_event also records facts (overrides, allowed stops); only failures carry "error".
        count += entry.get("session") == session_id and "error" in entry
    return count


def status(session_id: str) -> dict:
    doc = state.read(session_id)
    last = doc["waves"][-1] if doc["waves"] else None
    open_wave = _open_wave(doc)
    return {
        "wave": last["n"] if last else None,
        "verdict": last["verdict"] if last else None,
        "running": [{"id": r["agent_id"], **{k: r[k] for k in ("label", "globs", "exports", "board")}}
                    for r in state.running(doc)],
        "warnings": [w["text"] for w in doc["warnings"] if open_wave and w["wave"] == open_wave["n"]],
        "strays": {a: r["strays"] for a, r in doc["agents"].items() if r["strays"]},
        "latest_test": doc["tests"][-1] if doc["tests"] else None,
        "errors": _error_count(session_id),
    }


def _with_git_budget(op: Callable[[dict], dict]) -> Callable[[dict], dict]:
    def run(req: dict) -> dict:
        with git.budget(HOOK_GIT_S):
            return op(req)
    return run


CLIENT_OPS = {name: _with_git_budget(op) for name, op in (
    ("session_start", session_start), ("spawn_check", spawn_check), ("spawn_record", spawn_record),
    ("spawn_abort", spawn_abort), ("complete", complete), ("reconcile", reconcile),
    ("claim_notice", claim_notice))}
