-- 05-engine, section 8, Table `unit_attempt`: one row for each attempt of a unit: its sealed transfer plan, its liveness marks, its unit conditions and its settlement.
CREATE TABLE mission_control.unit_attempt (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  attempt integer NOT NULL CHECK (attempt >= 1),
  plan jsonb NOT NULL,
  plan_hash text NOT NULL CHECK (plan_hash ~ '^sha256:[0-9a-f]{64}$'),
  configuration_hash text NOT NULL CHECK (configuration_hash ~ '^sha256:[0-9a-f]{64}$'),
  repair_turns integer NOT NULL CHECK (repair_turns >= 0),
  queue_class text NOT NULL CHECK (queue_class IN ('scheduler', 'agent', 'sandbox', 'compute', 'effect',
                                                   'maintenance')),
  admitted_at timestamptz NOT NULL,
  start_requested_at timestamptz,
  start_listed_at timestamptz,
  cancel_listed_at timestamptz,
  -- reading: each element of `sessions` and of `conditions` is an object with the keys 05 names
  sessions jsonb NOT NULL DEFAULT '[]' CHECK (
    jsonb_typeof(sessions) = 'array'
    AND NOT jsonb_path_exists(sessions,
      '$[*] ? (@.type() != "object" || !exists(@.session) || !exists(@.configuration_hash) || !exists(@.instruction_hash) || !exists(@.tools_hash) || !exists(@.placements) || !exists(@.started_at))')
  ),
  session_started_at timestamptz,
  alive_at timestamptz,
  first_model_call_at timestamptz,
  conditions jsonb NOT NULL DEFAULT '[]' CHECK (
    jsonb_typeof(conditions) = 'array'
    AND NOT jsonb_path_exists(conditions,
      '$[*] ? (@.type() != "object" || !exists(@.session) || !exists(@.wait_id) || !exists(@.condition) || !exists(@.at))')
  ),
  conditions_decided integer NOT NULL DEFAULT 0,
  settlement text CHECK (settlement IN ('complete', 'incomplete', 'declined', 'cut_short', 'refused',
                                        'uncertain', 'stopped', 'fault')),
  settled_by text CHECK (settled_by IN ('unit', 'tick')),
  -- reading: `{"outputs": [SavedOutput, ...]}`: an object whose `outputs` is an array of objects
  saved_result jsonb CHECK (
    saved_result IS NULL
    OR (jsonb_typeof(saved_result) = 'object'
        AND jsonb_typeof(saved_result -> 'outputs') = 'array'
        AND NOT jsonb_path_exists(saved_result, '$.outputs[*] ? (@.type() != "object")'))
  ),
  result_hash text CHECK (result_hash ~ '^sha256:[0-9a-f]{64}$'),
  settled_at timestamptz,
  decided_at timestamptz,
  PRIMARY KEY (run_id, address, attempt),
  FOREIGN KEY (run_id, address) REFERENCES mission_control.unit (run_id, address),
  CHECK (conditions_decided >= 0 AND conditions_decided <= jsonb_array_length(conditions)),
  CHECK (num_nulls(settlement, settled_by, saved_result, result_hash, settled_at) IN (0, 5)),
  CHECK (decided_at IS NULL OR settled_at IS NOT NULL)
);
CREATE INDEX unit_attempt_unsettled ON mission_control.unit_attempt (run_id, address) WHERE settled_at IS NULL;
