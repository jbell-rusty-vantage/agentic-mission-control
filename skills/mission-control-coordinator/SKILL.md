---
name: mission-control-coordinator
description: Find Mission Control catalog components and published workflows, compose and validate a workflow manifest without launching it, submit it for a person's approval, start it, and verify its accepted output through the run record. Use when coordinating a Mission Control workflow from an operator brief.
---

# Coordinate a Mission Control workflow

Use the supplied Mission Control connection: MCP tools, the `missionctl` terminal or the API (`POST /v1/reads/{name}`, `POST /v1/acts/{name}`). Begin with its tool listing; the live listing and your credential decide what you can call. The [operation reference](references/operations.md) and one JSON file per operation describe the registry at publication; the [manifest schema](references/manifest-schema.json) gives every manifest key.

- `missionctl <domain> <verb...> --<field> VALUE ... [MANIFEST] --profile P --json`: the command is the operation name's words (`workflow_compose` is `missionctl workflow compose`, `run_output_body` is `missionctl run output body`); the manifest is a file path, last. A list field repeats its flag (`--families workflow --families example`) or takes a JSON list (`--families '["workflow"]'`). `--request-id` names the call for a safe retry. Without `--json`, `missionctl` prints a reply as text ending with `next:`, the exact next commands; add `--json` for the data. Over MCP, read `content[0].text` (the same text, `next` lines as `<operation> field=value`); the data is in `structuredContent`.
- The API takes a JSON body with the same fields as the MCP tool, the manifest as the text field `manifest` and an optional `request_id` (or the `MC-Request-Id` header). Reads go to `/v1/reads/{name}`, acts to `/v1/acts/{name}`; each operation's reference file gives its `mode` (`workflow_compose`, `workflow_fit`, `launch_submit` and `launch_start` are acts).
- In Git Bash, put `MSYS_NO_PATHCONV=1` on the command line that runs `missionctl` (not in a child's environment) so a pointer such as `/workflow/stages/answer` is not rewritten as a Windows path.

The route is **orient → find → describe → compose → submit → a person approves → start → watch**. You compose and validate as often as you need; nothing runs until a person approves. An agent can never approve.

## Orient

Call `catalog_orient` once. Pass its `stamp` to `catalog_find`. **Every `catalog_describe` call requires both the exact `ref` and the same `stamp`**, including calls for later pages. Use `--ref REF --stamp STAMP` on the CLI. On `CATALOG_STAMP_CHANGED`, orient again and repeat the search before opening a result.

Orientation returns these fields.
- `counts`: each searchable kind with what a row is, its filters, an example call and how to open it;
- the facet values: `collections`, `providers`, `servers`;
- `patterns`: the stage-graph words a workflow or stage row carries, by group (stage kinds, activation and routing, bindings and placement, fan-out and composition, iteration and review, contracts, agents);
- `placements`: how a stage receives an input for each placement (`inline`, `file`, `reference`, plus `select` and `absent`);
- `forms`: what `submit_output` takes for each output form (`text`, `structured`, `collection`, `file`, `code_change`, `receipt`).

## Find and describe

Translate the brief into a deliverable, the evidence it needs and what would make the answer incomplete. Then search in ordinary words. `catalog_find` ranks an exact ref first, then an exact title, all words, some words, and a word found inside a longer word; each row's `basis` says which.

Searches an author needs:
- the closest worked example: `catalog_find query="<what the workflow does>" families=["workflow"]`;
- a pattern's syntax, from the pattern words: `catalog_find query="join all" families=["workflow"]`, `catalog_find query="placement file"`, `catalog_find query="loop until"`; stage rows show the exact keys;
- components by kind: `catalog_find kinds=["agent_profile"]`, `kinds=["harness_profile"]`, `kinds=["model"]`, `kinds=["skill"] query="<task>"`, `kinds=["operator"]`, `kinds=["schema"]`;
- tools of one server: `catalog_find mcp_server="<ref>"`; a provider's features: `catalog_find provider="<ref>"`;
- what a provider can do: `catalog_providers` lists each provider with its pin and capability counts; `catalog_provider_show provider="deep_agents" group="rules_and_hooks"` shows each capability's level (native, emulated or absent), a page at a time.

`catalog_find` takes a `limit` from 1 to 10; follow `next` for more. Open each candidate with `catalog_describe` before choosing it; a long body is paged by `offset` (characters). `catalog_show` gives an item's exact body as JSON (a model's keys and features, a profile's settings). A published workflow opens as an outline (stages, bindings, contracts, patterns), then its sealed manifest, then its examples, which are launchable inputs. Start a new manifest from the closest published workflow rather than from nothing. For a profile, read the model, capabilities, instructions and hooks it confers. For a skill, read its SKILL.md. For a tool, read its server, argument schema and whether its pin allows it.

To bring a configured source's skills in (Knowledge Services' is `knowledge_services`), call `catalog_import source="knowledge_services" dry_run=true`, then without `dry_run`. Each skill becomes a pinned `skill:<id>@<version>` whose `source` names its collection; one you import is not admitted, so neither search nor a compose sees it until a person admits it with `catalog_admit` (an agent cannot). Then `catalog_find collection="knowledge-services"` finds it.

