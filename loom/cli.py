"""The `loom` command the Bash tool runs.

The caller types its identity as a `LOOM_SESSION=<id> LOOM_AGENT=<id>` prefix; loom's tool.call hook checks it."""

import collections
import os
import subprocess
import sys
import time

import click

from loom import board, git, state, waves

PREFIX_HINT = ("Prefix the command with `LOOM_SESSION=<id> LOOM_AGENT=<id>` (the main session leaves LOOM_AGENT "
               "empty). loom gave you both values at start, and a refused call's message repeats them.")
NO_IDENTITY = f"loom: LOOM_SESSION is not set. {PREFIX_HINT}"
TAIL_LINES = 40


class _Commands(click.Group):
    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except state.LockTimeout:
            raise click.ClickException("loom: another process holds the session lock, so nothing was recorded. "
                                       "Run the command again.") from None


def identity() -> tuple[str, str]:
    session_id, agent_id = os.environ.get("LOOM_SESSION"), os.environ.get("LOOM_AGENT", "")
    if not session_id:
        raise click.UsageError(NO_IDENTITY)
    try:
        state.session_dir(session_id)
        if agent_id:
            state.check_agent_id(agent_id)
    except ValueError as e:
        raise click.UsageError(f"loom: LOOM_SESSION or LOOM_AGENT is not valid: {e}. {PREFIX_HINT}") from None
    return session_id, agent_id


@click.group(cls=_Commands)
def main() -> None:
    """Record tests, post to the research board and read wave state for this session."""


@main.command()
def test() -> None:
    """Run the repo's test command and record the result for the gate."""
    session_id, _ = identity()
    root = git.toplevel(os.getcwd())
    if not root:
        raise click.ClickException("loom: this directory is not in a git repository.")
    try:
        command = (state.repo_config(root) or {}).get("test")
    except ValueError as e:
        raise click.ClickException(f"loom: .claude/loom.toml does not parse: {e}") from None
    if not command:
        raise click.ClickException(f"loom: {root}/.claude/loom.toml has no `test` command. "
                                   'Add a line such as: test = "just test"')

    digest_before = git.tree_digest(root)
    untracked_before = set(git.untracked(root))
    started = time.monotonic()
    tail = collections.deque(maxlen=TAIL_LINES)
    with subprocess.Popen(command, shell=True, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace") as process:
        for line in process.stdout:
            click.echo(line, nl=False)
            tail.append(line.rstrip("\n"))
    duration = time.monotonic() - started
    digest_after = git.tree_digest(root)
    new_untracked = sorted(set(git.untracked(root)) - untracked_before)
    waves.record_test(session_id, {
        "digest_before": digest_before, "digest_after": digest_after, "exit": process.returncode,
        "duration_s": round(duration, 1), "tail": list(tail), "new_untracked": new_untracked,
    })

    problem = None
    if digest_before is None or digest_after is None:
        problem = "git could not read the tree"
    elif digest_before != digest_after:
        problem = f"files changed while the test ran ({', '.join(new_untracked) or 'tracked files'})"
    if problem:
        click.echo(f"loom: {problem}, so this run does not count as a pass.", err=True)
        sys.exit(process.returncode or 1)
    sys.exit(process.returncode)


@main.command()
@click.argument("reason")
def override(reason: str) -> None:
    """Let the next coding wave open without a passing test."""
    session_id, _ = identity()
    if not reason.strip():
        raise click.UsageError("loom: give a reason for the override.")
    waves.override(session_id, reason.strip())
    click.echo("loom: the next coding wave opens without a pass. Reason logged.")


@main.command()
@click.argument("type", metavar="FACT|FAIL|CLAIM")
@click.argument("text")
def post(type: str, text: str) -> None:
    """Post one line to the research board."""
    session_id, agent_id = identity()
    reply = board.post(session_id, agent_id, type, text)
    if "error" in reply:
        raise click.ClickException(f"loom: {reply['error']}")
    click.echo(reply["id"])


@main.command()
def status() -> None:
    """Show the wave, agents, warnings, strays, the latest test, the gate, errors and the board."""
    session_id, _ = identity()
    report = waves.status(session_id)
    lines = [f"wave {report['wave']} (gate: {report['verdict']})" if report["wave"] else "no wave yet"]
    for agent in report["running"]:
        detail = [", ".join(agent["globs"]) or "research"]
        if agent["exports"]:
            detail.append(f"changes {', '.join(agent['exports'])}")
        if agent["board"]:
            detail.append("board on")
        lines.append(f'running: {agent["id"]} "{agent["label"]}" ({"; ".join(detail)})')
    lines += [f"warning: {text}" for text in report["warnings"]]
    lines += [f"writes outside Owns by {agent}: {', '.join(paths)}" for agent, paths in report["strays"].items()]
    latest = report["latest_test"]
    lines.append(f"latest test: exit {latest['exit']}" if latest else "latest test: none")
    root = git.toplevel(os.getcwd())
    if root:
        allowed, verdict = waves.gate_verdict(state.read(session_id), git.tree_digest(root),
                                              waves._has_test(root, session_id))
        lines.append(f"next wave: {verdict}" if allowed else f"next wave: blocked. {verdict}")
    lines.append(f"errors: {report['errors']}")
    notes, _ = board.read_for(session_id, "")
    if notes:
        lines.append(board.format_entries(notes, 0))
    click.echo("\n".join(lines))


@main.command()
def mcp() -> None:
    """Run the MCP server on stdio."""
    from loom.mcp_server import mcp as server  # fastmcp is slow to import and only this command needs it

    server.run(show_banner=False)


if __name__ == "__main__":
    main(prog_name="loom")
