-- 04-launch, section 8, Table `effective_run_configuration`: one row for each sealed run: the three hashes, the blobs the seal names, and the sealed engine values the engine reads.
CREATE TABLE mission_control.effective_run_configuration (
  run_id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  workflow_id uuid NOT NULL REFERENCES mission_control.workflow (id),
  version text NOT NULL CHECK (version ~ '^[0-9]+\.[0-9]+$'),
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  stable_hash text NOT NULL CHECK (stable_hash ~ '^sha256:[0-9a-f]{64}$'),
  per_run_hash text NOT NULL CHECK (per_run_hash ~ '^sha256:[0-9a-f]{64}$'),
  document_hash text NOT NULL CHECK (document_hash ~ '^sha256:[0-9a-f]{64}$'),
  plan_hash text NOT NULL CHECK (plan_hash ~ '^sha256:[0-9a-f]{64}$'),
  renderer_version integer NOT NULL CHECK (renderer_version >= 1),
  manifest_hash text NOT NULL CHECK (manifest_hash ~ '^sha256:[0-9a-f]{64}$'),
  lock_hash text NOT NULL CHECK (lock_hash ~ '^sha256:[0-9a-f]{64}$'),
  check_result_id uuid NOT NULL,
  graph_hash text NOT NULL CHECK (graph_hash ~ '^sha256:[0-9a-f]{64}$'),
  compile_product_hash text NOT NULL CHECK (compile_product_hash ~ '^sha256:[0-9a-f]{64}$'),
  forecast_hash text CHECK (forecast_hash ~ '^sha256:[0-9a-f]{64}$'),
  scheduler text NOT NULL CHECK (scheduler <> ''),
  scope_width integer NOT NULL CHECK (scope_width >= 1),
  silence_bound_s integer NOT NULL CHECK (silence_bound_s >= 1),
  reconcile_interval_s integer NOT NULL CHECK (reconcile_interval_s >= 1),
  admission_batch integer NOT NULL CHECK (admission_batch >= 1),
  fairness text NOT NULL CHECK (fairness = 'by_address'),
  -- reading: "their SHA-256 is GraphIR.hash, which is graph_hash" is held as a CHECK, beside guard 6 of seal_configuration
  graph text NOT NULL CHECK ('sha256:' || encode(sha256(convert_to(graph, 'UTF8')), 'hex') = graph_hash),
  -- reading: "every stage that opens an agent session" cannot be checked here; the object and its values are
  stage_configurations jsonb NOT NULL CHECK (
    jsonb_typeof(stage_configurations) = 'object'
    AND NOT jsonb_path_exists(stage_configurations,
      '$.* ? (@.type() != "string" || !(@ like_regex "^sha256:[0-9a-f]{64}$"))')
  ),
  -- reading: "sorted by name" is the caller's; the array and the four keys of each element are checked
  inputs jsonb NOT NULL CHECK (
    jsonb_typeof(inputs) = 'array'
    AND NOT jsonb_path_exists(inputs,
      '$[*] ? (@.type() != "object" || !exists(@.name) || !exists(@.hash) || !exists(@.size) || !exists(@.media_type))')
  ),
  -- reading: "every element the hash pattern": the joined array matches the pattern of hashes joined by commas,
  -- and its length is that of exactly one hash (71 characters) for each element, so that no element holds two
  blobs text[] NOT NULL CHECK (
    array_position(blobs, NULL) IS NULL
    AND array_to_string(blobs, ',') ~ '^sha256:[0-9a-f]{64}(,sha256:[0-9a-f]{64})*$'
    AND char_length(array_to_string(blobs, ',')) = 72 * cardinality(blobs) - 1
    AND blobs @> ARRAY[document_hash, plan_hash, compile_product_hash]
  ),
  sealed_at timestamptz NOT NULL DEFAULT now(),
  sealed_by uuid NOT NULL REFERENCES mission_control.principal (id),
  PRIMARY KEY (run_id)
);
CREATE INDEX effective_run_configuration_workflow_sealed ON mission_control.effective_run_configuration (tenant_id, workflow_id, sealed_at DESC);
