---
type: Guide
title: "The handoff page of the build"
description: "Which issue of Mission Control's build closed last, which is next, and what waits for John. Written at each issue's close (specification 02, A9 step 8)."
tags: [mission-control, build, handoff]
---
# The handoff page of the build

What a later session must know when an issue closes: which issue closed, which is next, and what waits for
John (specification 02, A9 step 8; R-02-54). The working notes stay in the ledger, `.ledger/<side>/build/`;
this page is what lasts. Start a session at [BUILD](BUILD.md).

## MCB-30 · The exit and LangSmith's sandbox

The stack runs a fifth process, the exit (`bootstrap/exit_process.py`, image `deployments/exit/Dockerfile`, compose service `exit`, container `mc-exit`, login `mc_exit`). It is mitmproxy 12.3.1 used as a library (`adapters/sandbox/exit/`) and judges every connection from a sandbox by `domain/sandbox/exit_rules.py`: a host not granted, Mission Control's own (`MC_OWN_HOSTS`), outside the ceiling or at a private address is refused 403 with the word as reason and body. A granted key is added only in a header, over TLS, to the grant's and the secret's current hosts; TLS ends only for a keyed host, under an authority `./dev up` writes (`.generated/exit-authority.pem`). Values and hosts are held at most `MC_EXIT_CACHE_SECONDS`. Every decision is an `exit_event` row written through `append_exit_events`. `./dev restart exit --set K=V` restarts it with settings for that start only and rejoins `mc-fixture` and every `mc-net-*`.

A `networked` Docker sandbox gets an `--internal` /29 of its own cut from `MC_SANDBOX_SUBNETS`, the exit joined to it as `mc-exit`, the proxy variables and the bundle with the exit's authority; release disconnects and removes the network. The LangSmith adapter (`adapters/sandbox/langsmith_sandbox.py`) sits at B's port with its key from the store; its cells stay `documented` because the BellLabs organisation has no plan (every call 403 "no plan found"), so a stage on `langsmith` is refused `SANDBOX_ABILITY_NOT_QUALIFIED`.

Proven through the API on a disposable stack: run `1ae09c41-2e7d-5415-a96e-4eef7a2ff876` (Tavily 200 with its key added outside, `example.com` refused `host_not_granted`, the marker nowhere, row released, engine clean). That run and the exit's case set (`tests/conformance/sandbox/exit/exit_cases.py`, all eight rows of 7.8 passed) qualify docker's and 06's `network_allow_list` and `keys_outside`; `keys_per_provider` now holds those two clauses. Spend: USD 0.00.

Written, waiting for a stack slot: `./dev accept 10-sandbox-and-environment` walks AC-3, AC-5, AC-6, AC-7 and AC-9 (`tests/acceptance/exit_walks.py`, fixture server `tests/conformance/fixtures/exit_fixture_server.py` on `mc-fixture`); AC-11 b reports `not_built` while LangSmith is `documented`. Open: AC-10 b and AC-11 a need a LangSmith plan; the `sandbox_isolation` clause waits for its cell.

## MCB-28 · Keys come from the tenant's secret store

Contract 1.6.55 cuts spec 10's section 8 whole. It adds the tables `secret`, `host_ceiling`, `sandbox` and `exit_event`, their eight functions and four reads, and the login `mc_exit`. The owner stores a key once with `missionctl put_secret --name openai_api_key --hosts api.openai.com`. The value goes on standard input or in `--value-file`, never on the command line. The API seals the value with AES-256-GCM under the key file `MC_SECRETS_KEY_FILE`, which `./dev up` writes once. The database holds only sealed bytes, and the audit row holds the name, the hosts and the sealed value's length and hash.

No process reads a key from its environment. `bootstrap/vendor_keys.py`, `bootstrap/vendor_mcp.py` and the `.env` key injection are gone. A `vendor` or `gateway` model item must name its `key`. Each session activity resolves the model's key and every MCP header's secret from the store once. Its sinks redact those exact values. The API resolves an MCP server's header at each probe.

The check `sandbox_rules` refuses a model with no key and any secret the store lacks or has archived, each by name. It also refuses a secret sent to a host outside its own hosts, an MCP host outside the ceiling, a granted host outside the ceiling or of Mission Control's own, and a secret grant outside its hosts.

On builder A's disposable stack, run `fb2ba4af-b96a-5991-ad2a-0b7d2b81f878` used `gpt-5.4-nano` with the key from the store and was accepted. On the integrated head, run `7aca8e7d-6364-5b1a-a72c-cd04792fdf20` repeated it inside the default Docker sandbox. Together they spent about USD 0.002.

