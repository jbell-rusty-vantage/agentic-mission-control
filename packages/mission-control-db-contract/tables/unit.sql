-- 05-engine, section 8, Table `unit`: one row for each unit of a run: its stored status and everything Activation and the Scheduler decided about it.
-- reading: "an address" is checked by its length only (1 to 900); 03's address grammar from step 4 has no pattern here.
-- reading: "one of SkipReason when skipped, one of CancelReason when cancelled" is read as not null in those statuses.
CREATE TABLE mission_control.unit (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run (id),
  address text NOT NULL CHECK (char_length(address) BETWEEN 1 AND 900),
  -- reading: "equal to `address` at step 2" is a CHECK of this version (1.0.0 is step 2); the version of step 4
  -- drops it
  stage text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('agent', 'loop', 'map', 'subgraph', 'call', 'batch',
                                     'operator', 'effect', 'checkpoint', 'wait', 'knowledge')),
  parent text NOT NULL,
  -- reading: "`''` at step 2" is a CHECK of this version, as `stage` above
  scope text NOT NULL,
  expansion jsonb,
  item jsonb,
  product_hash text CHECK (product_hash ~ '^sha256:[0-9a-f]{64}$'),
  configuration_hash text NOT NULL CHECK (configuration_hash ~ '^sha256:[0-9a-f]{64}$'),
  status text NOT NULL CHECK (status IN ('blocked', 'ready', 'running', 'paused', 'waiting', 'accepted',
                                         'rejected', 'failed', 'cancelled', 'skipped', 'invalidated')),
  held boolean NOT NULL DEFAULT false,
  attempt integer NOT NULL DEFAULT 0 CHECK (attempt >= 0),
  wait_reason text CHECK (wait_reason IN ('upstream', 'person', 'declared_cap', 'budget', 'pending_guard',
                                          'worker_capacity', 'resolving_sources', 'stagger', 'paused',
                                          'not_chosen_line')),
  wait_detail text,
  release_result text CHECK (release_result IN ('release', 'wait', 'skip', 'closed')),
  reason text,
  reason_detail text,
  ready_at timestamptz,
  updated_at timestamptz NOT NULL,
  PRIMARY KEY (run_id, address),
  CHECK (NOT held OR status IN ('rejected', 'failed')),
  CHECK (CASE
           WHEN status IN ('running', 'accepted', 'skipped', 'cancelled', 'invalidated') THEN wait_reason IS NULL
           WHEN status IN ('rejected', 'failed') THEN (wait_reason IS NOT NULL) = held
           WHEN status IN ('blocked', 'paused', 'waiting') THEN wait_reason IS NOT NULL
           ELSE true
         END),
  CHECK (wait_reason IS NOT NULL OR wait_detail IS NULL),
  CHECK (CASE
           WHEN status = 'skipped' THEN COALESCE(reason IN ('route_not_taken', 'when_false', 'when_unknown',
                                                            'input_skipped'), false)
           WHEN status = 'cancelled' THEN COALESCE(reason IN ('stop', 'surplus', 'upstream_not_accepted',
                                                              'go_back', 'deadline', 'fail_fast'), false)
           ELSE reason IS NULL
         END)
);
CREATE INDEX unit_run_scope_status ON mission_control.unit (run_id, scope, status);
