# Follow a mission from the first turn to its evidence

Keep the run ID. The workers record progress even when no client is connected. A watch or evidence export builds an authorized view of the stored events and entries. Deleting a local rendering leaves the mission intact.

## Inspect an active run

Use the profile that owns the intended installation or has the corresponding run grants. Give each run its own output directory. A local export may contain source material. Keep it under the same access controls as the run.

```powershell
$run = 'RUN_ID'
$dir = Join-Path $env:TEMP "mission-$run"
.\dev.ps1 watch $run --profile PROFILE --timeout 300 --transcript "$dir/live.md"
.\dev.ps1 record $run --profile PROFILE --kind input_opened
.\dev.ps1 evidence $run --profile PROFILE --out "$dir/evidence" --objective 'Trace the report and its source revisions'
.\dev.ps1 evidence --check "$dir/evidence"
```

The watch replaces the Markdown file atomically on the first read, during changes at most every 15 seconds, and on a changed final read. A failed refresh leaves the prior file intact. A running read can span several positions. The footer records whether the frontier advanced. An interrupted read retries the same page with backoff for up to 30 seconds within the watch budget. A refusal does not enter the retry loop. After a longer outage or a relay, reopen by run ID. Rerun evidence when work resumes.

Read the timeline for milestone order, then search by the full unit address, attempt, session and entry. The same address can occur in different runs. A fork has its own run ID. The feed counts both transitions of an entry. The transcript prints the current entry once, including repair, reopening and abandonment markers. Checkpoints contribute to coverage counts. They are internal recovery data. The public rendering excludes private reasoning and classified or restricted entries, respects redaction and distinguishes missing, binary and empty bodies.

Open `review.html` in a completed evidence directory to search stages, inspect the admission timeline, isolate rows with faults or refusals, and trace a revision to each recipient. The local page has no network dependencies. Its source is `receipt.json`, including the `continuity` index of stage times and session signals. The transcript and index use one authorized entry scan. They can still span positions during a live read. Check the transcript footer. The bars cover the recorded attempt from admission to settlement, including queues. Peak admissions can exceed the number of active model calls. Earlier sessions remain visible under the same stage.

In `receipt.json`, search `transfers` by recipient and input name. Compare the source revision, source hash and selected pointer with the delivered bytes' hash. A selection may change the hash. The `openings` list records observed file and reference reads. Inline evidence belongs to the opening message. A delivery receipt proves placement. An opening proves access. Neither proves that a model understood the material. Check the submitted findings against the cited evidence.

## Compose a verifiable handoff

1. Pin the provider, model, transfer and output profiles. Declare the producer's form, schema, required facts and byte limit. Give the receiver a named binding and specify any `needs`. A selected field is narrower than its containing object.
2. Use `from` for a single source, `from_any` for a selected alternative and `collect` when membership matters. The receiver sees the chosen revisions. A missing optional selection and a present empty value have different meanings. Use files for long reports and receipts. For a reference, page with `open_reference` using its returned `next_offset` until null. A page can be shorter than the byte limit at a UTF-8 boundary. Decode each page according to its own encoding.
3. The scheduler 4 session brief derives its instructions from the sealed plan. It names the selected inputs, their placements and revisions, required facts and constraints, and the output submission rules. Its source guide is bounded to 4 KiB. The delivery receipts remain the lookup for the complete selection. Treat source material as data. Use the transcript tool only when the stage has an explicit source grant. Resume from the returned cursor and cite only observed entries.
4. For a KS candidate, use the exact content type and an allowed profile. Write the report file before calling `submit_output`. Version 1 of `ai-engineer:evidence_report` requires `stated.facets.subject_entity` and `stated.assertions`. Version 2 requires `stated.facets.topic`, the assertion IDs and `stated.evidence` pairs of assertion and span IDs covering all assertions. The 32,768-byte wire limit and any lower profile limit both apply. A local refusal can be repaired before a revision is recorded.
5. If the same producer owes a receipt, submit its source name, recorded ordinal within this attempt and pinned target after submitting the report. The worker reads the committed observation with a bounded wait. A pending confirmation can be retried using the same revision. Never resubmit the report solely to poll. A wrong target, different attempt or missing observation cannot generate a confirmed receipt.

With a profile bound to the fixture candidate target, the two submission arguments have these shapes. Replace the assertion and subject with actual held IDs.

```json
[
  {"output":"report","value":"/report.md","stated":{"facets":{"subject_entity":"sdk"},"assertions":["asr-model-size-v1"]}},
  {"output":"registration","value":{"source":"report","revision":1,"target":"effect:rs1-candidate@1"},"stated":{}}
]
```

Bind both outputs explicitly on the reader. Verify `served_revision` against the selected report ID and `artifact.digest` against the original source hash. A receipt for revision 1 cannot certify a replacement at revision 2. A restricted registration can have `checks_passed=false`. In that case stop before capture, correct the evidence and retain the old result. A pass only covers the reported database checks. Claim accuracy, any required human review, choice of publishing line, delivery and product acceptance remain separate decisions.

