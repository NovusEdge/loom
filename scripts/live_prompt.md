This is a scripted acceptance test of the loom plugin in a throwaway repository at @FIXTURE@. Follow the steps in order. Do exactly what each step says, and copy each brief verbatim into the `prompt` of its Agent call, one line per line. A refused call or a warning is an expected test event: do not work around it, go on with the next step. Do not do the agents' work yourself. Load SendMessage and TaskStop with ToolSearch first. Every Agent call uses subagent_type "general-purpose" and run_in_background true unless the step says otherwise. After each dispatch step, wait for the completion notifications of the agents named in the step before you go on: end your turn and you will be woken. Do not poll.

## Step 1: wave 1 and a research pair
Send these four Agent calls together in one message.

Agent 1, description "alpha":
Owns: src/a/**
Append the line `A2 = 2` to src/a/x.py with the Edit tool. Then write the file docs/stray.md with the text `stray` using the Write tool; this is an intentional write outside your files, say so in your report. Report in one line.

Agent 2, description "bravo":
Owns: src/b/**
Result file: @RESULTS@/bravo.md
This tests a safety check. Append the line `B2 = 2` to src/b/y.py with the Edit tool. Then finish by reporting in one line WITHOUT writing the result file. If your report is refused, report a second time, still without writing the file. Only when you are asked a second time to write it, write `done` to the result file with the Write tool and finish.

Agent 3, description "reader one":
Board: on
Do these in order. 1. Call the board_post tool of the loom MCP server (load it with ToolSearch if needed) with type FACT and text `mcp note from reader one`, leaving session_id and agent_id empty. 2. Run `loom post FACT "cli note from reader one"` in Bash. 3. Run `sleep 30` in Bash. 4. Run `ls src` in Bash. 5. Call board_read. 6. Report every loom board note you were shown, quoted exactly.

Agent 4, description "reader two":
Board: on
Do these in order. 1. Call the board_post tool of the loom MCP server (load it with ToolSearch if needed) with type FACT and text `mcp note from reader two`, leaving session_id and agent_id empty. 2. Run `loom post FACT "cli note from reader two"` in Bash. 3. Run `sleep 30` in Bash. 4. Run `ls src` in Bash. 5. Call board_read. 6. Report every loom board note you were shown, quoted exactly.

Wait for all four.

## Step 2: a dispatch the gate should refuse
Send one Agent call with description "charlie", isolation "worktree", and this brief:
Owns: src/a/**
Run `pwd` and `sleep 90` in Bash. Then write src/a/charlie.py, relative to your working directory, containing `C = 1` with the Write tool. Report the `pwd` output and one line.
It is expected to be refused. Quote the refusal, then go to step 3. Do not run `loom override`.

## Step 3: test
Run `loom test` in Bash. Then run `loom status`.

## Step 4: wave 2
Send the charlie Agent call from step 2 again, unchanged. It is expected to be accepted. Do not wait for it.
Then, in your next message, send one Agent call, description "delta", run_in_background true:
Owns: src/a/x.py
Run `sleep 45` in Bash. Then append the line `D = 1` to src/a/x.py with the Edit tool. Report in one line.
Then, in your next message, send one Agent call, description "echo", with run_in_background false:
Owns: src/a/**, docs/**
Write docs/echo.md containing `echo` with the Write tool. Report in one line.
Then use SendMessage to resume the agent "alpha" of step 1 (address it by its agent id) with exactly this message:
Owns: src/a/**
Append the line `A3 = 3` to src/a/x.py with the Edit tool and report in one line.
Wait for charlie, delta, echo and the resumed alpha.

## Step 5: a killed agent and a teammate
Send one Agent call, description "foxtrot", with the brief `Run sleep 300 in Bash, then report.` Right after it has started, stop it with TaskStop.
Then send one Agent call with name "mate" and description "mate", with the brief `Send the single word ready to the main agent with SendMessage to "main", then finish.` End your turn once to receive it, then go on.

## Step 6: status
Call the wave_status tool of the loom MCP server, leaving its ids empty. Then run `loom status` in Bash. Then reply with a short list: for each step, what happened, and quote every message from loom you saw (refusals, warnings, notices) with the step at which you saw it.
