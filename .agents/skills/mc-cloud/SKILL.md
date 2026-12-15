---
name: mc-cloud
description: Use when starting, checking, recovering or submitting a Mission Control workflow in an isolated BellLabs AI Engineer backend on Claude Code or Codex.
---

# MC cloud operator

Read [the MC runbook](../../../docs/CLOUD.md) and [the shared launcher guide](https://github.com/jbell-rusty-vantage/belllabs-design/blob/main/platform/environment/AI-ENGINEER-CLOUD.md). Explicitly read the four repository guides from their checkouts.

From the common parent run `./belllabs-design/belllabs doctor`, then `install`, `up ai-engineer`, `status` and `verify` using the same executable. Use one clean independent clone per repository. Leave private environment files, hosted services, other Compose projects and retained runs alone.

Confirm the isolated MC database and all four roles. Check the signed KS catalog and native descriptor independently. The quota workflow uses a free knowledge stage. Report verification only after MC's reopened bytes and the KS reader agree. Retry with the existing state and request keys.

`mission` stops for human review. Never approve a user submission, copy a reviewer key or infer spend authority. Use `evidence` to export the permitted receipt before `down`. Preserve the run and approval IDs, pins, refusals and next action. Keep credentials and private outputs out of Git and chat.