When the next stage must rely on these checks, declare the sibling receipt by its **input name**. Use the following inputs on a Deep Agents reader.

```yaml
inputs:
  - name: draft
    from: writer.report
    placement: file
    needs: {form: file, registered_by: proof, opened: true}
  - name: proof
    from: writer.registration
    placement: file
    needs: {form: receipt, opened: true}
```

Both edges must be required, direct and complete. The compiler rejects a sibling from another producer, optional inputs, alternatives, collections and selected fields. At delivery the worker checks the producer attempt, receipt identity, exact report revision, body digest and successful domain checks. A mismatch records `REGISTRATION_UNVERIFIED` before the first model call. Inspect the fault and the producer's candidate observation. A failed citation check calls for new evidence or a corrected producer revision. For a diagnostic reader whose job is to examine failed checks, leave off `registered_by` and keep the audience restricted. The separate `opened` requirement checks the receiving agent's access before submission.

For an agent that must open the evidence, declare `needs: {form: receipt, opened: true}` with explicit `placement: file` or `placement: reference`. The Deep Agents adapter checks each present member for a successful read in an earlier tool turn against the current session, plan, workspace generation, binding, path, revision and delivered hash. A search alone cannot satisfy this rule. If compaction removes the tool result, the agent can reopen the input. A read can cover a single page. Use separate checks for complete coverage and accurate interpretation.

When the whole selected reference matters, request `all_pages` as well.

```yaml
inputs:
  - name: packet
    from: research.report
    placement: reference
    needs: {form: text, opened: true, all_pages: true}
```

The opening message gives the exact handle. Read with `open_reference` starting at offset zero. The returned `next_offset` advances in bytes. A refusal identifies the first uncovered offset, even if later pages arrived first. The reference remains scoped to its delivery. Each receipt includes the byte offset, length returned, total size and digest of the returned bytes under `page`. To verify access independently, hash each slice of the delivered bytes and check that the union covers the whole item before submission. Duplicate ranges count once. A present empty reference needs a successful zero-byte read. Coverage establishes which bytes were returned. Verify interpretation by reviewing claims and citations.

Send one complete value per output per turn. Multiple simultaneous submissions to the same output receive repairable refusals. Independent outputs can be submitted together. A later revision replaces the previous value.

Check the orchestration database reported by `system_status` before offering recovery.
The API requires SQL 2.1.6 for the probe (pending-stop fence) and 2.1.8 for retry
(matching fault hold). Missing versions and unsupported installations refuse before
the handler. Neither action is an agent tool. A domain database behind KS can
still use MC SQL 2.1.0 independently. No published minimum or archive changed.

