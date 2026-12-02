# Trusted composition and startup

The four processes of 01's 7.8 are `api_process.py`, `scheduler_process.py`,
`work_process.py` and `ingress_process.py`, each started as `python -m
mission_control.bootstrap.<process>_process` (by `./dev up` locally); `install.py` is the
installer, `mission-control install [--mint [--agent <name>]]` (04 section 7.8). `process_settings.py` reads their `MC_`
settings (5.9) and nothing else; `serving.py` is their one lifecycle (9.5): the log, step 0 of the
start-up checks, the health check at 503, the checks, then 200 and serving, or the refusals on
standard error and exit 1. Today's api.py, worker.py, preflight.py and settings.py wait on the
waiting list for their owners;
common_installation.py verifies the installed common release and, when the application declares
one, the release of the bound database (VER-S1); composition.py wires actual repositories and
application services. application_profiles.py loads the
installation's `deployments/<app>/application.toml` (OC-R4); bootstrap passes the application
id explicitly and never discovers profiles or names an application in code.

Validate binding digests, actual persisted installation identity, the attested
release and fingerprint, restricted roles and configured queues before readiness. Startup never invents
catalog definitions or policy grants, migrates schema or fetches token-supplied keys.
The four processes and the installer read only settings named `MC_`, with no alias; today's
waiting `settings.py` and its `MISSION_CONTROL_HOME` are read by no process of 7.8. Never resolve
deployment secrets from the installed wheel location.

storage_mode is production_common only; missing or mismatched evidence fails
closed with no transitional fallback. Test real startup with restricted PostgreSQL
pools and signed identity. Operator guide: docs/MISSION_CONTROL_LOCAL_API.md.

<!-- BEGIN:sdlc-module id=bootstrap -->
## Trusted composition and startup
Trusted startup and composition. Covers the API and worker factories, read-only preflight, the common-release check, the release check of the bound database and the wiring of repositories and services; bootstrap passes the application id explicitly and never discovers profiles.
Entrypoints:
- api.py — Configured scoped API: uvicorn mission_control.bootstrap.api:create_app --factory…
- preflight.py — Read-only validation of the configured Mission Control installation
- composition.py — Concrete per-installation PostgreSQL composition over the common component
- settings.py
- manifests.py — Composition of the Mission Manifest service
- common_installation.py — Read-only verification of an installed common mission_control component
- subscriptions.py — Composition for subscriptions: scoped services and the relay loop
Also: worker.py, ingress_drainer.py, owner_probe.py, trusted_judgment.py, application_profiles.py, provider_auth.py, selection.py, hosted_readonly.py, resolution.py, model_profiles.py, session_time_travel.py, host_preflight.py, runners/, runtime_control.py (+23)
Invariants:
- storage_mode is production_common only; missing or mismatched evidence fails closed with no transitional fallback.
- Startup never migrates schema, invents catalog definitions or policy grants, or fetches token-supplied keys.
Explained by (docs/knowledge): operations, interfaces, application-profile, owner-probe-bootstrap, persistence, wake-channels
Decided by (docs/adr): ADR-0002, ADR-0003, ADR-0009, ADR-0015, ADR-0017
Depends on: application, adapters.postgres, adapters.temporal, adapters, interfaces.http, adapters.deep_agents (+17) · Used by: adapters.temporal, interfaces.mcp, adapters, adapters.agent_server, interfaces.http, adapters.capabilities (+1)
Verify: ./dev check; ./dev up (the four processes and the installer)
<!-- END:sdlc-module -->
