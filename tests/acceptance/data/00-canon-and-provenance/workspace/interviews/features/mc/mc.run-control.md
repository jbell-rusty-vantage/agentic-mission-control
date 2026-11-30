---
type: Feature Card
key: mc.run-control
title: "Steer, pause, cancel and budget a run"
cluster: mc
status: draft
release: "?"
eval_target: "qualified"
aliases:
  journeys: [GF10, GF12]
  items: []
  mc_catalog: [R06, R07, R08, R10, F05, F11]
  subunits: []
  service_features: []
decisions: [FV-D1, FV-D3, FV-D6, FV-D20, FV-D21, FV-D23, FV-D25, FV-D33, FV-D35, FV-D40, FV-D41, FV-D42, FV-D43, FV-D69, FV-D135, FV-D143, FV-D144]
grid:
  - {actor: person, role: "the installation's owner", surface: api, value: "?", operation: null, stories: []}
  - {actor: person, role: "the installation's owner", surface: mcp, value: "?", operation: null, stories: []}
  - {actor: person, role: "the installation's owner", surface: harness, value: "?", operation: null, stories: []}
  - {actor: person, role: "the installation's owner", surface: in_app_agent, value: "?", operation: null, stories: []}
  - {actor: person, role: "the installation's owner", surface: web, value: "?", today: implemented, operation: null, stories: []}
  - {actor: agent, surface: api, value: "?", operation: null, stories: []}
  - {actor: agent, surface: mcp, value: "?", operation: null, stories: []}
  - {actor: agent, surface: harness, value: "?", operation: null, stories: []}
  - {actor: agent, surface: in_app_agent, value: "?", operation: null, stories: []}
  - {actor: agent, surface: web, value: "?", operation: null, stories: []}
  - {actor: run, role: "an agent session inside a run, on the run's grant", surface: api, value: "?", operation: null, stories: []}
  - {actor: run, role: "an agent session inside a run, on the run's grant", surface: mcp, value: "?", today: implemented, operation: null, stories: []}
  - {actor: run, role: "an agent session inside a run, on the run's grant", surface: harness, value: "?", operation: null, stories: []}
  - {actor: run, role: "an agent session inside a run, on the run's grant", surface: in_app_agent, value: "?", operation: null, stories: []}
  - {actor: run, role: "an agent session inside a run, on the run's grant", surface: web, value: "?", operation: null, stories: []}
  - {actor: service, surface: api, value: "?", operation: null, stories: []}
  - {actor: service, surface: mcp, value: "?", operation: null, stories: []}
  - {actor: service, surface: harness, value: "?", operation: null, stories: []}
  - {actor: service, surface: in_app_agent, value: "?", operation: null, stories: []}
  - {actor: service, surface: web, value: "?", operation: null, stories: []}
records:
  reads: [sandbox]
  writes: [artifacts]
codebases: [platform/agentic-mission-control, platform/mission-control-web]
issues: []
evals: []
---

# Steer, pause, cancel and budget a run

A fixture card of specification 00's acceptance walks: 5.5's valid front matter with its key and title changed.
