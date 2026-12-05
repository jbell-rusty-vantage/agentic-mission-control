---
type: Guide
title: "Feature maps: where a feature lives, and how to drive it"
description: "The index of Mission Control's feature maps: what each maps, how a map is written from the registry, the code map and the contract, how to drive a mission with ./dev, the exit codes, and what is not mapped yet."
tags: [mission-control, feature-map, dev, runners]
questions:
  - How do I drive a mission end to end and read its outputs?
  - How do I send, watch and record a run with ./dev?
  - How do I keep the evidence of a run, its transcript and receipt?
  - Where does a feature live?
  - What do the exit codes of the runners mean?
---
# Feature maps

A feature map follows one feature the way a user meets it, part by part, and names for each part its
operation, its module, the tables it writes, the acceptance file that walks it and the command that
drives it. A map is written by `./dev docs` from its source `features/<map>.toml`, the Operation
registry, `.sdlc/modules.json` and the contract package's SQL (`tools/dev/feature_maps.py`). Never edit
a map's `.md`: edit its `.toml`, then run `./dev docs`. `./dev check` fails while a map is stale
(`shells.generated`) or names an operation, a `./dev` command, a `missionctl` command or a path that no
longer exists (`features`).

| Map | What it maps |
| --- | --- |
| [spine.md](spine.md) | One mission checked, launched, run and read back: the spine of steps 1 and 2 |

For a module rather than a feature, read the [code map](../docs/CODE-MAP.md): every module, its paths,
its tests and the command that verifies it.

## Drive one mission at no cost

The scripted model replaces the vendor model (SD-164), so this costs nothing and is what CI runs:

```text
./dev up --seed tests/tables/compiler/fixtures/seed_f0
./dev status
./dev send tests/tables/compiler/fixtures/manifests/f0.yaml --input topic="agent SDKs"
./dev watch RUN_ID
./dev record RUN_ID --kind output_submitted
./dev evidence RUN_ID
./dev down
```

`./dev send` prints the run's id. It checks the manifest, submits it, answers the approval yes with the
owner's profile (a person's act, on the API only), and starts the run. `./dev evidence` writes
`.generated/runs/RUN_ID/`: each output reopened and re-hashed, `transcript.md` and `receipt.json`. The
folder outlives the stack, and `./dev evidence --check .generated/runs/RUN_ID` re-hashes it with no
stack. The six-stage fixture is `tests/tables/compiler/fixtures/manifests/f1.yaml` on the seed
`tests/tables/compiler/fixtures/seed_f1`. A paid run needs a vendor seed, the owner's ceiling and a
transcript beside its receipt (`docs/BUILD.md`, "Paid fixture transcripts"):
`./dev evidence RUN_ID --out DIR --receipt RECEIPT.json --objective "what it proves"`.

The same operations without `./dev`: `missionctl <operation> --<field> VALUE`, with a manifest's path
last, as the map's last column shows. Its commands are listed in `skills/mission-control/entries.json`.
`missionctl` and `./dev` read the profile `<home>/.missionctl/<installation>.json` that `./dev up`
writes; `--profile <installation>` picks another. Over MCP, the API process serves `POST /mcp` with
the profile's token as a bearer token.

## Exit codes of the runners

| Exit | `./dev` (every command) | For `send`, `watch`, `record`, `evidence` |
| --- | --- | --- |
| 0 | done | `watch`: the run ended completed and accepted |
| 1 | a check failed | a refusal; a run that ended otherwise or still runs at `--timeout`; evidence whose bytes disagree |
| 2 | usage, or a check that could not run | usage |
| 3 | the environment is not ready | the stack does not answer, or no profile |
| 4 | refused by policy (`./dev db`) | not used |

`missionctl` keeps its own: 0 a reply, 1 a refusal to mend, 3 `UNAUTHENTICATED`.

## Not mapped yet

| What | Why |
| --- | --- |
| Goal to draft, component discovery | Not built: step 7 (MCB-47, MCB-64, MCB-86) |
| Knowledge Services | Not built in Mission Control: the seam row of [spine.md](spine.md#knowledge) |
| Data planes (`./dev planes`, `./dev db`) | Build tooling, not a feature of the product: `tools/dev/planes.toml` |
| The build protocol (`./dev check`, `accept`, `gate`, `cut`) | In [BUILD](../docs/BUILD.md) and `./dev --help` |

## When a map is made

A step's feature maps and runners are made when its parts near full function, by the last issue before
that step's gate, and never before the part works ([BUILD](../docs/BUILD.md#feature-maps)).
