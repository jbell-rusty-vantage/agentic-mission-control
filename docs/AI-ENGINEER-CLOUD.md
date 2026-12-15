# AI Engineer cloud inspection

This page covers hosted inspection. Use [the isolated development runbook](CLOUD.md) for Claude Code and Codex tasks. Leave hosted credentials out of those tasks.

From the Mission Control runtime checkout run `./dev aieng profile` to see the selected project, storage plane, logical installation and Temporal namespace. In PowerShell use `.\dev.ps1`. These developer commands use the runtime's pinned environment. The coordinator continues to operate runs through `missionctl`.

| Question | Command | Evidence |
| --- | --- | --- |
| Which execution handled this Mission Control run? | `./dev aieng temporal <mission-control-run-uuid> --limit 25` | Namespace, workflow and Temporal execution IDs, status, task queue, and the first bounded page of event IDs, types and times. The queue belongs to the root workflow. |
| What database am I reading? | `./dev aieng db` | Registered Supabase project, effective PostgreSQL role and the installed contract's own `api.database_release()` response. Inspect its state as well as its release before interpreting results. |
| Do stored bytes match their registration? | `./dev aieng artifact <artifact-uuid>` | Registered bucket and object path, byte count, expected and observed SHA-256. A mismatch returns exit 1. Use the UUID from the service's artifact registration or upload receipt. |

**Temporal Cloud.** Set `TEMPORAL_CLOUD_ADDRESS`, `TEMPORAL_CLOUD_NAMESPACE` and `TEMPORAL_CLOUD_API_KEY` for the intended namespace. Set `AIENG_MC_INSTALLATION` to the running deployment's logical `MC_INSTALLATION` value. The runner derives the stable workflow ID with the runtime's own naming function and pins the history read to the described execution. A disposable local run will only have history in its own local namespace.

**Remote database.** The existing [plane registry](../tools/dev/planes.toml) supplies the project and reader DSN location for `aieng-db`. The reader needs permission to execute `api.database_release()` and, for artifact inspection, select the registered metadata. Both commands open a read-only session through the existing identity guard.

**Storage.** Set `AIENG_DB_PUBLISHABLE_KEY` for that project and `AIENG_STORAGE_ACCESS_TOKEN` to a signed-in user's access token with permission to read the object. The runner resolves the registered UUID through PostgreSQL, then streams a single authenticated Supabase Storage GET. The response contains digests and metadata. HTTP 403/404 can indicate an inaccessible object, missing object or missing read policy. Only registered buckets in `aieng-storage` are eligible.

**Issue context.** Set `DEV_SPECS_DIR` to the specifications checkout's `interviews/specs`, then run `./dev context MCB-13` (or another issue). It reads the issue and interview sources on disk; `./dev why FV-D172` opens the full decision.
