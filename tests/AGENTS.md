# Verification navigation

The automated test suite was removed on 2026-11-29 ahead of the rebuild (owner decision). What is
left here is not tests:
- `fixtures/` holds data the runtime and scripts read (recorded provider frames, discovery
  projections, manifests, MCP tool lists, custody sources). Keep it until the code stops reading it.
- `support/`, `qualification/two_project/domain_fixtures.py` and
  `unit/authoring/manifest_launch_fixture.py` are the helper modules that `scripts/` and
  `experiments/knowledge_loop/` still import (the local stack, watch and dry-run tools).

New tests come back with the build issues that need them. When they do: fake only what we do not
control (models, provider APIs, Knowledge Services, clock), one double per boundary; use real
PostgreSQL and Temporal ([RECOMMENDATION section 1](../docs/specs/agentic-sdlc-2026-11/test-suite-review-2026-11-17/RECOMMENDATION.md#1-how-to-decide-what-a-test-may-fake)).
No provider spend without authorization; destructive setup only on generated `mct_*` names.

<!-- BEGIN:sdlc-module id=tests -->
## Verification navigation
Fixture data and helpers the runtime and scripts still read. The automated test suite was removed on 2026-11-29 ahead of the rebuild.
Entrypoints:
- fixtures/
- support/
- qualification/
- unit/
Invariants:
- Delete a fixture or helper only after nothing in src, scripts or experiments reads it.
- Destructive fixture setup never targets live or unknown databases.
Explained by (docs/knowledge): environment-preparation, instruction-layering, selection-workspace, stage-graph
Decided by (docs/adr): ADR-0013, ADR-0025, ADR-0042, ADR-0044, ADR-0063
Verify: make check
<!-- END:sdlc-module -->
