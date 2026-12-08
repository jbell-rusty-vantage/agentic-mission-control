-- 07-record, section 8, Table `entry`: one row for each entry of a session log (R-07-1), written when it opens and completed when it closes.
CREATE TABLE mission_control.entry (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES mission_control.run (id),
  unit_address text NOT NULL CHECK (char_length(unit_address) BETWEEN 1 AND 900),
  attempt integer NOT NULL CHECK (attempt >= 1),
  session integer NOT NULL CHECK (session >= 1),
  -- reading: "one or more sub:<name> joined by /" takes the name pattern of A1 step 1 and of 5.1
  sub text NOT NULL DEFAULT '' CHECK (
    sub = ''
    OR (sub ~ '^sub:[a-z0-9][a-z0-9_.-]*(/sub:[a-z0-9][a-z0-9_.-]*)*$' AND char_length(sub) <= 300)
  ),
  address text NOT NULL GENERATED ALWAYS AS (
    unit_address || '/attempt:' || attempt::text || '/session:' || session::text
    || (CASE WHEN sub = '' THEN '' ELSE '/' || sub END)
  ) STORED,
  seq integer NOT NULL CHECK (seq >= 1),
  key text NOT NULL CHECK (char_length(key) BETWEEN 1 AND 2000),
  key_hash text NOT NULL CHECK (key_hash ~ '^sha256:[0-9a-f]{64}$'),
  position bigint,
  kind text NOT NULL CHECK (kind IN (
    'session_started', 'plan_delivered', 'model_call', 'message', 'tool_call', 'point', 'turn_ended',
    'provider_status', 'fault', 'output_submitted', 'output_refused', 'session_ended',
    'reasoning', 'shell', 'file_read', 'file_edit', 'web_search', 'web_read', 'knowledge_read',
    'knowledge_write', 'subagent_call', 'request', 'approval', 'addition', 'input_opened', 'skill_loaded',
    'memory_opened', 'compaction', 'relay', 'checklist', 'hook_ran', 'artifact', 'workspace_snapshot'
  )),
  kind_version integer NOT NULL CHECK (kind_version >= 1),
  state text NOT NULL CHECK (state IN ('open', 'closed', 'abandoned')),
  time timestamptz NOT NULL,
  actor jsonb NOT NULL CHECK (
    jsonb_typeof(actor) = 'object'
    AND coalesce(actor ->> 'kind', '') IN ('agent', 'person', 'engine', 'hook', 'provider')
    AND coalesce(jsonb_typeof(actor -> 'ref'), 'missing') IN ('string', 'null')
  ),
  facts jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(facts) = 'object'),
  body_hash text CHECK (body_hash ~ '^sha256:[0-9a-f]{64}$'),
  body_size bigint CHECK (body_size >= 0),
  body_media_type text CHECK (char_length(body_media_type) BETWEEN 1 AND 255),
  body_inline bytea CHECK (octet_length(body_inline) <= 65536 AND octet_length(body_inline) = body_size),
  excerpt text CHECK (char_length(excerpt) <= 2000),
  not_kept boolean NOT NULL DEFAULT false,
  frames jsonb,
  -- reading: "an array of {ref, hash}" is checked as an array whose every element has a string ref and a
  -- string hash; append_entries checks the same first
  uses jsonb NOT NULL DEFAULT '[]' CHECK (
    jsonb_typeof(uses) = 'array'
    AND NOT jsonb_path_exists(uses, '$[*] ? (!(@.ref.type() == "string" && @.hash.type() == "string"))')
  ),
  -- reading: "the key text of a point entry of the same session log" names a row of the table, which no
  -- CHECK can reach; it is held by append_entries' caller and not by a constraint
  after_point text,
  cause jsonb CHECK (
    cause IS NULL
    OR (jsonb_typeof(cause) = 'object'
        AND coalesce(cause ->> 'kind', '') IN ('entry', 'command', 'event')
        AND coalesce(jsonb_typeof(cause -> 'id'), 'missing') = 'string')
  ),
  trust text NOT NULL CHECK (trust IN ('inside', 'outside')),
  data_class text,
  level text CHECK (level IN ('native', 'emulated', 'absent')),
  level_note text CHECK (char_length(level_note) <= 200),
  terms text CHECK (terms IN ('cite', 'display_only')),
  filled_in boolean NOT NULL DEFAULT false,
  reopened integer NOT NULL DEFAULT 0 CHECK (reopened >= 0),
  abandoned_reason text CHECK (
    abandoned_reason IN ('worker_lost', 'interrupted', 'session_failed', 'stopped', 'superseded')
  ),
  recorded_at timestamptz NOT NULL,
  PRIMARY KEY (id),
  UNIQUE (run_id, key_hash),
  UNIQUE (run_id, address, seq),
  -- reading: "unique (run_id, position) where position is not null" is a plain unique key, since PostgreSQL
  -- counts no two nulls as equal; it is the same rule, and it stays a table constraint
  UNIQUE (run_id, position),
  FOREIGN KEY (run_id, unit_address, attempt) REFERENCES mission_control.unit_attempt (run_id, address, attempt),
  CHECK (
    (body_hash IS NULL AND body_size IS NULL AND body_media_type IS NULL AND body_inline IS NULL
      AND excerpt IS NULL AND NOT not_kept)
    OR (body_hash IS NOT NULL AND body_size IS NOT NULL AND body_media_type IS NOT NULL)
  ),
  CHECK (NOT (body_inline IS NOT NULL AND not_kept)),
  CHECK ((abandoned_reason IS NOT NULL) = (state = 'abandoned'))
);
CREATE INDEX entry_run_position ON mission_control.entry (run_id, position);
CREATE INDEX entry_run_unit_attempt_kind ON mission_control.entry (run_id, unit_address, attempt, kind);
CREATE INDEX entry_run_address_kind_seq ON mission_control.entry (run_id, address, kind, seq);
CREATE INDEX entry_run_address_open ON mission_control.entry (run_id, address) WHERE state = 'open';
