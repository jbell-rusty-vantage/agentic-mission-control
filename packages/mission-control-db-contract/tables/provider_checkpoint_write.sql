-- 06-provider-port-and-deep-agents-adapter, section 8, Table `provider_checkpoint_write`: the writes of tasks, kept with the checkpoint their superstep started from.
CREATE TABLE mission_control.provider_checkpoint_write (
  tenant_id uuid NOT NULL,
  thread_id text NOT NULL,
  checkpoint_ns text NOT NULL,
  checkpoint_id text NOT NULL,
  task_id text NOT NULL,
  task_path text NOT NULL,
  idx integer NOT NULL,
  channel text NOT NULL,
  value bytea CHECK (octet_length(value) <= 1048576),
  -- reading: "a hash of a blob of this tenant (07)" is held by the functions; the column takes 02's hash pattern
  value_hash text CHECK (value_hash ~ '^sha256:[0-9a-f]{64}$'),
  -- reading: "the serializer's type tag" names no closed set here, so no CHECK
  value_type text NOT NULL,
  PRIMARY KEY (tenant_id, thread_id, checkpoint_ns, checkpoint_id, task_id, idx),
  CHECK ((value IS NULL) <> (value_hash IS NULL))
);
