# Mission Control direct OpenAI

Use `missionctl openai` for an operator-directed session against an OpenAI project.
Each turn runs a selected Python SDK method with its own arguments.
The local route runs in an isolated, locked environment so the Deep Agents dependency pins stay intact.
It has no Temporal worker, Agents API, operation registration, shared HTTP listener or browser credentials.
Anyone running it needs local access to their own project key. The CLI does not inherit a Mission Control tenant's grants or spend limits.

## Start in the Mission Control checkout

With Mission Control's environment activated and uv on PATH, run the following in PowerShell.
The first invocation installs the locked package. Outside a checkout install it with
`uv tool install ./packages/mission-control-openai` to expose `mc-openai`.

```powershell
$examples = 'packages/mission-control-openai/examples'
missionctl openai discover
missionctl openai discover turn
missionctl openai discover responses.create --field tools.shell
missionctl openai discover decisions.create --field questions
missionctl openai run "$examples/respond.json"
```

The last command validates locally. To authorize that exact call with the existing operator key,
append `--env-file .env --send`. An exported `OPENAI_API_KEY` also works.
Treat every turn and variable document as trusted operator input. Review the resolved destination,
tools, network permissions, output limits and model before sending. Sending can incur charges,
write or delete provider resources, or allow third-party actions. This module sets no dollar ceiling.

```powershell
'{"document":"Sent yesterday."}' | missionctl openai run "$examples/decide.json" --variables - --step second --env-file .env --send
missionctl openai history review --env-file .env
```

| Example | What it demonstrates |
| --- | --- |
| [respond](examples/respond.json) | Responses with a strict output schema and cache key. Check usage for actual cache hits. |
| [decide](examples/decide.json) | A predicate probability. Also accepts choices and ordered scores. |
| [batch](examples/batch.json) | Validate rows, upload JSONL and start a 24-hour Batch job. |
| [shell](examples/shell.json) | A network-disabled hosted Python environment. |
| [subagents](examples/subagents.json) | The beta Responses header and concurrency control. The model decides when to delegate. |

## Send another turn

Reuse the session name and exact goal. Give each action a new step name.
The goal identifies the local session. Send it to the model explicitly with
`{"$goal":true}`. Place `{"$var":"document"}` at any argument depth for a typed JSON value.
Use `--variables FILE` for replacements, or `-` for stdin. Variable contents stay literal,
including JSON Schema references. A new turn can select a different method, model and settings.
A session name alone sends no history to OpenAI.

For example, after sending `respond.json`, pass this JSON to `run -` with the same credential.
The reference resolves to the stored provider ID from the earlier step. Resend instructions and
tools when needed. A response created with `store=false` may require explicit replay of input and output items.

```json
{
  "session": "review",
  "goal": "Review one submission for a missing date.",
  "step": "explain",
  "call": "responses.create",
  "args": {
    "model": "gpt-6-luna",
    "previous_response_id": {"$receipt": "answer.id"},
    "instructions": {"$goal": true},
    "input": "Quote the date or explain what is missing.",
    "stream": true
  }
}
```

Streaming prints JSON event lines followed by the result and receipt. Inspect the provider's status,
refusals and pending tool calls. An accepted background job is still running. Use
`responses.retrieve` or `responses.cancel` with `response_id`. Function calls, computer actions
and MCP approval requests require the operator or application to review them and submit matching
output items on a later turn. The CLI never executes proposed commands on your computer.

## Discover and supply inputs

- Send `models.list` with empty arguments for the project's live inventory. SDK schemas describe
  available parameters. Project permissions and model support are checked by the provider.
  Use `responses.input_tokens.count` to estimate the input size before generation.
- Use `discover responses.create --field input` for text, messages, media, files, tool calls
  and outputs. Inspect `text`, `prompt_cache_options`, `tools.mcp`, `tools.computer` or
  `tools.code_interpreter` the same way. Raw SDK transport overrides are excluded.
- For multipart arguments supply `{"filename":"notes.txt","base64":"aGVsbG8="}`.
  Use `files.create` with a purpose, then reuse its ID. `files.content` and
  `containers.files.content.retrieve` return base64. List methods return one page.
- Create a skill with `skills.create` and a ZIP or array of named files. Reference it in
  `containers.create` or a hosted shell environment with
  `{"type":"skill_reference","skill_id":{"$receipt":"upload.id"},"version":"1"}`.
  Reuse a container by setting a shell tool's `environment` to
  `{"type":"container_reference","container_id":{"$receipt":"sandbox.id"}}`.
  To install packages, explicitly allow the package hosts in the container network policy,
  request a pinned installation through hosted shell, then verify its exit code and installed version.
  Delete temporary containers after downloading needed files.
- For an MCP authorization field or header use `{"$secret":"DOCS"}`. Bind
  `MC_OPENAI_SECRET_DOCS` in the operator environment and set `MC_OPENAI_SECRET_DOCS_TARGET`
  to the exact HTTPS server URL or connector ID. For a network policy domain secret, put the alias
  in its `value` and set the target to the exact allowed domain. These values travel to OpenAI for
  the configured destination. Never put credentials in prompts, URLs, metadata, batch files or
  examples. Dry runs check binding shape. Actual secret and destination checks happen on send.
- Decisions supports typed evidence and tool transcripts. It cannot run tools.
  Batch accepts only the listed endpoints and one model per file. For image edit rows inspect
  `discover batch.images.edit`. Use `batches.create` for an existing provider input file.
  Only `batches.submit` checks inline rows locally.

After sending the batch example use the same session and goal with these step values.
Give each poll a fresh step name. Read both output and error files when present.

| Step | Call | Args |
| --- | --- | --- |
| poll | `batches.retrieve` | `{"batch_id":{"$receipt":"queue.id"}}` |
| results | `batches.results` | `{"file_id":{"$receipt":"poll.output_file_id"}}` |
| errors | `batches.results` | `{"file_id":{"$receipt":"poll.error_file_id"}}` |

## Recovery and tests

The default journal is `~/.missionctl/openai.sqlite3`. Use the same `--journal` and key on every
turn. It records fingerprints, step names, methods, timestamps, resource IDs, status and usage,
excluding prompt and result bodies. Keep sensitive text out of names. Protect terminal output
separately. The journal prevents a repeated send for the same key, session and step on this device.
A timeout or crash can leave `pending_or_unknown`. Inspect history and reconcile with OpenAI before
starting another attempt. If Batch upload succeeded, the receipt retains the input file ID.
SDK retries are disabled. To demonstrate refusal, repeat an attempted step or add `tools` to
`decisions.create` in a dry run.

Run `uv run --locked --project packages/mission-control-openai pytest -c packages/mission-control-openai/pyproject.toml --confcutdir=tests/checks/openai_direct tests/checks/openai_direct` for the offline suite.

See the OpenAI guides for [Responses subagents](https://developers.openai.com/api/docs/guides/responses-multi-agent),
[hosted shell](https://developers.openai.com/api/docs/guides/tools-shell),
[computer use](https://developers.openai.com/api/docs/guides/tools-computer-use),
[Decisions](https://developers.openai.com/api/docs/guides/decisions)
and [Batch](https://developers.openai.com/api/docs/guides/batch).