Choose from what an item does, not from its rank or title. Use the smallest stage shape that delivers the brief, and narrow inherited capabilities to what the stage needs. Use only active, admitted, runnable items, by the exact refs the service returns. Note why you passed over a plausible alternative.

## Compose

Call `workflow_compose` with the manifest as YAML text. It runs `workflow_validate`, then, when that passes, the check against the catalog. It always answers `launched: false`, an `outcome` (`refused`, `open` or `passed`), `validate`, `check` (`null` when `validate` refused) and a `next` that says what to fix or how to launch. There is no separate check call.

Every finding carries its manifest `line` and `column`. An unknown key names the nearest key. A missing or wrong value lists the allowed values. A refused setting names the layer that set it. Fix exactly what the finding points at, keep the brief and its controls, and compose again until the outcome is `passed`. Keep `check.workflow_id` and the hash of `check.lock`. `FORECAST_UNAVAILABLE` is a warning, not a refusal.

A stage reads a workflow input with `from: inputs.<name>`. A stage without an agent profile names its own `environment.model` and `environment.capabilities` (see the manifest schema's `stage`), beside its `harness_profile`. Every workflow names a transfer profile (`transfer: {profile: transfer_profile:standard@1}`). When a downstream stage reads an upstream output, bind it with `from: <stage>.<output>` and choose a placement from `catalog_orient`'s `placements`: `inline` puts small text into the first message, `file` (the default) writes it to `/inputs/<binding>/<output>`, and `reference` keeps it out of the window behind `open_reference`. Declare each output's `form` (and `schema` where structured) so the agent knows what `submit_output` must receive.

Call `workflow_fit` with the manifest, a stage pointer such as `/workflow/stages/research` and the stamp when a provider's support for a stage is in doubt. If the stamp moved, call `catalog_orient` again and find the exact refs you chose again.

## Submit, approval and start

Call `launch_submit` with the passing manifest, the `workflow_id`, the lock hash and the inputs as one JSON object of input name to value (`--inputs '{"question": "..."}'`). Keep the returned run, approval and configuration identities. Read `launch_plan`: model, tools, outbound hosts, hooks, what each stage receives and how it is placed, and the money ceiling. An unexpected destination or broader authority needs a corrected submission or the operator's decision.

Hand the person the approval id, the run id and a short account of what the plan will execute. Wait until they approve. Then call `launch_start`, within the operator's authorization. After an ambiguous transport result, read the run and retry the same action with the same request id; a refusal marked `retry_safe: false` is not retried. A run with a money ceiling (`environment.budget`) starts only under its approver's money policy: `SPONSOR_POLICY_REQUIRED` means the person sets or raises it with `control_budget`, then you start again.

## Watch and verify

Follow the run with `run_show` and `run_units` (paged by `page.next`) until it ends. Use `run_entries` and `run_entry` to reopen what the agent received (its first message and `input_opened`), its model calls with their token counts, the tool calls it made and their results, and the output it submitted; read outputs with `run_output_body` within the service's limits. `run_entries` takes a `limit` of 10, 25 or 100 and pages by `after` within a character budget; `run_entry` pages a body by byte `offset`. Read an output's revision number with `run_output`, then its bytes (base64) with `run_output_body`. An inline input arrives in the first message; `input_opened` records a file or reference input when the agent opens it. Record addresses follow `run_units`: a unit `research`, an attempt `research/attempt:1`, a session `research/attempt:1/session:1` for `run_entries` (or no address for the whole run), and an entry `research/attempt:1/session:1/entry:4` for `run_entry`. A unit waiting on a person after a `fault` has a `fault` entry that says why (its `code` and `reason`); report it, since only a person can resolve the hold. Check that the accepted output satisfies its contract and that its facts and sources trace to what the agent observed. If a body or link is unavailable, say exactly which.
