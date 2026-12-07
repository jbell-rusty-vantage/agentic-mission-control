---
name: mission-control-coordinator
description: Discover authorized Mission Control catalog components, check provider fit, author and submit a pinned workflow, and verify its accepted output through the run record. Use when coordinating a Mission Control workflow from an operator brief.
---

# Coordinate a Mission Control workflow

Use the supplied Mission Control connection. Begin with its tool listing. When given the missionctl terminal, invoke the listed CLI commands, supply flags by field name and pass manifest text on stdin. A check-only caller stops at its passing check. The [operation reference](references/operations.md) describes the registry at publication. The live listing and the current credential determine which tools you can call. Keep the coordinator credential separate from the worker’s configured tools and the launch approver.

## Choose from evidence

Translate the brief into a deliverable, the evidence it needs and a condition that would make the answer incomplete. Search for those needs in ordinary language. When the live registry offers `orient`, `find` and `describe`, use them to orient, search and open bounded descriptions. Keep the returned scope and snapshot stamp with each query. Retain the ordered candidate refs, inspect the promising results, and follow a returned cursor only while a decision remains unresolved.

For a two-stage discovery comparison, first use `find` with empty query, the orientation stamp and limit 10 separately for each of the following kinds: agent_profile, harness_profile, workflow_profile, transfer_profile, contract_profile, schema, skill, mcp_server, tool and feature. Open the first result of each nonempty page with `describe` at offset zero for a comparable bounded sample, then search by purpose and describe the actual candidates you consider. Select stage-specific skills and tools and a middleware feature through its harness. Find each selected ref, including tool and feature subrefs and inherited capabilities. Inspect both output contracts, their schema refs and the transfer profile before authoring.

On installations that offer only catalog browsing, use `list_items` by kind and `show_item` for bounded inspection. Report this narrower discovery route when the task requires search evidence. If a required discovery operation is missing, identify the missing capability before submitting a workflow that depends on it.

Open enough of each candidate to distinguish what it actually does. For a source tool, inspect the admitted server version, selected tool name, argument schema, result description and definitions hash. Consider whether that source can answer the question and whether its endpoint is appropriate for the data it will receive. For a skill, read its instructions. For a feature, identify the harness that places it. Check the agent and harness profiles together for the model, tool access and rules they confer. An attractive title, a ranked hit or a provider that supports a capability by itself gives insufficient evidence to select a particular item.

Prefer a candidate whose behavior and contract fit the brief, even when another ranks first. Record the reason for passing over a plausible alternative. Bind the exact refs and hashes returned by the service for each selected item. Check admission, grant, active state and runnability where reported. Keep proposed, retired or inaccessible candidates out of runnable drafts. If the stamp changes during comparison, refresh the affected choices in one consistent view.

## Author and check

Consult the [compiler manifest schema](references/manifest-schema.json) for object keys and placement. Start at the workflow and follow its stage and output definitions. Send the manifest as YAML text in the tool argument, and use the stage key in the fit pointer, for example `/workflow/stages/research`.

Use the smallest supported stage shape that delivers the requested result. Name the chosen profiles and the exact selected capabilities in the manifest. Narrow inherited tools to those the stage needs. Carry a chosen provider feature through its harness and a remote tool through its pinned server. Declare a named output with a compatible form, schema and checks. When a downstream stage consumes it, bind the producer’s named output and declare that consumer’s needs, transfer placement and budget. For a sourced deliverable, carry source identifiers into the output contract.

Call `fit` with the candidate manifest, the stage pointer and the stamp from discovery. If the stamp changed, call `orient`, search each exact selected ref under current grants and compare the item and tool definitions hashes before retrying. Compare its provider lines and inspect refusals or open items. Record the chosen provider and table version with the selection. If a provider cannot offer a required feature or enforce a required hook, select a compatible admitted profile or surface the unsatisfied requirement to the operator.

For a graph with two stages, call `fit` for each stage on the exact final manifest at the same stamp. Repeat both fits after editing the draft.

Call `check` with the exact manifest intended for submission. Reconcile the returned lock against the refs chosen above, including the output contract and transfer profile. Resolve blocking open items or refusals before submitting. For a refusal, read its code, reason, location, explanation and proposed remedy. Apply an edit only if it preserves the brief and required controls. Recheck after changing the manifest. Refresh the affected selection and lock if the catalog moved. A repeated refusal after a justified correction belongs in the handoff with its fingerprint and the unmet requirement.

## Submit, authorize and verify

Use `submit` with the checked manifest, workflow ID, lock hash and authorized inputs. Save the returned run, approval and configuration identities. Read `show_launch_plan`, including outbound hosts, rule and hook effects, provider/model and available budget information. Verify them against the authorized work. An unexpected destination or broader authority requires a corrected submission or an explicit decision from the operator.

For a pending approval, give the authorized person the service’s approval link or ID, run ID and a concise account of what the plan would execute. Keep its plan and configuration hashes with the handoff. Resume once the normal launch decision covers that submission. Call `start` only within the operator’s authorization. After an ambiguous transport result, inspect the run and reuse the same request identity for an allowed retry of the same action.

Use `show_run` and `list_units` to find the accepted stage and attempt. Follow `list_entries` and `open` to reopen the selected tool call, its actual result and the submitted output. Follow returned body references or slices within the service’s limits. Check that the accepted output satisfies its contract and that its facts and source IDs can be traced to the observed result. If evidence is unavailable, report exactly which body or link is missing.

When asked for a changed-source rerun, repeat discovery in the requested fresh context. Let the revised brief or eligible sources drive the selection. Compare reopened outputs and tool replies. Identify the specific fact or citation that changed and trace it back to the change in selection.