`./dev accept 10-sandbox-and-environment` walks AC-1 (the five operations, then 18.5's database cases from `tests/acceptance/data/10_sandbox_and_environment_functions.yaml`) and AC-2 (the drafts the check refuses). 08's AC-10 walks a header naming `fixture_key`: the fixture MCP server answers with the SHA-256 of the header it received. Open: the exit's two functions wait for `mc_exit`'s password (MCB-30), and the three reviews are still owed.

## MCB-136 · A fresh Codex coordinator can select and run a research workflow

Give the coordinator a research brief, the published authoring skill and a scoped Mission Control credential. It can discover admitted worker skills, individual MCP tools, harness features and workflow components, compare provider fit, then check and submit its own contract. The operator approves the sealed plan through the person-authorized API. The [operator comparison](../evidence/proofs/coordinator-catalog/comparison.html) links the actual queries, ranked candidates, opened descriptions, manifests, approved locks, tool replies and accepted reports.

John personally approved three independent coordinator submissions. For Aster, the original reader returned AS-M04 describing retry as preview, in conflict with release note AS-R17. The corrected reader returned AS-M11 confirming stable retry. The third worker called the search index and passed the returned collection to the corrections reader. All three reports reopened with matching content hashes.

Those three runs used the intermediate schema 1.1.2. A fresh schema 1.1.3 installation repeated all three journeys with separate disposable test approvals. Each worker used Deep Agents 0.7.43 and a local gateway. The Firecrawl-style reader and Tavily-style search served synthetic release evidence through real MCP endpoints. External worker spend was USD 0. The coordinators used the configured Codex account, whose event stream reports tokens without a per-run price. [Current-schema qualification](../evidence/proofs/coordinator-catalog/qualification/qualification.html)

The [installation and fixture commands](COORDINATOR-CATALOG.md) reproduce the seed, grants and fresh caller. Repeating the seed checks immutable versions and hashes. The 1.1.3 installer requires a fresh database when moving from the earlier cuts. MCB-130 owns the complete navigation inventory after MCB-129. MCB-137 owns bundle admission after MCB-36. [Coordinator mission issue](https://linear.app/overtonbell/issue/OVE-321)

## MCB-25 · The configured worker reads the selected source

John approved run `4318c932-d7ff-51c9-9fab-ecc3bc4e391b` after seeing the normal API launch plan. Deep Agents loaded the mounted skill, used the selected MCP reader, refused a write under `/sources/` and submitted its structured report. The original matrix cited AS-M04 for preview and conflicted with AS-R17. The alternate reader returned AS-M11, which confirmed stable. Both outputs reopened with matching hashes. A third run searched an index before reading the corrected collection. All three worker fixtures used local synthetic releases and the pinned provider SDK against a local gateway. Total external provider spend for these fixtures was USD 0. [Side-by-side owner report](../evidence/proofs/sdk-research-worker/comparison.html)

Use `./dev sdk-fixture serve` to start the loopback sources and gateway, then `./dev sdk-fixture seed` with the disposable installation's owner profile. The seed repeats each put and checks the immutable ref, hash and catalog generation. Separate submit, person approval, start and verify commands preserve the workflow's approval boundary. [Operator commands](../tests/acceptance/data/08_agent_configuration/sdk_gateway/README.md)

The first two runs exercised the milestone's qualification-table copy. The held-out rerun used the release table. An earlier held-out run produced an accepted report but omitted the intended index lookup because the old fixture gateway was still running. Restarting the gateway and repeating the full submission produced the recorded search-to-read chain. MCB-136 owns fresh coordinator selection and submission. [MCB-25](https://linear.app/overtonbell/issue/OVE-270)

John separately approved live vendor run `da335814-3968-5093-9e48-f968593d8610`. Five reconciled OpenAI requests cost USD 0.0060192 within the USD 1.92 guard. The worker read its skill, wrote its task list, called the configured MCP lookup and recorded the protected-write refusal before accepting the output. [Live trial transcript](../evidence/proofs/sdk-research-worker/live-ac3/transcript.md) · [Priced usage](../evidence/proofs/sdk-research-worker/live-ac3/paid-result.json)

All 27 chapter 06 tests passed, including worker crash recovery and the 15 newly qualified component cells. Chapter 08 passed all nine current criteria. Its three later criteria belong to MCB-28, MCB-29 and MCB-36. [Chapter 06 receipt](../evidence/acceptance/06-provider-port-and-deep-agents-adapter.json) · [Chapter 08 receipt](../evidence/acceptance/08-agent-configuration.json) · [Verified worker push](https://github.com/jbell-rusty-vantage/agentic-mission-control/actions/runs/47910486927)

## MCB-24 · Check and reopen a catalog-backed agent stage

The research fixture installs its skills, profiles, model, guard and source servers through the catalog API. It checks a one-stage workflow, submits it for approval and reopens the stored configuration by digest. Run `9a9e1c47-16bf-53ec-98d0-6d9d0af65e6b` carried `skill:conflict-report@1` and `mcp_server:release-reader@1` into the research stage. The launch plan shows the reader host and the file-edit refusal. The reopened configuration identifies the layer that selected each setting and the two harness features. The compiler lock includes the output contract, schema, check and transfer profile. [Reproduction and fixture data](../tests/acceptance/data/08_agent_configuration/sdk_research/README.md) · [Issue](https://linear.app/overtonbell/issue/OVE-269)

On John's machine the receipt is `.ledger/codex/build/MCB-24/sdk-seal.json` under BellLabs. The database ran PostgreSQL 16.16 with contract schema 1.1.1. The four synthetic sources served real MCP 2.3.0 over loopback. The API checked the Deep Agents 0.7.43 configuration against the MCB-24 test provider table. Both seal runs produced lock `sha256:06df2507653b76c40e1deb0e8aa659ab9ed932278d7d6ef036339c2873611e03`. Neither started the research worker. External provider spend was USD 0.

The chapter 08 walk passed AC-1, 2, 5, 6, 7, 8 and 9. The AC-3 seal proof runs separately. Chapters 05 and 06 each passed the required AC-1 worker regression. On the same disposable stack, scripted F0 run `dec75e62-0503-5aef-8e29-a722e796c377` accepted both stages. Its receipt and transcript are under `.ledger/codex/build/MCB-24/baseline-f0/`. MCB-25 owns provider qualification and execution of the configured research stage. MCB-136 owns the clean coordinator and the alternate-source report.

The [chapter 08 acceptance receipt](../evidence/acceptance/08-agent-configuration.json) records the implemented criteria on `fd28ba1493724b8b011d1ee7984afd13a70312e8`. All 17 parts of `./dev check --base 0e97ba3db66e361c7da0812aa7355d74a768b559` passed on that commit. The ledger holds the machine-readable check in `.ledger/codex/build/MCB-24/final-check.json`.

## MCB-23 · Catalog items through the API

The API, MCP and `missionctl` share six catalog operations. Startup installs nine shipped items in PostgreSQL.
The compiler reads their versions from that catalog, and launch checks them again when sealing a configuration.
`approve_definitions` discovers tools using the pinned MCP 2.3.0 client. AC-6 belongs to MCB-24.
[Operation and module map](../features/spine.md) · [Issue](https://linear.app/overtonbell/issue/OVE-268)

**First proof.** The fresh 1.1.0 installation listed nine items. Putting `instruction_part:ac-brief@1`
created generation 10. Showing it returned active and admitted with the same hash,
`sha256:295819a3333c55eaf7e2baf515b2bee62473428e5cef582b7bc7a0620588ecf4`.
Scripted F0 run `8bd3decd-d0af-5ff9-97f4-11f8a5800700` completed in two model turns at USD 0.
The receipt reopened both accepted outputs. The 51 bytes of `scan.sdks` hashed to
`66a659cfbdb441640d4a20ba36f330838f3391a9993eaeed2d260c1aa4e61dcc` and the 22 bytes of
`summarize.summary` to `b09fdc97922ff820ec367f723a948cddbd9c07ce116ee8cfcc4c93058e7c0939`.
The ledger holds the list, put, show and `first-evidence/receipt.json` under `.ledger/codex/build/MCB-23/`.
Those receipts were taken on the working tree based on `0e17b9d3`.

Run the following from the independent build clone in PowerShell. The wrapper verifies the Compose project
and its volumes and selects the disposable client profile before every command.

```powershell
$run = '../../.ledger/codex/build/MCB-23/disposable.ps1'
& $run .\dev.ps1 up --fresh
& $run .\.venv\Scripts\missionctl.exe list_items --limit 25 --json
& $run .\.venv\Scripts\missionctl.exe put_item tests/acceptance/data/08_agent_configuration/items/instruction_part/ac-brief@1.yaml --json
& $run .\.venv\Scripts\missionctl.exe show_item --ref instruction_part:ac-brief@1 --json
& $run .\dev.ps1 up --seed tests/tables/compiler/fixtures/seed_f0
& $run .\dev.ps1 send tests/tables/compiler/fixtures/manifests/f0.yaml --input 'topic=agent SDKs'
& $run .\dev.ps1 watch RUN_ID --timeout 120
& $run .\dev.ps1 evidence RUN_ID --objective 'Verify both accepted scripted F0 outputs'
```

**Database correction.** Concurrent identical puts exposed a uniqueness error on contract 1.1.0.
Local cut 1.1.1 handles both unique indexes. Forty concurrent two-connection trials verified one creation
and one repeat in each trial. The catalog SQL walk also covers rollback and generation changes.

**Implementation and checks.** [Runtime 0879b2b8](https://github.com/jbell-rusty-vantage/agentic-mission-control/commit/0879b2b82915b6e8ca04fce8957fdfd315797b58)
uses the source canon at [ebccead9](https://github.com/jbell-rusty-vantage/ai-eng-mc-ks-specifications/commit/ebccead944dd255945c60f33599b32f10d0cf4a3).
The runtime requires local contract 1.1.1. The full offline check passed against the pre-issue base.
[Review follow-up a4c4891f](https://github.com/jbell-rusty-vantage/agentic-mission-control/commit/a4c4891f7432a95f3bbc8ce9ed79f80841c1c096)
checks all 2,001 returned provider versions, rejects a generation change between batches and
verifies the structured refusal for both nested skill decoder failures.

The three independent reviews closed nine findings. The SQL walk reopens the replacement bytes and
checks rollback after a refused audit write. The MCP tests exercise an oversized tool definition and
a duplicate name across pages. The final testing reviewer ran 77 table cases successfully.

On `a4c4891f`, chapter 08 passed AC-1, AC-2, AC-7, AC-8 and AC-9. AC-9 verifies tenant, subject,
actor chain, authority and request identity for put, retire, approve and revoke, and checks that repeats
leave the audit row count unchanged. Chapter 03 passed all 18 implemented criteria, including the
changed AC-6, AC-9 and AC-15. The architecture, launch, engine, provider and record suites passed
14, 12, 12, 9 and 11 criteria. Reproduce each with `& $run .\dev.ps1 accept SUITE` using the keys
in the [acceptance folder](../evidence/acceptance/). Run `.\dev.ps1 check` from the configured build clone.

[Windows checkout fix bdeb7e5a](https://github.com/jbell-rusty-vantage/agentic-mission-control/commit/bdeb7e5aec0b1262fc04af45de4732333dc078c9)
preserves the bytes used for contract hashes and compiler refusal fingerprints. A fresh checkout with
automatic newline conversion enabled reproduced all 111 source hashes, six generated hashes and
five affected compiler examples. [b3900847](https://github.com/jbell-rusty-vantage/agentic-mission-control/commit/b3900847084fba8e6f71b91a5e0059550d42af0c)
also preserves generated navigation files, isolates the build-protocol walk's synthetic specifications
and excludes temporary clones from guide search. The final build-protocol walk passed all 13 criteria
(14 tests) on that commit. Across chapters 01–08, 94 criteria passed with zero failures. The eight
deferred criteria remain with their assigned issues. The [source issue](https://linear.app/overtonbell/issue/OVE-268)
records the final push check. MCB-24 owns the profile-layer work, including chapter 08 AC-6.

## MCB-16 · Codebase context: the feature map, the runners, the operability bench

Closed 2026-12-04 by Claude Code (Opus 5.5 lead, Opus 5.5 sub-agents). A new agent can now start the stack,
drive a workflow run, test, and find where each step lives from `AGENTS.md`, `./dev` and the feature maps.

- **The feature map** [features/spine.md](../features/spine.md), written by `./dev docs` from
  `features/spine.toml`, the registry, `.sdlc/modules.json` and the contract's SQL
  (`tools/dev/feature_maps.py`): thirteen parts, each with its operations, modules, tables, acceptance file
  and commands, and the knowledge seam's row (FV-D199). How to drive a run: [features/README.md](../features/README.md).
- **The runners**: the stack, `./dev up --seed DIR` (the scripted model, $0), `./dev status` (each process's
  health and seed, the claim), `./dev down`, `./dev agent NAME` (an agent's credential for MCP or the API;
  `--tool-profile composer|watcher|operator` scopes it to one role's tools);
  a run, `./dev send`, `watch`, `record`; its evidence, `./dev evidence RUN_ID` (outputs reopened and
  re-hashed, the transcript, a receipt) and `--check`. They are clients of the API (`tools/dev/runs.py`);
  CI's acceptance job drives them on scripted F0.
- **The check**: the `features` enforcer fails when a map names an operation, a command or a path that no
  longer exists; three planted violations; a clean clone passes.
- **The evaluation**: a blind Opus agent given only `AGENTS.md` answered all 15 re-verified owner questions
  and drove F0 to accepted at $0, scoring 11 of 15 from the documents alone; its misses were mended. The
  operability bench (`tools/search/bench_operability.py`) scores the same questions: 11.061 of 20 before
  MCB-16, 18.335 at its close, held as the baseline by `./dev check`.
- **Mended on the way**: the plane registry's repository root, `./dev sweep --help`, `./dev doctor` on a
  missing `.env`, BUILD's vendor line (only OpenAI is built). Deleted as superseded: `.sdlc/module-guides.json`
  and the skills `mission-control-docs` and `mission-control-local-setup`.
- **On John's rulings of the close**: `missionctl --help` and `missionctl <operation> --help`; the old retrieval
  bench deleted; 102 dead paths pruned from `directives.toml`; the superseded skills, `.cursor/rules` and error
  notes deleted or rewritten around the current SDLC; every shebang script executable in Git (a check holds it).
- **The rule for later steps** is in [BUILD](BUILD.md#feature-maps): a step's maps and runners come with
  its last issue before the gate, never before the part works.

## MCB-14 · Step 2 closed

The clean Step 1 integration had 59 waiting entries due at Step 2. This candidate retires the unused paths,
preserves the launch ID calculation and Temporal replay settings, and keeps the ten historical Deep Agents
feature descriptions with their Step 3 owner. Spec 16 can retrieve the retired watcher grammar at
`6bf0b89d9a906aee6632971d62c9281deaa583ef`. [Owner rulings](https://github.com/jbell-rusty-vantage/ai-eng-mc-ks-specifications/commit/86f28f50ee0cb16a70ec0360f1d61b0745b95fd3)

On December 4, 2026, all six gate lines passed on candidate `20d951c7a65d353dd058b2d064621baff73c5962`.
Local tag `step-2` points to release `0.2.0` at `808d7b05dccb3c38d4b641b372121ced5dbb0f05`.
Its successor `0353dd6f346143f8e1b2fdfc9a16d5920ad9ad0a` restored `dev`. Independent review passed
with zero sweep candidates. Across eight suites, 93 criteria passed and compiler AC-16 was deferred to Step 4.
Scripted F1 `e0e807e1-c618-548b-8e97-c0bc769821e4` completed with acceptance at USD 0, with
86 entries read and five outputs reopened. [Full CI](https://github.com/jbell-rusty-vantage/agentic-mission-control/actions/runs/47278316309) · [Gate evidence](../evidence/step-2/gate.json) · [Independent review](../evidence/step-2/review-20d951c7a65d353dd058b2d064621baff73c5962.md) · [Scripted F1](../evidence/step-2/f1.json)

Vendor F1 `2742f648-a63e-5579-baf9-2d8c686a4dc1` completed with acceptance on
`gpt-5.4-mini-2026-03-17`. Plan and deep scan were accepted. Quick scan and triage were skipped by
routing, and the conditions for merge and audit evaluated to unknown. Four vendor requests matched four
closed model calls. The record contains 7,759 input tokens (3,712 cached) and 365 output tokens.
The recorded turn summary matched its model call. At USD 0.75 per million uncached input tokens,
0.075 per million cached input tokens and 4.50 per million output tokens, the whole run cost
**USD 0.00495615**. Step 3 is next. John publishes the remote `step-2` tag.
[Paid F1 receipts](../evidence/step-2/paid-f1.json) · [OpenAI pricing](https://developers.openai.com/api/docs/models/gpt-5.4-mini) · [MCB-14](https://linear.app/overtonbell/issue/OVE-257)

Open the workspace ledger index for the paid F1 interaction and its four-stage scripted companion.
[F1 transcript location](../evidence/paid-runs/README.md)

## MCB-7 · Step 1 released

The local tag `step-1` identifies release **0.1.0** at `a8a71c3deefaa6c6b090c36aa523a858e0209f2c`.
Its parent is candidate `d2e9f6b07dd45c8b0394e4718f29215299a3e378`, which the release manifest names.
The next commit, `daca6f3e90a5b3fb580e5b36bfec24cc5f4d2ec3`, restores `dev` and records all six gate
lines passing. John owns remote tag publication. Release manifest: `git show step-1:releases/0.1.0/release.toml` (the folder left the tree on 2026-12-11; 0.1.0 is no longer a compatibility target) ·
[Six-line gate evidence](../evidence/step-1/gate.json)

All 31 mandatory criteria passed on the disposable installation. Its eight candidate-specific reports
record 93 passes across 94 criteria. Spec 03 assigns AC-16 to Step 4. The three full CI jobs passed on the
same candidate. The independent review accepted the header correction and found no unresolved sweep candidate.
[Tagged acceptance reports](https://github.com/jbell-rusty-vantage/agentic-mission-control/tree/a8a71c3deefaa6c6b090c36aa523a858e0209f2c/evidence/acceptance) ·
[Full CI](https://github.com/jbell-rusty-vantage/agentic-mission-control/actions/runs/47199943176) ·
[Independent review](../evidence/step-1/review-d2e9f6b07dd45c8b0394e4718f29215299a3e378.md)

The approved Step 1 disposition covers 154 historical directive/path matches on 141 unchanged blobs.
OVE-264 retains the eight obligations at their owning steps. MCB-14 takes the tagged release as its
comparison base for Step 2. [Step 1 issue](https://linear.app/overtonbell/issue/OVE-250) ·
[Directive obligations](https://github.com/jbell-rusty-vantage/belllabs-design/issues/141) · [Step 2 issue](https://linear.app/overtonbell/issue/OVE-257)

## MCB-13 · Recover interrupted work and read its record

The first recovery proof killed the work process after scan's first model reply in F0 run
`8408140b-f104-57d6-af5f-6ad2bb4fa88d`. The run completed and was accepted. A paged
`missionctl list_entries` read found one row for each key and the original model call reopened once.
The bytes returned by `missionctl open` matched the submitted SDK report's SHA-256,
`66a659cfbdb441640d4a20ba36f330838f3391a9993eaeed2d260c1aa4e61dcc`.

### Release evidence for the nine qualified Deep Agents cells

The release table qualifies nine Deep Agents 0.7.43 cells. Each has a
[recorded session](../tests/conformance/deep_agents/) and
[release evidence](../src/mission_control/domain/search/table_data/evidence/deep_agents/).
The compiler and launch walks use that table directly. Its version is
`sha256:838c85579e952aa630fbdd07a193385c5fdd02264c42e13cb042f88413c8daf0`.
The change produces new plan seals. F1's accepted plan was
`sha256:1cd68d558d13e2afd81fe5c3e2365842d921347a8100a1a3c80235f5c94ac007`.
Its rejected-path plan was
`sha256:1ecdb73badf0d5b57b51069292c1e38777fad2d35802761d23458d597173bff5`.
Both ran to completion with the scripted model. Reference placement is unworkable on this release
because `open_reference` and `inline_ceiling` have documented proof only.

The four acceptance suites cover 44 criteria: 12 launch, 12 engine, nine provider and 11 record.
The CI acceptance log records the results and source commit for each criterion. The
[adapter reports](../src/mission_control/domain/search/table_data/evidence/deep_agents/adapter/)
retain the Temporal SDK, concurrent driver, drive outcome and injected record-loss cases.
HTTP and MCP returned the same ordered entries across both stages. Opening each stage's
submitted output through MCP reproduced its recorded digest.

The step-1 gate belongs to MCB-7. MCB-14 requires that gate and MCB-13, and owns the first
paid run. The MCB-13 walks used a disposable installation and made zero paid model calls.
[Source issue](https://github.com/jbell-rusty-vantage/ai-eng-mc-ks-specifications/blob/main/interviews/specs/issues/06-provider-port-and-deep-agents-adapter/MCB-13-the-walks-and-the-cells-qualified.md) · [OVE-256](https://linear.app/overtonbell/issue/OVE-256)

## MCB-6 landed, and the old code deleted · 2026-12-02

**MCB-6** (OVE-249), the build protocol's enforcers and commands, sat uncommitted on `c91b7c2` since 2026-12-01. At
John's word on 2026-12-02 ("Finish MCB-6", "I want the old code deleted") it was backed up as `backup/mcb6-dirty`
(`767aa55`, in the owner's checkout), replayed on `main` in an independent clone, and landed:

- `6af53e4`: the eleven enforcers main lacked, each with its planted violation; import-linter's six contracts;
  `./dev review`, `./dev gate`, `./dev sweep`, `./dev cut release`; CI's `check`, `accept` and `commits` jobs. What
  they found in MCB-9 to MCB-12's code is fixed: 16 module entries, strict types, `domain/search/table_data/` (the
  provider table's folder, renamed for 02's folder rule), the model factory's settings read in `bootstrap/`, the
  provider tests under `tests/conformance/providers/`, the launch walks in `tests/acceptance/launch_start_walks.py`.
- `blr` is pinned from the public `belllabs-records` at `7207e36` (O-02-11, the interviewer's reading); CI
  fetches its registry as `BLR_HOME`.
- `7bd2394`: 1,636 old files and 550 waiting entries deleted; fifteen runtime dependencies gone; `temporalio`
  pinned at 1.34.0. Read a deleted file back with `git show adf15ea2:<path>` ([history](REPOSITORY-HISTORY.md)).
- `73adf94`, `05e060c`: what CI's first `./dev accept all` found (identity, `BLR_HOME`, two walk constants, an
  executable bit). 01's AC-9 is off the built list (below).

Later the same evening, at John's rulings: the 449 old files under unenforced directives deleted (`directives.touched`
no longer counts a deletion, 02's entry 57), four more unused dependencies gone, and 01's AC-9 walked in its
build-step-2 form, the refusal `STORE_UNAVAILABLE` with the database stopped (01's entry 47). The waiting list
holds 70 entries: the 51 files the new code imports, and the agent tooling and data files it holds by name.

**CI on `05e060c`** ([run 47028423667](https://github.com/jbell-rusty-vantage/agentic-mission-control/actions/runs/47028423667)):
`check`, `accept` and `commits` pass. `./dev accept all` walked every built criterion: 00 4/4, 01 13/13, 02 12/12, 03
18/18, 04 11/11, 05 4/4, 06 1/1, 07 3/3; `not_built` are 01's AC-9, 02's AC-12 and what MCB-13 owes.

## MCB-12 · Execute and record a sealed workflow

On December 2, the owner approved retained F0 seal `B6FFB1VN` as rendered. The delegated agent
started run `aeb78583-6a1e-5345-9055-fb1d73d533d4` through the API. Three seconds later,
`show_run` returned `ended`, `completed` and `accepted: true`. Both units used the scripted
Deep Agents 0.7.43 adapter. The two blob readbacks matched their accepted hashes, and each
PostgreSQL session held 19 consecutive entries from `session_started` through `session_ended`.
[Retained approval, run, outputs and session records](../evidence/proofs/MCB-12-f0.json)

| Accepted output | Bytes | SHA-256 |
| --- | ---: | --- |
| `scan.sdks` | 51 | `66a659cfbdb441640d4a20ba36f330838f3391a9993eaeed2d260c1aa4e61dcc` |
| `summarize.summary` | 22 | `b09fdc97922ff820ec367f723a948cddbd9c07ce116ee8cfcc4c93058e7c0939` |

The assigned 04, 05, 06 and 07 walks passed on Python 3.13.18 in a disposable installation.
The three independent reviews closed all findings. When the retained scheduler resumed, it also
completed the previously approved MCB-11 F1 waiting on its queue. F1 ended accepted with four
accepted units and two skipped. MCB-13 owns release qualification. [Source issue](https://github.com/jbell-rusty-vantage/ai-eng-mc-ks-specifications/blob/main/interviews/specs/issues/05-engine/MCB-12-the-run-tick-unit-workflow-adapter-and-recorder.md) · [OVE-255](https://linear.app/overtonbell/issue/OVE-255)

## MCB-11 - Seal, approve and start a checked workflow

On December 2 the build agent checked and submitted the six-stage F1 SDK survey against the
qualified fixture table. The owner approved the exact configuration and plan hashes with renderer
version 1. The agent started run `7a988ddb-e761-550c-a46a-c18a2d392cc5`.
The API returned `active`, the approval row was `used`, and Temporal held one execution at
`mc/belllabs-local/ai-engineer/run/7a988ddb-e761-550c-a46a-c18a2d392cc5`.
All ten assigned 04 criteria passed locally, along with all eight assigned 03 criteria. The F0
walk also verified person launch and recovery after an interrupted Temporal start.
The pending and active readbacks are in the MCB-11 Codex ledger. The release table has zero
qualified cells. MCB-12 owns the run workflow body and MCB-13 owns release qualification.

## MCB-10 · Check a workflow selection

The API registers `validate`, `check` and `fit`. Missionctl and MCP use the generated contracts.
Local `missionctl validate <file> --json` reads a draft with the API stopped. A check compiles the
manifest against the selected seed catalog and provider table, uploads immutable refusal details,
then records the result and any passing lock in Mission Control's PostgreSQL database. The owner's
credential supplies the tenant and principal. Repeating a check with the same workflow, manifest
and world returns the recorded result.

With the local stack running, the following walk calls the installed CLI twice, reads the PostgreSQL
rows and refusal detail, prints the replies, and restarts the API on the ordinary release table.

```powershell
.venv/Scripts/python.exe -m pytest -q -s tests/acceptance/test_03_manifest_and_compiler.py::test_f1_check_through_missionctl
```

F1 selects Deep Agents for an SDK survey. The passing reply reports ten entries and
`FORECAST_UNAVAILABLE`. The failing version changes the audit stage's report binding to
`merge.repor`. It returns `BINDING_UNCOVERED` and a replacement edit to `merge.report`.
The qualified provider cells used by this walk belong to the test folder. The release cells
remain documented or unread. Launch and result retrieval belong to later issues.

The real-stack acceptance commands are `./dev accept 03-manifest-and-compiler` and
`./dev accept 07-record`. Under FV-D190 a partial-stage fit returns the compiler's original
`OUTPUT_MISSING` open item and zero provider lines. Responses that exceed their bounds report omissions. Each check
result records its full findings and lock independently of the size of its reply.

The workflow-check implementation landed in `f94949b13078c4878cbb6b68db6ca3aaea83a132`.
Its first Linux acceptance run caught a restart race. The local stack now waits for the old
process to exit and checks the bind address before launching its replacement. This lets the
walk distinguish the fixture API from the release API during both configuration changes.

## MCB-9 landed (OVE-252), 2026-12-01

MCB-9 landed as `144a9665adde5ec689a84dace595ab78e97abd38`. Its three push CI jobs passed in run 46795425870.
The first Scheduler proof uses 03's two compiled GraphIR files.
Eleven distinct tick cases cover F0, the false condition in F0, and both F1 outcomes. F1 ends
completed on each path, with acceptance false when the deep scan is rejected.

The twelve issue tables passed 363 cases. The ordinary canon pull staged the pin and closed sets from
specifications commit `5d5d437` (FV-D188 and FV-D189). All three parts of the normal check passed,
with 865 tests passed and three pre-existing compiler skips. Three rounds of independent build
reviews and the reports are in the Codex ledger under `build/MCB-9/`. Spec 07 question 22 records
the three published sets for fact types and open and close bodies.

05 build question 18 records a closed run with 262,140 bytes of mandatory observations. Its required
Complete gives a 262,215-byte envelope, with zero admissible units. The current implementation
keeps the observations together and decides the run's end immediately. John approved the exception
for mandatory completion with zero admissions. Every terminal step returns `more=false`, including
fail-fast with a listed attempt still pending. Ordinary admissions were verified at exactly
262,144 bytes with and without additional ready work.

The 04 and 05 machine tables follow 00 A5. MCB-10 should compose the compiler with
`release_registries()` to install the join check. MCB-12 migrates the old StageGraph service and
workflow callers and removes the historical interface with its last user, per 02 section 7.1.
MCB-11 owns launch SQL parity. MCB-12 and MCB-13 own the recorder and read interfaces.

John brought SD-173 forward for MCB-9 and MCB-10, superseding the earlier scheduling hold.
Execution state belongs in Mission Control's database. The integrated enforcer rejects a domain-schema
write, an alternate database, and a durable execution-state file. The MCB-6 owner's deferred-path
comparison reports zero violations on this change. The local Codex hooks and MCB-6 edits remain in
their owner's checkout. The generated map includes the seven issue modules and Compiler's registry.
Paid calls were zero. Exact pushed-commit CI and closure are recorded in the issue and build ledger.

## Last closed: MCB-8, the compiler's pure modules (OVE-251), 2026-11-30

**A manifest's bytes go into `Compiler.compile` with a `CompileWorld` and come out as a `GraphIR` and a lock, or as
refusals, open items and warnings in the one refusal shape**, with no server, no database and no clock. Built in a Git
worktree (`wt/MCB-8`) beside MCB-3 and landed on `main` by a fast-forward after a rebase.

- **The Expression evaluator** (03's 7.1, A7) in `domain/engine/expressions/`, over `cel-expr-python==0.1.4` (the only
  importer, `[drivers].cel` of `tools/quality/imports.toml`): `compile` with its three bounds counted on its own parse of
  CEL (the library gives no tree), the boolean result, `checked` bytes of RFC 8785 JSON with the pin as a constant;
  `eval` gives `None` only for CEL's missing fact and raises `ExpressionFault` for any other fault; `functions()`;
  `CEL_RESERVED`. The watcher grammar's bounds come from it.
- **The compiler** (7.2 to 7.6, A1 to A8, A11, A12) in `domain/engine/compiler/`: the manifest's types and YAML 1.2
  parse; one base schema (`manifest_schema()`); the four registries (`registry/compiler_registries.py`; the registry
  of codes the same in any order of registration); the Contract resolver (`contracts/`); the thirteen passes in both
  modes with containers, fragments, layers and whole-ness; `validate`, `needs`, `compile_fragment`, `check_forecast`,
  `check_stage_cells`, `judge_cell` (03's five arguments, `stage_where` optional), `resolve_pointer` and `apply_edit`
  (the one resolver); `domain/engine/canonical_json.py` (A8's form, read both ways).
- **`SeedCatalog`** (`application/authoring/seed_catalog.py`, section 2's rules 1 to 6) and **the seed directory that
  ships**, `application/authoring/seed_items/` (`SHIPPED_SEED_DIR`; its transfer limits are F0's until 13 gives them).
- **Stand-ins**: `SeedCatalog` (step 3), `AGENT_FRAGMENT` (3), `AGENT_STANDARD_OUTPUTS` (4).
- **Tests** (all in `./dev check`): the compiler's table (F0; F1 to a `GraphIR` and a lock of ten entries; the five
  refusals of 5.10 compared whole; one case per in-process line of 18.3, each edit applied and compiled again; 3
  pending for 21's slot form and 17's `links`), the evaluator's and the resolver's tables of 18.4, and
  `tests/checks/test_compiler_same_bytes.py` (18.6). The independent scripts that computed the lock hashes and chose the
  hash seeds are in the ledger, `.ledger/claude/build/MCB-8/scripts/`.
- **`./dev check`** starts its pytest run without the repository variables Git exports to a hook (`652a265`): in a
  linked worktree they once made the planted runner write the worktree's index and set `core.bare` (02's build
  questions, entry 27).
- **No criterion of 03's acceptance closes here**: every one walks the stack (MCB-10, MCB-11).
- **Readings and conflicts** are 03's build questions from entry 10 (the research workspace).

**For MCB-10** (also written into its issue file): the World reader (`for_draft`, `for_lock`, A9's loop over
`Compiler.needs`, `WORLD_UNAVAILABLE`, the defect after eight reads, `MC_SEED_DIR` against `SHIPPED_SEED_DIR`); the draft
check (`check`, `prepare_submission`, `NoWindowComposer`, `FORECAST_UNAVAILABLE`, the `detail_ref` puts, the lock's join:
no lock when the forecast refuses); the operations `validate`, `check`, `submit`, `fit` (stand-ins `NoWindowComposer`,
`CheckRequest`, `derive_workflow_id`) and 18.5; the API's snapshot of codes from `CompilerRegistries.codes()`, the
take-over of 01's stand-in; and the deletion of today's manifest code with its callers, module by module (listed in
MCB-10's issue file). Elsewhere: `watcher_conditions.py`'s grammar waits for 16; `imports.toml`'s required tables are
MCB-6's; `TenantId` and `PrincipalId` are declared in `compile_types.py` until 01's arrive; `.sdlc/modules.json` lacks the
evaluator's entry.

## Closed before it: MCB-3, the registry, the surfaces, the four processes and the installer (OVE-246), 2026-11-30

**One registry entry gives three surfaces on four processes.** `show_status` answers the same, field for field but the
request id, through `POST /v1/reads/show_status`, the MCP tool at `/mcp` and `missionctl show_status --json`, on the four
processes `./dev up` starts after the installer.

- **The edge** (01's 7.2 to 7.6): `domain/surface/` (`edge_types`, `operation_registry` with A1's every reason, `shape`,
  `contract_hash`, `snapshot`, `changed_since`, `reads_compatible`, RFC 8785 JSON; `surface_generator` with `routes`,
  `mcp_tools`, `cli_commands`, `skill_entries`, `check_ceilings`, `tool_list_items`, `envelope`, `to_wire`;
  `local_operations`, empty until step 2); `application/edge/` (`edge_codes` holds the ten codes and every `why` and
  remedy as templates, `request_parse` with the one request-id rule, `request_verifier`, `operation_dispatcher` with
  `dispatch`, `dispatch_for_agent`, `authenticate`, `fault_refusal`, `repeat_passing`, `local_dispatch`, `show_status`,
  `startup`); `adapters/local/` (`local_issuer_keys`, Ed25519; `seed_principals`, YAML 1.2).
- **The processes** (7.8, A8): `bootstrap/api_process`, `scheduler_process`, `work_process`, `ingress_process` start through
  `bootstrap/serving.py` (one request id per start, the start-up checks, and nothing but `GET /healthz` answered until
  they pass); `bootstrap/process_settings.py` reads 01's `MC_` settings and nothing else (today's `bootstrap/settings.py`
  waits for its readers); `release.py`; `adapters/postgres/scope.py` holds 7.7 alone (the wrappers type-checked again);
  `adapters/temporal/temporal_client.py`; `adapters/storage/object_storage_probe.py`.
- **The installer** `mission-control install [--mint]` (`bootstrap/install.py`, 7.9): schema 1.0.0 under the installer
  lock, the seed file's tenant, the issuer's keys, the owner's `missionctl` profile; `./dev up` runs it before the
  processes.
- **The binders** (7.4): `interfaces/http/api_binder.py`, `interfaces/mcp/mcp_binder.py` (stateless JSON-RPC at `/mcp`),
  `interfaces/socketio/socketio_binder.py` (authenticates at connect, nothing more), `interfaces/cli/missionctl.py`. Each
  calls the dispatcher and holds no rule.
- **`.generated/registry.json`** is the first snapshot, tracked; `canon.name` reads the operations from it. It is written
  from `snapshot` by a script in the ledger until MCB-6's `./dev docs --snapshot`; `missionctl` reads it.
- **Deleted**: Redis (code, settings, pin), today's socket server, `bootstrap/cli.py`, `technical_api.py`, `realtime.py`,
  `interfaces/mcp/__main__.py`, the `token` command, `adapters/auth/operator_token.py`, `scripts/socketio_smoke.py`, and the
  canon's stand-in path for the missing snapshot.
- **Stand-ins** (`tools/quality/stand-ins.toml`): `SeedPrincipals` (step 2), `OwnerAuthority` (3), the installer's minting
  (3), `approximate_tokens` (3), the snapshot's codes being the edge's ten (2). **`directives.toml`** holds 01's 34 rows of
  16.2 (15 `unenforced` until MCB-6's enforcers).
- **Tests**: five tables (`operation_registry`, `surface_generator`, `operation_dispatcher`, `startup`, and `missionctl`, a
  sixth file 01's 18.2 does not name: 01's build questions, entry 26); `tests/acceptance/test_01_architecture.py`.
- **Evidence**: `./dev accept 01-architecture`: AC-1 to AC-13 pass; AC-14 is written and waits for `./dev docs` (MCB-6).
  `./dev accept 02-code-organization-and-build-protocol`: AC-4 closes here (with AC-5, AC-6, AC-8).
- **Readings and conflicts** are 01's build questions, entries 2 to 46 (the research workspace): among them the 7.10
  signatures the code changed, 5.8 against 9.3 on the profile, EdDSA against `Ed25519`, and the step-1 waiting entries
  below.

**Left for later issues, by name:**

- **Step 1's gate** must rule on seven step-1 waiting entries of 01 whose importers belong to later steps
  (`bootstrap/api.py`, `bootstrap/worker.py`, `adapters/temporal/client.py`, `adapters/auth/jwt.py`,
  `interfaces/cli/exits.py`, `application/guide/operations.py`, `skills/mission-control/references/operations.json`),
  and on `bootstrap/settings.py` (step 2, readers to step 6) and today's scope helpers in
  `adapters/postgres/run_control/canonical.py`, which still set `mc.tenant_id` for 25 waiting callers (entries 24, 34, 45).
- **MCB-6**: `./dev docs` writes `.generated/registry.json`, `skills/mission-control/entries.json` (AC-14), the directives
  block of `AGENTS.md` and its baseline; `./dev cut release` and the `surfaces.ceilings` enforcer call `check_ceilings` and
  `reads_compatible`; Redis in `docker-compose.yml` and `.env.example`; `.sdlc/modules.json` still says "make preflight";
  `.agents/error-solutions/python-inline-async-def.yaml` names the deleted `scripts/socketio_smoke.py`.
- **Step 2 (04)**: `SeedPrincipals` gives way to the principal table; the edge's four refusals step 1 cannot show
  (`PERSON_ONLY`, a revoked principal, an `acting_for` with no person, a `service` principal off the API) are walked there.

## Closed before it: MCB-4, the canon in the repository (OVE-247), 2026-11-30

**The canon is in `canon/`**: the ten files of the research workspace's `synthesis/canon/`, byte for byte, with
`cards.yaml` (the seventeen feature cards' front matter), `retired.yaml` (the naming conventions' section 4) and
`SOURCE.toml` (the workspace's commit `a71028e`, its date, the twelve hashes). Never edited by hand: `canon/` changes
only by a pull, as a commit of its own.

- **`./dev canon pull`** (`tools/canon/pull.py`, 00's A3), with `DEV_CANON_DIR` set to the workspace's
  `interviews/sessions/FV-S1/synthesis/canon`: copies, checks every card against 00's 5.5, writes the record, then the
  three derived files from `canon/` alone (`tests/tables/machines/directive_table_row.toml`,
  `src/mission_control/domain/surface/feature_keys.py`, `tools/quality/retired-names.toml`), stages exactly those
  and prints the commit message. It refuses a staged index, an uncommitted workspace, a card that breaks 5.5; a pull at
  the recorded commit says "nothing to pull", or writes again what a hand edit broke. `--root` names another tree.
- **The Canon enforcer** (`tools/quality/canon.py`) runs **`canon.source`** (00's A2) and **`canon.name`** (A1) in
  `./dev check`, the hook and CI.
- **`canon.name`** (00's A1, `tools/canon/names.py`) **runs in the Canon enforcer** since 2026-11-30 (`d154cf4`),
  beside `canon.source`. Its first run had refused eight members of 1.0.0's CHECK lists that no closed set of the
  canon held; by John's decision FV-D187 the canon gained five closed sets that hold them (kinds of an entry's cause,
  effects of a launch policy rule, writers of a lock, types of a provider checkpoint's body, JSON value types),
  pulled at `1f88b8d`. Its planted violation (`tests/enforcers/canon/name/`), its 28 cases and the stand-in row for
  the missing registry snapshot (`tools/quality/stand-ins.toml`, which MCB-3 removes with its first
  `.generated/registry.json`) came in with it. A canon that lacks a file now exits 2 with both rules' lines (00's
  entry 14), and AC-2 step 3 says so.
- **`./dev why <id>`** (`tools/canon/why.py`, 00's A4) prints the row an id names from `DEV_SPECS_DIR` and the session
  files: every form of 00's 5.6, its refusals, at most 6,000 characters with a cut line; `--page <path>` checks a
  page's ids. `docs/tools/trace.py` keeps only `check` (the commit-msg hook, CI) until MCB-6.
- **`./dev search <words>`** (`tools/search/search.py`, moved from `docs/tools/okf_search.py`) ranks the documents and
  one entry for each row of `canon/`'s nine family files, with its `Decided by:` line.
- **`docs/provenance.md`** says what an agent is given and never reads; the root `AGENTS.md` carries 00's three
  sentences under "Provenance".
- **Evidence**: `./dev accept 00-canon-and-provenance`: AC-2 and AC-3 pass (last at `d154cf4`, evidence `a91459f`).
  AC-1 and AC-4 are written whole and wait
  for MCB-6's `./dev docs` (which must take `--root`: 00's build questions, entry 15). The pull's refusals that no walk
  reaches are held by `tests/checks/test_canon_pull_refusals.py`, but for an uncommitted `NAMING.md` (A3 step 3's
  last part), which no test holds.

## Closed before it: MCB-5, schema version 1.0.0 and the local stack (OVE-248), 2026-11-30

**The stack installs schema version 1.0.0**, cut from the section 8 of 01 and 03 to 07: 27 tables, 46
functions (15 of them internal), 24 named reads, the two owning roles and the seven logins.

**To bring it up:** `./dev up` (a first run writes the five files of `deployments/local/.generated/`, never
committed), or `./dev up --fresh` (removes the volumes `postgres-data`, `temporal-data`,
`object-storage-data` and the five files, then a first run). It starts the four services of
`deployments/local/compose.yaml` (`postgres`, `temporal`, `temporal-store`, `object-storage`: PostgreSQL 16,
the Temporal server 1.31.0, SeaweedFS 4.55), applies Temporal's schema, makes the namespace
`mission-control` with the keyword search attributes `McRun`, `McAddress`, `McKind`, the role `mc_admin` and
its database `mission_control`, waits for a signed `HeadBucket` of the custody bucket, and installs 1.0.0 with
each login's password from `local.env`. `./dev down` stops it and keeps the volumes. About 14 seconds.

- **Ports**: 7.4's are the defaults (55432, 7233, 8333). A first run that finds one taken takes the next free one
  and writes it into `local.env` (John's ruling of 2026-11-29). On John's machine 55432 and 7233 are held by the
  stack of today's `docker-compose.yml` (project `biotech-research-ingestion-evaluation-system`), so the new
  stack, project `mission-control-local`, runs on 55433 and 7234. `--fresh` removes only its own volumes.
- **The claim** (02's build question 24): a session is its working tree. `./dev up` takes
  `<DEV_LEDGER_DIR>/stack-claim.md` and keeps it, refusing one another tree holds; `./dev down` gives it back.
  `./dev accept` takes it for its walk when it is free and gives it back after; while another tree holds it, it
  waits (every 5 s, at most 30 min, or `DEV_CLAIM_WAIT_SECONDS`) and then exits 2 naming the holder. With no ledger,
  as in CI, no claim is taken and `./dev up` says so.
- **In a Git worktree** `./dev` reads the main tree's `local.env` and starts nothing; `./dev up --fresh` and
  `./dev restart` refuse there.
- **The contract package** (`packages/mission-control-db-contract/`): `mc-db-contract generate | cut <version>
  | prove [--generated F] | check [<database>]`, and `install(connection, logins, version)` with
  `installer_lock(connection)` for MCB-3's installer. `./dev cut schema <version>` is the cut; a later
  specification's version takes `--specification <key>`. `./dev check contract` is the contract enforcer, on
  the stack's database.
- **Evidence**: `./dev accept 02-code-organization-and-build-protocol`: AC-5, AC-6 and AC-8 pass (AC-4 closes
  with MCB-3). `./dev accept` reads the stack's versions and exits 2, writing nothing, when it is down.
- **What the cut deleted** stays at the tag `step-0`: the seventeen earlier releases, the release inputs, the
  second migration chain, the old tool `mission-db` and its commands, the package's `component/`,
  `bundle-sources/`, `scripts/`, most of `runtime/` and `seeds/`, today's `scripts/dev/` stack scripts, and the
  settings check. `config/planes.toml` is `tools/dev/planes.toml`, its local plane `local-stack`.

## Next

Step 3: MCB-18 writes its specifications (08 onward) and cuts its issues; MCB-15, the priced Linux trial,
waits for John's price. The issue that closes step 3 makes its feature maps and runners and re-runs the
operability bench and a blind pass ([BUILD](BUILD.md#feature-maps)).

## For John

1. **Answered 2026-12-02**: the 449 old files deleted (ruling a, 02's entry 57); 01's AC-9 walks 18.3's step-2 form.
2. **The `Dispatcher` alias** in `interfaces/http/api_binder.py` stays until SD-39 is enforced and `mcp_binder.py` may change.
3. **O-02-11** is the interviewer's reading (02's entry 56): `blr` from the public repository at a commit.
4. **Step 1 tag publication** belongs to John. From the integration checkout `MCB-fast-push`, run
   `git push --no-follow-tags origin refs/tags/step-1:refs/tags/step-1`.
5. **Your checkout** `platform/agentic-mission-control` is on `main`; MCB-6's old working tree is the branch
   `backup/mcb6-dirty`.
6. From before: 02's entries 28 to 55, 01's 2 to 46, 03's from 10 (builders' readings to confirm or refuse); the
   retrieval bench (02's entry 49); the old `biotech-research-ingestion-evaluation-system` containers still running.
7. **From MCB-16, answered by John on 2026-12-04** (02's entries 67 to 72, 01's 48), and done: the old
   retrieval bench deleted, the operability bench its measure; 102 dead paths of deleted code pruned from
   `directives.toml` (rows whose every path is a future home kept whole); the superseded skills
   `belllabs-method` and `sdlc-docs`, five stale `.cursor/rules` and four stale error notes deleted, the rest
   rewritten around `docs/BUILD.md`, the code map, the feature maps and `./dev`; `missionctl --help` added.
   `missionctl submit --inputs '<JSON>'` always worked: MCB-16's report that it could not was a PowerShell
   quoting mistake in its own test.
