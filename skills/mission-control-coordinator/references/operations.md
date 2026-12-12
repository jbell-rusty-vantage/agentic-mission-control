# Mission Control operations

Release `dev` · Registry `sha256:db482a8ad0fe030a28a7ccbb92766a103341c056606d01d62b38a59d52344b79`

These are agent-visible reads and authoring actions at publication. Use the current connection’s listing to determine availability. Each schema gives the required arguments and declared limits.

| Operation | Use | Required MCP arguments |
|---|---|---|
| [`catalog_describe`](catalog_describe.json) | Open one search row: its text, its exact pin, and the rows under it, in pages. | `ref`, `stamp` |
| [`catalog_find`](catalog_find.json) | Search visible components by text, kind, provider, MCP server or what they use. | None |
| [`catalog_list`](catalog_list.json) | List catalog items by kind and state, one line for each version, in pages. | None |
| [`catalog_orient`](catalog_orient.json) | Say who you are to the catalog and count the components you can see, by kind. | None |
| [`catalog_show`](catalog_show.json) | Show one catalog item: its state, flags, hash, tool names and body within a budget. | `ref` |
| [`workflow_compose`](workflow_compose.json) | Validate a manifest, then compile it against the catalog and return its lock. | `manifest` |
| [`workflow_fit`](workflow_fit.json) | Judge one stage of a draft against every provider, with the refusals compile would give on each. | `manifest`, `stage` |
| [`workflow_validate`](workflow_validate.json) | Check a workflow manifest's schema, structure and expressions without the catalog. | `manifest` |
| [`launch_approval`](launch_approval.json) | Show an approval's state, its short code and the link a person opens to answer it. | `approval_id` |
| [`launch_plan`](launch_plan.json) | Show the launch plan of a sealed run, whole or by section. | `run_id` |
| [`launch_start`](launch_start.json) | Start a sealed run whose launch is approved; the reply says what let it through. | `run_id` |
| [`launch_submit`](launch_submit.json) | Seal a composed workflow with its inputs; returns the plan and an approval link. | `manifest`, `workflow_id`, `lock_hash` |
| [`run_entries`](run_entries.json) | List the entries under an address of a run in position order, with excerpts, one page at a time. | `run_id` |
| [`run_entry`](run_entry.json) | Open one entry's body by its address, one slice at a time. | `run_id`, `address` |
| [`run_feed`](run_feed.json) | Read a scoped snapshot of a run, or resume its ordered changes from a cursor. | `run_id` |
| [`run_output`](run_output.json) | Read the custody, checks and decision position of one exact output revision. | `run_id`, `address`, `attempt`, `output`, `revision` |
| [`run_output_body`](run_output_body.json) | Open up to 65,536 exact bytes of an authorized output revision. | `run_id`, `address`, `attempt`, `output`, `revision` |
| [`run_show`](run_show.json) | Show one run: status, result, position, unit counts, waits and publications. | `run_id` |
| [`run_units`](run_units.json) | List a run's units in address order with status, wait reason, release result and seven times. | `run_id` |
| [`control_command_show`](control_command_show.json) | Read the receipt for one addressed command. | `run_id`, `sender`, `id` |
| [`control_fork_compare`](control_fork_compare.json) | Freeze or reopen two authorized lines at their accounting and output cutoffs. | `left`, `right` |
| [`access_host_ceiling_show`](access_host_ceiling_show.json) | Show the tenant's host ceiling. | None |
| [`access_secret_list`](access_secret_list.json) | List the tenant's secrets by name, a page at a time, with their states and hosts. No value is ever shown. | None |
| [`system_status`](system_status.json) | Report this Mission Control's release, the oldest client it serves, and which stores it can reach. | None |