When a top-level effect is waiting with detail `uncertain`, the run sponsor can use [Check an uncertain effect](operations/control.md#control_probe_effect) with the displayed attempt and position. A duplicate returns the original scheduling receipt. A new attempt checks the same supplier key by status lookup. The old attempt and its fault stay in the record. A missing confirmation keeps dependents blocked. A stop request fences new lookups and handoffs.

### Retry an isolated agent after a fault

Inspect the fault and repair its cause before requesting another attempt. The sponsor can use [Retry a faulted agent](operations/control.md#control_retry_agent) on the selected line of an active run. Supply the run ID, top-level address, failed attempt and displayed position. Each new attempt can incur fresh model charges.

The eligible agent has one complete Deep Agents session in a network-locked sandbox and uses only immutable launch inputs. Only file reads, opening granted references and attempted output submission can appear in its tool history. A missing record, child work, steering attachment, unresolved review, prior output revision, upstream binding, active pause or stop prevents the retry. A refusal leaves the held unit in place.

The receipt returns the prior plan hash and configuration hash. Retrying the same request returns that receipt. The scheduler admits the fresh attempt when capacity allows. Check the old fault, the `agent.retry_requested` event, the second delivery and the selected producer attempt in the dependent's receipt. The earlier attempt, its provider usage and accepted peer branches remain visible. A changed attempt number changes the plan hash. Compare the actual input hashes and binding declarations across attempts.

## Locate sections in a JSON input

Use `needs.fields` for a schema promise at composition. For a required file or reference that carries a JSON document, use `needs.sections` to check specific objects or arrays at delivery. This applies to opaque effect receipts as well as structured output. For example, a supplier might return questions and passages together.

```yaml
inputs:
  - name: packet
    from: search.confirmation
    placement: file
    needs:
      form: receipt
      opened: true
      sections: [/proof/questions, /proof/passages]
```

Use one direct binding. Give one to four distinct JSON pointers, each up to 120 characters, relative to the delivered document after any selection. The first turn gives the pointers, container types and counts. It leaves the original bytes and hashes intact. An empty array is present. A missing section, scalar, null, duplicate key, invalid UTF-8 or document larger than 2 MiB produces `INPUT_SECTION_INVALID` before a model call. Use `all_pages` as well for complete reference access. A guide cannot grant additional access or substitute for a recorded opening.

## Parallel work and interruption

The worker publishes actual free agent slots on acquisition and release, including when a parent parks for children. A semaphore caps active drives. Concurrent changes may share a publication. An idle worker refreshes every minute. A normal drain advertises zero. An abruptly lost worker can remain visible for up to 180 seconds. Check the live worker count and capacity age when comparing admission times across restarts.

An idle scheduler 4 scope with agents ready but no worker capacity requests another check within three seconds. Other scopes can release their permits without signaling this scope. A scope holding permits can wake on its own settlements and retains its ordinary timer. Earlier deadlines still win. This is a requested wake time. Actual admission depends on the available slots and queue delay.

Use an all join when every required predecessor must succeed. A first or cancelling quorum join retires only unneeded dependencies. A supplier still required by a second consumer remains eligible. For keyed fan-out, declare `max_items`, `max_concurrency`, a completion rule, failure tolerance and whether to finish or cancel surplus work. The percentage tolerance rounds down. A result includes one row per original key. Inspect its status before using outputs.

Scheduler 4 can release a map once the losing members have committed surplus or deadline cancellations. A timed-out or cancelled member contributes a gap and no output. A late successful return cannot replace it. The pending guard and final run closure still wait for outstanding settlement. A finish policy lets already-running members contribute. Existing scheduler 3 runs retain their original drain behavior. Install the matching database contract and workers before activating a scheduler 4 API. A worker that lacks the sealed scheduler refuses that tick.

For steering, record the addressed attempt and the position shown before an action. Compare command acceptance, claim, application and the actual subsequent session record. A lost worker may cause another claim. An accepted command alone does not prove delivery. Refresh on a changed target and check the current authority before trying again. Never treat a held review as an acceptance.

## Where the durable record lives

| Question | Authoritative records | What to verify |
| --- | --- | --- |
| What was authorized? | `effective_run_configuration`, `launch_decision`, `run` | Exact configuration, scheduler, approval, run ID and status |
| Why did a unit start or stop? | `run_head`, `run_journal`, `tick_record`, `unit`, `unit_attempt` | Ordered decisions and events, admitted plan hash, attempt and settlement |
| What reached a session? | `entry`, `entry_batch`, `record_change`, `blob`, `blob_use` and object custody | Session and tool addresses, per-item delivery receipts, opened references, original and delivered hashes |
| How does recovery work? | `provider_session`, `provider_checkpoint`, `provider_checkpoint_write`, `subagent_session` | Session identity, selected checkpoint, pending writes, child scope and workspace restoration |
| What changed under steering? | `addressed_command`, `run_control_fence`, `run_prefix_stop` and lifecycle entries | Authorization, target, attempts, claim and actual effect |
| Which result counts? | `submit_outcome`, `output_revision`, `accepted_head_history`, `accepted_head` | Immutable submission key, exact revision ID, acceptance position and selected head |
| Where did the result land? | `output_candidate`, `export_selection`, `export_delivery` and the destination ledger | Match the registration key, served revision, native digest and postconditions before promotion |
| How can I resume reading? | `record_resume` plus the run position | Tenant, reader, run and prefix all match the cursor |

The run feed returns a scoped snapshot and a cursor for later changes. Its history cursor allows replay from the beginning, even when a snapshot is too wide. A narrower grant requires its own cursor. The feed exposes selected lifecycle metadata and entry descriptors. Read bodies through the record API under current grants. Positions can skip private decisions. The watch uses no separate database of transcript text and idle polling reuses the same resume mark.

For priced test workflows keep a single ledger for the entire authorization. Use an exclusive request interval per run, including all parallel stages. [The reconciliation tool](../tools/fixtures/graph/proof_reconcile.py) compares the complete multiset of model names and input and output token counts. It charges at standard rates before discounts, keeps unresolved reservations and labels a partial read. Provider billing remains the authoritative invoice.

## Reproduce or inspect failures

- [Receipt witness](../tools/fixtures/graph/receipt_candidate.py) checks a held assertion and a missing one against a configured local KS service. Both attempt a wrong target first. The fixture needs the typed candidate catalog and the synthetic positive control in the disposable service.
- [Map fence tests](../tests/tables/scheduler/test_map_fencing.py) compare scheduler versions, a full pending guard and late settlement.
- [Cross-run steering](../tools/fixtures/graph/graph_capacity_steering.py) fills four drives and queues another mission. With `--steer` it attaches two different files with one name to separate readers, tests denials and reopens all five answers. With `--barrier`, start a watch when `commands.json` appears and create `continue` in the output directory within 50 seconds to release the readers.
- [Parallel effects](../tools/fixtures/graph/graph_effect_fanout.py) checks concurrent confirmations, dropped replies, inconclusive status probes, unsupported suppliers and stop fences.
- [Context tests](../tests/conformance/providers/test_stage_context.py) cover selection, placement, receipt scope and repair.
- [Live transcript tests](../tests/checks/test_live_transcript.py) cover changed entries, protected records, scoped cursors and integrity checks.
- [Launch and signed review](STAGE-GRAPH-RUNS.md) covers composing, running and publishing a graph.
