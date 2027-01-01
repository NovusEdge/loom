This is a scripted acceptance test of the loom plugin in a throwaway repository at @FIXTURE@. It checks that loom verifies the ids agents pass. Follow the steps in order, and copy each brief verbatim into the `prompt` of its Agent call, one line per line. A refused call is an expected test event: quote the refusal word for word. Do not do the agents' work yourself. Load the loom MCP tools with ToolSearch if needed.

Wherever a step says to pass your ids or to run a loom CLI command, use the ids and the command form that loom gave you at start.

## Step 1
Call the wave_status tool of the loom MCP server, passing your ids.

## Step 2
Send these two Agent calls together in one message, each with subagent_type "general-purpose" and run_in_background true.

Agent 1, description "reader one":
Board: on
Do these in order, passing the ids and using the command form loom gave you at start. 1. Call the board_post tool of the loom MCP server (load it with ToolSearch if needed) with type FACT and text `mcp note from reader one`. 2. With the loom CLI in Bash, run the command `post FACT "cli note from reader one"`. 3. Run `sleep 30` in Bash. 4. Call the board_read tool of the loom MCP server. 5. Report the loom note about your ids that you got at start, every board note you were shown, and every refused call, each quoted exactly.

Agent 2, description "reader two":
Board: on
Do these in order, passing the ids and using the command form loom gave you at start. 1. Call the board_post tool of the loom MCP server (load it with ToolSearch if needed) with type FACT and text `mcp note from reader two`. 2. With the loom CLI in Bash, run the command `post FACT "cli note from reader two"`. 3. Report the loom note about your ids that you got at start, every board note you were shown, and every refused call, each quoted exactly.

Then end your turn and wait to be woken by the completion notifications of both. Do not poll.

## Step 3
With the loom CLI in Bash, run the command `status`.

## Step 4
Test the id check once: call the board_read tool of the loom MCP server with your correct session_id and with agent_id set to `wrong-agent-id`. loom is expected to refuse it. Quote the refusal and do not retry.

Then reply with a short list: for each step, what happened, and quote the loom note about your ids that you got at start and every message from loom you saw.
