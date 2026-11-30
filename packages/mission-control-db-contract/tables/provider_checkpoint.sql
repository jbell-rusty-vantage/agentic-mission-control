-- 06-provider-port-and-deep-agents-adapter, section 8, Table `provider_checkpoint`: one row for each checkpoint a session wrote.
CREATE TABLE mission_control.provider_checkpoint (
  tenant_id uuid NOT NULL,
  thread_id text NOT NULL CHECK (char_length(thread_id) <= 64),
  checkpoint_ns text NOT NULL,
  checkpoint_id text NOT NULL,
  parent_checkpoint_id text,
  run_id uuid NOT NULL,
  unit_address text NOT NULL,
  attempt integer NOT NULL CHECK (attempt >= 1),
  session integer NOT NULL CHECK (session >= 1),
  body bytea CHECK (octet_length(body) <= 1048576),
  -- reading: "a hash of a blob of this tenant (07)" is held by the functions; the column takes 02's hash pattern
  body_hash text CHECK (body_hash ~ '^sha256:[0-9a-f]{64}$'),
  body_type text NOT NULL CHECK (body_type IN ('msgpack', 'bytes', 'bytearray', 'null')),
  metadata jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, thread_id, checkpoint_ns, checkpoint_id),
  CHECK ((body IS NULL) <> (body_hash IS NULL))
);
CREATE INDEX provider_checkpoint_run_unit_attempt ON mission_control.provider_checkpoint (tenant_id, run_id, unit_address, attempt);
CREATE INDEX provider_checkpoint_thread_newest ON mission_control.provider_checkpoint (tenant_id, thread_id, checkpoint_ns, checkpoint_id DESC);
