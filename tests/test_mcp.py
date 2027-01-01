import asyncio

from fastmcp import Client

from loom import mcp_server, state


def call(*calls):
    async def go():
        async with Client(mcp_server.mcp) as c:
            return [await c.call_tool(name, args, raise_on_error=False) for name, args in calls]

    return asyncio.run(go())


def test_post_read_and_status_round_trip(sid):
    ids = {"session_id": sid, "agent_id": ""}
    ok, read, status = call(
        ("board_post", {"type": "FACT", "text": "found it", **ids}),
        ("board_read", ids),
        ("wave_status", ids))
    assert ok.data == {"id": 0}
    assert "found it" in read.data
    assert "wave" in status.data


def test_a_post_the_board_refuses_is_an_error_result(sid):
    [post] = call(("board_post", {"type": "FACT", "text": "x" * 501, "session_id": sid, "agent_id": ""}))
    assert post.is_error and "501" in str(post.content)


def test_a_locked_board_is_reported_to_the_caller(sid):
    with state.locked(sid):
        [read] = call(("board_read", {"session_id": sid, "agent_id": "r1"}))
    assert read.is_error and "locked" in str(read.content)
