# Mission Control operations

Release `dev` · Registry `sha256:7c9bed55d4ee931347353c5feb4a71dbb910436ed2677be4da886a2f740239b7`

These are agent-visible reads and authoring actions at publication. Use the current connection’s listing to determine availability. Each schema gives the required arguments and declared limits.

| Operation | Use | Required MCP arguments |
|---|---|---|
| [`check`](check.json) | Compile a workflow manifest against the catalog. Returns refusals, open items, the forecast and, when it passes, the lock. | `manifest` |
| [`compose`](compose.json) | Compose a workflow manifest without launching it: validate it, then compile it against the catalog. Returns every finding with its manifest line and, when it passes, the lock. Nothing is sealed or started; launching is submit, a person's approval, then start. | `manifest` |
| [`describe`](describe.json) | Inspect a component and its immutable pin at a visible catalog stamp. | `ref`, `stamp` |
| [`find`](find.json) | Search visible components by ref, title, provider or purpose. | None |
| [`fit`](fit.json) | Judge one stage of a draft against every provider, with the refusals compile would give on each. | `manifest`, `stage` |
| [`list_items`](list_items.json) | List catalog items by kind and state, one line for each version, in pages. | None |
| [`orient`](orient.json) | Identify the caller and count visible, runnable components. | None |
| [`show_item`](show_item.json) | Show one catalog item: its state, its hash and its body, within a budget of characters. | `ref` |
| [`show_status`](show_status.json) | Report this Mission Control's release, the oldest client it serves, and which stores it can reach. | None |
| [`validate`](validate.json) | Check a workflow manifest's schema, references and expressions without the catalog. Returns refusals, open items and what was not checked. | `manifest` |
| [`list_entries`](list_entries.json) | List the entries under an address of a run in position order, with excerpts, one page at a time. | `run_id` |
| [`list_units`](list_units.json) | List a run's units in address order with status, wait reason, release result and seven times. | `run_id` |
| [`open`](open.json) | Open one entry's body by its address, one slice at a time. | `run_id`, `address` |
| [`read_output_body`](read_output_body.json) | Open up to 65,536 exact bytes of an authorized output revision. | `run_id`, `address`, `attempt`, `output`, `revision` |
| [`read_output_revision`](read_output_revision.json) | Read the custody, checks and decision position of one exact output revision. | `run_id`, `address`, `attempt`, `output`, `revision` |
| [`read_run_feed`](read_run_feed.json) | Read a scoped snapshot or resume ordered changes from its cursor. | `run_id` |
| [`show_approval`](show_approval.json) | Show an approval's state, its short code and the link a person opens to answer it. | `approval_id` |
| [`show_launch_plan`](show_launch_plan.json) | Show the launch plan of a sealed run, whole or by section. | `run_id` |
| [`show_run`](show_run.json) | Show a run's status, result, unit counts by status and wait reason, and its last tick. | `run_id` |
| [`start`](start.json) | Start a sealed run whose launch is approved; the reply says what let it through. | `run_id` |
| [`submit`](submit.json) | Submit a checked workflow with its inputs for launch. Returns the launch plan's hash and summary and the pending approval a person must answer. | `manifest`, `workflow_id`, `lock_hash` |
| [`compare_lines`](compare_lines.json) | Freeze or reopen two authorized lines at their accounting and output cutoffs. | `left`, `right` |
| [`read_command`](read_command.json) | Read the receipt for one addressed command. | `run_id`, `sender`, `id` |
| [`list_secrets`](list_secrets.json) | List the tenant's secrets by name, a page at a time, with their states and hosts. No value is ever shown. | None |
| [`show_host_ceiling`](show_host_ceiling.json) | Show the tenant's host ceiling. | None |
