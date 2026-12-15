-- The schema mission_control, in the order of the cut (02, section 8).
-- role: mc_owner
CREATE FUNCTION mission_control.current_tenant() RETURNS uuid
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_setting text := current_setting('mc.tenant_id', true);
BEGIN
  IF v_setting IS NULL OR v_setting = '' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC001', MESSAGE = 'tenant_unbound', DETAIL = '{}';
  END IF;
  RETURN v_setting::uuid;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.current_tenant FROM PUBLIC;
-- role: mc_owner
CREATE TABLE mission_control.tenant (
  id uuid NOT NULL,
  application text NOT NULL CHECK (application ~ '^[a-z][a-z0-9-]{0,31}$'),
  slug text NOT NULL CHECK (slug ~ '^[a-z][a-z0-9-]{0,62}$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (application, slug)
);
-- role: mc_owner
ALTER TABLE mission_control.tenant ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.tenant FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.tenant FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (id = mission_control.current_tenant())
  WITH CHECK (id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.tenant FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.run (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  workflow_id uuid NOT NULL,
  configuration_hash text NOT NULL CHECK (configuration_hash ~ '^sha256:[0-9a-f]{64}$'),
  parent_run_id uuid REFERENCES mission_control.run (id),
  root_run_id uuid NOT NULL REFERENCES mission_control.run (id),
  status text NOT NULL CHECK (status IN ('pending', 'active', 'paused', 'ended')),
  result text CHECK (result IN ('completed', 'failed', 'stopped')),
  accepted boolean,
  sponsor_id uuid,
  position bigint NOT NULL DEFAULT 0 CHECK (position >= 0),
  created_at timestamptz NOT NULL,
  started_at timestamptz,
  ended_at timestamptz,
  PRIMARY KEY (id),
  CHECK ((result IS NULL) = (status <> 'ended')),
  CHECK ((accepted IS NULL) = (status <> 'ended')),
  CHECK ((sponsor_id IS NULL) = (status = 'pending')),
  CHECK ((started_at IS NULL) = (status = 'pending')),
  CHECK ((ended_at IS NULL) = (status <> 'ended')),
  CONSTRAINT run_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX run_tenant_status ON mission_control.run (tenant_id, status);
-- role: mc_owner
ALTER TABLE mission_control.run ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.run FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.run FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.run FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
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
         END),
  CONSTRAINT unit_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX unit_run_scope_status ON mission_control.unit (run_id, scope, status);
-- role: mc_owner
ALTER TABLE mission_control.unit ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.unit FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.unit FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.unit FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.accepted_head (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  output text NOT NULL,
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  size bigint NOT NULL CHECK (size >= 0),
  media_type text,
  attempt integer NOT NULL,
  accepted_at timestamptz NOT NULL,
  PRIMARY KEY (run_id, address, output),
  FOREIGN KEY (run_id, address) REFERENCES mission_control.unit (run_id, address),
  CONSTRAINT accepted_head_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.accepted_head ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.accepted_head FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.accepted_head FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.accepted_head FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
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
  CHECK (decided_at IS NULL OR settled_at IS NOT NULL),
  CONSTRAINT unit_attempt_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX unit_attempt_unsettled ON mission_control.unit_attempt (run_id, address) WHERE settled_at IS NULL;
-- role: mc_owner
ALTER TABLE mission_control.unit_attempt ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.unit_attempt FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.unit_attempt FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.unit_attempt FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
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
  CHECK ((abandoned_reason IS NOT NULL) = (state = 'abandoned')),
  CONSTRAINT entry_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX entry_run_position ON mission_control.entry (run_id, position);
CREATE INDEX entry_run_unit_attempt_kind ON mission_control.entry (run_id, unit_address, attempt, kind);
CREATE INDEX entry_run_address_kind_seq ON mission_control.entry (run_id, address, kind, seq);
CREATE INDEX entry_run_address_open ON mission_control.entry (run_id, address) WHERE state = 'open';
-- role: mc_owner
ALTER TABLE mission_control.entry ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.entry FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.entry FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.entry FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.output_revision (
  tenant_id uuid NOT NULL,
  revision_id uuid PRIMARY KEY REFERENCES mission_control.entry (id),
  run_id uuid NOT NULL,
  address text NOT NULL,
  attempt integer NOT NULL,
  output text NOT NULL,
  revision integer NOT NULL CHECK (revision > 0),
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  size bigint NOT NULL CHECK (size >= 0),
  media_type text NOT NULL,
  contract_hash text NOT NULL CHECK (contract_hash ~ '^sha256:[0-9a-f]{64}$'),
  checks jsonb NOT NULL CHECK (jsonb_typeof(checks) = 'array'),
  stated jsonb NOT NULL CHECK (jsonb_typeof(stated) = 'object'),
  UNIQUE (run_id, address, attempt, output, revision),
  FOREIGN KEY (run_id, address, attempt) REFERENCES mission_control.unit_attempt (run_id, address, attempt),
  CONSTRAINT output_revision_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.output_revision ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.output_revision FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.output_revision FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.output_revision FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.accepted_head_history (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  output text NOT NULL,
  revision_id uuid NOT NULL REFERENCES mission_control.output_revision (revision_id),
  decision_tx bigint NOT NULL,
  PRIMARY KEY (run_id, address, output, decision_tx),
  CONSTRAINT accepted_head_history_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.accepted_head_history ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.accepted_head_history FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.accepted_head_history FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.accepted_head_history FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.principal (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('person', 'agent', 'run', 'service')),
  issuer text NOT NULL CHECK (issuer <> ''),
  issuer_subject text NOT NULL CHECK (issuer_subject <> '' AND char_length(issuer_subject) <= 255),
  expires_at timestamptz,
  revoked_at timestamptz,
  revoked_by uuid REFERENCES mission_control.principal (id),
  catalog_items text[],
  operations text[],
  -- A list of items needs a list of operations; a profile agent's operations may come without items (2.1.0).
  CONSTRAINT principal_items_need_operations CHECK (catalog_items IS NULL OR operations IS NOT NULL),
  CHECK (operations IS NULL OR kind IN ('agent','person')),
  written_by text NOT NULL CHECK (written_by IN ('installer', 'start_run')),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (issuer, issuer_subject),
  CHECK ((revoked_by IS NULL) = (revoked_at IS NULL)),
  CONSTRAINT principal_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.principal ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.principal FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.principal FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.principal FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.addressed_command (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  address text NOT NULL,
  attempt integer NOT NULL,
  generation integer NOT NULL,
  actor uuid NOT NULL REFERENCES mission_control.principal(id),
  request_id text NOT NULL,
  -- The operation the command was accepted under, whose right its sender must still hold (2.1.0).
  operation text NOT NULL CHECK (operation ~ '^[a-z][a-z0-9_]{0,39}$'),
  kind text NOT NULL CHECK (kind IN ('tell','add_context','interrupt','relay','pause','resume','stop','raise_budget')),
  payload jsonb NOT NULL,
  digest text NOT NULL,
  received bigint NOT NULL,
  seen bigint,
  applied bigint,
  disposition text NOT NULL CHECK (disposition IN ('accepted','applied','stopped','stale','revoked','unsupported_target')),
  claimant uuid,
  driver integer[],
  expires_at timestamptz,
  boundary text,
  PRIMARY KEY (tenant_id,actor,request_id),
  CONSTRAINT addressed_command_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX addressed_command_delivery ON mission_control.addressed_command(run_id,address,attempt,generation,received);
-- role: mc_owner
ALTER TABLE mission_control.addressed_command ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.addressed_command FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.addressed_command FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.addressed_command FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.agent_catalog_revision (
  tenant_id uuid NOT NULL,
  agent uuid NOT NULL REFERENCES mission_control.principal(id),
  sponsor uuid NOT NULL REFERENCES mission_control.principal(id),
  revision bigint GENERATED ALWAYS AS IDENTITY,
  old_items text[] NOT NULL,
  new_items text[] NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id,agent,revision),
  CONSTRAINT agent_catalog_revision_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.agent_catalog_revision ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.agent_catalog_revision FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.agent_catalog_revision FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.agent_catalog_revision FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.agent_subscription_revision (
  tenant_id uuid NOT NULL,
  agent uuid NOT NULL REFERENCES mission_control.principal(id),
  sponsor uuid NOT NULL REFERENCES mission_control.principal(id),
  prior_operations text[] NOT NULL,
  new_operations text[] NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, agent),
  CONSTRAINT agent_subscription_revision_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.agent_subscription_revision ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.agent_subscription_revision FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.agent_subscription_revision FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.agent_subscription_revision FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.workflow (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  owner_id uuid NOT NULL REFERENCES mission_control.principal (id),
  opened_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  CONSTRAINT workflow_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.workflow ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.workflow FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.workflow FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.workflow FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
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
  PRIMARY KEY (run_id),
  CONSTRAINT effective_run_configuration_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX effective_run_configuration_workflow_sealed ON mission_control.effective_run_configuration (tenant_id, workflow_id, sealed_at DESC);
-- role: mc_owner
ALTER TABLE mission_control.effective_run_configuration ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.effective_run_configuration FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.effective_run_configuration FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.effective_run_configuration FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.approval (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('one_start', 'standing')),
  state text NOT NULL CHECK (
    (kind = 'one_start' AND state IN ('pending', 'approved', 'used', 'lapsed', 'revoked'))
    OR (kind = 'standing' AND state IN ('pending', 'active', 'lapsed', 'revoked'))
  ),
  workflow_id uuid NOT NULL REFERENCES mission_control.workflow (id),
  run_id uuid REFERENCES mission_control.effective_run_configuration (run_id),
  configuration_hash text CHECK (configuration_hash ~ '^sha256:[0-9a-f]{64}$'),
  stable_hash text CHECK (stable_hash ~ '^sha256:[0-9a-f]{64}$'),
  plan_hash text NOT NULL CHECK (plan_hash ~ '^sha256:[0-9a-f]{64}$'),
  renderer_version integer NOT NULL CHECK (renderer_version >= 1),
  short_code text NOT NULL CHECK (short_code ~ '^[0-9A-HJKMNP-TV-Z]{6,12}$'),
  opened_at timestamptz NOT NULL DEFAULT now(),
  opened_by uuid NOT NULL REFERENCES mission_control.principal (id),
  lapses_at timestamptz NOT NULL,
  -- reading: "an object from level (as a string) to a count of at least 1" is checked by type and value; a count
  -- is a whole number
  required jsonb NOT NULL CHECK (
    jsonb_typeof(required) = 'object'
    AND NOT jsonb_path_exists(required, '$.* ? (@.type() != "number" || @ < 1 || @ != @.floor())')
  ),
  -- reading: the array is checked; the keys of each entry are record_approval's
  approvals jsonb NOT NULL CHECK (jsonb_typeof(approvals) = 'array'),
  answer text CHECK (answer IN ('yes', 'no')),
  answered_at timestamptz,
  answered_by uuid REFERENCES mission_control.principal (id),
  used_at timestamptz,
  revoked_at timestamptz,
  revoked_by uuid REFERENCES mission_control.principal (id),
  renews uuid REFERENCES mission_control.approval (id),
  -- reading: `covers` is an object with its five keys, `inputs` an object from name to range; the values of the
  -- other four are 17's
  covers jsonb CHECK (
    covers IS NULL
    OR (jsonb_typeof(covers) = 'object'
        AND covers ?& ARRAY['workflow', 'versions', 'inputs', 'budget', 'expires_at']
        AND jsonb_typeof(covers -> 'inputs') = 'object')
  ),
  request_id text NOT NULL,
  PRIMARY KEY (id),
  CHECK ((run_id IS NOT NULL) = (kind = 'one_start')),
  CHECK ((configuration_hash IS NOT NULL) = (kind = 'one_start')),
  CHECK ((stable_hash IS NOT NULL) = (kind = 'standing')),
  CHECK ((answered_at IS NOT NULL) = (answer IS NOT NULL)),
  CHECK ((answered_by IS NOT NULL) = (answered_at IS NOT NULL)),
  CHECK ((used_at IS NOT NULL) = (state = 'used')),
  CHECK ((revoked_at IS NOT NULL) = (state = 'revoked')),
  CHECK ((revoked_by IS NOT NULL) = (revoked_at IS NOT NULL)),
  CHECK (renews IS NULL OR kind = 'standing'),
  CHECK (covers IS NULL OR kind = 'standing'),
  CONSTRAINT approval_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- reading: the two unique keys are partial ("where"), so each is a unique index and not a table constraint
CREATE UNIQUE INDEX approval_one_start_run ON mission_control.approval (tenant_id, run_id) WHERE kind = 'one_start';
CREATE UNIQUE INDEX approval_pending_short_code ON mission_control.approval (tenant_id, short_code) WHERE state = 'pending';
CREATE INDEX approval_workflow_answered ON mission_control.approval (tenant_id, workflow_id, answered_by, answered_at DESC) WHERE state IN ('approved', 'used');
-- role: mc_owner
ALTER TABLE mission_control.approval ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.approval FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.approval FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.approval FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.audit_row (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  operation text NOT NULL CHECK (operation ~ '^[a-z][a-z0-9_]{0,39}$'),
  request_id text NOT NULL CHECK (request_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
  subject_id uuid NOT NULL REFERENCES mission_control.principal (id),
  -- reading: "each names a principal row of the tenant of that kind" is write_audit_row's guard 2; the column holds the array
  actor_chain jsonb NOT NULL CHECK (jsonb_typeof(actor_chain) = 'array' AND jsonb_array_length(actor_chain) >= 1),
  authority jsonb NOT NULL CHECK (jsonb_typeof(authority) = 'object'),
  rule_id text,
  policy_version integer,
  -- reading: "the launch decision" names no foreign key; none is written
  decision_id uuid,
  -- reading: the outcomes are a closed set; later specifications widen the CHECK (10 adds secret_put, secret_archived, host_ceiling_set; 2.1.0 adds item_admitted)
  outcome text NOT NULL CHECK (outcome IN ('sealed', 'approved', 'declined', 'revoked', 'started', 'principal_revoked', 'item_put', 'item_retired', 'item_revoked', 'definitions_approved', 'secret_put', 'secret_archived', 'host_ceiling_set', 'item_admitted')),
  inputs jsonb NOT NULL CHECK (jsonb_typeof(inputs) = 'object'),
  -- reading: `{"text": <the outside user>, "evidence": <a hash>}`: an object whose text is a string and whose
  -- evidence matches the hash pattern
  on_behalf_of jsonb CHECK (
    on_behalf_of IS NULL
    OR (jsonb_typeof(on_behalf_of) = 'object'
        AND jsonb_typeof(on_behalf_of -> 'text') = 'string'
        AND jsonb_typeof(on_behalf_of -> 'evidence') = 'string'
        AND (on_behalf_of ->> 'evidence') ~ '^sha256:[0-9a-f]{64}$')
  ),
  at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (tenant_id, operation, request_id),
  CHECK ((policy_version IS NOT NULL) = (rule_id IS NOT NULL)),
  CONSTRAINT audit_row_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX audit_row_subject_at ON mission_control.audit_row (tenant_id, subject_id, at DESC);
-- role: mc_owner
ALTER TABLE mission_control.audit_row ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.audit_row FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.audit_row FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.audit_row FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.blob (
  tenant_id uuid NOT NULL,
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  size bigint NOT NULL CHECK (size >= 0),
  media_type text NOT NULL CHECK (char_length(media_type) BETWEEN 1 AND 255 AND media_type = lower(media_type)),
  data_class text,
  outside boolean NOT NULL,
  state text NOT NULL CHECK (state IN ('present', 'expired', 'deleted', 'lost')),
  created_at timestamptz NOT NULL,
  state_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, hash),
  CONSTRAINT blob_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.blob ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.blob FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.blob FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.blob FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.blob_use (
  tenant_id uuid NOT NULL,
  hash text NOT NULL,
  holder text NOT NULL CHECK (holder ~ '^[a-z][a-z0-9_]{0,62}$'),
  holder_id text NOT NULL CHECK (char_length(holder_id) BETWEEN 1 AND 1000),
  created_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, hash, holder, holder_id),
  FOREIGN KEY (tenant_id, hash) REFERENCES mission_control.blob (tenant_id, hash),
  CONSTRAINT blob_use_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX blob_use_holder ON mission_control.blob_use (tenant_id, holder, holder_id);
-- role: mc_owner
ALTER TABLE mission_control.blob_use ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.blob_use FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.blob_use FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.blob_use FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.stage_request (
  tenant_id uuid NOT NULL, request_ref uuid PRIMARY KEY, run_id uuid NOT NULL, address text NOT NULL,
  attempt integer NOT NULL CHECK (attempt > 0), reviewer uuid NOT NULL, version integer NOT NULL CHECK (version > 0),
  question text NOT NULL, choices jsonb NOT NULL CHECK (jsonb_typeof(choices)='array' AND jsonb_array_length(choices)>0),
  request_kind text NOT NULL DEFAULT 'question' CHECK (request_kind IN ('question','terminal_hold','budget')),
  answer_ref uuid UNIQUE, choice text, answered_by uuid, position bigint,
  FOREIGN KEY (run_id,address,attempt) REFERENCES mission_control.unit_attempt (run_id,address,attempt),
  CHECK (num_nonnulls(answer_ref,choice,answered_by,position) IN (0,4)),
  CONSTRAINT stage_request_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE UNIQUE INDEX stage_terminal_hold_attempt
  ON mission_control.stage_request(run_id,address,attempt) WHERE request_kind='terminal_hold';
-- role: mc_owner
ALTER TABLE mission_control.stage_request ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.stage_request FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.stage_request FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.stage_request FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.budget_waiter (
  tenant_id uuid NOT NULL, task uuid PRIMARY KEY REFERENCES mission_control.stage_request(request_ref),
  origin uuid NOT NULL UNIQUE, run_id uuid NOT NULL, address text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, wait_id text NOT NULL, generation integer NOT NULL CHECK(generation>0),
  display jsonb NOT NULL, display_hash text NOT NULL, expires_at timestamptz NOT NULL,
  state text NOT NULL CHECK(state IN ('parked','released','consumed','stopped','expired','replaced')),
  opened bigint NOT NULL, wake bigint, consumed bigint, signed_request text,
  UNIQUE(run_id,address,attempt,session,wait_id), UNIQUE(run_id,address,attempt,generation),
  FOREIGN KEY(run_id,address,attempt) REFERENCES mission_control.unit_attempt(run_id,address,attempt),
  CONSTRAINT budget_waiter_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.budget_waiter ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.budget_waiter FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.budget_waiter FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.budget_waiter FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.budget_workspace (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, address text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, wait_id text NOT NULL, snapshot_hash text NOT NULL,
  PRIMARY KEY(run_id,address,attempt,session,wait_id),
  FOREIGN KEY(run_id,address,attempt) REFERENCES mission_control.unit_attempt(run_id,address,attempt),
  CONSTRAINT budget_workspace_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.budget_workspace ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.budget_workspace FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.budget_workspace FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.budget_workspace FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.catalog_head (
  tenant_id uuid NOT NULL,
  generation bigint NOT NULL CHECK (generation >= 1),
  changed_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id),
  CONSTRAINT catalog_head_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.catalog_head ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.catalog_head FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.catalog_head FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.catalog_head FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.catalog_item (
  tenant_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('schema', 'check', 'contract_profile', 'operator', 'effect', 'rubric', 'transfer_profile', 'provider', 'model', 'workflow', 'skill', 'mcp_server', 'hook', 'plugin', 'instruction_part', 'agent_profile', 'harness_profile', 'workflow_profile', 'content_type')),
  item text NOT NULL CHECK (item ~ '^[a-z0-9][a-z0-9_-]{0,127}$'),
  version text NOT NULL CHECK (version ~ '^(0|[1-9][0-9]*|[0-9]+[a-z][0-9a-z]*)(\.(0|[1-9][0-9]*|[0-9a-z]*[a-z][0-9a-z]*))*$' AND char_length(version) <= 64),
  version_key text NOT NULL CHECK (version_key <> ''),
  ref text NOT NULL CHECK (ref = kind || ':' || item || '@' || version),
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  document text NOT NULL CHECK (octet_length(document) <= 1048576),
  state text NOT NULL CHECK (state IN ('active', 'retired', 'revoked')),
  admitted boolean NOT NULL,
  runnable boolean NOT NULL,
  tool_definitions jsonb CHECK (tool_definitions IS NULL OR (kind = 'mcp_server' AND jsonb_typeof(tool_definitions) = 'array')),
  definitions_hash text CHECK (definitions_hash ~ '^sha256:[0-9a-f]{64}$'),
  definitions_changed_at timestamptz,
  definitions_changed_by uuid,
  footprint jsonb CHECK (jsonb_typeof(footprint) = 'object'),
  publisher_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  state_changed_at timestamptz,
  state_changed_by uuid,
  CHECK ((tool_definitions IS NULL) = (definitions_hash IS NULL)),
  CHECK ((state = 'active') = (state_changed_at IS NULL)),
  PRIMARY KEY (tenant_id, kind, item, version),
  CONSTRAINT catalog_item_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE UNIQUE INDEX catalog_item_ref_key ON mission_control.catalog_item (tenant_id, ref);
CREATE INDEX catalog_item_order_idx ON mission_control.catalog_item (tenant_id, kind, item, version_key COLLATE "C");
-- role: mc_owner
ALTER TABLE mission_control.catalog_item ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.catalog_item FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.catalog_item FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.catalog_item FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.catalog_search_doc (
  tenant_id uuid NOT NULL,
  doc_ref text NOT NULL CHECK (char_length(doc_ref) BETWEEN 1 AND 600),
  item_ref text NOT NULL,
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  definitions_hash text CHECK (definitions_hash ~ '^sha256:[0-9a-f]{64}$'),
  parent_ref text,
  family text NOT NULL CHECK (family IN ('component', 'tool', 'capability', 'workflow', 'example')),
  kind text NOT NULL CHECK (kind ~ '^[a-z][a-z0-9_]{0,63}$'),
  title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 300),
  summary text NOT NULL CHECK (char_length(summary) <= 2000),
  body text NOT NULL CHECK (octet_length(body) <= 1048576),
  keywords text NOT NULL CHECK (char_length(keywords) <= 4000),
  facets jsonb NOT NULL CHECK (jsonb_typeof(facets) = 'object'),
  terms tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english'::regconfig, title), 'A')
    || setweight(to_tsvector('english'::regconfig, summary), 'B')
    || setweight(to_tsvector('english'::regconfig, left(body, 200000)), 'C')
    || setweight(to_tsvector('english'::regconfig, keywords), 'D')
  ) STORED,
  CHECK (doc_ref = item_ref OR starts_with(doc_ref, item_ref || '#')),
  CHECK ((parent_ref IS NULL) = (doc_ref = item_ref)),
  PRIMARY KEY (tenant_id, doc_ref),
  FOREIGN KEY (tenant_id, item_ref) REFERENCES mission_control.catalog_item (tenant_id, ref),
  CONSTRAINT catalog_search_doc_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX catalog_search_doc_terms_idx ON mission_control.catalog_search_doc USING gin (terms);
CREATE INDEX catalog_search_doc_item_idx ON mission_control.catalog_search_doc (tenant_id, item_ref);
CREATE INDEX catalog_search_doc_parent_idx ON mission_control.catalog_search_doc (tenant_id, parent_ref);
CREATE INDEX catalog_search_doc_facets_idx ON mission_control.catalog_search_doc USING gin (facets jsonb_path_ops);
-- role: mc_owner
ALTER TABLE mission_control.catalog_search_doc ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.catalog_search_doc FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.catalog_search_doc FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.catalog_search_doc FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.lock (
  tenant_id uuid NOT NULL,
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  entries jsonb NOT NULL CHECK (jsonb_typeof(entries) = 'object'),
  written_by text NOT NULL CHECK (written_by IN ('draft_check', 'unattended_start')),
  subject_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, hash),
  CONSTRAINT lock_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.lock ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.lock FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.lock FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.lock FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.check_result (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  workflow_id uuid NOT NULL,
  manifest_hash text NOT NULL CHECK (manifest_hash ~ '^sha256:[0-9a-f]{64}$'),
  result_hash text NOT NULL CHECK (result_hash ~ '^sha256:[0-9a-f]{64}$'),
  release text NOT NULL CHECK (release <> ''),
  catalog_generation text NOT NULL CHECK (catalog_generation <> ''),
  provider_table_version text NOT NULL CHECK (provider_table_version <> ''),
  outcome text NOT NULL CHECK (outcome IN ('passed', 'refused', 'open')),
  refusals jsonb NOT NULL,
  open_items jsonb NOT NULL,
  warnings jsonb NOT NULL,
  forecast_hash text CHECK (forecast_hash ~ '^sha256:[0-9a-f]{64}$'),
  lock_hash text CHECK (lock_hash ~ '^sha256:[0-9a-f]{64}$'),
  subject_id uuid NOT NULL,
  actor_chain jsonb NOT NULL,
  authority jsonb NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (tenant_id, manifest_hash, result_hash),
  FOREIGN KEY (tenant_id, lock_hash) REFERENCES mission_control.lock (tenant_id, hash),
  -- constraint 5: the four lists are JSON arrays, and actor_chain is not empty
  CHECK (
    jsonb_typeof(refusals) = 'array'
    AND jsonb_typeof(open_items) = 'array'
    AND jsonb_typeof(warnings) = 'array'
    AND CASE WHEN jsonb_typeof(actor_chain) = 'array' THEN jsonb_array_length(actor_chain) >= 1 ELSE false END
  ),
  -- constraint 1: outcome is passed exactly when lock_hash is not null
  CHECK ((outcome = 'passed') = (lock_hash IS NOT NULL)),
  -- constraint 2: passed has no refusals and no open items
  CHECK (outcome <> 'passed' OR (refusals = '[]'::jsonb AND open_items = '[]'::jsonb)),
  -- constraint 3: refused has one refusal or more
  CHECK (
    outcome <> 'refused'
    OR CASE WHEN jsonb_typeof(refusals) = 'array' THEN jsonb_array_length(refusals) >= 1 ELSE false END
  ),
  -- constraint 4: open has no refusal and one open item or more
  CHECK (
    outcome <> 'open'
    OR (refusals = '[]'::jsonb
        AND CASE WHEN jsonb_typeof(open_items) = 'array' THEN jsonb_array_length(open_items) >= 1 ELSE false END)
  ),
  CONSTRAINT check_result_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX check_result_manifest_recorded ON mission_control.check_result (tenant_id, manifest_hash, recorded_at DESC);
CREATE INDEX check_result_lock_workflow_recorded ON mission_control.check_result (tenant_id, lock_hash, workflow_id, recorded_at DESC)
  WHERE lock_hash IS NOT NULL;
-- role: mc_owner
ALTER TABLE mission_control.check_result ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.check_result FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.check_result FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.check_result FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.checkpoint_resolution (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  address text NOT NULL,
  round integer NOT NULL CHECK(round > 0),
  actor uuid NOT NULL,
  request_id text NOT NULL,
  argument_hash text NOT NULL,
  receipt jsonb NOT NULL,
  PRIMARY KEY (tenant_id,run_id,address,round),
  UNIQUE(tenant_id,actor,request_id),
  CONSTRAINT checkpoint_resolution_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.checkpoint_resolution ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.checkpoint_resolution FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.checkpoint_resolution FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.checkpoint_resolution FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.edge_outcome (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  upstream text NOT NULL,
  consumer text NOT NULL,
  form text NOT NULL CHECK (form IN ('route', 'on_reject', 'on_fail')),
  outcome text NOT NULL CHECK (outcome IN ('taken', 'not_taken')),
  decided_at timestamptz NOT NULL,
  PRIMARY KEY (run_id, upstream, consumer, form),
  FOREIGN KEY (run_id, upstream) REFERENCES mission_control.unit (run_id, address),
  FOREIGN KEY (run_id, consumer) REFERENCES mission_control.unit (run_id, address),
  CONSTRAINT edge_outcome_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.edge_outcome ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.edge_outcome FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.edge_outcome FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.edge_outcome FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.effect_invocation(
 tenant_id uuid NOT NULL, key uuid PRIMARY KEY DEFAULT gen_random_uuid(), origin uuid NOT NULL, address text NOT NULL,
 run_id uuid NOT NULL REFERENCES mission_control.run(id), attempt integer NOT NULL, target text NOT NULL,
 input_hash text NOT NULL, plan_hash text NOT NULL, confirmed jsonb, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,origin,address,target),
  CONSTRAINT effect_invocation_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.effect_invocation ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.effect_invocation FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.effect_invocation FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.effect_invocation FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.entry_batch (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run (id),
  address text NOT NULL,
  batch_id uuid NOT NULL,
  batch_hash text NOT NULL CHECK (batch_hash ~ '^sha256:[0-9a-f]{64}$'),
  reply jsonb NOT NULL,
  created_at timestamptz NOT NULL,
  PRIMARY KEY (run_id, address, batch_id),
  CONSTRAINT entry_batch_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.entry_batch ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.entry_batch FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.entry_batch FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.entry_batch FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.sandbox (
  tenant_id uuid NOT NULL,
  id text NOT NULL CHECK (id ~ '^mc-[0-9a-f]{32}$'),
  provider text NOT NULL CHECK (provider ~ '^[a-z][a-z0-9_]{0,31}$'),
  run_id uuid NOT NULL,
  unit_address text NOT NULL,
  attempt integer NOT NULL CHECK (attempt >= 1),
  recipe_hash text NOT NULL CHECK (recipe_hash ~ '^sha256:[0-9a-f]{64}$'),
  size text NOT NULL CHECK (size IN ('small', 'medium', 'large')),
  network text NOT NULL CHECK (network IN ('locked', 'networked')),
  hosts text[] NOT NULL CHECK (cardinality(hosts) <= 64),
  -- reading: "an array of at most 16 objects with the four keys" is held by claim_sandbox; the column holds the array
  grants jsonb NOT NULL CHECK (jsonb_typeof(grants) = 'array' AND jsonb_array_length(grants) <= 16),
  state text NOT NULL CHECK (state IN ('starting', 'running', 'stopped', 'released', 'failed')),
  exit_address inet CHECK (exit_address IS NULL OR state = 'running'),
  address_at timestamptz,
  created_at timestamptz NOT NULL,
  started_at timestamptz,
  released_at timestamptz,
  CONSTRAINT sandbox_pkey PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (run_id, unit_address, attempt) REFERENCES mission_control.unit_attempt (run_id, address, attempt),
  CHECK (network = 'networked' OR cardinality(hosts) = 0),
  CHECK ((exit_address IS NULL) = (address_at IS NULL)),
  CHECK ((state IN ('released', 'failed')) = (released_at IS NOT NULL)),
  CONSTRAINT sandbox_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE UNIQUE INDEX sandbox_attempt_key ON mission_control.sandbox (tenant_id, run_id, unit_address, attempt);
CREATE INDEX sandbox_exit_address_idx ON mission_control.sandbox (exit_address, address_at DESC) WHERE exit_address IS NOT NULL;
CREATE INDEX sandbox_live_idx ON mission_control.sandbox (tenant_id, state) WHERE state NOT IN ('released', 'failed');
-- role: mc_owner
ALTER TABLE mission_control.sandbox ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.sandbox FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.sandbox FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.sandbox FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.exit_event (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  sandbox_id text NOT NULL,
  at timestamptz NOT NULL,
  host text NOT NULL CHECK (char_length(host) <= 253),
  outcome text NOT NULL CHECK (outcome IN ('keyed', 'host_not_granted', 'own_host', 'ceiling', 'private_address',
                                           'not_a_host', 'no_address', 'host_mismatch', 'port')),
  secrets text[] NOT NULL,
  fixture boolean NOT NULL DEFAULT false,
  CONSTRAINT exit_event_pkey PRIMARY KEY (id),
  FOREIGN KEY (tenant_id, sandbox_id) REFERENCES mission_control.sandbox (tenant_id, id),
  CHECK (outcome = 'keyed' OR cardinality(secrets) = 0),
  CONSTRAINT exit_event_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX exit_event_sandbox_idx ON mission_control.exit_event (tenant_id, sandbox_id, at);
-- role: mc_owner
ALTER TABLE mission_control.exit_event ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.exit_event FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.exit_event FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.exit_event FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.export_selection (
 tenant_id uuid NOT NULL, seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 run_id uuid NOT NULL REFERENCES mission_control.run(id), workflow_id uuid NOT NULL,
 export_name text NOT NULL, target text NOT NULL, pin text NOT NULL,
 effect text NOT NULL, effect_hash text NOT NULL, revision_id uuid NOT NULL REFERENCES mission_control.output_revision(revision_id),
 origin_revision_id uuid NOT NULL REFERENCES mission_control.output_revision(revision_id),
 claims_id uuid REFERENCES mission_control.output_revision(revision_id),
 terminal_position bigint NOT NULL, sponsor_id uuid NOT NULL, guards jsonb NOT NULL,
 hash text NOT NULL, changed boolean NOT NULL,
 UNIQUE(tenant_id,run_id,export_name,target),
  CONSTRAINT export_selection_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX export_selection_previous ON mission_control.export_selection(tenant_id,workflow_id,export_name,target,pin,seq DESC);
-- role: mc_owner
ALTER TABLE mission_control.export_selection ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.export_selection FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.export_selection FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.export_selection FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.export_delivery (
 tenant_id uuid NOT NULL, selection bigint PRIMARY KEY REFERENCES mission_control.export_selection(seq),
 key uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(), state text NOT NULL DEFAULT 'pending'
    CHECK (state IN ('pending','reconciling','delivered','refused')),
 claim_id uuid, retry_at timestamptz NOT NULL DEFAULT now(), receipt jsonb,
  CONSTRAINT export_delivery_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.export_delivery ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.export_delivery FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.export_delivery FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.export_delivery FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.fact (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  name text NOT NULL,
  value jsonb NOT NULL CHECK (
    jsonb_typeof(value) IN ('boolean', 'number', 'string')
    OR (jsonb_typeof(value) = 'array' AND NOT jsonb_path_exists(value, '$[*] ? (@.type() != "string")'))
  ),
  attempt integer NOT NULL,
  decided_at timestamptz NOT NULL,
  PRIMARY KEY (run_id, address, name),
  FOREIGN KEY (run_id, address) REFERENCES mission_control.unit (run_id, address),
  CONSTRAINT fact_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.fact ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.fact FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.fact FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.fact FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.fork_group(
 tenant_id uuid NOT NULL, id uuid PRIMARY KEY,
 source_run uuid NOT NULL REFERENCES mission_control.run(id), actor uuid NOT NULL, act uuid NOT NULL,
 plan_hash text NOT NULL, plan jsonb NOT NULL, signed_destinations jsonb NOT NULL,
 selected uuid, generation integer NOT NULL DEFAULT 1, selection_act uuid, created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT fork_group_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.fork_group ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.fork_group FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.fork_group FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.fork_group FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.fork_comparison(
 tenant_id uuid NOT NULL,id uuid PRIMARY KEY DEFAULT gen_random_uuid(),group_id uuid NOT NULL REFERENCES mission_control.fork_group(id),
 left_run uuid NOT NULL,right_run uuid NOT NULL, snapshot jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT fork_comparison_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.fork_comparison ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.fork_comparison FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.fork_comparison FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.fork_comparison FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.fork_line(
 tenant_id uuid NOT NULL, run_id uuid PRIMARY KEY REFERENCES mission_control.run(id),
 group_id uuid NOT NULL REFERENCES mission_control.fork_group(id), name text NOT NULL, allocation_usd numeric(18,6) NOT NULL,
 point_copy jsonb NOT NULL, UNIQUE(group_id,name),
  CONSTRAINT fork_line_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.fork_line ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.fork_line FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.fork_line FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.fork_line FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.fork_preview (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  actor uuid NOT NULL,
  request_id text NOT NULL,
  request_hash text NOT NULL,
  plan_hash text NOT NULL,
  expires_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id,id),
  UNIQUE (tenant_id,actor,request_id),
  CONSTRAINT fork_preview_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.fork_preview ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.fork_preview FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.fork_preview FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.fork_preview FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.host_ceiling (
  tenant_id uuid NOT NULL,
  -- reading: "the one element * or 0 to 256 host patterns" is held by set_host_ceiling; the column bounds the count
  hosts text[] NOT NULL CHECK (cardinality(hosts) <= 256),
  changed_at timestamptz NOT NULL,
  changed_by uuid NOT NULL,
  CONSTRAINT host_ceiling_pkey PRIMARY KEY (tenant_id),
  CONSTRAINT host_ceiling_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.host_ceiling ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.host_ceiling FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.host_ceiling FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.host_ceiling FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.launch_decision (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.effective_run_configuration (run_id),
  kind text NOT NULL CHECK (kind IN ('person', 'policy', 'standing', 'covered', 'override')),
  -- reading: "equals the run's sealed hash" is decide_launch's; the column holds the pattern
  configuration_hash text NOT NULL CHECK (configuration_hash ~ '^sha256:[0-9a-f]{64}$'),
  approval_id uuid REFERENCES mission_control.approval (id),
  rule_id text,
  policy_version integer,
  -- reading: "an array of what moved": the column holds the array; its elements are 17's
  moved jsonb CHECK (moved IS NULL OR jsonb_typeof(moved) = 'array'),
  parent_run_id uuid,
  -- reading: "a `person`" is the branch's; the column holds the foreign key
  sponsor_id uuid NOT NULL REFERENCES mission_control.principal (id),
  request_id text NOT NULL,
  decided_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (run_id),
  CHECK (approval_id IS NOT NULL OR kind NOT IN ('person', 'standing', 'covered')),
  CHECK ((rule_id IS NOT NULL) = (kind = 'policy')),
  CHECK ((policy_version IS NOT NULL) = (kind = 'policy')),
  CHECK ((moved IS NOT NULL) = (kind = 'standing')),
  CHECK ((parent_run_id IS NOT NULL) = (kind = 'covered')),
  CONSTRAINT launch_decision_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.launch_decision ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.launch_decision FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.launch_decision FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.launch_decision FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.launch_policy_rule (
  tenant_id uuid NOT NULL,
  rule_id text NOT NULL CHECK (rule_id ~ '^[a-z][a-z0-9-]{0,62}$'),
  version integer NOT NULL,
  effect text NOT NULL CHECK (effect IN ('permit', 'deny')),
  principals jsonb NOT NULL CHECK (jsonb_typeof(principals) = 'array'),
  action text NOT NULL CHECK (action = 'launch'),
  -- reading: `{"workflow": <ref>, "versions": [<from>, <to>]}`: an object with a workflow and an array of two
  resource jsonb NOT NULL CHECK (
    jsonb_typeof(resource) = 'object'
    AND resource ? 'workflow'
    AND jsonb_typeof(resource -> 'versions') = 'array'
    AND jsonb_array_length(CASE WHEN jsonb_typeof(resource -> 'versions') = 'array'
                                THEN resource -> 'versions' ELSE '[]'::jsonb END) = 2
  ),
  conditions jsonb NOT NULL,
  retired boolean NOT NULL DEFAULT false,
  -- reading: "a `person`" is 22's writer's; the column holds the foreign key
  written_by uuid NOT NULL REFERENCES mission_control.principal (id),
  written_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, rule_id, version),
  CONSTRAINT launch_policy_rule_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.launch_policy_rule ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.launch_policy_rule FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.launch_policy_rule FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.launch_policy_rule FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.memory_version (
 tenant_id uuid NOT NULL, run_id uuid NOT NULL, address text NOT NULL, attempt integer NOT NULL,
 version bigint NOT NULL, session integer NOT NULL, body_hash text NOT NULL,
 PRIMARY KEY(run_id,address,attempt,version),
 FOREIGN KEY(run_id,address,attempt) REFERENCES mission_control.unit_attempt(run_id,address,attempt),
  CONSTRAINT memory_version_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.memory_version ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.memory_version FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.memory_version FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.memory_version FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.memory_use (
 tenant_id uuid NOT NULL, run_id uuid NOT NULL, address text NOT NULL, attempt integer NOT NULL,
 session integer NOT NULL, version bigint NOT NULL,
 PRIMARY KEY(run_id,address,attempt,session),
 FOREIGN KEY(run_id,address,attempt,version) REFERENCES mission_control.memory_version(run_id,address,attempt,version),
  CONSTRAINT memory_use_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.memory_use ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.memory_use FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.memory_use FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.memory_use FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.sponsor_money_account (
  tenant_id uuid NOT NULL,
  payer uuid NOT NULL REFERENCES mission_control.principal(id),
  maximum_usd numeric(18,6) NOT NULL CHECK(maximum_usd >= 0),
  price_ref text NOT NULL,
  usd_per_token numeric(18,8) NOT NULL CHECK(usd_per_token >= 0),
  version bigint NOT NULL CHECK(version > 0),
  posting_watermark bigint NOT NULL DEFAULT 0,
  PRIMARY KEY(tenant_id,payer),
  CONSTRAINT sponsor_money_account_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.sponsor_money_account ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.sponsor_money_account FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.sponsor_money_account FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.sponsor_money_account FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.run_money_account (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  payer uuid NOT NULL,
  maximum_usd numeric(18,6) NOT NULL CHECK(maximum_usd >= 0),
  version bigint NOT NULL CHECK(version > 0),
  PRIMARY KEY(tenant_id,run_id),
  FOREIGN KEY (tenant_id,payer) REFERENCES mission_control.sponsor_money_account(tenant_id,payer),
  CONSTRAINT run_money_account_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.run_money_account ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.run_money_account FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.run_money_account FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.run_money_account FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.money_posting (
  tenant_id uuid NOT NULL,
  payer uuid NOT NULL,
  run_id uuid NOT NULL,
  source text NOT NULL,
  receipt text NOT NULL,
  unit_address text NOT NULL,
  attempt integer NOT NULL,
  position bigint NOT NULL,
  watermark bigint NOT NULL CHECK(watermark > 0),
  price_ref text NOT NULL,
  quantity numeric(18,6) NOT NULL CHECK(quantity >= 0),
  amount_usd numeric(18,6) NOT NULL CHECK(amount_usd >= 0),
  PRIMARY KEY(tenant_id,payer,source,receipt),
  UNIQUE(tenant_id,payer,watermark),
  FOREIGN KEY(tenant_id,run_id) REFERENCES mission_control.run_money_account(tenant_id,run_id),
  CONSTRAINT money_posting_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.money_posting ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.money_posting FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.money_posting FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.money_posting FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.operation_rename (
  tenant_id uuid NOT NULL,
  old_name text NOT NULL CHECK (old_name ~ '^[a-z][a-z0-9_]{0,39}$'),
  new_name text NOT NULL CHECK (new_name ~ '^[a-z][a-z0-9_]{0,39}$'),
  renamed_in text NOT NULL CHECK (renamed_in ~ '^[0-9]+\.[0-9]+\.[0-9]+$'),
  PRIMARY KEY (tenant_id, old_name),
  CHECK (old_name <> new_name),
  CONSTRAINT operation_rename_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.operation_rename ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.operation_rename FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.operation_rename FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.operation_rename FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.operator_result (
  tenant_id uuid NOT NULL,
  cache_key text NOT NULL CHECK (cache_key ~ '^sha256:[0-9a-f]{64}$'),
  pin text NOT NULL,
  inputs jsonb NOT NULL,
  params_hash text NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  attempt integer NOT NULL,
  holder uuid NOT NULL,
  expires_at timestamptz NOT NULL,
  state text NOT NULL CHECK (state IN ('claimed','committed','refused')),
  result_hash text,
  failure jsonb,
  PRIMARY KEY (tenant_id,cache_key),
  FOREIGN KEY (run_id,address,attempt) REFERENCES mission_control.unit_attempt (run_id,address,attempt),
  CONSTRAINT operator_result_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.operator_result ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.operator_result FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.operator_result FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.operator_result FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.output_candidate (
  tenant_id uuid NOT NULL,
  revision_id uuid NOT NULL REFERENCES mission_control.output_revision (revision_id),
  target text NOT NULL,
  registration_key text NOT NULL UNIQUE,
  intent jsonb NOT NULL CHECK (jsonb_typeof(intent) = 'object'),
  state text NOT NULL CHECK (state IN ('pending','registered','refused','reconciling')),
  receipt jsonb,
  claim_id uuid,
  retry_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (revision_id, target),
  CONSTRAINT output_candidate_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.output_candidate ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.output_candidate FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.output_candidate FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.output_candidate FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.output_edit (
  tenant_id uuid NOT NULL, request_ref uuid PRIMARY KEY REFERENCES mission_control.stage_request(request_ref),
  actor uuid NOT NULL REFERENCES mission_control.principal(id),
  parent uuid NOT NULL REFERENCES mission_control.output_revision(revision_id),
  revision_id uuid NOT NULL UNIQUE REFERENCES mission_control.output_revision(revision_id),
  argument_hash text NOT NULL, reply jsonb NOT NULL,
  CONSTRAINT output_edit_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.output_edit ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.output_edit FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.output_edit FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.output_edit FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.person_catalog_revision (
 tenant_id uuid NOT NULL, person uuid NOT NULL REFERENCES mission_control.principal(id),
 revision bigint GENERATED ALWAYS AS IDENTITY, old_items text[] NOT NULL,
 new_items text[] NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (tenant_id,person,revision),
  CONSTRAINT person_catalog_revision_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.person_catalog_revision ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.person_catalog_revision FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.person_catalog_revision FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.person_catalog_revision FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.person_challenge (
  tenant_id uuid NOT NULL,
  hash text PRIMARY KEY,
  person uuid NOT NULL REFERENCES mission_control.principal(id),
  purpose text NOT NULL,
  accepted boolean NOT NULL,
  used_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT person_challenge_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX person_challenge_failures ON mission_control.person_challenge(person,used_at) WHERE NOT accepted;
-- role: mc_owner
ALTER TABLE mission_control.person_challenge ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.person_challenge FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.person_challenge FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.person_challenge FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.person_enrolment (
  tenant_id uuid NOT NULL,
  token_hash text PRIMARY KEY,
  person uuid NOT NULL REFERENCES mission_control.principal(id),
  expires_at timestamptz NOT NULL,
  used boolean NOT NULL DEFAULT false,
  CONSTRAINT person_enrolment_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.person_enrolment ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.person_enrolment FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.person_enrolment FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.person_enrolment FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.person_grant_revision (
 tenant_id uuid NOT NULL, person uuid NOT NULL REFERENCES mission_control.principal(id),
 revision bigint GENERATED ALWAYS AS IDENTITY, old_operations text[] NOT NULL,
 new_operations text[] NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (tenant_id,person,revision),
  CONSTRAINT person_grant_revision_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.person_grant_revision ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.person_grant_revision FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.person_grant_revision FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.person_grant_revision FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.person_passkey (
  tenant_id uuid NOT NULL,
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  person uuid NOT NULL REFERENCES mission_control.principal(id),
  credential text NOT NULL UNIQUE,
  public_key text NOT NULL,
  counter bigint NOT NULL CHECK(counter>=0),
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT person_passkey_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.person_passkey ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.person_passkey FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.person_passkey FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.person_passkey FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.person_page_act (
  tenant_id uuid NOT NULL,
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  person uuid NOT NULL REFERENCES mission_control.principal(id),
  creator uuid NOT NULL REFERENCES mission_control.principal(id),
  request_id text NOT NULL,
  operation text NOT NULL,
  fields jsonb NOT NULL CHECK(jsonb_typeof(fields)='object' AND octet_length(fields::text)<=65536),
  expires_at timestamptz NOT NULL DEFAULT (now()+interval '24 hours'),
  passkey uuid REFERENCES mission_control.person_passkey(id),
  reply jsonb,
  UNIQUE(tenant_id,creator,request_id),
  CONSTRAINT person_page_act_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.person_page_act ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.person_page_act FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.person_page_act FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.person_page_act FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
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
  CHECK ((body IS NULL) <> (body_hash IS NULL)),
  CONSTRAINT provider_checkpoint_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX provider_checkpoint_run_unit_attempt ON mission_control.provider_checkpoint (tenant_id, run_id, unit_address, attempt);
CREATE INDEX provider_checkpoint_thread_newest ON mission_control.provider_checkpoint (tenant_id, thread_id, checkpoint_ns, checkpoint_id DESC);
-- role: mc_owner
ALTER TABLE mission_control.provider_checkpoint ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.provider_checkpoint FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.provider_checkpoint FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.provider_checkpoint FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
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
  CHECK ((value IS NULL) <> (value_hash IS NULL)),
  CONSTRAINT provider_checkpoint_write_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.provider_checkpoint_write ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.provider_checkpoint_write FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.provider_checkpoint_write FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.provider_checkpoint_write FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.provider_point_copy (
  tenant_id uuid NOT NULL,
  destination_thread text NOT NULL,
  selection jsonb NOT NULL,
  receipt jsonb NOT NULL,
  PRIMARY KEY (tenant_id, destination_thread),
  CONSTRAINT provider_point_copy_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.provider_point_copy ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.provider_point_copy FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.provider_point_copy FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.provider_point_copy FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.provider_session (
  tenant_id uuid NOT NULL,
  thread_id text NOT NULL CHECK (char_length(thread_id) <= 64),
  driver_drive integer NOT NULL CHECK (driver_drive >= 1),
  driver_attempt integer NOT NULL CHECK (driver_attempt >= 1),
  claimed_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, thread_id),
  CONSTRAINT provider_session_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.provider_session ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.provider_session FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.provider_session FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.provider_session FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.record_change (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  position bigint NOT NULL,
  entry_id uuid NOT NULL REFERENCES mission_control.entry(id),
  address text NOT NULL,
  descriptor jsonb NOT NULL,
  -- Preserve the origin of an opening across abandonment and later reopens.
  opened_filled boolean,
  -- This batch withdrew earlier facts. Never expose this list in a descriptor.
  withdrawn_kinds text[],
  PRIMARY KEY (run_id, position),
  CONSTRAINT record_change_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX record_change_entry ON mission_control.record_change (entry_id, position);
CREATE INDEX record_change_withdrawal ON mission_control.record_change (run_id, position)
  WHERE withdrawn_kinds IS NOT NULL;
-- role: mc_owner
ALTER TABLE mission_control.record_change ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.record_change FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.record_change FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.record_change FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.record_reader_grant (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  reader uuid NOT NULL REFERENCES mission_control.principal(id),
  prefix text NOT NULL,
  purpose text NOT NULL CHECK (purpose IN ('live','archive')),
  granted_by uuid NOT NULL REFERENCES mission_control.principal(id),
  granted_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(run_id,reader,prefix,purpose),
  CONSTRAINT record_reader_grant_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.record_reader_grant ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.record_reader_grant FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.record_reader_grant FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.record_reader_grant FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.record_resume (
  tenant_id uuid NOT NULL,
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  reader uuid NOT NULL REFERENCES mission_control.principal(id),
  prefix text NOT NULL,
  position bigint NOT NULL,
  UNIQUE(run_id,reader,prefix,position),
  CONSTRAINT record_resume_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.record_resume ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.record_resume FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.record_resume FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.record_resume FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.review_edit_candidate(
 tenant_id uuid NOT NULL,id uuid PRIMARY KEY DEFAULT gen_random_uuid(),run_id uuid NOT NULL REFERENCES mission_control.run(id),
 address text NOT NULL,round integer NOT NULL, actor uuid NOT NULL,parent uuid NOT NULL REFERENCES mission_control.output_revision(revision_id),
 hash text NOT NULL,size bigint NOT NULL,contract_hash text NOT NULL,
 UNIQUE(run_id,address,round,actor,parent,hash),
  CONSTRAINT review_edit_candidate_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.review_edit_candidate ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.review_edit_candidate FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.review_edit_candidate FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.review_edit_candidate FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.review_point (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  address text NOT NULL,
  round integer NOT NULL CHECK (round > 0),
  act uuid NOT NULL,
  packet_hash text NOT NULL,
  revisions jsonb NOT NULL,
  heads jsonb NOT NULL,
  settled jsonb NOT NULL,
  held boolean NOT NULL,
  position bigint NOT NULL,
  PRIMARY KEY (tenant_id, run_id, address, round),
  CONSTRAINT review_point_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.review_point ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.review_point FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.review_point FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.review_point FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.run_control_fence (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  prefix text NOT NULL,
  pause_ref text NOT NULL,
  applied bigint NOT NULL,
  cleared bigint,
  PRIMARY KEY (run_id,pause_ref),
  CONSTRAINT run_control_fence_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE UNIQUE INDEX run_control_open_prefix ON mission_control.run_control_fence(run_id,prefix) WHERE cleared IS NULL;
-- role: mc_owner
ALTER TABLE mission_control.run_control_fence ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.run_control_fence FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.run_control_fence FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.run_control_fence FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.run_head (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run (id),
  scope text NOT NULL,
  position bigint NOT NULL,
  hint boolean NOT NULL,
  hint_set_at timestamptz,
  hint_cleared_at timestamptz,
  ticked_at timestamptz,
  PRIMARY KEY (run_id, scope),
  CONSTRAINT run_head_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.run_head ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.run_head FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.run_head FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.run_head FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.run_journal (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run (id),
  tx bigint NOT NULL,
  ordinal integer NOT NULL CHECK (ordinal >= 1),
  position bigint,
  kind text NOT NULL CHECK (kind IN ('decision', 'event')),
  scope text NOT NULL,
  source text,
  tick_id uuid,
  loaded_position bigint,
  scheduler text,
  body jsonb NOT NULL,
  body_hash text NOT NULL CHECK (body_hash ~ '^sha256:[0-9a-f]{64}$'),
  event_type text,
  at timestamptz NOT NULL,
  PRIMARY KEY (run_id, tx, ordinal),
  UNIQUE (run_id, position),
  CHECK (CASE WHEN kind = 'decision' THEN COALESCE(source IN ('start', 'tick'), false)
              ELSE source IS NULL END),
  CHECK ((tick_id IS NOT NULL) = (kind = 'decision' AND source IS NOT DISTINCT FROM 'tick')),
  CHECK ((loaded_position IS NOT NULL) = (kind = 'decision' AND source IS NOT DISTINCT FROM 'tick')),
  CHECK ((scheduler IS NOT NULL) = (kind = 'decision' AND source IS NOT DISTINCT FROM 'tick')),
  CHECK ((event_type IS NOT NULL) = (kind = 'event')),
  CONSTRAINT run_journal_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.run_journal ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.run_journal FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.run_journal FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.run_journal FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.run_memory_policy (
 tenant_id uuid NOT NULL, run_id uuid PRIMARY KEY REFERENCES mission_control.effective_run_configuration(run_id),
 enabled boolean NOT NULL,
  CONSTRAINT run_memory_policy_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.run_memory_policy ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.run_memory_policy FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.run_memory_policy FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.run_memory_policy FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.run_money_price (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  payer uuid NOT NULL,
  policy_version bigint NOT NULL,
  price_ref text NOT NULL,
  usd_per_token numeric(18,8) NOT NULL,
  PRIMARY KEY(tenant_id,run_id),
  FOREIGN KEY(tenant_id,run_id) REFERENCES mission_control.run_money_account(tenant_id,run_id),
  CONSTRAINT run_money_price_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.run_money_price ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.run_money_price FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.run_money_price FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.run_money_price FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.run_prefix_stop (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  prefix text NOT NULL CHECK (prefix<>''),
  position bigint NOT NULL,
  PRIMARY KEY(run_id,prefix),
  CONSTRAINT run_prefix_stop_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.run_prefix_stop ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.run_prefix_stop FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.run_prefix_stop FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.run_prefix_stop FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.sandbox_handoff (
 tenant_id uuid NOT NULL, id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES mission_control.run(id),
 address text NOT NULL, attempt integer NOT NULL, generation integer NOT NULL, sandbox uuid NOT NULL,
 actor uuid NOT NULL, pause_ref text NOT NULL, pause_prefix text NOT NULL, initial_epoch integer NOT NULL,
 phase text NOT NULL, begin_position bigint NOT NULL, end_position bigint,
 before_hash text NOT NULL, after_hash text, return_act uuid, file_name text, file_hash text,
 addition_id uuid NOT NULL DEFAULT gen_random_uuid(), addition_position bigint, resume_position bigint,
  CONSTRAINT sandbox_handoff_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE UNIQUE INDEX sandbox_single_handoff ON mission_control.sandbox_handoff(sandbox)
 WHERE phase NOT IN ('agent_in_control','closed');
-- role: mc_owner
ALTER TABLE mission_control.sandbox_handoff ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.sandbox_handoff FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.sandbox_handoff FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.sandbox_handoff FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.secret (
  tenant_id uuid NOT NULL,
  name text NOT NULL CHECK (name ~ '^[a-z][a-z0-9_]{0,63}$'),
  state text NOT NULL CHECK (state IN ('active', 'archived')),
  sealed bytea CHECK (sealed IS NULL OR octet_length(sealed) BETWEEN 29 AND 40000),
  key_id text CHECK (key_id IS NULL OR char_length(key_id) <= 64),
  -- reading: "1 to 32 elements, each the host pattern or localhost" is held by put_secret; the column bounds the count
  hosts text[] NOT NULL CHECK (cardinality(hosts) BETWEEN 1 AND 32),
  created_at timestamptz NOT NULL,
  changed_at timestamptz NOT NULL,
  changed_by uuid NOT NULL,
  CONSTRAINT secret_pkey PRIMARY KEY (tenant_id, name),
  CHECK ((state = 'active') = (sealed IS NOT NULL)),
  CHECK ((sealed IS NULL) = (key_id IS NULL)),
  CONSTRAINT secret_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.secret ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.secret FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.secret FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.secret FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.stage_call (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  attempt integer NOT NULL,
  callee_run_id uuid NOT NULL UNIQUE REFERENCES mission_control.run (id),
  parent_decision_id uuid NOT NULL REFERENCES mission_control.launch_decision (id),
  workflow_ref text NOT NULL,
  workflow_hash text NOT NULL,
  inputs jsonb NOT NULL CHECK (jsonb_typeof(inputs) = 'array'),
  allocated_slots integer NOT NULL CHECK (allocated_slots > 0),
  cancel_requested boolean NOT NULL DEFAULT false,
  released_at timestamptz,
  PRIMARY KEY (run_id, address, attempt),
  FOREIGN KEY (run_id,address,attempt) REFERENCES mission_control.unit_attempt (run_id,address,attempt),
  CONSTRAINT stage_call_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.stage_call ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.stage_call FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.stage_call FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.stage_call FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.steering_file (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  address text NOT NULL,
  attempt integer NOT NULL,
  generation integer NOT NULL,
  actor uuid NOT NULL REFERENCES mission_control.principal(id),
  ref text NOT NULL,
  hash text NOT NULL,
  PRIMARY KEY (run_id,address,attempt,generation,actor,ref),
  FOREIGN KEY (tenant_id,hash) REFERENCES mission_control.blob(tenant_id,hash),
  CONSTRAINT steering_file_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.steering_file ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.steering_file FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.steering_file FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.steering_file FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.subagent_session (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, parent text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, name text NOT NULL, profile text NOT NULL, profile_hash text NOT NULL,
  path text NOT NULL CHECK(path IN ('native','tool')), thread_id uuid NOT NULL,
  state text NOT NULL CHECK(state IN ('requested','running','waiting_caller','waiting_person','finished','closed')),
  exchange integer NOT NULL CHECK(exchange>0), created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(run_id,parent,attempt,session,name),
  FOREIGN KEY(run_id,parent,attempt) REFERENCES mission_control.unit_attempt(run_id,address,attempt),
  CONSTRAINT subagent_session_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.subagent_session ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.subagent_session FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.subagent_session FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.subagent_session FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.subagent_exchange (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, parent text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, name text NOT NULL, number integer NOT NULL, request_hash text NOT NULL,
  reply_kind text CHECK(reply_kind IN ('report','question','interrupted','closed','fault')),
  reply_hash text, delivered bigint, consumed text,
  PRIMARY KEY(run_id,parent,attempt,session,name,number),
  FOREIGN KEY(run_id,parent,attempt,session,name)
    REFERENCES mission_control.subagent_session(run_id,parent,attempt,session,name),
  CONSTRAINT subagent_exchange_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.subagent_exchange ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.subagent_exchange FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.subagent_exchange FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.subagent_exchange FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.subagent_invocation (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, parent text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, actor text NOT NULL, call_id text NOT NULL, digest text NOT NULL,
  reply jsonb NOT NULL, PRIMARY KEY(run_id,parent,attempt,session,actor,call_id),
  FOREIGN KEY(run_id,parent,attempt) REFERENCES mission_control.unit_attempt(run_id,address,attempt),
  CONSTRAINT subagent_invocation_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.subagent_invocation ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.subagent_invocation FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.subagent_invocation FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.subagent_invocation FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.subagent_window (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, parent text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, name text NOT NULL, generation integer NOT NULL CHECK(generation>1),
  thread_id uuid NOT NULL, summary_hash text NOT NULL, source_exchange integer NOT NULL,
  PRIMARY KEY(run_id,parent,attempt,session,name,generation),
  FOREIGN KEY(run_id,parent,attempt,session,name) REFERENCES mission_control.subagent_session(run_id,parent,attempt,session,name),
  CONSTRAINT subagent_window_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.subagent_window ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.subagent_window FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.subagent_window FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.subagent_window FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.submit_outcome (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  attempt integer NOT NULL,
  session integer NOT NULL,
  sub text NOT NULL,
  operation_id text NOT NULL,
  argument_hash text NOT NULL CHECK (argument_hash ~ '^sha256:[0-9a-f]{64}$'),
  outcome text NOT NULL CHECK (outcome IN ('recorded','refused','cut_short','declined')),
  entry_id uuid NOT NULL UNIQUE REFERENCES mission_control.entry (id),
  revision_id uuid REFERENCES mission_control.output_revision (revision_id),
  CHECK ((outcome = 'recorded') = (revision_id IS NOT NULL)),
  PRIMARY KEY (run_id, address, attempt, session, sub, operation_id),
  CONSTRAINT submit_outcome_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.submit_outcome ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.submit_outcome FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.submit_outcome FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.submit_outcome FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.subscription_mark (
  tenant_id uuid NOT NULL,
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  reader uuid NOT NULL REFERENCES mission_control.principal(id),
  audience bytea NOT NULL CHECK (octet_length(audience)=32),
  salt uuid NOT NULL DEFAULT gen_random_uuid(),
  visible bigint NOT NULL CHECK (visible>=0),
  position bigint NOT NULL CHECK (position>=0),
  issued_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL DEFAULT now()+interval '24 hours',
  UNIQUE(tenant_id,run_id,reader,audience,visible),
  CONSTRAINT subscription_mark_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.subscription_mark ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.subscription_mark FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.subscription_mark FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.subscription_mark FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.tick_record (
  tenant_id uuid NOT NULL,
  tick_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run (id),
  scope text NOT NULL,
  loaded_position bigint NOT NULL,
  woke text[] NOT NULL CHECK (woke <@ ARRAY['start', 'more', 'timer', 'reconcile', 'unit_settled',
                                             'command_accepted', 'lease_released', 'operator_done']::text[]),
  started_at timestamptz NOT NULL,
  lock_wait_ms integer NOT NULL,
  load_ms integer NOT NULL,
  step_ms integer NOT NULL,
  apply_ms integer NOT NULL,
  units_loaded integer NOT NULL,
  decided integer NOT NULL,
  admitted integer NOT NULL,
  starts_listed integer NOT NULL,
  cancels_listed integer NOT NULL,
  head_moved integer NOT NULL CHECK (head_moved BETWEEN 0 AND 2),
  work jsonb NOT NULL,
  PRIMARY KEY (tick_id),
  CONSTRAINT tick_record_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
CREATE INDEX tick_record_run_scope_started ON mission_control.tick_record (run_id, scope, started_at);
-- role: mc_owner
ALTER TABLE mission_control.tick_record ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.tick_record FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.tick_record FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.tick_record FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.work_capacity (
  process text NOT NULL CHECK (char_length(process) BETWEEN 1 AND 200),
  queue_class text NOT NULL CHECK (queue_class IN ('scheduler', 'agent', 'sandbox', 'compute', 'effect',
                                                   'maintenance')),
  slots integer NOT NULL CHECK (slots >= 0),
  free integer NOT NULL,
  alive_at timestamptz NOT NULL,
  PRIMARY KEY (process, queue_class),
  CHECK (free >= 0 AND free <= slots)
);
-- role: mc_owner
ALTER TABLE mission_control.work_capacity ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.work_capacity FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.work_capacity FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.workflow_right (
  tenant_id uuid NOT NULL,
  workflow_id uuid NOT NULL REFERENCES mission_control.workflow(id),
  person uuid NOT NULL REFERENCES mission_control.principal(id),
  right_name text NOT NULL CHECK(right_name IN ('read','review','steer')),
  granted_by uuid NOT NULL REFERENCES mission_control.principal(id),
  PRIMARY KEY(workflow_id,person,right_name),
  CONSTRAINT workflow_right_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.workflow_right ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.workflow_right FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.workflow_right FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress, mc_exit
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.workflow_right FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE FUNCTION mission_control.accept_outputs(p_run_id uuid, p_address text, p_attempt integer,
                                               p_outputs jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_output jsonb;
  v_stored text;
  selected mission_control.output_revision%ROWTYPE;
BEGIN
  FOR v_output IN SELECT e FROM jsonb_array_elements(COALESCE(p_outputs, '[]'::jsonb)) AS e LOOP
    SELECT * INTO selected FROM mission_control.output_revision
     WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt AND output=v_output->>'name'
     ORDER BY revision DESC LIMIT 1;
    IF FOUND THEN
      IF selected.revision_id::text IS DISTINCT FROM v_output->>'revision_id'
         OR selected.hash IS DISTINCT FROM v_output->>'hash' OR selected.size IS DISTINCT FROM (v_output->>'size')::bigint THEN
        RAISE EXCEPTION USING ERRCODE = 'MCD05', MESSAGE = 'STALE_HEAD',
          DETAIL = json_build_object('code','STALE_HEAD','field','revision','retryable',false,
                                     'operation_id',selected.revision_id)::text;
      END IF;
      INSERT INTO mission_control.accepted_head_history (tenant_id,run_id,address,output,revision_id,decision_tx)
        VALUES (mission_control.current_tenant(),p_run_id,p_address,selected.output,selected.revision_id,txid_current());
      INSERT INTO mission_control.accepted_head (tenant_id,run_id,address,output,hash,size,media_type,attempt,accepted_at)
        VALUES (mission_control.current_tenant(),p_run_id,p_address,selected.output,selected.hash,
                selected.size,selected.media_type,p_attempt,now())
        ON CONFLICT (run_id,address,output) DO UPDATE SET hash=excluded.hash,size=excluded.size,
          media_type=excluded.media_type,attempt=excluded.attempt,accepted_at=excluded.accepted_at;
      CONTINUE;
    END IF;
    INSERT INTO mission_control.accepted_head (tenant_id, run_id, address, output, hash, size, media_type,
                                               attempt, accepted_at)
    VALUES (mission_control.current_tenant(), p_run_id, p_address, v_output->>'name', v_output->>'hash',
            (v_output->>'size')::bigint, v_output->>'media_type', p_attempt, now())
    ON CONFLICT (run_id, address, output) DO NOTHING;
    IF NOT FOUND THEN
      SELECT hash INTO v_stored FROM mission_control.accepted_head
       WHERE run_id = p_run_id AND address = p_address AND output = v_output->>'name';
      IF v_stored IS DISTINCT FROM v_output->>'hash' THEN
        RAISE EXCEPTION USING ERRCODE = 'MC511', MESSAGE = 'DECISION_CONFLICT',
          DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'output', v_output->>'name',
                                     'stored_hash', v_stored, 'hash', v_output->>'hash')::text;
      END IF;
    END IF;
  END LOOP;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.accept_outputs FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.admit_units(p_run_id uuid, p_scope text, p_admits jsonb, p_plans jsonb)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_d jsonb;
  v_plan jsonb;
  v_address text;
  v_attempt integer;
  v_unit mission_control.unit%ROWTYPE;
  v_count integer := 0;
BEGIN
  FOR v_d IN SELECT e FROM jsonb_array_elements(COALESCE(p_admits, '[]'::jsonb)) WITH ORDINALITY AS t(e, n)
             ORDER BY n LOOP
    v_address := v_d->>'address';
    v_attempt := (v_d->>'attempt')::integer;
    SELECT * INTO v_unit FROM mission_control.unit
     WHERE run_id = p_run_id AND address = v_address AND scope = p_scope
     FOR UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
        DETAIL = json_build_object('run_id', p_run_id, 'scope', p_scope, 'address', v_address)::text;
    END IF;
    SELECT p INTO v_plan FROM jsonb_array_elements(COALESCE(p_plans, '[]'::jsonb)) AS p
     WHERE p->>'address' = v_address AND (p->>'attempt')::integer = v_attempt
     LIMIT 1;
    IF v_unit.status <> 'ready' OR v_attempt IS DISTINCT FROM v_unit.attempt + 1 OR v_plan IS NULL
       OR EXISTS (SELECT 1 FROM mission_control.unit_attempt
                   WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt) THEN
      RAISE EXCEPTION USING ERRCODE = 'MC511', MESSAGE = 'DECISION_CONFLICT',
        DETAIL = json_build_object('run_id', p_run_id, 'address', v_address, 'attempt', v_attempt,
                                   'status', v_unit.status, 'unit_attempt', v_unit.attempt,
                                   'plan_given', v_plan IS NOT NULL)::text;
    END IF;
    UPDATE mission_control.unit
       SET status = 'running', attempt = v_attempt, wait_reason = NULL, wait_detail = NULL, updated_at = now()
     WHERE run_id = p_run_id AND address = v_address;
    INSERT INTO mission_control.unit_attempt (tenant_id, run_id, address, attempt, plan, plan_hash,
                                              configuration_hash, repair_turns, queue_class, admitted_at)
    VALUES (mission_control.current_tenant(), p_run_id, v_address, v_attempt, v_plan->'plan',
            v_plan->>'plan_hash', v_unit.configuration_hash, (v_d->>'repair_turns')::integer,
            v_d->>'queue_class', now());
    PERFORM mission_control.append_event(p_run_id, p_scope, 'stage.admitted', v_address, v_attempt,
                                         jsonb_build_object('plan_hash', v_plan->>'plan_hash'));
    v_count := v_count + 1;
  END LOOP;
  RETURN v_count;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.admit_units FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.append_event(p_run_id uuid, p_scope text, p_type text, p_address text, p_attempt integer, p_ids jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_body jsonb;
  v_ordinal integer;
BEGIN
  -- reading: a null run id, scope, type, address, attempt or ids is out of its bounds and earns EVENT_INVALID,
  -- so that no error outside the class MC rises from run_journal's columns
  IF p_run_id IS NULL OR p_scope IS NULL
     OR p_type IS NULL OR p_type !~ '^[a-z][a-z_]*(\.[a-z][a-z_]*)+$'
     OR p_address IS NULL OR char_length(p_address) > 900
     OR p_attempt IS NULL OR p_attempt < 0
     OR p_ids IS NULL OR jsonb_typeof(p_ids) <> 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC711', MESSAGE = 'EVENT_INVALID',
      DETAIL = json_build_object('run_id', p_run_id, 'scope', p_scope, 'type', p_type,
                                 'address_length', char_length(p_address),
                                 'attempt', p_attempt, 'ids_type', jsonb_typeof(p_ids))::text;
  END IF;
  v_body := jsonb_build_object('type', p_type, 'address', p_address, 'attempt', p_attempt, 'ids', p_ids);
  SELECT coalesce(max(ordinal), 0) + 1 INTO v_ordinal
  FROM run_journal WHERE run_id = p_run_id AND tx = txid_current();
  INSERT INTO run_journal (
    tenant_id, run_id, tx, ordinal, position, kind, scope, source, tick_id, loaded_position, scheduler,
    body, body_hash, event_type, at)
  VALUES (
    current_tenant(), p_run_id, txid_current(), v_ordinal, NULL, 'event', p_scope, NULL, NULL, NULL, NULL,
    v_body, 'sha256:' || encode(sha256(convert_to(v_body::text, 'UTF8')), 'hex'), p_type, now());
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.append_event FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.blob_present(p_tenant_id uuid, p_hash text) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS DISTINCT FROM current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC710', MESSAGE = 'BLOB_TENANT_MISMATCH',
      DETAIL = json_build_object('tenant_id', p_tenant_id)::text;
  END IF;
  IF p_hash IS NULL OR p_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RETURN false;
  END IF;
  RETURN EXISTS (SELECT 1 FROM blob WHERE tenant_id = p_tenant_id AND hash = p_hash AND state = 'present');
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.blob_present FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.budget_authorized(p_run_id uuid,p_actor uuid,p_operation text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT EXISTS(SELECT 1 FROM mission_control.run_money_account a
    JOIN mission_control.principal p ON p.id=p_actor AND p.tenant_id=a.tenant_id
    JOIN mission_control.effective_run_configuration c USING(run_id)
    JOIN mission_control.workflow w ON w.id=c.workflow_id
    WHERE a.run_id=p_run_id AND a.tenant_id=mission_control.current_tenant() AND p.kind='person'
      AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
      AND (p.operations IS NULL OR p_operation=ANY(p.operations)) AND
      (p.id IN (w.owner_id,a.payer) OR EXISTS(SELECT 1 FROM mission_control.launch_decision d
       JOIN mission_control.approval ap ON ap.id=d.approval_id AND ap.tenant_id=d.tenant_id
       WHERE d.run_id=a.run_id AND ap.answer='yes' AND ap.answered_by=p_actor AND ap.state IN ('used','active'))))
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.budget_authorized FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.budget_wait_condition(p_run uuid,p_address text,p_attempt integer,p_session integer,p_wait text,p_condition text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE account mission_control.run_money_account%ROWTYPE; hold mission_control.budget_waiter%ROWTYPE;
  spent numeric; point jsonb; saved jsonb; pos bigint;
BEGIN
  SELECT * INTO account FROM mission_control.run_money_account WHERE run_id=p_run FOR UPDATE;
  IF NOT FOUND THEN RETURN; END IF;
  IF p_condition='resumed' THEN
    SELECT * INTO hold FROM mission_control.budget_waiter WHERE run_id=p_run AND address=p_address
      AND attempt=p_attempt AND session=p_session AND wait_id=p_wait AND state='released' FOR UPDATE;
    IF FOUND THEN
      pos:=mission_control.command_event(p_run,p_address,p_attempt,'budget.readmitted',
         jsonb_build_object('task',hold.task,'generation',hold.generation,'wake',hold.wake));
      UPDATE mission_control.budget_waiter SET state='consumed',consumed=pos WHERE task=hold.task;
    END IF;
    RETURN;
  END IF;
  SELECT coalesce(sum(amount_usd),0) INTO spent FROM mission_control.money_posting WHERE run_id=p_run;
  IF p_condition<>'paused' OR account.maximum_usd>spent THEN RETURN; END IF;
  SELECT coalesce(max(generation),0)+1 INTO hold.generation FROM mission_control.budget_waiter
    WHERE run_id=p_run AND address=p_address AND attempt=p_attempt;
  SELECT jsonb_build_object('key',key,'position',position,'facts',facts) INTO point FROM mission_control.entry
    WHERE run_id=p_run AND unit_address=p_address AND attempt=p_attempt AND session=p_session AND sub=''
      AND kind='point' AND state='closed' ORDER BY seq DESC LIMIT 1;
  SELECT jsonb_build_object('plan_hash',a.plan_hash,'configuration_hash',a.configuration_hash,
      'placements',a.sessions->-1->'placements','point',point) INTO saved
    FROM mission_control.unit_attempt a WHERE a.run_id=p_run AND a.address=p_address AND a.attempt=p_attempt;
  saved:=saved||jsonb_build_object('workspace_hash',(SELECT snapshot_hash FROM mission_control.budget_workspace
    WHERE run_id=p_run AND address=p_address AND attempt=p_attempt AND session=p_session AND wait_id=p_wait));
  hold.task:=gen_random_uuid(); hold.origin:=gen_random_uuid(); hold.expires_at:=now()+interval '30 days';
  hold.display:=jsonb_build_object('task',hold.task,'origin',hold.origin,'generation',hold.generation,
    'account',p_run,'payer',account.payer,'metric','USD','account_version',account.version,
    'ceiling',account.maximum_usd::text,'minimum_exclusive',spent::text,'address',p_address,
    'attempt',p_attempt,'session',p_session,'saved',saved,'expires_at',hold.expires_at);
  hold.display_hash:='sha256:'||encode(sha256(convert_to(hold.display::text,'UTF8')),'hex');
  pos:=mission_control.command_event(p_run,p_address,p_attempt,'budget.waiting',
    jsonb_build_object('task',hold.task,'origin',hold.origin,'generation',hold.generation,'display_hash',hold.display_hash));
  INSERT INTO mission_control.stage_request(tenant_id,request_ref,run_id,address,attempt,reviewer,version,question,choices,request_kind)
    VALUES(account.tenant_id,hold.task,p_run,p_address,p_attempt,account.payer,hold.generation,
      'Raise the displayed run USD ceiling to re-admit this unit?', '["raise_budget"]','budget');
  INSERT INTO mission_control.budget_waiter(tenant_id,task,origin,run_id,address,attempt,session,wait_id,generation,
    display,display_hash,expires_at,state,opened) VALUES(account.tenant_id,hold.task,hold.origin,p_run,p_address,
    p_attempt,p_session,p_wait,hold.generation,hold.display,hold.display_hash,hold.expires_at,'parked',pos);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.budget_wait_condition FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.bump_catalog_generation(p_tenant_id uuid) RETURNS bigint
LANGUAGE sql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
INSERT INTO mission_control.catalog_head (tenant_id, generation, changed_at) VALUES (p_tenant_id, 1, now())
ON CONFLICT (tenant_id) DO UPDATE SET generation = catalog_head.generation + 1, changed_at = now()
RETURNING generation;
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.bump_catalog_generation FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.catalog_search_missing(p_tenant_id uuid, p_principal_id uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  RETURN (SELECT jsonb_agg(m.ref ORDER BY m.ref COLLATE "C") FROM (
    SELECT i.ref FROM mission_control.catalog_item i WHERE i.tenant_id = p_tenant_id
      AND i.admitted AND i.runnable AND i.state = 'active'
      AND mission_control.catalog_item_granted(p_tenant_id, p_principal_id, i.kind, i.item)
      AND NOT EXISTS (SELECT FROM mission_control.catalog_search_doc d WHERE d.tenant_id = i.tenant_id
        AND d.doc_ref = i.ref AND d.hash = i.hash AND d.definitions_hash IS NOT DISTINCT FROM i.definitions_hash)
      ORDER BY i.ref COLLATE "C" LIMIT 8) m);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.catalog_search_missing FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.catalog_version_key(p_version text) RETURNS text
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_version IS NULL OR char_length(p_version) > 64 OR p_version !~ '^(0|[1-9][0-9]*|[0-9]+[a-z][0-9a-z]*)(\.(0|[1-9][0-9]*|[0-9a-z]*[a-z][0-9a-z]*))*$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'version_key', DETAIL = '{"reason":"version_key"}';
  END IF;
  RETURN (SELECT string_agg(CASE WHEN part ~ '^[0-9]+$' THEN '0' || lpad(length(part)::text, 3, '0') || part
                                 ELSE '1' || part END, '.' ORDER BY n)
          FROM unnest(string_to_array(p_version, '.')) WITH ORDINALITY AS parts(part, n));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.catalog_version_key FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.close_subagent_sessions(p_run_id uuid,p_parent text,p_attempt integer) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE ended record; pos bigint;
BEGIN
  FOR ended IN UPDATE mission_control.subagent_session SET state='closed'
    WHERE tenant_id=mission_control.current_tenant() AND run_id=p_run_id AND state<>'closed'
      AND (p_parent IS NULL OR (parent,attempt)=(p_parent,p_attempt))
    RETURNING parent,attempt,session,name,exchange LOOP
    pos:=mission_control.command_event(p_run_id,ended.parent,ended.attempt,'subagent.closed',
      jsonb_build_object('name',ended.name,'session',ended.session,'exchange',ended.exchange,'reason','parent_ended'));
    UPDATE mission_control.subagent_exchange SET reply_kind='closed',delivered=pos
      WHERE (run_id,parent,attempt,session,name,number)=(p_run_id,ended.parent,ended.attempt,
        ended.session,ended.name,ended.exchange) AND reply_kind IS NULL;
  END LOOP;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.close_subagent_sessions FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.command_event(p_run_id uuid,p_address text,p_attempt integer,p_type text,p_ids jsonb) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE pos bigint; owner_scope text;
BEGIN
  SELECT scope INTO owner_scope FROM mission_control.unit WHERE run_id=p_run_id AND address=p_address;
  PERFORM mission_control.append_event(p_run_id,coalesce(owner_scope,''),p_type,p_address,p_attempt,p_ids);
  pos:=mission_control.take_positions(p_run_id,1);
  UPDATE mission_control.run_journal SET position=pos WHERE run_id=p_run_id AND tx=txid_current() AND position IS NULL;
  UPDATE mission_control.run_head SET position=pos WHERE run_id=p_run_id AND scope=coalesce(owner_scope,'');
  RETURN pos;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.command_event FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.commit_reviewed_edit(p_parent uuid,p_actor uuid,p_request uuid,p_answer uuid,p_hash text,p_size integer,
 p_contract text,prefix text) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE parent_ output_revision%ROWTYPE;original entry%ROWTYPE;fresh uuid:=gen_random_uuid();curr uuid;
 seq_ integer;rev integer;pos bigint;key_ text;reply_ jsonb;
BEGIN
 SELECT * INTO STRICT parent_ FROM output_revision WHERE revision_id=p_parent AND tenant_id=current_tenant();
  SELECT r.revision_id INTO curr FROM accepted_head_history h JOIN output_revision r USING(revision_id)
    JOIN run_journal j ON j.run_id=h.run_id AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
    WHERE h.run_id=parent_.run_id AND h.address=parent_.address AND h.output=parent_.output ORDER BY j.position DESC LIMIT 1;
  IF curr IS DISTINCT FROM p_parent THEN RETURN jsonb_build_object('state','stale_head'); END IF;
  IF p_contract IS DISTINCT FROM parent_.contract_hash OR NOT EXISTS (
    SELECT 1 FROM blob WHERE tenant_id=parent_.tenant_id AND hash=p_hash AND size=p_size AND state='present')
    THEN RETURN jsonb_build_object('state','invalid'); END IF;
  SELECT * INTO STRICT original FROM entry WHERE id=p_parent;
  key_:='person-edit:'||p_request::text;
  SELECT COALESCE(max(seq),0)+1 INTO seq_ FROM entry WHERE run_id=parent_.run_id AND address=original.address;
  SELECT max(revision)+1 INTO rev FROM output_revision WHERE run_id=parent_.run_id AND address=parent_.address
    AND attempt=parent_.attempt AND output=parent_.output;
  pos:=take_positions(parent_.run_id,2);
  INSERT INTO entry(tenant_id,id,run_id,unit_address,attempt,session,sub,seq,key,key_hash,position,kind,
       kind_version,state,time,actor,facts,body_hash,body_size,body_media_type,trust,terms,not_kept,recorded_at)
    VALUES(parent_.tenant_id,fresh,parent_.run_id,parent_.address,parent_.attempt,original.session,original.sub,seq_,key_,
      'sha256:'||encode(sha256(convert_to(key_,'UTF8')),'hex'),pos,'output_submitted',1,'closed',now(),
      jsonb_build_object('kind','person','ref',p_actor),jsonb_build_object('name',parent_.output,
        'edited_parent',p_parent,'request',p_request,'answer',p_answer),p_hash,p_size,parent_.media_type,
      'inside','cite',false,now());
  PERFORM use_blob(parent_.tenant_id,p_hash,'entry',fresh::text);
  INSERT INTO output_revision(tenant_id,revision_id,run_id,address,attempt,output,revision,hash,size,media_type,contract_hash,checks,stated)
    VALUES(parent_.tenant_id,fresh,parent_.run_id,parent_.address,parent_.attempt,parent_.output,rev,p_hash,p_size,
      parent_.media_type,p_contract,'[]',coalesce(parent_.stated,'{}')-'assessment');
  INSERT INTO accepted_head_history(tenant_id,run_id,address,output,revision_id,decision_tx)
    VALUES(parent_.tenant_id,parent_.run_id,parent_.address,parent_.output,fresh,txid_current());
  UPDATE accepted_head SET hash=p_hash,size=p_size,accepted_at=now()
    WHERE run_id=parent_.run_id AND address=parent_.address AND output=parent_.output;
  PERFORM append_event(parent_.run_id,prefix,'output.edited',parent_.address,parent_.attempt,
    jsonb_build_object('actor',p_actor,'request',p_request,'answer',p_answer,'revision_id',fresh,'parent',p_parent));
  UPDATE run_journal SET position=pos+1 WHERE run_id=parent_.run_id AND tx=txid_current() AND event_type='output.edited';
  UPDATE run_head SET position=pos+1,hint=true,hint_set_at=now() WHERE run_id=parent_.run_id AND scope=prefix;
  reply_:=jsonb_build_object('state','edited','run_id',parent_.run_id,'parent',p_parent,'revision_id',fresh,
    'revision',rev,'actor',p_actor,'hash',p_hash,'position',pos+1);
  RETURN reply_;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.commit_reviewed_edit FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.complete_run(p_run_id uuid, p_result text, p_accepted boolean) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  UPDATE mission_control.run
     SET status = 'ended', result = p_result, accepted = p_accepted, ended_at = now()
   WHERE id = p_run_id AND status = 'active';
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC502', MESSAGE = 'RUN_NOT_ACTIVE',
      DETAIL = json_build_object('run_id', p_run_id)::text;
  END IF;
  PERFORM mission_control.append_event(p_run_id, '', 'run.ended', '', 0,
                                       jsonb_build_object('result', p_result, 'accepted', p_accepted));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.complete_run FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.create_pending_run(p_run_id uuid, p_workflow_id uuid, p_configuration_hash text,
                                                   p_parent_run_id uuid, p_root_run_id uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.run%ROWTYPE;
BEGIN
  IF p_run_id IS NULL OR p_workflow_id IS NULL OR p_configuration_hash IS NULL OR p_root_run_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC599', MESSAGE = 'run_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'workflow_id', p_workflow_id,
        'configuration_hash', p_configuration_hash, 'root_run_id', p_root_run_id)::text;
  END IF;
  INSERT INTO mission_control.run (tenant_id, id, workflow_id, configuration_hash, parent_run_id, root_run_id,
                                   status, position, created_at)
  VALUES (mission_control.current_tenant(), p_run_id, p_workflow_id, p_configuration_hash, p_parent_run_id,
          p_root_run_id, 'pending', 0, now())
  ON CONFLICT (id) DO NOTHING;
  IF FOUND THEN
    RETURN;
  END IF;
  SELECT * INTO v_row FROM mission_control.run WHERE id = p_run_id;
  IF NOT FOUND
     OR v_row.workflow_id IS DISTINCT FROM p_workflow_id
     OR v_row.configuration_hash IS DISTINCT FROM p_configuration_hash
     OR v_row.parent_run_id IS DISTINCT FROM p_parent_run_id
     OR v_row.root_run_id IS DISTINCT FROM p_root_run_id THEN
    RAISE EXCEPTION USING ERRCODE = 'MC504', MESSAGE = 'RUN_ID_TAKEN',
      DETAIL = json_build_object('run_id', p_run_id)::text;
  END IF;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.create_pending_run FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.decide_launch(p_run_id uuid, p_decision_id uuid, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text)
RETURNS TABLE (repeated boolean, decision_id uuid, decision_kind text, sponsor_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
#variable_conflict use_column
DECLARE
  v_status text;
  v_result text;
  v_hash text;
  v_a mission_control.approval%ROWTYPE;
  v_effective text;
  v_changed integer;
  v_parent mission_control.launch_decision%ROWTYPE;
  v_policy mission_control.launch_policy_rule%ROWTYPE;
BEGIN
  -- Guard 1.
  IF p_decision_id IS NULL OR p_audit_id IS NULL OR p_subject_id IS NULL
     OR jsonb_typeof(p_actor_chain) IS DISTINCT FROM 'array' OR jsonb_array_length(p_actor_chain) < 1
     OR jsonb_typeof(p_authority) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'start_invalid',
      DETAIL = json_build_object('run_id', p_run_id)::text;
  END IF;
  -- Guard 2: the run's row, locked first (the order of locks).
  SELECT r.status, r.result, r.configuration_hash INTO v_status, v_result, v_hash
  FROM mission_control.run r WHERE r.id = p_run_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'RUN_NOT_PENDING',
      DETAIL = json_build_object('reason', 'unknown', 'run_id', p_run_id)::text;
  END IF;
  -- Guard 3.
  IF v_status IN ('active', 'paused') THEN
    RETURN QUERY SELECT true, d.id, d.kind, d.sponsor_id
      FROM mission_control.launch_decision d WHERE d.run_id = p_run_id;
    RETURN;
  END IF;
  IF v_status = 'ended' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'RUN_NOT_PENDING',
      DETAIL = json_build_object('reason', 'ended', 'run_id', p_run_id, 'run_result', v_result)::text;
  END IF;
  -- Only the atomic covered reservation can authorize a child without a new person decision.
  SELECT d.* INTO v_parent FROM mission_control.stage_call s JOIN mission_control.launch_decision d
    ON d.id=s.parent_decision_id AND d.run_id=s.run_id
    WHERE s.callee_run_id=p_run_id AND s.run_id=p_subject_id AND NOT s.cancel_requested;
  IF FOUND THEN
    IF EXISTS(SELECT FROM effective_run_configuration c WHERE c.run_id=p_run_id
      AND jsonb_path_exists(c.graph::jsonb,'$.exports[*].publish[*]')) THEN
      RAISE EXCEPTION USING ERRCODE='MC400', MESSAGE='APPROVAL_REQUIRED',
        DETAIL=json_build_object('reason','no_approval','configuration_hash',v_hash)::text;
    END IF;
    INSERT INTO mission_control.launch_decision(id,tenant_id,run_id,kind,configuration_hash,
      approval_id,parent_run_id,sponsor_id,request_id) VALUES(p_decision_id,mission_control.current_tenant(),
      p_run_id,'covered',v_hash,v_parent.approval_id,v_parent.run_id,v_parent.sponsor_id,p_request_id);
    INSERT INTO mission_control.principal(id,tenant_id,kind,issuer,issuer_subject,written_by,created_at)
      VALUES(p_run_id,mission_control.current_tenant(),'run','mission-control/run',p_run_id::text,'start_run',now());
    PERFORM mission_control.write_audit_row(p_audit_id,p_operation,p_request_id,p_subject_id,p_actor_chain,
      p_authority,p_decision_id,NULL,NULL,'started',jsonb_build_object('run_id',p_run_id),NULL);
    PERFORM mission_control.append_event(p_run_id,'','launch.decided','',0,jsonb_build_object(
      'approval',v_parent.approval_id,'launch_decision',p_decision_id,'parent_decision',v_parent.id));
    RETURN QUERY SELECT false,p_decision_id,'covered'::text,v_parent.sponsor_id;
    RETURN;
  END IF;
  -- Guard 4 is the offer's, from build step 13.
  -- An explicit answer takes precedence. Never apply a policy to a refused or revoked run.
  -- reading: "the run's sealed hash" is the run's configuration_hash, the effective run configuration's whole hash
  SELECT * INTO v_a FROM mission_control.approval a WHERE a.run_id = p_run_id AND a.kind = 'one_start';
  IF FOUND THEN
    v_effective := mission_control.approval_effective_state(v_a.kind, v_a.state, v_a.lapses_at, now());
  END IF;
  IF v_effective='pending' AND p_operation='launch_start'
     AND operation_granted_in(p_authority->'operations',p_operation) THEN
    v_policy:=mission_control.launch_delegation(p_run_id,p_subject_id,p_actor_chain,p_authority);
    IF v_policy.rule_id IS NOT NULL THEN
      -- Close the unanswered offer without inventing a human answer.
      UPDATE mission_control.approval SET state='lapsed' WHERE id=v_a.id AND state='pending';
      IF NOT FOUND THEN RAISE EXCEPTION 'launch offer changed' USING ERRCODE='40001'; END IF;
      INSERT INTO mission_control.launch_decision(id,tenant_id,run_id,kind,configuration_hash,
        rule_id,policy_version,sponsor_id,request_id)
        VALUES(p_decision_id,current_tenant(),p_run_id,'policy',v_hash,
          v_policy.rule_id,v_policy.version,p_subject_id,p_request_id);
      INSERT INTO mission_control.principal(id,tenant_id,kind,issuer,issuer_subject,written_by,created_at)
        VALUES(p_run_id,current_tenant(),'run','mission-control/run',p_run_id::text,'start_run',now());
      PERFORM mission_control.write_audit_row(p_audit_id,p_operation,p_request_id,p_subject_id,p_actor_chain,
        p_authority,p_decision_id,v_policy.rule_id,v_policy.version,'started',
        jsonb_build_object('run_id',p_run_id,'configuration_hash',v_hash,'act',v_policy.conditions->>'act'),NULL);
      PERFORM mission_control.append_event(p_run_id,'','launch.decided','',0,
        jsonb_build_object('launch_decision',p_decision_id,'rule_id',v_policy.rule_id,'policy_version',v_policy.version));
      RETURN QUERY SELECT false,p_decision_id,'policy'::text,p_subject_id;
      RETURN;
    END IF;
  END IF;
  IF v_effective IS DISTINCT FROM 'approved' OR v_a.configuration_hash IS DISTINCT FROM v_hash THEN
    -- A5 step 3 f: start_refusal, from the run's one-start approval.
    IF v_a.id IS NULL THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REQUIRED',
        DETAIL = json_build_object('reason', 'no_approval', 'configuration_hash', v_hash)::text;
    ELSIF v_effective = 'lapsed' AND v_a.state = 'pending' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unanswered', 'approval_id', v_a.id, 'opened_at', v_a.opened_at)::text;
    ELSIF v_effective = 'lapsed' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unused', 'approval_id', v_a.id, 'answered_at', v_a.answered_at)::text;
    ELSIF v_effective = 'revoked' AND v_a.answer = 'no' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REVOKED',
        DETAIL = json_build_object('reason', 'declined', 'approval_id', v_a.id, 'answered_by', v_a.answered_by,
          'answered_at', v_a.answered_at)::text;
    ELSIF v_effective = 'revoked' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REVOKED',
        DETAIL = json_build_object('reason', 'revoked', 'approval_id', v_a.id, 'revoked_by', v_a.revoked_by,
          'revoked_at', v_a.revoked_at)::text;
    ELSIF v_effective = 'used' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_USED',
        DETAIL = json_build_object('approval_id', v_a.id, 'run_id', v_a.run_id, 'used_at', v_a.used_at)::text;
    ELSIF v_effective = 'approved' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'CONFIGURATION_MISMATCH',
        DETAIL = json_build_object('reason', 'configuration', 'approved_hash', v_a.configuration_hash,
          'named_hash', v_hash)::text;
    ELSE
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REQUIRED',
        DETAIL = json_build_object('reason', 'pending', 'approval_id', v_a.id,
          'configuration_hash', v_hash)::text;
    END IF;
  END IF;

  -- Writes, in the caller's transaction (A5 steps g to k).
  INSERT INTO mission_control.launch_decision (id, tenant_id, run_id, kind, configuration_hash, approval_id,
    sponsor_id, request_id, decided_at)
  VALUES (p_decision_id, mission_control.current_tenant(), p_run_id, 'person', v_hash, v_a.id,
    v_a.answered_by, p_request_id, now());
  UPDATE mission_control.approval SET state = 'used', used_at = now()
  WHERE id = v_a.id AND state = 'approved';
  GET DIAGNOSTICS v_changed = ROW_COUNT;
  IF v_changed = 0 THEN
    SELECT * INTO v_a FROM mission_control.approval a WHERE a.id = v_a.id;
    IF v_a.state = 'revoked' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REVOKED',
        DETAIL = json_build_object('reason', CASE WHEN v_a.answer = 'no' THEN 'declined' ELSE 'revoked' END,
          'approval_id', v_a.id, 'answered_by', v_a.answered_by, 'answered_at', v_a.answered_at,
          'revoked_by', v_a.revoked_by, 'revoked_at', v_a.revoked_at)::text;
    ELSIF v_a.state = 'used' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_USED',
        DETAIL = json_build_object('approval_id', v_a.id, 'run_id', v_a.run_id, 'used_at', v_a.used_at)::text;
    ELSE
      -- reading: any other state found again is read as lapsed, `unused`
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unused', 'approval_id', v_a.id, 'answered_at', v_a.answered_at)::text;
    END IF;
  END IF;
  INSERT INTO mission_control.principal (id, tenant_id, kind, issuer, issuer_subject, written_by, created_at)
  VALUES (p_run_id, mission_control.current_tenant(), 'run', 'mission-control/run', p_run_id::text, 'start_run', now());
  PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
    p_authority, p_decision_id, NULL, NULL, 'started', jsonb_build_object('run_id', p_run_id), NULL);
  -- calls: 07-record
  PERFORM mission_control.append_event(p_run_id, '', 'launch.decided', '', 0,
    jsonb_build_object('approval', v_a.id, 'launch_decision', p_decision_id));
  RETURN QUERY SELECT false, p_decision_id, 'person'::text, v_a.answered_by;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.decide_launch FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.decide_results(p_run_id uuid, p_scope text, p_decisions jsonb) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_d jsonb;
  v_o jsonb;
  v_count integer := 0;
  v_address text;
  v_attempt integer;
  v_old_status text;
  v_new_status text;
  v_a mission_control.unit_attempt%ROWTYPE;
  v_ids jsonb;
  v_fact record;
  v_stored text;
  v_request uuid;
BEGIN
  FOR v_d IN SELECT e FROM jsonb_array_elements(COALESCE(p_decisions, '[]'::jsonb)) WITH ORDINALITY AS t(e, n)
             ORDER BY n LOOP
    v_address := v_d->>'address';
    IF v_d->>'kind' = 'decide' THEN
      v_attempt := COALESCE((v_d->>'attempt')::integer, 0);
      v_new_status := v_d->>'status';
      SELECT status INTO v_old_status FROM mission_control.unit
       WHERE run_id = p_run_id AND address = v_address AND scope = p_scope
       FOR UPDATE;
      IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
          DETAIL = json_build_object('run_id', p_run_id, 'scope', p_scope, 'address', v_address)::text;
      END IF;
      UPDATE mission_control.unit
         SET status = v_new_status,
             held = COALESCE((v_d->>'held')::boolean, false),
             wait_reason = v_d->>'wait_reason',
             wait_detail = v_d->>'wait_detail',
             reason = v_d->>'reason',
             reason_detail = v_d->>'reason_detail',
             release_result = COALESCE(v_d->>'release_result', release_result),
             ready_at = CASE WHEN ready_at IS NULL AND v_d->>'cause' = 'release' THEN now() ELSE ready_at END,
             updated_at = now()
       WHERE run_id = p_run_id AND address = v_address;

      IF v_d->>'cause' = 'settlement' THEN
        SELECT * INTO v_a FROM mission_control.unit_attempt
         WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt
         FOR UPDATE;
        IF NOT FOUND THEN
          RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
            DETAIL = json_build_object('run_id', p_run_id, 'address', v_address, 'attempt', v_attempt)::text;
        END IF;
        IF v_a.settled_at IS NULL OR v_a.decided_at IS NOT NULL
           OR v_a.result_hash IS DISTINCT FROM v_d->>'settlement_hash' THEN
          RAISE EXCEPTION USING ERRCODE = 'MC511', MESSAGE = 'DECISION_CONFLICT',
            DETAIL = json_build_object('run_id', p_run_id, 'address', v_address, 'attempt', v_attempt,
                                       'settlement_hash', v_d->>'settlement_hash',
                                       'stored_hash', v_a.result_hash)::text;
        END IF;
        UPDATE mission_control.unit_attempt SET decided_at = now()
         WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt;
        IF v_new_status = 'accepted' THEN
          PERFORM mission_control.accept_outputs(p_run_id, v_address, v_attempt, v_d->'accepted');
          FOR v_fact IN SELECT key, value FROM jsonb_each(COALESCE(v_d->'facts', '{}'::jsonb)) LOOP
            INSERT INTO mission_control.fact (tenant_id, run_id, address, name, value, attempt, decided_at)
            VALUES (mission_control.current_tenant(), p_run_id, v_address,
                    substr(v_fact.key, position('.' in v_fact.key) + 1), v_fact.value, v_attempt, now());
          END LOOP;
        END IF;
      ELSIF v_d->>'cause' = 'condition' THEN
        UPDATE mission_control.unit_attempt
           SET conditions_decided = (v_d->>'condition_index')::integer + 1
         WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt;
        IF NOT FOUND THEN
          RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
            DETAIL = json_build_object('run_id', p_run_id, 'address', v_address, 'attempt', v_attempt)::text;
        END IF;
      END IF;

      IF COALESCE((v_d->>'settles')::boolean, false) THEN
        UPDATE mission_control.unit_attempt
           SET settlement = 'stopped', settled_by = 'tick', saved_result = '{"outputs": []}'::jsonb,
               result_hash = 'sha256:b08492e54429a493c95c96d3ac1f259e3d81e51724193cb998c89a607b3f61ac',
               settled_at = now(), decided_at = now()
         WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt AND settled_at IS NULL;
      END IF;
      IF v_d->>'cause' = 'cancel' THEN
        UPDATE mission_control.unit_attempt SET decided_at = now()
         WHERE run_id = p_run_id AND address = v_address AND attempt = v_attempt
           AND settled_at IS NOT NULL AND decided_at IS NULL;
      END IF;

      IF v_new_status = 'running' AND v_old_status IN ('paused', 'waiting')
         AND v_d->>'cause' = 'condition' THEN
        PERFORM mission_control.append_event(p_run_id, p_scope, 'stage.resumed', v_address, v_attempt,
                                             '{}'::jsonb);
      ELSIF v_new_status IS DISTINCT FROM v_old_status
         AND v_new_status IN ('ready', 'accepted', 'rejected', 'failed', 'waiting', 'paused', 'cancelled') THEN
        v_ids := '{}'::jsonb;
        IF v_d->'witness' IS NOT NULL AND v_d->'witness' <> 'null'::jsonb THEN
          v_ids := v_ids || jsonb_build_object('activation', v_d->'witness');
        END IF;
        IF v_new_status = 'cancelled' AND v_d->>'reason' IS NOT NULL THEN
          v_ids := v_ids || jsonb_build_object('reason', v_d->>'reason');
        END IF;
        IF v_d->>'cause' = 'settlement' THEN
          v_ids := v_ids || jsonb_build_object('result_hash', v_d->>'settlement_hash');
          IF v_d->>'wait_reason' = 'person' AND v_d->>'wait_detail' IN ('fault','rejected') THEN
            INSERT INTO mission_control.stage_request
              (tenant_id,request_ref,run_id,address,attempt,reviewer,version,request_kind,question,choices)
            SELECT r.tenant_id,gen_random_uuid(),r.id,v_address,v_attempt,r.sponsor_id,1,'terminal_hold',
                   'Record a final failure for this held attempt?', '["final_fail"]'::jsonb
              FROM mission_control.run r JOIN mission_control.principal p ON p.id=r.sponsor_id AND p.tenant_id=r.tenant_id AND p.kind='person'
             WHERE r.id=p_run_id
            RETURNING request_ref INTO v_request;
            IF v_request IS NOT NULL THEN
              v_ids := v_ids || jsonb_build_object('request_ref',v_request);
              PERFORM mission_control.append_event(p_run_id,p_scope,'request.opened',v_address,v_attempt,
                jsonb_build_object('request_ref',v_request,'version',1,'kind','terminal_hold'));
            END IF;
          END IF;
        END IF;
        PERFORM mission_control.append_event(p_run_id, p_scope, 'stage.' || v_new_status, v_address, v_attempt,
                                             v_ids);
      END IF;
      v_count := v_count + 1;

    ELSIF v_d->>'kind' = 'skip' THEN
      UPDATE mission_control.unit
         SET status = 'skipped', release_result = 'skip', reason = v_d->>'reason',
             wait_reason = NULL, wait_detail = NULL, updated_at = now()
       WHERE run_id = p_run_id AND address = v_address AND scope = p_scope;
      IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
          DETAIL = json_build_object('run_id', p_run_id, 'scope', p_scope, 'address', v_address)::text;
      END IF;
      PERFORM mission_control.append_event(p_run_id, p_scope, 'stage.skipped', v_address, 0,
                                           jsonb_build_object('reason', v_d->>'reason'));
      v_count := v_count + 1;

    ELSIF v_d->>'kind' = 'route' THEN
      v_address := v_d->>'upstream';
      FOR v_o IN SELECT e FROM jsonb_array_elements(COALESCE(v_d->'outcomes', '[]'::jsonb)) AS e LOOP
        INSERT INTO mission_control.edge_outcome (tenant_id, run_id, upstream, consumer, form, outcome, decided_at)
        VALUES (mission_control.current_tenant(), p_run_id, v_address, v_o->>'consumer', v_o->>'form',
                v_o->>'outcome', now())
        ON CONFLICT (run_id, upstream, consumer, form) DO NOTHING;
        IF NOT FOUND THEN
          SELECT outcome INTO v_stored FROM mission_control.edge_outcome
           WHERE run_id = p_run_id AND upstream = v_address AND consumer = v_o->>'consumer'
             AND form = v_o->>'form';
          IF v_stored IS DISTINCT FROM v_o->>'outcome' THEN
            RAISE EXCEPTION USING ERRCODE = 'MC511', MESSAGE = 'DECISION_CONFLICT',
              DETAIL = json_build_object('run_id', p_run_id, 'upstream', v_address,
                                         'consumer', v_o->>'consumer', 'form', v_o->>'form',
                                         'stored_outcome', v_stored, 'outcome', v_o->>'outcome')::text;
          END IF;
        END IF;
      END LOOP;
      v_count := v_count + 1;
    END IF;
  END LOOP;
  RETURN v_count;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.decide_results FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.freeze_export_selections(p_run uuid,p_complete jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE r_ run%ROWTYPE; graph_ jsonb; exp_ jsonb; dest_ jsonb; frozen_ jsonb;
 rev_ output_revision%ROWTYPE; claims_ uuid; origin_ uuid; prior_ text; seq_ bigint;
 source_ uuid; review_ text; round_ integer; cutoff_ bigint;
BEGIN
 SELECT * INTO r_ FROM run WHERE id=p_run AND tenant_id=current_tenant() AND status='ended' AND accepted;
 IF NOT FOUND OR NOT selected_effect_line(p_run) THEN RETURN; END IF;
 SELECT graph::jsonb INTO graph_ FROM effective_run_configuration WHERE run_id=p_run;
 IF NOT jsonb_path_exists(graph_,'$.exports[*].publish[*]') THEN RETURN; END IF;
 -- This installation's delivery scope requires a person start of this exact configuration.
 IF NOT EXISTS (SELECT FROM launch_decision d JOIN approval a ON a.id=d.approval_id
   WHERE d.run_id=p_run AND d.kind='person' AND a.state='used' AND a.configuration_hash=r_.configuration_hash)
 THEN RETURN; END IF;
 PERFORM 1 FROM workflow WHERE id=r_.workflow_id FOR UPDATE;
 SELECT g.source_run,g.plan#>>'{source,address}',(g.plan#>>'{source,generation}')::integer,(g.plan#>>'{source,position}')::bigint
   INTO source_,review_,round_,cutoff_ FROM fork_line l JOIN fork_group g ON g.id=l.group_id
   WHERE l.tenant_id=r_.tenant_id AND l.run_id=p_run AND g.plan#>>'{source,point,kind}'='reviewed snapshot';
 FOR exp_ IN SELECT value FROM jsonb_array_elements(graph_->'exports') LOOP
   frozen_:=p_complete->'reviewed_exports'->(exp_->>'name');
   IF frozen_ IS NULL OR jsonb_array_length(coalesce(frozen_->'guards','[]'))=0 THEN CONTINUE; END IF;
   SELECT o.* INTO STRICT rev_ FROM output_revision o WHERE o.tenant_id=r_.tenant_id
     AND (o.run_id=p_run OR (source_ IS NOT NULL AND EXISTS(SELECT FROM accepted_head_history h WHERE h.run_id=p_run
       AND h.revision_id=o.revision_id AND h.address=o.address AND h.output=o.output)))
     AND o.revision_id=(frozen_->>'revision_id')::uuid AND o.hash=frozen_->>'hash'
     AND o.address=exp_->>'source' AND o.output=exp_->>'output';
   -- A loop's projected output has a distinct revision. Follow its sealed winning binding. A person's
   -- reviewed edit of that output is its own origin: the person, not the winning iteration, wrote it.
   SELECT CASE WHEN e.facts ? 'edited_parent' THEN rev_.revision_id
     ELSE coalesce((a.plan#>>ARRAY['loop_selection',rev_.output,'revision_id'])::uuid,rev_.revision_id) END
     INTO STRICT origin_ FROM unit_attempt a JOIN entry e ON e.id=rev_.revision_id
     WHERE a.run_id=rev_.run_id AND a.address=rev_.address AND a.attempt=rev_.attempt;
   IF NOT EXISTS(SELECT FROM output_revision v WHERE v.tenant_id=r_.tenant_id AND v.run_id=rev_.run_id
     AND v.revision_id=origin_ AND v.hash=rev_.hash) THEN RAISE EXCEPTION 'Export origin mismatch'; END IF;
   FOR dest_ IN SELECT value FROM jsonb_array_elements(exp_->'publish') LOOP
     claims_:=NULL;
     IF dest_->>'claims' IS NOT NULL THEN
       SELECT h.revision_id INTO claims_ FROM accepted_head_history h JOIN run_journal j
        ON j.run_id=h.run_id AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
        WHERE h.run_id=p_run AND h.address=split_part(dest_->>'claims','.',1)
        AND h.output=split_part(dest_->>'claims','.',2) ORDER BY j.position DESC LIMIT 1;
       IF claims_ IS NULL AND source_ IS NOT NULL THEN
         SELECT h.revision_id INTO claims_ FROM accepted_head_history h JOIN output_revision o
           ON o.revision_id=h.revision_id AND o.run_id<>h.run_id
           WHERE h.run_id=p_run AND h.address=split_part(dest_->>'claims','.',1)
           AND h.output=split_part(dest_->>'claims','.',2) ORDER BY h.decision_tx DESC LIMIT 1;
       END IF;
       IF claims_ IS NULL THEN CONTINUE; END IF;
     END IF;
     -- Verify each signed act and both subjects against the resolution retained by the person desk.
     IF EXISTS (SELECT FROM jsonb_array_elements(frozen_->'guards') g
       WHERE NOT EXISTS (SELECT FROM checkpoint_resolution cr JOIN unit u
         ON u.run_id=p_run AND u.address=cr.address AND u.status='accepted'
         WHERE (cr.run_id=p_run OR (cr.run_id=source_ AND cr.address=review_ AND cr.round=round_
             AND (cr.receipt->>'position')::bigint=cutoff_ AND EXISTS(SELECT FROM review_point rp
               WHERE rp.tenant_id=r_.tenant_id AND rp.run_id=source_ AND rp.address=cr.address AND rp.round=cr.round
               AND rp.position=cutoff_ AND rp.act::text=cr.receipt->>'act' AND rp.packet_hash=cr.receipt->>'packet_hash'
               AND rp.revisions=u.expansion#>'{signed_review,revisions}')))
           AND cr.address=g->>'checkpoint' AND cr.round=(g->>'round')::int
           AND cr.receipt->>'act'=g->>'act' AND cr.receipt->>'packet_hash'=g->>'packet_hash'
           AND u.expansion#>>'{signed_review,act}'=g->>'act'
           AND (u.expansion#>'{signed_review,revisions}') ? rev_.revision_id::text
           AND (claims_ IS NULL OR (u.expansion#>'{signed_review,revisions}') ? claims_::text)))
       THEN CONTINUE; END IF;
     -- The approval names one predecessor even when another run finishes before this one.
     SELECT i#>>'{selected,hash}' INTO prior_ FROM effective_run_configuration cfg
       CROSS JOIN LATERAL jsonb_array_elements(cfg.inputs) i
       WHERE cfg.run_id=p_run AND i->>'name'='@previous-export:'||(exp_->>'name');
     IF NOT FOUND THEN
       -- Configurations sealed on 1.6.51 retain their original comparison rule.
       SELECT hash INTO prior_ FROM export_selection WHERE tenant_id=r_.tenant_id AND workflow_id=r_.workflow_id
         AND export_name=exp_->>'name' AND target=dest_->>'target' AND pin=dest_->>'pin' ORDER BY seq DESC LIMIT 1;
     END IF;
     INSERT INTO export_selection(tenant_id,run_id,workflow_id,export_name,target,pin,effect,effect_hash,
       revision_id,origin_revision_id,claims_id,terminal_position,sponsor_id,guards,hash,changed)
       VALUES(r_.tenant_id,p_run,r_.workflow_id,exp_->>'name',dest_->>'target',dest_->>'pin',dest_->>'effect',
       dest_->>'effect_hash',rev_.revision_id,origin_,claims_,r_.position,r_.sponsor_id,frozen_->'guards',
       rev_.hash,rev_.hash IS DISTINCT FROM prior_)
       ON CONFLICT(tenant_id,run_id,export_name,target) DO NOTHING RETURNING seq INTO seq_;
     IF seq_ IS NOT NULL AND (rev_.hash IS DISTINCT FROM prior_ OR NOT (dest_->>'changed_only')::boolean) THEN
       INSERT INTO export_delivery(tenant_id,selection) VALUES(r_.tenant_id,seq_);
     END IF;
   END LOOP;
 END LOOP;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.freeze_export_selections FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.increase_run_money(p_run_id uuid,p_actor uuid,p_operation text,p_payload jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE current_account mission_control.run_money_account%ROWTYPE; available numeric; committed numeric; next_value numeric; selected jsonb:=p_payload->'waiters'; payer_id uuid; total_spent numeric;
BEGIN
  IF p_payload->>'account' IS DISTINCT FROM p_run_id::text OR p_payload->>'metric'<>'USD' OR jsonb_typeof(selected)<>'array'
    OR p_payload->>'new_ceiling' !~ '^(0|[1-9][0-9]{0,10})(\.[0-9]{1,6})?$' THEN RETURN 'unavailable'; END IF;
  IF NOT mission_control.budget_authorized(p_run_id,p_actor,p_operation) THEN RETURN 'unavailable'; END IF;
  SELECT payer INTO payer_id FROM mission_control.run_money_account WHERE run_id=p_run_id;
  SELECT maximum_usd INTO available FROM mission_control.sponsor_money_account WHERE tenant_id=mission_control.current_tenant() AND payer=payer_id FOR UPDATE;
  IF NOT FOUND THEN RETURN 'unavailable'; END IF;
  SELECT * INTO current_account FROM mission_control.run_money_account WHERE run_id=p_run_id AND payer=payer_id FOR UPDATE;
  IF NOT FOUND THEN RETURN 'unavailable'; END IF;
  next_value:=(p_payload->>'new_ceiling')::numeric;
  IF current_account.version<>(p_payload->>'expected_version')::bigint OR next_value<=current_account.maximum_usd THEN RETURN 'stale'; END IF;
  SELECT coalesce(sum(CASE WHEN r.status='ended' THEN (SELECT coalesce(sum(m.amount_usd),0) FROM mission_control.money_posting m WHERE m.run_id=a.run_id)
      ELSE a.maximum_usd END),0) INTO committed FROM mission_control.run_money_account a JOIN mission_control.run r ON r.id=a.run_id
      WHERE a.payer=payer_id AND a.run_id<>p_run_id;
  IF next_value+committed>available THEN RETURN 'stale'; END IF;
  SELECT coalesce(sum(amount_usd),0) INTO total_spent FROM mission_control.money_posting WHERE run_id=p_run_id;
  IF next_value<=total_spent THEN RETURN 'stale'; END IF;
  PERFORM 1 FROM mission_control.budget_waiter WHERE run_id=p_run_id AND state='parked' ORDER BY task FOR UPDATE;
  UPDATE mission_control.budget_waiter w SET state=CASE WHEN w.expires_at<=statement_timestamp() THEN 'expired' ELSE 'replaced' END
    WHERE run_id=p_run_id AND state='parked' AND (w.expires_at<=statement_timestamp() OR NOT EXISTS(
      SELECT 1 FROM mission_control.unit u JOIN mission_control.unit_attempt a USING(run_id,address,attempt)
      WHERE u.run_id=w.run_id AND u.address=w.address AND u.attempt=w.attempt AND a.settled_at IS NULL));
  IF jsonb_array_length(selected)>64 OR EXISTS(SELECT 1 FROM jsonb_array_elements(selected) q GROUP BY q->>'task' HAVING count(*)>1)
    OR EXISTS(SELECT 1 FROM jsonb_array_elements(selected) q WHERE NOT EXISTS(
        SELECT 1 FROM mission_control.budget_waiter w WHERE w.run_id=p_run_id AND q=jsonb_build_object(
          'task',w.task,'origin',w.origin,'generation',w.generation,'display_hash',w.display_hash))) THEN RETURN 'stale'; END IF;
  IF (selected='[]' AND EXISTS(SELECT 1 FROM mission_control.budget_waiter WHERE run_id=p_run_id AND state='parked'))
    OR (selected<>'[]' AND NOT EXISTS(SELECT 1 FROM mission_control.budget_waiter w JOIN jsonb_array_elements(selected) q
      ON q->>'task'=w.task::text WHERE w.run_id=p_run_id AND w.state='parked')) THEN RETURN 'stale'; END IF;
  UPDATE mission_control.run_money_account SET version=version+1,maximum_usd=next_value WHERE run_id=p_run_id;
  RETURN 'applied';
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.increase_run_money FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.launch_delegation(p_run uuid,p_person uuid,p_actor_chain jsonb,p_authority jsonb)
RETURNS mission_control.launch_policy_rule LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  agent_ uuid := (p_actor_chain->-1->>'principal')::uuid;
  rule_ text := 'delegate-' || left(encode(sha256(convert_to(p_person::text || ':' || agent_::text,'UTF8')),'hex'),48);
  grant_ launch_policy_rule%ROWTYPE;
  at_ timestamptz;
BEGIN
  IF jsonb_array_length(p_actor_chain)<>1 OR p_actor_chain->0->>'kind' IS DISTINCT FROM 'agent'
     OR p_authority->>'grant' IS DISTINCT FROM 'scoped'
     OR NOT coalesce(operation_granted_in(p_authority->'operations','launch_start'),false)
    THEN RETURN NULL; END IF;
  SELECT * INTO grant_ FROM launch_policy_rule WHERE tenant_id=current_tenant() AND rule_id=rule_
    AND written_by=p_person AND NOT retired AND effect='permit' AND action='launch'
    AND principals=jsonb_build_array(agent_) AND resource->>'workflow'='new_seals_by_agent'
    AND conditions#>>'{fields,action}'='allow_new_uncapped_paid_runs_for_24_hours'
    FOR UPDATE;
  IF NOT FOUND THEN RETURN NULL; END IF;
  at_:=clock_timestamp();
  IF grant_.written_at>at_ OR at_>=grant_.written_at+interval '24 hours' OR NOT EXISTS (
    SELECT FROM effective_run_configuration c JOIN run r ON r.id=c.run_id AND r.tenant_id=c.tenant_id
    JOIN workflow w ON w.id=c.workflow_id AND w.tenant_id=c.tenant_id
    JOIN approval a ON a.run_id=r.id AND a.tenant_id=r.tenant_id AND a.kind='one_start'
    JOIN audit_row ar ON ar.request_id=a.request_id AND ar.tenant_id=a.tenant_id AND ar.operation='launch_submit'
    JOIN principal p ON p.id=p_person AND p.tenant_id=c.tenant_id AND p.kind='person'
    JOIN principal g ON g.id=agent_ AND g.tenant_id=c.tenant_id AND g.kind='agent'
    WHERE c.tenant_id=current_tenant() AND c.run_id=p_run AND c.sealed_by=p_person AND w.owner_id=p_person
      AND c.sealed_at>=grant_.written_at AND c.sealed_at<=at_ AND r.parent_run_id IS NULL
      AND r.status='pending' AND c.hash=r.configuration_hash AND a.configuration_hash=c.hash
      AND a.state='pending' AND a.answer IS NULL AND a.lapses_at>at_ AND a.opened_by=p_person
      AND ar.inputs->>'workflow_id'=c.workflow_id::text AND ar.inputs->>'lock_hash'=c.lock_hash
      AND ar.subject_id=p_person AND ar.outcome='sealed' AND ar.actor_chain=p_actor_chain
      AND ar.authority->>'grant'='scoped' AND operation_granted_in(ar.authority->'operations','launch_start')
      AND operation_granted_in(ar.authority->'operations','launch_submit')
      AND p.operations @> ARRAY['access_launch_delegation','launch_approve','launch_submit','launch_start']
      AND g.operations @> ARRAY['launch_submit','launch_start'] AND p.revoked_at IS NULL AND g.revoked_at IS NULL
      AND (p.expires_at IS NULL OR p.expires_at>at_) AND (g.expires_at IS NULL OR g.expires_at>at_)
      AND (c.graph::jsonb#>>'{ceilings,run_usd_micros}') IS NULL
      AND NOT jsonb_path_exists(c.graph::jsonb,'$.exports[*].publish[*]')
  ) THEN RETURN NULL; END IF;
  RETURN grant_;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.launch_delegation FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.link_fork_heads(p_run uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE g_ fork_group%ROWTYPE; item_ record; head_ output_revision%ROWTYPE; point_ jsonb;
BEGIN
 SELECT g.* INTO g_ FROM fork_line l JOIN fork_group g ON g.id=l.group_id WHERE l.run_id=p_run AND l.tenant_id=current_tenant();
 IF NOT FOUND THEN RETURN; END IF;
 point_:=g_.plan#>'{source,point}';
 IF point_->>'kind'='reviewed snapshot' THEN
   UPDATE unit u SET status=s.value->>'status',attempt=coalesce((s.value->>'attempt')::integer,0),
       reason=s.value->>'reason',release_result=s.value->>'release_result',held=false,wait_reason=NULL,
       wait_detail=NULL,updated_at=now()
     FROM jsonb_each(coalesce(point_->'settled','{}')) s
     WHERE u.run_id=p_run AND u.address=s.key AND u.status='blocked' AND u.attempt=0
       AND NOT EXISTS(SELECT FROM jsonb_array_elements(g_.plan->'frontier') f WHERE f->>'address'=u.address);
   UPDATE unit SET status='accepted',wait_reason=NULL,wait_detail=NULL,release_result='release',updated_at=now(),
       expansion=coalesce(expansion,'{}')||jsonb_build_object('signed_review',jsonb_build_object(
         'round',(point_->>'round')::integer,'act',point_->>'act','packet_hash',point_->>'packet_hash',
         'revisions',point_->'revisions'),'review_point',jsonb_build_object('run_id',g_.source_run,
         'address',g_.plan#>>'{source,address}','round',(point_->>'round')::integer,'position',(point_->>'cutoff')::bigint))
     WHERE run_id=p_run AND address=g_.plan#>>'{source,address}' AND status='blocked';
 ELSE
   UPDATE unit u SET expansion=coalesce(u.expansion,'{}')||jsonb_build_object('fork_variant',v||jsonb_build_object('anchor',l.point_copy->'frontier'->>'','frontier',l.point_copy->'frontier'))
      FROM fork_line l CROSS JOIN LATERAL jsonb_array_elements(g_.plan->'variants') v
      WHERE l.run_id=p_run AND l.name=v->>'name' AND u.run_id=p_run AND u.address=g_.plan#>>'{source,address}'
        AND u.attempt=0 AND u.status='blocked';
 END IF;
 FOR item_ IN SELECT r FROM jsonb_array_elements(g_.plan->'reuse') r JOIN unit u ON u.run_id=p_run AND u.address=r->>'address'
     WHERE u.status IN ('blocked','accepted') AND NOT EXISTS(SELECT FROM jsonb_array_elements(g_.plan->'frontier') f WHERE f->>'address'=u.address)
       AND NOT EXISTS(SELECT FROM accepted_head h WHERE h.run_id=p_run AND h.address=u.address AND h.output=r->>'output') LOOP
   SELECT * INTO STRICT head_ FROM output_revision WHERE revision_id=(item_.r->>'revision_id')::uuid AND run_id=g_.source_run;
   INSERT INTO accepted_head(tenant_id,run_id,address,output,hash,size,media_type,attempt,accepted_at)
     VALUES(g_.tenant_id,p_run,head_.address,head_.output,head_.hash,head_.size,head_.media_type,head_.attempt,now());
   INSERT INTO fact(tenant_id,run_id,address,name,value,attempt,decided_at)
     SELECT g_.tenant_id,p_run,head_.address,key,value,head_.attempt,now() FROM jsonb_each(coalesce(item_.r->'facts','{}'))
     ON CONFLICT DO NOTHING;
   INSERT INTO accepted_head_history VALUES(g_.tenant_id,p_run,head_.address,head_.output,head_.revision_id,txid_current());
   UPDATE unit SET status='accepted',attempt=head_.attempt,release_result='release',wait_reason=NULL,wait_detail=NULL,updated_at=now()
     WHERE run_id=p_run AND address=head_.address;
 END LOOP;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.link_fork_heads FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.lock_moved(p_tenant_id uuid, p_owner_id uuid, p_entries jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF jsonb_typeof(p_entries) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'entries', DETAIL = '{"reason":"entries"}';
  END IF;
  RETURN (SELECT coalesce(jsonb_agg(e.key ORDER BY e.key COLLATE "C"), '[]'::jsonb)
    FROM jsonb_each(p_entries) e
    LEFT JOIN mission_control.catalog_item i ON i.tenant_id = p_tenant_id AND i.ref = e.value->>'exact'
    WHERE mission_control.resolve_catalog_ref(p_tenant_id, e.value->>'written') IS DISTINCT FROM e.value->>'exact'
       OR i.ref IS NULL OR i.hash IS DISTINCT FROM e.value->>'hash' OR i.state <> 'active'
       OR NOT i.admitted OR NOT i.runnable OR NOT mission_control.catalog_item_granted(p_tenant_id, p_owner_id, i.kind, i.item));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.lock_moved FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.mark_alive(p_run_id uuid, p_address text, p_attempt integer,
                                           p_first_model_call boolean) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  UPDATE mission_control.unit_attempt
     SET alive_at = now(),
         first_model_call_at = CASE WHEN p_first_model_call AND first_model_call_at IS NULL THEN now()
                                    ELSE first_model_call_at END
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt AND settled_at IS NULL;
  IF FOUND THEN
    RETURN true;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM mission_control.unit_attempt
                  WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt)::text;
  END IF;
  RETURN false;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.mark_alive FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.native_child_drive(p_run_id uuid,p_address text,p_attempt integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT EXISTS(SELECT 1 FROM mission_control.subagent_session s
     WHERE s.tenant_id=current_tenant() AND s.run_id=p_run_id AND s.attempt=p_attempt AND s.path='native'
       AND p_address=s.parent||'/attempt:'||s.attempt||'/session:'||s.session||'/sub:'||s.name)
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.native_child_drive FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.open_run_money(p_run_id uuid,p_payer uuid,p_micros bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE maximum numeric; committed numeric;
BEGIN
  IF p_micros IS NULL THEN RETURN; END IF;
  SELECT maximum_usd INTO maximum FROM mission_control.sponsor_money_account WHERE tenant_id=mission_control.current_tenant() AND payer=p_payer FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='sponsor_policy_missing'; END IF;
  SELECT coalesce(sum(CASE WHEN r.status='ended' THEN (
      SELECT coalesce(sum(m.amount_usd),0) FROM mission_control.money_posting m WHERE m.run_id=a.run_id) ELSE a.maximum_usd END),0)
     INTO committed FROM mission_control.run_money_account a JOIN mission_control.run r ON r.id=a.run_id WHERE a.payer=p_payer;
  IF committed+p_micros/1000000.0>maximum THEN RAISE EXCEPTION USING ERRCODE='MC599',MESSAGE='sponsor_allocation_refused'; END IF;
  INSERT INTO mission_control.run_money_account VALUES(mission_control.current_tenant(),p_run_id,p_payer,p_micros/1000000.0,1);
  INSERT INTO mission_control.run_money_price(tenant_id,run_id,payer,policy_version,price_ref,usd_per_token)
    SELECT tenant_id,p_run_id,payer,version,price_ref,usd_per_token FROM mission_control.sponsor_money_account
    WHERE tenant_id=mission_control.current_tenant() AND payer=p_payer;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.open_run_money FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.open_workflow(p_workflow_id uuid, p_owner uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_owner uuid;
BEGIN
  -- Guard 1.
  IF p_workflow_id IS NULL OR p_owner IS NULL
     OR NOT EXISTS (SELECT 1 FROM mission_control.principal WHERE id = p_owner) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'workflow_invalid',
      DETAIL = json_build_object('workflow_id', p_workflow_id, 'owner', p_owner)::text;
  END IF;
  INSERT INTO mission_control.workflow (id, tenant_id, owner_id, opened_at)
  VALUES (p_workflow_id, mission_control.current_tenant(), p_owner, now())
  ON CONFLICT (id) DO NOTHING;
  -- Guard 2: after the insert, the row has another owner (or is not the tenant's).
  SELECT owner_id INTO v_owner FROM mission_control.workflow WHERE id = p_workflow_id;
  IF v_owner IS DISTINCT FROM p_owner THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'workflow_owner_differs',
      DETAIL = json_build_object('workflow_id', p_workflow_id, 'owner', p_owner)::text;
  END IF;
  RETURN p_workflow_id;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.open_workflow FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.operation_granted_in(p_stored jsonb, p_operation text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT jsonb_typeof(p_stored) = 'array' AND (
    p_stored ? p_operation
    OR EXISTS (SELECT 1 FROM mission_control.operation_rename r
               WHERE r.tenant_id = mission_control.current_tenant()
                 AND r.new_name = p_operation AND p_stored ? r.old_name))
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.operation_granted_in FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.outstanding_work(p_run_id uuid, p_scope text, p_silence_s integer,
                                                 p_ending boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_status text;
  v_start jsonb := '[]'::jsonb;
  v_cancel jsonb := '[]'::jsonb;
  v_bound timestamptz := now() - make_interval(secs => p_silence_s);
BEGIN
  SELECT status INTO v_status FROM mission_control.run WHERE id = p_run_id;
  IF v_status IS DISTINCT FROM 'ended' AND NOT COALESCE(p_ending, false) THEN
    WITH listed AS (
      UPDATE mission_control.unit_attempt a
         SET start_listed_at = now(),
             start_requested_at = COALESCE(a.start_requested_at, now())
        FROM mission_control.unit u
       WHERE u.run_id = p_run_id AND u.scope = p_scope AND u.status IN ('running', 'paused', 'waiting')
         AND a.run_id = u.run_id AND a.address = u.address AND a.attempt = u.attempt
         AND a.settled_at IS NULL
         AND (a.start_listed_at IS NULL
              OR greatest(a.start_listed_at, a.session_started_at, a.alive_at) < v_bound)
      RETURNING a.address, a.attempt, u.kind, a.plan_hash, a.configuration_hash, a.repair_turns
    )
    SELECT COALESCE(jsonb_agg(jsonb_build_array(address, attempt, kind, plan_hash, configuration_hash,
                                                repair_turns) ORDER BY address COLLATE "C"), '[]'::jsonb)
      INTO v_start FROM listed;
  END IF;
  WITH listed AS (
    UPDATE mission_control.unit_attempt a
       SET cancel_listed_at = now()
      FROM mission_control.unit u
     WHERE u.run_id = p_run_id AND u.scope = p_scope AND u.status = 'cancelled'
       AND a.run_id = u.run_id AND a.address = u.address AND a.attempt = u.attempt
       AND a.settled_at IS NULL AND a.start_listed_at IS NOT NULL
       AND (a.cancel_listed_at IS NULL
            OR (a.cancel_listed_at < v_bound AND a.alive_at > a.cancel_listed_at))
    RETURNING a.address, a.attempt
  )
  SELECT COALESCE(jsonb_agg(jsonb_build_array(address, attempt) ORDER BY address COLLATE "C"), '[]'::jsonb)
    INTO v_cancel FROM listed;
  RETURN jsonb_build_object('start', v_start, 'cancel', v_cancel);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.outstanding_work FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.record_descriptor(p_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT jsonb_strip_nulls(jsonb_build_object(
    'entry_id',p_entry.id,'address',p_entry.address || '/entry:' || p_entry.seq,
    'unit',p_entry.unit_address,'attempt',p_entry.attempt,'session',p_entry.session,
    'kind',p_entry.kind,'state',p_entry.state,'reopened',p_entry.reopened,
    'at',p_entry.time,'cause',p_entry.cause,'after_point',p_entry.after_point,
    'step',p_entry.facts->'step','call_id',p_entry.facts->'call_id',
    'tool',p_entry.facts->'tool','status',p_entry.facts->'status',
    'generation',p_entry.session,'class',p_entry.data_class,'terms',p_entry.terms,
    'abandoned_reason',p_entry.abandoned_reason)) FROM entry p_entry WHERE id=p_id AND tenant_id=current_tenant()
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.record_descriptor FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.record_lock(p_tenant_id uuid, p_hash text, p_entries jsonb, p_written_by text,
  p_subject_id uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_key text;
  v_value jsonb;
  v_inserted text;
  v_stored jsonb;
BEGIN
  -- guard 1: the hash pattern
  IF p_hash IS NULL OR p_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC302', MESSAGE = 'LOCK_INVALID',
      DETAIL = json_build_object('guard', 1, 'field', 'hash', 'value', p_hash)::text;
  END IF;
  -- guard 2: entries is an object; each value is an object with the five keys, written equal to its key,
  -- hash in the hash pattern. An empty object is allowed.
  IF p_entries IS NULL OR jsonb_typeof(p_entries) <> 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC302', MESSAGE = 'LOCK_INVALID',
      DETAIL = json_build_object('guard', 2, 'field', 'entries')::text;
  END IF;
  FOR v_key, v_value IN SELECT key, value FROM jsonb_each(p_entries) LOOP
    -- reading: "an object with the keys ..." read as exactly those five keys
    IF jsonb_typeof(v_value) <> 'object'
       OR (SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(v_value) AS k)
          IS DISTINCT FROM ARRAY['exact', 'footprint', 'hash', 'tool_definitions', 'written']
       OR v_value -> 'written' IS DISTINCT FROM to_jsonb(v_key)
       OR jsonb_typeof(v_value -> 'hash') IS DISTINCT FROM 'string'
       OR (v_value ->> 'hash') !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC302', MESSAGE = 'LOCK_INVALID',
        DETAIL = json_build_object('guard', 2, 'field', 'entries', 'key', v_key)::text;
    END IF;
  END LOOP;
  -- guard 3: the writer
  IF p_written_by IS NULL OR p_written_by NOT IN ('draft_check', 'unattended_start') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC302', MESSAGE = 'LOCK_INVALID',
      DETAIL = json_build_object('guard', 3, 'field', 'written_by', 'value', p_written_by)::text;
  END IF;
  -- guard 4: tenant and subject
  IF p_tenant_id IS NULL OR p_subject_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC302', MESSAGE = 'LOCK_INVALID',
      DETAIL = json_build_object('guard', 4, 'field',
        CASE WHEN p_tenant_id IS NULL THEN 'tenant_id' ELSE 'subject_id' END)::text;
  END IF;

  -- write 1: insert, or nothing on a conflict of (tenant_id, hash)
  INSERT INTO mission_control.lock (tenant_id, hash, entries, written_by, subject_id)
  VALUES (p_tenant_id, p_hash, p_entries, p_written_by, p_subject_id)
  ON CONFLICT (tenant_id, hash) DO NOTHING
  RETURNING hash INTO v_inserted;

  -- write 2: when nothing was inserted, the stored entries must equal p_entries as jsonb
  IF v_inserted IS NULL THEN
    SELECT entries INTO v_stored FROM mission_control.lock
    WHERE tenant_id = p_tenant_id AND hash = p_hash;
    IF v_stored IS DISTINCT FROM p_entries THEN
      RAISE EXCEPTION USING ERRCODE = 'MC303', MESSAGE = 'LOCK_ENTRIES_CONFLICT',
        DETAIL = json_build_object('tenant_id', p_tenant_id, 'hash', p_hash)::text;
    END IF;
  END IF;

  RETURN p_hash;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.record_lock FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.record_output_outcome(p_entry_id uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  e mission_control.entry%ROWTYPE;
  disposition text;
  argument_hash text;
  operation_id text;
  metadata jsonb;
  registration jsonb;
  next_revision integer;
BEGIN
  SELECT * INTO STRICT e FROM mission_control.entry WHERE id = p_entry_id;
  IF e.kind = 'fault' THEN
    disposition := e.facts->>'kind';
    IF disposition NOT IN ('cut_short','declined') THEN RETURN; END IF;
    operation_id := e.key;
    argument_hash := e.facts->>'fingerprint';
  ELSE
    -- Historical recorder payloads had no canonical request digest. Preserve their old reader.
    IF NOT (e.facts ? 'request_hash') THEN RETURN; END IF;
    disposition := CASE e.kind WHEN 'output_submitted' THEN 'recorded' ELSE 'refused' END;
    operation_id := e.key;
    argument_hash := e.facts->>'request_hash';
  END IF;
  -- Serialize the revision counter across all sessions of the attempt, and fence settlement.
  PERFORM 1 FROM mission_control.unit u
    JOIN mission_control.unit_attempt a ON (a.run_id,a.address,a.attempt) = (u.run_id,u.address,u.attempt)
   WHERE u.run_id = e.run_id AND u.address = e.unit_address AND u.attempt = e.attempt
     AND a.settled_at IS NULL AND u.status IN ('running','paused')
   FOR UPDATE OF u,a;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MCD05', MESSAGE = 'STALE_HEAD',
      DETAIL = json_build_object('code','STALE_HEAD','field','attempt','retryable',false,
                                 'operation_id',operation_id)::text;
  END IF;
  IF disposition = 'recorded' THEN
    metadata := e.facts->'contract';
    SELECT COALESCE(max(revision),0) + 1 INTO next_revision FROM mission_control.output_revision
      WHERE run_id=e.run_id AND address=e.unit_address AND attempt=e.attempt AND output=e.facts->>'name';
    INSERT INTO mission_control.output_revision
      (tenant_id,revision_id,run_id,address,attempt,output,revision,hash,size,media_type,contract_hash,checks,stated)
      VALUES (e.tenant_id,e.id,e.run_id,e.unit_address,e.attempt,e.facts->>'name',next_revision,
              e.body_hash,e.body_size,e.body_media_type,metadata->>'hash',metadata->'checks',metadata->'stated');
    registration := metadata->'candidate_registration';
    IF jsonb_typeof(registration) = 'object' THEN
      INSERT INTO mission_control.output_candidate (tenant_id,revision_id,target,registration_key,intent,state)
        VALUES (e.tenant_id,e.id,registration->>'target',
                e.id::text || '/' || (registration->>'target'),registration,'pending');
    END IF;
  END IF;
  INSERT INTO mission_control.submit_outcome
    (tenant_id,run_id,address,attempt,session,sub,operation_id,argument_hash,outcome,entry_id,revision_id)
    VALUES (e.tenant_id,e.run_id,e.unit_address,e.attempt,e.session,e.sub,operation_id,
            argument_hash,disposition,e.id,CASE WHEN disposition = 'recorded' THEN e.id END);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.record_output_outcome FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.release_budget_waiters(p_run uuid,p_actor uuid,p_request text,p_selected jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE h mission_control.budget_waiter%ROWTYPE; pos bigint; answer uuid;
BEGIN
  FOR h IN SELECT w.* FROM mission_control.budget_waiter w JOIN jsonb_array_elements(p_selected) q
    ON q->>'task'=w.task::text WHERE w.run_id=p_run AND w.state='parked' ORDER BY w.task FOR UPDATE OF w LOOP
    answer:=gen_random_uuid();
    pos:=mission_control.command_event(p_run,h.address,h.attempt,'budget.released',
      jsonb_build_object('task',h.task,'origin',h.origin,'generation',h.generation,'request',p_request,'actor',p_actor,'answer_ref',answer));
    UPDATE mission_control.stage_request SET answer_ref=answer,choice='raise_budget',answered_by=p_actor,position=pos
      WHERE request_ref=h.task AND answer_ref IS NULL;
    UPDATE mission_control.budget_waiter SET state='released',wake=pos,signed_request=p_request WHERE task=h.task;
  END LOOP;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.release_budget_waiters FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.resolve_catalog_ref(p_tenant_id uuid, p_ref text) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_ref ~ '^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]*@latest$' THEN
    RETURN mission_control.resolve_latest_of(p_tenant_id, split_part(p_ref, ':', 1), split_part(split_part(p_ref, ':', 2), '@', 1));
  END IF;
  RETURN (SELECT ref FROM mission_control.catalog_item WHERE tenant_id = p_tenant_id AND ref = p_ref);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.resolve_catalog_ref FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.restore_fork_point(
  p_run_id uuid, p_unit_address text, p_attempt integer, p_source_session integer,
  p_source_thread text, p_namespace text, p_checkpoint text,
  p_destination_session integer, p_destination_thread text, p_target_run uuid, p_target_attempt integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  tenant_ uuid := mission_control.current_tenant();
  selection_ jsonb := jsonb_build_array(p_run_id,p_unit_address,p_attempt,p_source_session,
    p_source_thread,p_namespace,p_checkpoint,p_destination_session) || CASE WHEN p_target_run=p_run_id AND p_target_attempt=p_attempt THEN '[]'::jsonb ELSE jsonb_build_array(p_target_run,p_target_attempt) END;
  old_ mission_control.provider_point_copy%ROWTYPE;
  checkpoints_ jsonb;
  frontier_ jsonb;
  rows_ jsonb := '[]'::jsonb;
  row_ mission_control.provider_checkpoint%ROWTYPE;
  w_ mission_control.provider_checkpoint_write%ROWTYPE;
  receipt_ jsonb;
BEGIN
  IF p_source_thread IS NULL OR p_destination_thread IS NULL OR p_source_thread=p_destination_thread
    OR length(p_destination_thread) NOT BETWEEN 1 AND 64 OR p_destination_session IS NULL OR p_destination_session < 1
    OR p_namespace IS NULL OR p_checkpoint IS NULL THEN
    RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_unavailable';
  END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended(tenant_::text||':'||p_destination_thread,0));
  SELECT * INTO old_ FROM mission_control.provider_point_copy
    WHERE tenant_id=tenant_ AND destination_thread=p_destination_thread;
  IF FOUND THEN
    IF old_.selection<>selection_ THEN
      RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_copy_conflict';
    END IF;
    RETURN old_.receipt;
  END IF;
  -- A saver holds a shared lock on this driver when appending a checkpoint or task result.
  PERFORM 1 FROM mission_control.provider_session WHERE tenant_id=tenant_ AND thread_id=p_source_thread FOR UPDATE;
  IF NOT FOUND OR EXISTS (SELECT 1 FROM mission_control.provider_session
      WHERE tenant_id=tenant_ AND thread_id=p_destination_thread) THEN
    RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_copy_invalid_thread';
  END IF;
  SELECT coalesce(metadata->'parents','{}') || jsonb_build_object(p_namespace,p_checkpoint) INTO frontier_
  FROM mission_control.provider_checkpoint
  WHERE tenant_id=tenant_ AND run_id=p_run_id AND unit_address=p_unit_address AND attempt=p_attempt
    AND session=p_source_session AND thread_id=p_source_thread AND checkpoint_ns=p_namespace AND checkpoint_id=p_checkpoint;
  IF frontier_ IS NULL OR NOT frontier_ ? '' THEN
    RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_enclosing_checkpoint_missing';
  END IF;
  WITH RECURSIVE reachable(ns,id) AS (
    SELECT * FROM jsonb_each_text(frontier_)
    UNION
    SELECT link.ns,link.id FROM reachable r JOIN mission_control.provider_checkpoint c
      ON c.tenant_id=tenant_ AND c.thread_id=p_source_thread AND c.checkpoint_ns=r.ns AND c.checkpoint_id=r.id
      CROSS JOIN LATERAL (
        SELECT c.checkpoint_ns,c.parent_checkpoint_id WHERE c.parent_checkpoint_id IS NOT NULL
        UNION SELECT * FROM jsonb_each_text(c.metadata->'parents')
      ) link(ns,id)
  )
  SELECT jsonb_agg(jsonb_build_array(ns,id) ORDER BY ns,id) INTO checkpoints_ FROM reachable;
  FOR row_ IN SELECT c.* FROM jsonb_array_elements(checkpoints_) k
    JOIN mission_control.provider_checkpoint c ON c.tenant_id=tenant_ AND c.thread_id=p_source_thread
      AND c.checkpoint_ns=k->>0 AND c.checkpoint_id=k->>1 ORDER BY c.checkpoint_ns,c.checkpoint_id
  LOOP
    IF (row_.run_id,row_.unit_address,row_.attempt,row_.session)
      IS DISTINCT FROM (p_run_id,p_unit_address,p_attempt,p_source_session) THEN
      RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_ancestry_owner_mismatch';
    END IF;
    rows_ := rows_ || jsonb_build_array(jsonb_build_array(row_.checkpoint_ns,row_.checkpoint_id,
      row_.parent_checkpoint_id,row_.metadata,row_.body_type,coalesce(row_.body_hash,'sha256:'||encode(sha256(row_.body),'hex'))));
    INSERT INTO mission_control.provider_checkpoint(tenant_id,thread_id,checkpoint_ns,checkpoint_id,
      parent_checkpoint_id,run_id,unit_address,attempt,session,body,body_hash,body_type,metadata)
      VALUES(tenant_,p_destination_thread,row_.checkpoint_ns,row_.checkpoint_id,row_.parent_checkpoint_id,
        p_target_run,p_unit_address,p_target_attempt,p_destination_session,row_.body,row_.body_hash,row_.body_type,row_.metadata);
    IF row_.body_hash IS NOT NULL THEN
      PERFORM mission_control.use_blob(tenant_,row_.body_hash,'provider_checkpoint',
        concat_ws('/',p_destination_thread,row_.checkpoint_ns,row_.checkpoint_id));
    END IF;
  END LOOP;
  IF jsonb_array_length(rows_)<>jsonb_array_length(checkpoints_) THEN
    RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_ancestry_incomplete';
  END IF;
  -- Task writes belong to the step AFTER their checkpoint. The selected checkpoint and its
  -- enclosing unfinished frames must resume before those old tasks have produced their output.
  FOR w_ IN SELECT w.* FROM jsonb_array_elements(checkpoints_) k
    JOIN mission_control.provider_checkpoint_write w ON w.tenant_id=tenant_ AND w.thread_id=p_source_thread
      AND w.checkpoint_ns=k->>0 AND w.checkpoint_id=k->>1
    WHERE frontier_->>w.checkpoint_ns IS DISTINCT FROM w.checkpoint_id
    ORDER BY w.checkpoint_ns,w.checkpoint_id,w.task_path,w.task_id,w.idx
  LOOP
    rows_ := rows_ || jsonb_build_array(jsonb_build_array(w_.checkpoint_ns,w_.checkpoint_id,w_.task_id,w_.task_path,
      w_.idx,w_.channel,w_.value_type,coalesce(w_.value_hash,'sha256:'||encode(sha256(w_.value),'hex'))));
    INSERT INTO mission_control.provider_checkpoint_write(tenant_id,thread_id,checkpoint_ns,checkpoint_id,
      task_id,task_path,idx,channel,value,value_hash,value_type) VALUES
      (tenant_,p_destination_thread,w_.checkpoint_ns,w_.checkpoint_id,w_.task_id,w_.task_path,w_.idx,
       w_.channel,w_.value,w_.value_hash,w_.value_type);
    IF w_.value_hash IS NOT NULL THEN
      PERFORM mission_control.use_blob(tenant_,w_.value_hash,'provider_checkpoint_write',
        concat_ws('/',p_destination_thread,w_.checkpoint_ns,w_.checkpoint_id,w_.task_id,w_.idx));
    END IF;
  END LOOP;
  receipt_ := jsonb_build_object('thread_id',p_destination_thread,'checkpoint_ns',p_namespace,
    'checkpoint_id',p_checkpoint,'frontier',frontier_,'checkpoints',checkpoints_,'source_set_hash',
    'sha256:'||encode(sha256(convert_to(rows_::text,'UTF8')),'hex'));
  INSERT INTO mission_control.provider_point_copy VALUES (tenant_,p_destination_thread,selection_,receipt_);
  RETURN receipt_;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.restore_fork_point FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.selected_effect_line(p_run uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE r_ uuid:=p_run; link_ record;
BEGIN
 IF EXISTS(SELECT FROM fork_group WHERE tenant_id=current_tenant() AND source_run=p_run) THEN RETURN false; END IF;
 LOOP
  SELECT g.source_run,g.selected INTO link_ FROM fork_line l JOIN fork_group g ON g.id=l.group_id
    WHERE l.tenant_id=current_tenant() AND l.run_id=r_;
  IF NOT FOUND THEN RETURN true; END IF;
  IF r_ IS DISTINCT FROM link_.selected THEN RETURN false; END IF;
  r_:=link_.source_run;
 END LOOP;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.selected_effect_line FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.settle_model_usage(p_run uuid,p_first bigint,p_count integer) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE rate_ mission_control.run_money_price%ROWTYPE; row_ record; mark_ bigint;
BEGIN
  SELECT * INTO rate_ FROM mission_control.run_money_price WHERE run_id=p_run AND tenant_id=mission_control.current_tenant();
  IF NOT FOUND THEN RETURN; END IF;
  FOR row_ IN SELECT e.id,e.unit_address,e.attempt,c.position,
       (e.facts->>'input_tokens')::bigint+(e.facts->>'output_tokens')::bigint tokens
    FROM mission_control.record_change c JOIN mission_control.entry e
      ON e.tenant_id=c.tenant_id AND e.id=c.entry_id
    WHERE c.run_id=p_run AND c.tenant_id=rate_.tenant_id AND c.position>=p_first AND c.position<p_first+p_count
      AND c.descriptor->>'kind'='model_call' AND c.descriptor->>'state'='closed'
      AND e.facts->>'usage_observed'='true' ORDER BY c.position
  LOOP
    SELECT posting_watermark+1 INTO mark_ FROM mission_control.sponsor_money_account
      WHERE tenant_id=rate_.tenant_id AND payer=rate_.payer FOR UPDATE;
    INSERT INTO mission_control.money_posting(tenant_id,payer,run_id,source,receipt,unit_address,
      attempt,position,watermark,price_ref,quantity,amount_usd) VALUES(rate_.tenant_id,rate_.payer,p_run,
      'model',row_.id::text,row_.unit_address,row_.attempt,row_.position,mark_,rate_.price_ref,
      row_.tokens,row_.tokens*rate_.usd_per_token)
      ON CONFLICT(tenant_id,payer,source,receipt) DO NOTHING;
    IF FOUND THEN UPDATE mission_control.sponsor_money_account SET posting_watermark=mark_
      WHERE tenant_id=rate_.tenant_id AND payer=rate_.payer; END IF;
  END LOOP;
  FOR row_ IN SELECT e.unit_address,e.attempt,c.position,e.facts->'external_usage' u
    FROM mission_control.record_change c JOIN mission_control.entry e ON e.tenant_id=c.tenant_id AND e.id=c.entry_id
    WHERE c.run_id=p_run AND c.tenant_id=rate_.tenant_id AND c.position>=p_first AND c.position<p_first+p_count
      AND c.descriptor->>'kind'='tool_call' AND c.descriptor->>'state'='closed'
      AND e.facts->>'status'='ok' AND e.facts ? 'external_usage' ORDER BY c.position
  LOOP
    SELECT posting_watermark+1 INTO mark_ FROM mission_control.sponsor_money_account
      WHERE tenant_id=rate_.tenant_id AND payer=rate_.payer FOR UPDATE;
    INSERT INTO mission_control.money_posting(tenant_id,payer,run_id,source,receipt,unit_address,
      attempt,position,watermark,price_ref,quantity,amount_usd) VALUES(rate_.tenant_id,rate_.payer,p_run,
      'external:'||(row_.u->>'service'),row_.u->>'receipt',row_.unit_address,row_.attempt,row_.position,mark_,
      row_.u->>'price_ref',(row_.u->>'quantity')::numeric,(row_.u->>'quantity')::numeric*(row_.u->>'usd_per_unit')::numeric)
      ON CONFLICT(tenant_id,payer,source,receipt) DO NOTHING;
    IF FOUND THEN UPDATE mission_control.sponsor_money_account SET posting_watermark=mark_
      WHERE tenant_id=rate_.tenant_id AND payer=rate_.payer;
    ELSIF NOT EXISTS (SELECT 1 FROM mission_control.money_posting WHERE tenant_id=rate_.tenant_id AND payer=rate_.payer
      AND source='external:'||(row_.u->>'service') AND receipt=row_.u->>'receipt' AND price_ref=row_.u->>'price_ref'
      AND quantity=(row_.u->>'quantity')::numeric AND amount_usd=quantity*(row_.u->>'usd_per_unit')::numeric)
      THEN RAISE EXCEPTION 'supplier receipt conflicts with recorded usage'; END IF;
  END LOOP;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.settle_model_usage FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.steering_authorized(p_run_id uuid,p_actor uuid,p_operation text) RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM mission_control.run r
    JOIN mission_control.effective_run_configuration c ON c.run_id=r.id
    JOIN mission_control.principal p ON p.id=p_actor AND p.tenant_id=r.tenant_id
    WHERE r.id=p_run_id AND r.tenant_id=mission_control.current_tenant()
      AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
      AND (p.operations IS NULL OR p_operation=ANY(p.operations))
      AND ((p.kind='person' AND (p.id=r.sponsor_id OR EXISTS (SELECT 1 FROM mission_control.workflow_right g
             WHERE g.tenant_id=r.tenant_id AND g.workflow_id=c.workflow_id AND g.person=p.id AND g.right_name='steer'))) OR
           (p.kind='agent' AND p.operations IS NOT NULL AND EXISTS (
              SELECT 1 FROM mission_control.approval ap JOIN mission_control.audit_row ar
                ON ar.tenant_id=ap.tenant_id AND ar.request_id=ap.request_id
              WHERE ap.run_id=r.id AND ap.kind='one_start' AND ar.outcome='sealed'
                AND ar.actor_chain->-1->>'principal'=p.id::text AND ar.subject_id=c.sealed_by
                AND ar.authority->>'grant'='scoped' AND mission_control.operation_granted_in(ar.authority->'operations', p_operation)))))
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.steering_authorized FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.steering_live(p_run_id uuid,p_address text,p_attempt integer,p_generation integer) RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM mission_control.run r
    JOIN mission_control.unit u ON u.run_id=r.id
    JOIN mission_control.unit_attempt a ON a.run_id=u.run_id AND a.address=u.address AND a.attempt=u.attempt
    WHERE r.id=p_run_id AND r.tenant_id=mission_control.current_tenant() AND r.status='active'
    AND NOT EXISTS(SELECT 1 FROM mission_control.run_prefix_stop f WHERE f.run_id=r.id AND (u.address=f.prefix OR starts_with(u.address,f.prefix||'/')))
    AND u.attempt=p_attempt AND a.settled_at IS NULL AND (
      (u.address=p_address AND (a.sessions->-1->>'session')::integer=p_generation) OR EXISTS (
        SELECT 1 FROM mission_control.subagent_session s WHERE s.run_id=r.id AND s.parent=u.address
          AND s.attempt=p_attempt AND s.session=(a.sessions->-1->>'session')::integer AND s.state IN ('requested','running','waiting_caller')
          AND p_address=s.parent||'/attempt:'||s.attempt||'/session:'||s.session||'/sub:'||s.name
          AND p_generation=coalesce((SELECT max(w.generation) FROM mission_control.subagent_window w WHERE
              (w.run_id,w.parent,w.attempt,w.session,w.name)=(s.run_id,s.parent,s.attempt,s.session,s.name)),1)))
    AND NOT EXISTS(SELECT 1 FROM mission_control.run_journal j WHERE j.run_id=r.id AND j.event_type='run.stop_requested'))
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.steering_live FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.subscription_audience(p_run uuid,p_reader uuid,p_prefix text,p_view jsonb)
RETURNS bytea LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT sha256(convert_to(jsonb_build_array(
    current_tenant(),r.id,r.workflow_id,r.configuration_hash,p_reader,p_prefix,p_view,
    p.created_at,p.operations,p.expires_at,
    (p_view->'kinds' ? 'entry.closed' AND budget_authorized(r.id,p_reader,p_view->>'budget_operation')),
    -- Terms may arrive on close. Retire the affected projection even when the
    -- close itself must be omitted. Never rotate an unrelated sibling's marks.
    (SELECT max(c.position) FROM record_change c
      WHERE c.run_id=r.id AND c.tenant_id=r.tenant_id AND c.withdrawn_kinds IS NOT NULL
        AND p_view->'kinds' ?| c.withdrawn_kinds
        AND (p_prefix='' OR c.address=p_prefix OR starts_with(c.address,p_prefix||'/'))
        AND cardinality(string_to_array(c.address,'/'))-cardinality(string_to_array(p_prefix,'/'))
            <=(p_view->>'depth')::integer),
    (SELECT jsonb_agg(jsonb_build_array(g.prefix,g.granted_at,g.granted_by) ORDER BY g.prefix)
       FROM record_reader_grant g WHERE g.run_id=r.id AND g.tenant_id=r.tenant_id
       AND g.reader=p_reader AND g.purpose='live'
       AND (g.prefix='' OR g.prefix=p_prefix OR starts_with(p_prefix,g.prefix||'/'))),
    -- A direct reader can follow launch.waiting across their own approval. Readers
    -- relying on approval still lose their marks when that authority changes.
    (SELECT jsonb_agg(a.id ORDER BY a.id) FROM approval a WHERE a.tenant_id=r.tenant_id
       AND p_reader NOT IN (w.owner_id,cfg.sealed_by)
       AND a.run_id=r.id AND a.answered_by=p_reader AND a.state IN ('approved','used'))
  )::text,'UTF8'))
  FROM run r JOIN principal p ON p.id=p_reader AND p.tenant_id=r.tenant_id
  JOIN effective_run_configuration cfg ON cfg.run_id=r.id AND cfg.tenant_id=r.tenant_id
  JOIN workflow w ON w.id=r.workflow_id AND w.tenant_id=r.tenant_id
  WHERE r.tenant_id=current_tenant() AND r.id=p_run
    AND ((p.kind='person' AND p_view->>'policy'='person-descriptors/1')
      OR (p.kind='agent' AND p_view->>'policy'='submitter-status/1'
        AND p_view->>'detail'='status' AND p_view->'actors'=jsonb_build_array(p_reader)
        -- Match the presenting agent and its operation at seal time and now. This
        -- predicate checks the submitted run, granting no right to perform an act.
        AND steering_authorized(r.id,p_reader,p_view->>'status_operation')
        AND EXISTS (SELECT 1 FROM principal represented
          WHERE represented.id=cfg.sealed_by AND represented.tenant_id=r.tenant_id AND represented.kind='person'
            AND represented.id::text=p_view->>'subject' AND represented.revoked_at IS NULL
            AND (represented.expires_at IS NULL OR represented.expires_at>now())
            AND (represented.operations IS NULL OR p_view->>'status_operation'=ANY(represented.operations)))))
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.subscription_audience FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.subscription_cursor(p_run uuid,p_reader uuid,p_audience bytea,p_visible bigint,p_position bigint)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE mark uuid;
BEGIN
  SELECT id INTO mark FROM subscription_mark WHERE tenant_id=current_tenant()
    AND run_id=p_run AND reader=p_reader AND audience=p_audience AND visible=p_visible
    AND position=p_position AND expires_at>clock_timestamp();
  IF FOUND THEN RETURN mark; END IF;
  INSERT INTO subscription_mark AS m(tenant_id,run_id,reader,audience,visible,position)
    VALUES(current_tenant(),p_run,p_reader,p_audience,p_visible,p_position)
    ON CONFLICT(tenant_id,run_id,reader,audience,visible) DO UPDATE SET
      id=CASE WHEN m.expires_at<=clock_timestamp() THEN EXCLUDED.id ELSE m.id END,
      issued_at=CASE WHEN m.expires_at<=clock_timestamp() THEN EXCLUDED.issued_at ELSE m.issued_at END,
      expires_at=CASE WHEN m.expires_at<=clock_timestamp() THEN EXCLUDED.expires_at ELSE m.expires_at END
    WHERE m.position=EXCLUDED.position
    RETURNING id INTO mark;
  RETURN mark;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.subscription_cursor FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.take_positions(p_run_id uuid, p_count integer) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_first bigint;
BEGIN
  UPDATE mission_control.run SET position = position + p_count WHERE id = p_run_id
  RETURNING position - p_count + 1 INTO v_first;
  RETURN v_first;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.take_positions FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.use_blob(p_tenant_id uuid, p_hash text, p_holder text, p_holder_id text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS DISTINCT FROM current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC710', MESSAGE = 'BLOB_TENANT_MISMATCH',
      DETAIL = json_build_object('tenant_id', p_tenant_id)::text;
  END IF;
  -- reading: the guard checks the holder and the holder id; a hash out of its pattern is answered by
  -- blob_present (false), so it earns BLOB_MISSING, as the function's own guard orders them
  IF p_holder IS NULL OR p_holder !~ '^[a-z][a-z0-9_]{0,62}$'
     OR p_holder_id IS NULL OR char_length(p_holder_id) NOT BETWEEN 1 AND 1000 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC708', MESSAGE = 'BLOB_INVALID',
      DETAIL = json_build_object('holder', p_holder, 'holder_id', p_holder_id)::text;
  END IF;
  IF NOT blob_present(p_tenant_id, p_hash) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC707', MESSAGE = 'BLOB_MISSING',
      DETAIL = json_build_object('hash', p_hash, 'holder', p_holder, 'holder_id', p_holder_id)::text;
  END IF;
  INSERT INTO blob_use (tenant_id, hash, holder, holder_id, created_at)
  VALUES (p_tenant_id, p_hash, p_holder, p_holder_id, now())
  ON CONFLICT DO NOTHING;
  RETURN FOUND;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.use_blob FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.write_audit_row(p_id uuid, p_operation text, p_request_id text, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_decision_id uuid, p_rule_id text, p_policy_version integer, p_outcome text, p_inputs jsonb, p_on_behalf_of jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_actor jsonb;
  v_id uuid;
BEGIN
  -- Guard 1.
  IF p_id IS NULL
     OR p_operation IS NULL OR p_operation !~ '^[a-z][a-z0-9_]{0,39}$'
     OR p_request_id IS NULL OR p_request_id !~ '^[A-Za-z0-9._:-]{1,128}$'
     OR p_outcome IS NULL OR p_outcome = ''
     OR jsonb_typeof(p_inputs) IS DISTINCT FROM 'object'
     OR jsonb_typeof(p_authority) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'audit_invalid',
      DETAIL = json_build_object('id', p_id, 'operation', p_operation, 'request_id', p_request_id)::text;
  END IF;
  -- Guard 2: every actor names a principal row of the tenant of the kind given; the subject names a row.
  IF jsonb_typeof(p_actor_chain) IS DISTINCT FROM 'array' OR jsonb_array_length(p_actor_chain) < 1 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'actor_unknown',
      DETAIL = json_build_object('actor_chain', p_actor_chain)::text;
  END IF;
  FOR v_actor IN SELECT value FROM jsonb_array_elements(p_actor_chain) LOOP
    IF jsonb_typeof(v_actor) IS DISTINCT FROM 'object'
       OR coalesce(v_actor ->> 'principal', '') !~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
       OR NOT EXISTS (
         SELECT 1 FROM mission_control.principal
         WHERE id = (v_actor ->> 'principal')::uuid AND kind = v_actor ->> 'kind') THEN
      RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'actor_unknown',
        DETAIL = json_build_object('actor', v_actor)::text;
    END IF;
  END LOOP;
  IF p_subject_id IS NULL OR NOT EXISTS (SELECT 1 FROM mission_control.principal WHERE id = p_subject_id) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'actor_unknown',
      DETAIL = json_build_object('subject_id', p_subject_id)::text;
  END IF;
  -- Guard 3.
  IF (p_rule_id IS NULL) <> (p_policy_version IS NULL) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'audit_invalid',
      DETAIL = json_build_object('rule_id', p_rule_id, 'policy_version', p_policy_version)::text;
  END IF;
  INSERT INTO mission_control.audit_row (id, tenant_id, operation, request_id, subject_id, actor_chain, authority,
    rule_id, policy_version, decision_id, outcome, inputs, on_behalf_of, at)
  VALUES (p_id, mission_control.current_tenant(), p_operation, p_request_id, p_subject_id, p_actor_chain,
    p_authority, p_rule_id, p_policy_version, p_decision_id, p_outcome, p_inputs, p_on_behalf_of, now())
  ON CONFLICT (tenant_id, operation, request_id) DO NOTHING
  RETURNING id INTO v_id;
  -- reading: "Returns: the row's id": on a conflict, the id of the row that stands
  IF v_id IS NULL THEN
    SELECT id INTO v_id FROM mission_control.audit_row
    WHERE tenant_id = mission_control.current_tenant() AND operation = p_operation AND request_id = p_request_id;
  END IF;
  RETURN v_id;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.write_audit_row FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.accept_command(p_run_id uuid,p_address text,p_attempt integer,p_generation integer,p_actor uuid,p_operation text,p_request text,p_kind text,p_payload jsonb,p_digest text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE cmd mission_control.addressed_command%ROWTYPE; pos bigint; item jsonb; state text:='accepted';
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  IF NOT mission_control.steering_authorized(p_run_id,p_actor,p_operation) THEN RETURN '{"state":"unavailable"}'; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('command:'||p_actor||':'||p_request,0));
  SELECT * INTO cmd FROM mission_control.addressed_command WHERE actor=p_actor AND request_id=p_request AND tenant_id=mission_control.current_tenant();
  IF FOUND THEN
    IF cmd.digest<>p_digest THEN RETURN '{"state":"MCF01"}'; END IF;
  ELSE
    IF NOT mission_control.steering_live(p_run_id,p_address,p_attempt,p_generation) THEN state:='stale';
    ELSIF p_kind IN ('relay','interrupt') AND mission_control.native_child_drive(p_run_id,p_address,p_attempt) THEN state:='unsupported_target';
    END IF;
    IF p_kind='add_context' THEN
      FOR item IN SELECT value FROM jsonb_array_elements(p_payload->'attachments') LOOP
        IF NOT EXISTS(SELECT 1 FROM mission_control.steering_file f JOIN mission_control.blob b ON b.tenant_id=f.tenant_id AND b.hash=f.hash
          WHERE f.run_id=p_run_id AND f.address=p_address AND f.attempt=p_attempt AND f.generation=p_generation AND f.actor=p_actor
          AND f.ref=item->>'ref' AND f.hash=item->>'hash' AND b.state='present') THEN RETURN '{"state":"unavailable"}'; END IF;
      END LOOP;
    END IF;
    pos:=mission_control.command_event(p_run_id,p_address,p_attempt,CASE WHEN state='accepted' THEN 'command.accepted' ELSE 'command.refused' END,
        jsonb_build_object('actor',p_actor,'request_id',p_request,'digest',p_digest,'kind',p_kind,'generation',p_generation,'disposition',state));
    INSERT INTO mission_control.addressed_command(tenant_id,run_id,address,attempt,generation,actor,request_id,kind,payload,digest,received,disposition,operation)
      VALUES(mission_control.current_tenant(),p_run_id,p_address,p_attempt,p_generation,p_actor,p_request,p_kind,p_payload,p_digest,pos,state,p_operation) RETURNING * INTO cmd;
  END IF;
  RETURN jsonb_build_object('state',CASE WHEN cmd.disposition='stale' THEN 'MCF02' ELSE cmd.disposition END,'request_id',cmd.request_id,'actor',cmd.actor,
      'kind',cmd.kind,'digest',cmd.digest,'received',cmd.received,'seen',cmd.seen,'applied',cmd.applied,'boundary',cmd.boundary,
      'target',jsonb_build_object('run_id',cmd.run_id,'address',cmd.address,'attempt',cmd.attempt,'generation',cmd.generation));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.accept_command FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.admit_catalog_item(p_tenant_id uuid, p_ref text, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.catalog_item%ROWTYPE;
  v_changed boolean;
  v_generation text;
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF p_ref IS NULL OR p_ref !~ '^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]{0,127}@(0|[1-9][0-9]*|[0-9]+[a-z][0-9a-z]*)(\.(0|[1-9][0-9]*|[0-9a-z]*[a-z][0-9a-z]*))*$' OR char_length(split_part(p_ref, '@', 2)) > 64 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'ref', 'ref', p_ref)::text;
  END IF;
  IF num_nonnulls(p_operation, p_audit_id, p_subject_id, p_actor_chain, p_authority, p_request_id) <> 6 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'act', DETAIL = '{"reason":"act"}';
  END IF;
  IF jsonb_typeof(p_actor_chain) IS DISTINCT FROM 'array' OR p_actor_chain->-1->>'kind' IS DISTINCT FROM 'person' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'act', DETAIL = '{"reason":"person"}';
  END IF;
  SELECT * INTO v_row FROM mission_control.catalog_item WHERE tenant_id = p_tenant_id AND ref = p_ref FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC803', MESSAGE = 'ITEM_NOT_FOUND', DETAIL = json_build_object('ref', p_ref)::text;
  END IF;
  IF v_row.state <> 'active' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC804', MESSAGE = 'ITEM_STATE_REFUSED',
      DETAIL = json_build_object('ref', p_ref, 'from', v_row.state, 'to', v_row.state)::text;
  END IF;
  UPDATE mission_control.catalog_item SET admitted = true
    WHERE tenant_id = p_tenant_id AND ref = p_ref AND NOT admitted;
  v_changed := FOUND;
  IF v_changed THEN
    PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
        p_authority, NULL, NULL, NULL, 'item_admitted', jsonb_build_object('ref', p_ref), NULL);
    v_generation := mission_control.bump_catalog_generation(p_tenant_id)::text;
  ELSE
    v_generation := coalesce((SELECT generation FROM mission_control.catalog_head WHERE tenant_id = p_tenant_id), 0)::text;
  END IF;
  RETURN jsonb_build_object('ref', p_ref, 'admitted', true, 'generation', v_generation, 'changed', v_changed);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.admit_catalog_item FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.append_entries(p_run_id uuid, p_unit_address text, p_attempt integer, p_session integer, p_sub text, p_batch_id uuid, p_batch jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  -- The 32 kinds of 7.3; append_entries holds them as a constant of its own.
  c_kinds constant text[] := ARRAY[
    'session_started', 'plan_delivered', 'model_call', 'message', 'tool_call', 'point', 'turn_ended',
    'provider_status', 'fault', 'output_submitted', 'output_refused', 'session_ended',
    'reasoning', 'shell', 'file_read', 'file_edit', 'web_search', 'web_read', 'knowledge_read',
    'knowledge_write', 'subagent_call', 'request', 'approval', 'addition', 'input_opened', 'skill_loaded',
    'memory_opened', 'compaction', 'relay', 'checklist', 'hook_ran', 'artifact', 'workspace_snapshot'];
  c_reasons constant text[] := ARRAY['worker_lost', 'interrupted', 'session_failed', 'stopped', 'superseded'];
  c_hash constant text := '^sha256:[0-9a-f]{64}$';
  v_sub text;
  v_log text;
  v_hash text;
  v_tenant uuid;
  v_prior mission_control.entry_batch%ROWTYPE;
  v_seq integer;
  v_changes jsonb := '[]'::jsonb;
  v_change jsonb;
  v_first bigint;
  v_entry uuid;
  v_model boolean := false;
  v_had_model boolean;
  v_opened jsonb := '{}';
  v_ops jsonb := '[]';
  v_keys text[] := ARRAY[]::text[];
  v_key_hashes text[] := ARRAY[]::text[];
  v_abandoned integer := 0;
  v_rows jsonb;
  v_reply jsonb;
  -- one element
  e jsonb;
  i integer;
  v_op text;
  v_key text;
  v_kind text;
  v_allowed text[];
  v_required text[];
  v_field text;
  v_time timestamptz;
  v_body jsonb;
  v_has_body boolean;
  v_blob_body boolean;
  v_inline bytea;
  v_c integer;
  v_k text;
  r mission_control.entry%ROWTYPE;
  v_found boolean;
  v_id uuid;
  v_outcome text;
  v_differs boolean;
  v_count integer;
  v_e_trust text;
  v_e_terms text;
BEGIN
  -- 1. Arguments.
  v_field := CASE
    WHEN p_run_id IS NULL THEN 'p_run_id'
    WHEN p_unit_address IS NULL OR char_length(p_unit_address) NOT BETWEEN 1 AND 900 THEN 'p_unit_address'
    WHEN p_attempt IS NULL OR p_attempt < 1 THEN 'p_attempt'
    WHEN p_session IS NULL OR p_session < 1 THEN 'p_session'
    WHEN p_sub IS NOT NULL AND (p_sub !~ '^sub:[a-z0-9][a-z0-9_.-]*(/sub:[a-z0-9][a-z0-9_.-]*)*$'
                                OR char_length(p_sub) > 300) THEN 'p_sub'
    WHEN p_batch_id IS NULL THEN 'p_batch_id'
    -- reading: a p_batch that is null or not an array is out of its bounds (`arguments`); an empty or a long
    -- array, or a long text, is `size`
    WHEN p_batch IS NULL OR jsonb_typeof(p_batch) <> 'array' THEN 'p_batch'
    ELSE NULL END;
  IF v_field IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
      DETAIL = json_build_object('reason', 'arguments', 'field', v_field)::text;
  END IF;
  IF jsonb_array_length(p_batch) NOT BETWEEN 1 AND 1000 OR octet_length(p_batch::text) > 4194304 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
      DETAIL = json_build_object('reason', 'size', 'operations', jsonb_array_length(p_batch),
                                 'bytes', octet_length(p_batch::text))::text;
  END IF;
  v_sub := coalesce(p_sub, '');
  v_log := p_unit_address || '/attempt:' || p_attempt::text || '/session:' || p_session::text
           || (CASE WHEN v_sub = '' THEN '' ELSE '/' || v_sub END);
  v_hash := 'sha256:' || encode(sha256(convert_to(p_batch::text, 'UTF8')), 'hex');
  v_tenant := current_tenant();

  -- 2. The attempt row of 05 exists.
  IF NOT EXISTS (SELECT 1 FROM unit_attempt
                 WHERE run_id = p_run_id AND address = p_unit_address AND attempt = p_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC702', MESSAGE = 'ATTEMPT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'unit_address', p_unit_address, 'attempt', p_attempt)::text;
  END IF;

  -- 3. One writer of the session log at a time, until the commit (R-07-23).
  PERFORM pg_advisory_xact_lock(hashtextextended(p_run_id::text || '|' || v_log, 7));

  -- 4. A repeat (R-07-19).
  SELECT * INTO v_prior FROM entry_batch
  WHERE run_id = p_run_id AND address = v_log AND batch_id = p_batch_id;
  IF FOUND THEN
    IF v_prior.batch_hash <> v_hash THEN
      RAISE EXCEPTION USING ERRCODE = 'MC713', MESSAGE = 'BATCH_ID_REUSED',
        DETAIL = json_build_object('batch_id', p_batch_id, 'address', v_log)::text;
    END IF;
    PERFORM mark_alive(p_run_id, p_unit_address, p_attempt, false);
    RETURN v_prior.reply;
  END IF;

  -- 5.
  SELECT coalesce(max(seq), 0) INTO v_seq FROM entry WHERE run_id = p_run_id AND address = v_log;
  v_had_model := EXISTS (SELECT 1 FROM entry
                         WHERE run_id = p_run_id AND unit_address = p_unit_address AND attempt = p_attempt
                           AND kind = 'model_call');

  -- 6. Each element, in order.
  FOR e, i IN SELECT x.value, (x.n - 1)::integer FROM jsonb_array_elements(p_batch) WITH ORDINALITY AS x(value, n)
  LOOP
    -- Its fields, their JSON types and their bounds (`field`), the kind (`kind`), build step 2 (`step`).
    IF jsonb_typeof(e) <> 'object' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'field', 'index', i, 'field', 'op')::text;
    END IF;
    -- reading: `frames` is refused with the reason `step` (A1 step 6, 5.3), before the rule that refuses a
    -- field the operation does not take (`field`)
    IF e ? 'frames' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'step', 'index', i, 'field', 'frames')::text;
    END IF;
    v_op := CASE WHEN jsonb_typeof(e -> 'op') = 'string' THEN e ->> 'op' END;
    IF v_op = 'open' THEN
      v_required := ARRAY['op', 'key', 'kind', 'version', 'time', 'actor', 'facts', 'body', 'uses', 'trust', 'filled_in'];
      v_allowed := v_required || ARRAY['after_point', 'cause', 'data_class', 'level', 'level_note', 'terms'];
    ELSIF v_op = 'close' THEN
      v_required := ARRAY['op', 'key', 'kind', 'reopened', 'facts', 'body'];
      v_allowed := v_required || ARRAY['trust', 'terms'];
    ELSIF v_op = 'abandon' THEN
      v_required := ARRAY['op', 'key', 'kind', 'reopened', 'reason'];
      v_allowed := v_required;
    ELSIF v_op = 'abandon_open' THEN
      v_required := ARRAY['op', 'reason'];
      v_allowed := v_required;
    ELSE
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'field', 'index', i, 'field', 'op')::text;
    END IF;
    SELECT f INTO v_field FROM unnest(v_required) AS f WHERE NOT e ? f LIMIT 1;
    IF v_field IS NULL THEN
      SELECT k INTO v_field FROM jsonb_object_keys(e) AS k WHERE k <> ALL (v_allowed) LIMIT 1;
    END IF;
    IF v_field IS NOT NULL THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'field', 'index', i, 'field', v_field)::text;
    END IF;

    v_field := NULL;
    v_key := NULL;
    v_kind := NULL;
    IF v_op <> 'abandon_open' THEN
      IF jsonb_typeof(e -> 'key') <> 'string' OR char_length(e ->> 'key') NOT BETWEEN 1 AND 2000 THEN
        v_field := 'key';
      ELSIF jsonb_typeof(e -> 'kind') <> 'string' THEN
        v_field := 'kind';
      END IF;
      v_key := e ->> 'key';
      v_kind := e ->> 'kind';
    END IF;
    IF v_field IS NULL AND v_op = 'open' THEN
      v_field := CASE
        -- reading: an integer is a JSON number written as an integer (`1.0` is refused), tested on its text before
        -- any cast, so that no 22P02 rises from the casts below (07: no error outside the class MC)
        WHEN jsonb_typeof(e -> 'version') <> 'number' OR (e ->> 'version') !~ '^-?[0-9]+$'
             OR (CASE WHEN (e ->> 'version') ~ '^-?[0-9]+$' THEN (e ->> 'version')::numeric > 2147483647
                      ELSE true END) THEN 'version'
        WHEN jsonb_typeof(e -> 'time') <> 'string'
             OR (e ->> 'time') !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?([Zz]|[+-][0-9]{2}:[0-9]{2})$' THEN 'time'
        WHEN jsonb_typeof(e -> 'actor') <> 'object'
             OR coalesce(e -> 'actor' ->> 'kind', '') NOT IN ('agent', 'person', 'engine', 'hook', 'provider')
             OR jsonb_typeof(e -> 'actor' -> 'kind') <> 'string'
             OR coalesce(jsonb_typeof(e -> 'actor' -> 'ref'), 'missing') NOT IN ('string', 'null') THEN 'actor'
        WHEN jsonb_typeof(e -> 'facts') <> 'object' THEN 'facts'
        WHEN jsonb_typeof(e -> 'uses') <> 'array'
             OR jsonb_path_exists(e -> 'uses', '$[*] ? (!(@.ref.type() == "string" && @.hash.type() == "string"))') THEN 'uses'
        WHEN coalesce(jsonb_typeof(e -> 'after_point'), 'null') NOT IN ('string', 'null') THEN 'after_point'
        WHEN coalesce(jsonb_typeof(e -> 'cause'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'cause') <> 'object'
                  OR jsonb_typeof(e -> 'cause' -> 'kind') IS DISTINCT FROM 'string'
                  OR (e -> 'cause' ->> 'kind') NOT IN ('entry', 'command', 'event')
                  OR jsonb_typeof(e -> 'cause' -> 'id') IS DISTINCT FROM 'string') THEN 'cause'
        WHEN jsonb_typeof(e -> 'trust') <> 'string' OR (e ->> 'trust') NOT IN ('inside', 'outside') THEN 'trust'
        WHEN coalesce(jsonb_typeof(e -> 'level'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'level') <> 'string' OR (e ->> 'level') NOT IN ('native', 'emulated', 'absent')) THEN 'level'
        WHEN coalesce(jsonb_typeof(e -> 'level_note'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'level_note') <> 'string' OR char_length(e ->> 'level_note') > 200) THEN 'level_note'
        WHEN coalesce(jsonb_typeof(e -> 'terms'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'terms') <> 'string' OR (e ->> 'terms') NOT IN ('cite', 'display_only')) THEN 'terms'
        WHEN jsonb_typeof(e -> 'filled_in') <> 'boolean' THEN 'filled_in'
        ELSE NULL END;
      IF v_field IS NULL THEN
        BEGIN
          v_time := (e ->> 'time')::timestamptz;
        EXCEPTION WHEN OTHERS THEN
          v_field := 'time';
        END;
      END IF;
    ELSIF v_field IS NULL AND v_op = 'close' THEN
      v_field := CASE
        WHEN jsonb_typeof(e -> 'facts') <> 'object' THEN 'facts'
        WHEN coalesce(jsonb_typeof(e -> 'trust'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'trust') <> 'string' OR (e ->> 'trust') <> 'outside') THEN 'trust'
        WHEN coalesce(jsonb_typeof(e -> 'terms'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'terms') <> 'string' OR (e ->> 'terms') NOT IN ('cite', 'display_only')) THEN 'terms'
        ELSE NULL END;
    END IF;
    IF v_field IS NULL AND v_op IN ('close', 'abandon') THEN
      IF jsonb_typeof(e -> 'reopened') NOT IN ('number', 'null')
         OR (jsonb_typeof(e -> 'reopened') = 'number'
             AND ((e ->> 'reopened') !~ '^-?[0-9]+$'
                  OR (CASE WHEN (e ->> 'reopened') ~ '^-?[0-9]+$'
                           THEN abs((e ->> 'reopened')::numeric) > 2147483647 ELSE true END))) THEN
        v_field := 'reopened';
      END IF;
    END IF;
    IF v_field IS NULL AND v_op IN ('abandon', 'abandon_open') THEN
      IF jsonb_typeof(e -> 'reason') <> 'string' OR (e ->> 'reason') <> ALL (c_reasons) THEN
        v_field := 'reason';
      END IF;
    END IF;
    -- The body, of an open or a close.
    v_body := NULL;
    v_has_body := false;
    v_blob_body := false;
    v_inline := NULL;
    IF v_field IS NULL AND v_op IN ('open', 'close') THEN
      v_body := e -> 'body';
      IF jsonb_typeof(v_body) = 'object' THEN
        v_has_body := true;
        -- reading: a body holds exactly its six fields; one missing or one more is `field`
        IF NOT (v_body ?& ARRAY['hash', 'size', 'media_type', 'inline', 'excerpt', 'not_kept'])
           OR EXISTS (SELECT 1 FROM jsonb_object_keys(v_body) AS k
                      WHERE k NOT IN ('hash', 'size', 'media_type', 'inline', 'excerpt', 'not_kept'))
           OR jsonb_typeof(v_body -> 'hash') <> 'string' OR (v_body ->> 'hash') !~ c_hash
           OR jsonb_typeof(v_body -> 'size') <> 'number'
           OR (v_body ->> 'size') !~ '^[0-9]+$'
           OR (CASE WHEN (v_body ->> 'size') ~ '^[0-9]+$'
                    THEN (v_body ->> 'size')::numeric > 9223372036854775807 ELSE true END)
           OR jsonb_typeof(v_body -> 'media_type') <> 'string'
           OR char_length(v_body ->> 'media_type') NOT BETWEEN 1 AND 255
           OR jsonb_typeof(v_body -> 'inline') NOT IN ('string', 'null')
           OR jsonb_typeof(v_body -> 'excerpt') NOT IN ('string', 'null')
           OR char_length(v_body ->> 'excerpt') > 2000
           OR jsonb_typeof(v_body -> 'not_kept') <> 'boolean'
           OR (jsonb_typeof(v_body -> 'inline') = 'string' AND (v_body ->> 'not_kept')::boolean) THEN
          v_field := 'body';
        END IF;
        IF v_field IS NULL AND jsonb_typeof(v_body -> 'inline') = 'string' THEN
          BEGIN
            v_inline := decode(v_body ->> 'inline', 'base64');
          EXCEPTION WHEN OTHERS THEN
            -- reading: an inline that is not base64 is of the wrong type (`field`)
            v_field := 'body';
          END;
        END IF;
      ELSIF jsonb_typeof(v_body) <> 'null' THEN
        v_field := 'body';
      END IF;
    END IF;
    IF v_field IS NOT NULL THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'field', 'index', i, 'field', v_field)::text;
    END IF;
    IF v_op <> 'abandon_open'
       AND (v_kind <> ALL (c_kinds) OR (v_op = 'open' AND (e ->> 'version')::numeric < 1)) THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'kind', 'index', i, 'field', CASE WHEN v_kind <> ALL (c_kinds) THEN 'kind' ELSE 'version' END)::text;
    END IF;
    IF v_op = 'open' AND coalesce(jsonb_typeof(e -> 'data_class'), 'null') <> 'null' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'step', 'index', i, 'field', 'data_class')::text;
    END IF;
    IF v_has_body THEN
      IF v_inline IS NOT NULL THEN
        IF octet_length(v_inline) <> (v_body ->> 'size')::bigint OR octet_length(v_inline) > 65536 THEN
          RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
            DETAIL = json_build_object('reason', 'inline', 'index', i, 'field', 'body')::text;
        END IF;
      ELSIF NOT (v_body ->> 'not_kept')::boolean THEN
        v_blob_body := true;
        IF NOT blob_present(v_tenant, v_body ->> 'hash') THEN
          RAISE EXCEPTION USING ERRCODE = 'MC707', MESSAGE = 'BLOB_MISSING',
            DETAIL = json_build_object('index', i, 'hash', v_body ->> 'hash')::text;
        END IF;
      END IF;
    END IF;

    v_outcome := NULL;
    v_differs := false;
    IF v_op = 'abandon_open' THEN
      -- d.
      v_count := 0;
      FOR v_entry IN SELECT id FROM entry WHERE run_id=p_run_id AND address=v_log AND state='open' ORDER BY seq LOOP
        UPDATE entry SET state='abandoned', abandoned_reason=e->>'reason' WHERE id=v_entry;
        v_changes := v_changes || jsonb_build_array(record_descriptor(v_entry));
        v_count := v_count+1;
      END LOOP;
      v_abandoned := v_abandoned + v_count;
      v_outcome := 'abandoned';
    ELSE
      v_k := 'sha256:' || encode(sha256(convert_to(v_log || chr(10) || v_key, 'UTF8')), 'hex');
      SELECT * INTO r FROM entry WHERE run_id = p_run_id AND key_hash = v_k FOR UPDATE;
      v_found := FOUND;
      IF v_found AND v_op = 'open' AND v_kind IN ('output_submitted','output_refused')
         AND r.kind IN ('output_submitted','output_refused')
         AND (r.facts->>'name' IS DISTINCT FROM e->'facts'->>'name'
              OR r.facts->>'request_hash' IS DISTINCT FROM e->'facts'->>'request_hash') THEN
        RAISE EXCEPTION USING ERRCODE = 'MCD01', MESSAGE = 'OUTPUT_KEY_CONFLICT',
          DETAIL = json_build_object('code','OUTPUT_KEY_CONFLICT','field','operation_id',
                                     'retryable',false,'operation_id',v_key)::text;
      END IF;
      IF v_found AND r.kind <> v_kind THEN
        RAISE EXCEPTION USING ERRCODE = 'MC703', MESSAGE = 'ENTRY_KIND_CONFLICT',
          DETAIL = json_build_object('index', i, 'key', v_key, 'kind', v_kind, 'stored_kind', r.kind)::text;
      END IF;
      IF NOT v_found AND v_op IN ('close', 'abandon') THEN
        RAISE EXCEPTION USING ERRCODE = 'MC704', MESSAGE = 'ENTRY_UNKNOWN',
          DETAIL = json_build_object('index', i, 'key', v_key)::text;
      END IF;

      IF v_op = 'open' THEN
        -- a.
        IF NOT v_found THEN
          v_seq := v_seq + 1;
          INSERT INTO entry (
            tenant_id, run_id, unit_address, attempt, session, sub, seq, key, key_hash, position, kind,
            kind_version, state, time, actor, facts, body_hash, body_size, body_media_type, body_inline,
            excerpt, not_kept, frames, uses, after_point, cause, trust, data_class, level, level_note, terms,
            filled_in, reopened, abandoned_reason, recorded_at)
          VALUES (
            v_tenant, p_run_id, p_unit_address, p_attempt, p_session, v_sub, v_seq, v_key, v_k, NULL, v_kind,
            (e ->> 'version')::integer, 'open', v_time, e -> 'actor', e -> 'facts',
            CASE WHEN v_has_body THEN v_body ->> 'hash' END,
            CASE WHEN v_has_body THEN (v_body ->> 'size')::bigint END,
            CASE WHEN v_has_body THEN v_body ->> 'media_type' END,
            v_inline,
            CASE WHEN v_has_body THEN v_body ->> 'excerpt' END,
            CASE WHEN v_has_body THEN (v_body ->> 'not_kept')::boolean ELSE false END,
            NULL, e -> 'uses', e ->> 'after_point', CASE WHEN jsonb_typeof(e -> 'cause') = 'object' THEN e -> 'cause' END,
            e ->> 'trust', NULL, e ->> 'level', e ->> 'level_note', e ->> 'terms',
            (e ->> 'filled_in')::boolean, 0, NULL, now())
          RETURNING id INTO v_id;

          v_opened := v_opened || jsonb_build_object(v_key, 0);
          IF v_blob_body THEN
            PERFORM use_blob(v_tenant, v_body ->> 'hash', 'entry', v_id::text);
          END IF;
          IF v_kind = 'model_call' THEN
            v_model := true;
          END IF;
          v_outcome := 'inserted';
        ELSIF r.state IN ('open', 'closed') THEN
          v_opened := v_opened || jsonb_build_object(v_key, r.reopened);
          v_outcome := 'repeat';
        ELSE
          -- abandoned: open the row again (R-07-17)
          UPDATE entry SET
            state = 'open', reopened = r.reopened + 1, abandoned_reason = NULL,
            kind_version = (e ->> 'version')::integer, time = v_time, actor = e -> 'actor', facts = e -> 'facts',
            body_hash = CASE WHEN v_has_body THEN v_body ->> 'hash' END,
            body_size = CASE WHEN v_has_body THEN (v_body ->> 'size')::bigint END,
            body_media_type = CASE WHEN v_has_body THEN v_body ->> 'media_type' END,
            body_inline = v_inline,
            excerpt = CASE WHEN v_has_body THEN v_body ->> 'excerpt' END,
            not_kept = CASE WHEN v_has_body THEN (v_body ->> 'not_kept')::boolean ELSE false END,
            uses = e -> 'uses', trust = e ->> 'trust', data_class = NULL,
            level = e ->> 'level', level_note = e ->> 'level_note', terms = e ->> 'terms',
            filled_in = (e ->> 'filled_in')::boolean,
            after_point = CASE WHEN coalesce(jsonb_typeof(e -> 'after_point'), 'null') = 'null' THEN r.after_point ELSE e ->> 'after_point' END,
            cause = CASE WHEN coalesce(jsonb_typeof(e -> 'cause'), 'null') = 'null' THEN r.cause ELSE e -> 'cause' END
          WHERE id = r.id;
          IF v_blob_body THEN
            PERFORM use_blob(v_tenant, v_body ->> 'hash', 'entry', r.id::text);
          END IF;
          v_opened := v_opened || jsonb_build_object(v_key, r.reopened + 1);
          v_outcome := 'reopened';
        END IF;
      ELSE
        -- b. and c.: c is e.reopened, or this batch's count for the key, or none
        v_c := CASE WHEN jsonb_typeof(e -> 'reopened') = 'number' THEN (e ->> 'reopened')::integer
                    ELSE (v_opened ->> v_key)::integer END;
        IF v_op = 'close' THEN
          IF r.state = 'open' AND v_c IS NOT DISTINCT FROM r.reopened THEN
            v_e_trust := e ->> 'trust';
            v_e_terms := e ->> 'terms';
            UPDATE entry SET
              state = 'closed',
              facts = r.facts || (e -> 'facts'),
              body_hash = CASE WHEN v_has_body THEN v_body ->> 'hash' ELSE body_hash END,
              body_size = CASE WHEN v_has_body THEN (v_body ->> 'size')::bigint ELSE body_size END,
              body_media_type = CASE WHEN v_has_body THEN v_body ->> 'media_type' ELSE body_media_type END,
              body_inline = CASE WHEN v_has_body THEN v_inline ELSE body_inline END,
              excerpt = CASE WHEN v_has_body THEN v_body ->> 'excerpt' ELSE excerpt END,
              not_kept = CASE WHEN v_has_body THEN (v_body ->> 'not_kept')::boolean ELSE not_kept END,
              trust = CASE WHEN v_e_trust = 'outside' THEN 'outside' ELSE trust END,
              terms = coalesce(v_e_terms, terms)
            WHERE id = r.id;
            IF v_blob_body THEN
              PERFORM use_blob(v_tenant, v_body ->> 'hash', 'entry', r.id::text);
            END IF;
            v_outcome := 'closed';
            IF v_kind IN ('output_submitted','output_refused','fault') THEN
              PERFORM mission_control.record_output_outcome(r.id);
            END IF;
          ELSIF r.state = 'closed' AND v_c IS NOT DISTINCT FROM r.reopened AND v_c IS NOT NULL THEN
            v_outcome := 'repeat';
            v_differs := v_has_body
              AND ((v_body ->> 'hash') IS DISTINCT FROM r.body_hash
                   OR (v_body ->> 'not_kept')::boolean IS DISTINCT FROM r.not_kept);
          ELSE
            v_outcome := 'stale';
          END IF;
        ELSE
          IF r.state = 'open' AND v_c IS NOT NULL AND v_c = r.reopened THEN
            UPDATE entry SET state = 'abandoned', abandoned_reason = e ->> 'reason' WHERE id = r.id;
            v_outcome := 'abandoned';
          ELSE
            v_outcome := 'stale';
          END IF;
        END IF;
      END IF;
      IF v_outcome IN ('inserted','reopened','closed','abandoned') THEN
        v_entry := CASE WHEN v_outcome='inserted' THEN v_id ELSE r.id END;
        v_change := record_descriptor(v_entry);
        IF v_outcome IN ('inserted','reopened') THEN
          v_change := v_change || jsonb_build_object('opened_filled',e->'filled_in');
        END IF;
        v_changes := v_changes || jsonb_build_array(v_change);
      END IF;
      IF NOT v_key = ANY (v_keys) THEN
        v_keys := v_keys || v_key;
        v_key_hashes := v_key_hashes || v_k;
      END IF;
    END IF;
    v_ops := v_ops || jsonb_build_array(jsonb_build_object(
      'index', i, 'key', v_key, 'outcome', v_outcome, 'differs', v_differs));
  END LOOP;

  -- 7. The alive mark, and the first model call (05; R-07-22). UNIT_UNKNOWN rises from it.
  PERFORM mark_alive(p_run_id, p_unit_address, p_attempt, v_model AND NOT v_had_model);

  -- Reserve the entire batch at commit. A retry or stale operation staged no change.
  IF jsonb_array_length(v_changes)>0 THEN
    v_first:=take_positions(p_run_id,jsonb_array_length(v_changes));
    INSERT INTO record_change(tenant_id,run_id,position,entry_id,address,descriptor,opened_filled,withdrawn_kinds)
      SELECT v_tenant,p_run_id,v_first+ordinal-1,(item->>'entry_id')::uuid,v_log,
             item-'opened_filled',(item->>'opened_filled')::boolean,
             -- Only a later batch can withdraw a fact already visible to a subscriber.
             CASE WHEN item ?| ARRAY['class','terms'] AND item->>'kind'<>'reasoning' THEN
               (SELECT array_agg(DISTINCT CASE WHEN old.descriptor->>'state'='open'
                                              THEN 'entry.opened' ELSE 'entry.closed' END)
                FROM record_change old WHERE old.entry_id=(item->>'entry_id')::uuid
                  AND old.tenant_id=v_tenant AND old.run_id=p_run_id
                  AND NOT old.descriptor ?| ARRAY['class','terms']) END
      FROM jsonb_array_elements(v_changes) WITH ORDINALITY changes(item,ordinal);
    UPDATE entry target SET position=opens.position
      FROM (SELECT entry_id,min(position) AS position FROM record_change
            WHERE run_id=p_run_id AND position>=v_first GROUP BY entry_id) opens
      WHERE target.id=opens.entry_id AND target.position IS NULL;
    PERFORM settle_model_usage(p_run_id,v_first,jsonb_array_length(v_changes));
  END IF;
  -- 8. The rows the batch names, in the order first named.
  SELECT coalesce(jsonb_agg(jsonb_build_object(
           'key', x.key, 'seq', x.seq, 'position', x.position, 'state', x.state, 'reopened', x.reopened)
           ORDER BY o.n), '[]')
  INTO v_rows
  FROM unnest(v_key_hashes) WITH ORDINALITY AS o(key_hash, n)
  JOIN entry x ON x.run_id = p_run_id AND x.key_hash = o.key_hash;

  INSERT INTO entry_batch (tenant_id, run_id, address, batch_id, batch_hash, reply, created_at)
  VALUES (v_tenant,p_run_id,v_log,p_batch_id,v_hash,jsonb_build_object(
    'batch_id',p_batch_id,'ops',v_ops,'entries',v_rows,'abandoned',v_abandoned),now())
  RETURNING reply INTO v_reply;

  -- 10.
  RETURN v_reply;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.append_entries FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.append_exit_events(p_tenant_id uuid, p_events jsonb) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_event jsonb;
  v_at timestamptz;
  v_count integer := 0;
  v_one integer;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF jsonb_typeof(p_events) IS DISTINCT FROM 'array' OR jsonb_array_length(p_events) NOT BETWEEN 1 AND 500 THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'events', DETAIL = '{}';
  END IF;
  FOR v_event IN SELECT value FROM jsonb_array_elements(p_events) LOOP
    IF jsonb_typeof(v_event) IS DISTINCT FROM 'object'
       OR (SELECT array_agg(k ORDER BY k COLLATE "C") FROM jsonb_object_keys(v_event) AS k)
          IS DISTINCT FROM ARRAY['at', 'fixture', 'host', 'id', 'outcome', 'sandbox_id', 'secrets']
       OR jsonb_typeof(v_event -> 'id') IS DISTINCT FROM 'string'
       OR (v_event ->> 'id') !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
       OR jsonb_typeof(v_event -> 'sandbox_id') IS DISTINCT FROM 'string'
       OR (v_event ->> 'sandbox_id') !~ '^mc-[0-9a-f]{32}$'
       OR jsonb_typeof(v_event -> 'at') IS DISTINCT FROM 'string'
       OR jsonb_typeof(v_event -> 'host') IS DISTINCT FROM 'string'
       OR char_length(v_event ->> 'host') > 253
       OR jsonb_typeof(v_event -> 'outcome') IS DISTINCT FROM 'string'
       OR (v_event ->> 'outcome') NOT IN ('keyed', 'host_not_granted', 'own_host', 'ceiling', 'private_address',
                                         'not_a_host', 'no_address', 'host_mismatch', 'port')
       OR jsonb_typeof(v_event -> 'secrets') IS DISTINCT FROM 'array'
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(v_event -> 'secrets') AS s(name)
                  WHERE jsonb_typeof(s.name) IS DISTINCT FROM 'string' OR (s.name #>> '{}') !~ '^[a-z][a-z0-9_]{0,63}$')
       OR ((v_event ->> 'outcome') <> 'keyed' AND jsonb_array_length(v_event -> 'secrets') > 0)
       OR jsonb_typeof(v_event -> 'fixture') IS DISTINCT FROM 'boolean' THEN
      RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'events', DETAIL = '{}';
    END IF;
    BEGIN
      v_at := (v_event ->> 'at')::timestamptz;
    EXCEPTION WHEN others THEN
      RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'events', DETAIL = '{}';
    END;
    IF NOT EXISTS (SELECT 1 FROM mission_control.sandbox
                   WHERE tenant_id = p_tenant_id AND id = v_event ->> 'sandbox_id') THEN
      RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'events', DETAIL = '{}';
    END IF;
  END LOOP;
  FOR v_event IN SELECT value FROM jsonb_array_elements(p_events) LOOP
    INSERT INTO mission_control.exit_event (tenant_id, id, sandbox_id, at, host, outcome, secrets, fixture)
    VALUES (p_tenant_id, (v_event ->> 'id')::uuid, v_event ->> 'sandbox_id', (v_event ->> 'at')::timestamptz,
      v_event ->> 'host', v_event ->> 'outcome',
      ARRAY(SELECT jsonb_array_elements_text(v_event -> 'secrets')), (v_event ->> 'fixture')::boolean)
    ON CONFLICT (id) DO NOTHING;
    GET DIAGNOSTICS v_one = ROW_COUNT;
    v_count := v_count + v_one;
  END LOOP;
  RETURN v_count;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.append_exit_events FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.apply_child_invocation(
  p_run_id uuid, p_parent text, p_attempt integer, p_session integer, p_actor text, p_call text,
  p_digest text, p_verb text, p_name text, p_fields jsonb
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  tenant uuid := mission_control.current_tenant();
  child mission_control.subagent_session%ROWTYPE;
  inv mission_control.subagent_invocation%ROWTYPE;
  result jsonb; pos bigint; slot_limit integer; env jsonb; profile jsonb;
  chosen text := p_name; serial integer := 1; request_ref text := p_fields->>'request_hash';
  reply_ref text := p_fields->>'reply_hash'; outcome text; generation integer;
BEGIN
  IF p_actor IS NULL OR p_call IS NULL OR length(p_call) NOT BETWEEN 1 AND 256 OR
     p_digest !~ '^sha256:[0-9a-f]{64}$' OR p_digest IS NULL THEN RETURN '{"error":"invalid_invocation"}'; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run_id,0));
  IF NOT EXISTS(SELECT 1 FROM mission_control.unit_attempt a WHERE a.run_id=p_run_id AND
     a.tenant_id=tenant AND a.address=p_parent AND a.attempt=p_attempt) THEN RETURN '{"error":"unknown_owner"}'; END IF;
  SELECT * INTO inv FROM mission_control.subagent_invocation i WHERE
    (i.run_id,i.parent,i.attempt,i.session,i.actor,i.call_id)=(p_run_id,p_parent,p_attempt,p_session,p_actor,p_call);
  IF FOUND THEN
    IF inv.digest<>p_digest THEN RETURN '{"error":"invocation_conflict"}'; END IF;
    RETURN inv.reply;
  END IF;
  IF NOT mission_control.steering_live(p_run_id,p_parent,p_attempt,p_session) THEN
    RETURN '{"error":"owner_stopped"}';
  END IF;
  IF p_actor<>'' AND (p_actor IS DISTINCT FROM p_name OR p_verb NOT IN ('begin','report','ask_back','fault')) THEN
    RETURN '{"error":"wrong_caller"}';
  END IF;
  IF p_actor='' AND p_verb IN ('begin','report','ask_back','fault') THEN RETURN '{"error":"wrong_caller"}'; END IF;
  IF (request_ref IS NOT NULL AND NOT mission_control.blob_present(tenant,request_ref)) OR
     (reply_ref IS NOT NULL AND NOT mission_control.blob_present(tenant,reply_ref)) THEN RETURN '{"error":"body_absent"}'; END IF;
  SELECT * INTO child FROM mission_control.subagent_session s WHERE
    (s.run_id,s.parent,s.attempt,s.session,s.name)=(p_run_id,p_parent,p_attempt,p_session,p_name) FOR UPDATE;
  IF p_verb IN ('spawn','native_spawn') THEN
    IF chosen IS NULL OR chosen !~ '^[a-z0-9][a-z0-9_-]{0,47}$' OR request_ref IS NULL THEN RETURN '{"error":"invalid_spawn"}'; END IF;
    SELECT c.graph::jsonb->'stages'->u.stage->'environment' INTO env
      FROM mission_control.effective_run_configuration c JOIN mission_control.unit u ON c.run_id=u.run_id
      WHERE c.run_id=p_run_id AND u.address=p_parent;
    env:=coalesce(env->'values',env);
    SELECT item INTO profile FROM jsonb_array_elements(env->'roster'->'value') item
      WHERE coalesce(item->>'name',split_part(split_part(item->>'use',':',2),'@',1))=p_fields->>'profile';
    IF profile IS NULL THEN RETURN '{"error":"SUBAGENT_UNKNOWN"}'; END IF;
    slot_limit := (env->'max_alive'->>'value')::integer;
    IF slot_limit IS NOT NULL AND slot_limit <= (SELECT count(*) FROM mission_control.subagent_session s
        WHERE (s.run_id,s.parent,s.attempt)=(p_run_id,p_parent,p_attempt)
        AND s.state<>'closed' AND (s.path='tool' OR s.state='running')) THEN
      result := '{"error":"SUBAGENT_CEILING"}';
    ELSE
      WHILE EXISTS(SELECT 1 FROM mission_control.subagent_session s WHERE
        (s.run_id,s.parent,s.attempt,s.session,s.name)=(p_run_id,p_parent,p_attempt,p_session,chosen)) LOOP
        serial:=serial+1; chosen:=p_name||'.'||serial;
      END LOOP;
      INSERT INTO mission_control.subagent_session(tenant_id,run_id,parent,attempt,session,name,profile,profile_hash,path,thread_id,state,exchange)
        VALUES(tenant,p_run_id,p_parent,p_attempt,p_session,chosen,p_fields->>'profile',p_fields->>'profile_hash',
          CASE WHEN p_verb='spawn' THEN 'tool' ELSE 'native' END,gen_random_uuid(),
          CASE WHEN p_verb='spawn' THEN 'requested' ELSE 'running' END,1) RETURNING * INTO child;
      INSERT INTO mission_control.subagent_exchange(tenant_id,run_id,parent,attempt,session,name,number,request_hash)
        VALUES(tenant,p_run_id,p_parent,p_attempt,p_session,chosen,1,request_ref);
    END IF;
  ELSIF p_verb='status' THEN
    SELECT coalesce(jsonb_agg(jsonb_build_object('name',s.name,'state',s.state,'exchange',s.exchange)
      ORDER BY s.created_at,s.name),'[]'::jsonb) INTO result FROM mission_control.subagent_session s
      WHERE (s.run_id,s.parent,s.attempt,s.session)=(p_run_id,p_parent,p_attempt,p_session)
        AND (NOT (p_fields ? 'names') OR (p_fields->'names') ? s.name);
  ELSIF p_verb='wait' THEN
    WITH pending AS (SELECT x.name,x.number FROM mission_control.subagent_exchange x
      WHERE (x.run_id,x.parent,x.attempt,x.session)=(p_run_id,p_parent,p_attempt,p_session)
        AND x.reply_kind IS NOT NULL AND x.consumed IS NULL
        AND (NOT (p_fields ? 'names') OR (p_fields->'names') ? x.name)
      ORDER BY x.delivered,x.name,x.number LIMIT 8), got AS (
      UPDATE mission_control.subagent_exchange e SET consumed=p_call FROM pending
      WHERE (e.run_id,e.parent,e.attempt,e.session,e.name,e.number)=
            (p_run_id,p_parent,p_attempt,p_session,pending.name,pending.number)
      RETURNING e.name,e.number,e.reply_kind,e.reply_hash,e.delivered)
    SELECT jsonb_build_object('replies',coalesce(jsonb_agg(jsonb_build_object('name',name,'exchange',number,
      'kind',reply_kind,'reply_hash',reply_hash) ORDER BY delivered,name,number),'[]'::jsonb),
      'timed_out',count(*)=0) INTO result FROM got;
    IF (result->>'timed_out')::boolean AND NOT coalesce((p_fields->>'timeout')::boolean,false) THEN RETURN result; END IF;
  ELSIF child.name IS NULL THEN result:='{"error":"SUBAGENT_UNKNOWN"}';
  ELSIF p_verb IN ('begin','report','ask_back','fault') AND
      (p_fields->>'exchange')::integer IS DISTINCT FROM child.exchange THEN result:='{"error":"stale_exchange"}';
  ELSIF p_verb='begin' AND child.path='tool' AND child.state IN ('requested','running') THEN
    UPDATE mission_control.subagent_session SET state='running' WHERE
        (run_id,parent,attempt,session,name)=(p_run_id,p_parent,p_attempt,p_session,chosen) RETURNING * INTO child;
  ELSIF p_verb IN ('report','ask_back','fault','interrupt','close') THEN
    IF p_verb='close' AND child.state='closed' THEN result:=jsonb_build_object('name',chosen,'state','closed','exchange',child.exchange);
    ELSIF p_verb <> 'close' AND child.state <> 'running' THEN result:='{"error":"stale_exchange"}';
    ELSE
      outcome:=CASE p_verb WHEN 'ask_back' THEN 'question' WHEN 'interrupt' THEN 'interrupted'
        WHEN 'close' THEN 'closed' ELSE p_verb END;
      IF outcome IN ('question','report') AND reply_ref IS NULL THEN RETURN '{"error":"body_absent"}'; END IF;
      pos:=mission_control.command_event(p_run_id,p_parent,p_attempt,'subagent.exchange_replied',
          jsonb_build_object('name',chosen,'exchange',child.exchange,'kind',outcome,'reply_hash',reply_ref));
      UPDATE mission_control.subagent_exchange SET reply_kind=outcome,reply_hash=reply_ref,delivered=pos
        WHERE (run_id,parent,attempt,session,name,number)=(p_run_id,p_parent,p_attempt,p_session,chosen,child.exchange)
        AND reply_kind IS NULL;
      UPDATE mission_control.subagent_session SET state=CASE outcome WHEN 'question' THEN 'waiting_caller'
        WHEN 'closed' THEN 'closed' ELSE 'finished' END WHERE
        (run_id,parent,attempt,session,name)=(p_run_id,p_parent,p_attempt,p_session,chosen) RETURNING * INTO child;
    END IF;
  ELSIF ((p_verb='resume' AND child.state='finished') OR (p_verb='send' AND child.state='waiting_caller'))
     AND child.path='tool' AND request_ref IS NOT NULL THEN
    UPDATE mission_control.subagent_session SET state='requested', exchange=exchange+1 WHERE
      (run_id,parent,attempt,session,name)=(p_run_id,p_parent,p_attempt,p_session,chosen) RETURNING * INTO child;
    INSERT INTO mission_control.subagent_exchange(tenant_id,run_id,parent,attempt,session,name,number,request_hash)
      VALUES(tenant,p_run_id,p_parent,p_attempt,p_session,chosen,child.exchange,request_ref);
  ELSE result:='{"error":"invalid_state"}'; END IF;
  IF result IS NULL THEN
    pos:=mission_control.command_event(p_run_id,p_parent,p_attempt,'subagent.'||p_verb,
      jsonb_build_object('name',chosen,'generation',p_session,'exchange',child.exchange,'state',child.state));
    result:=jsonb_build_object('name',chosen,'state',child.state,'exchange',child.exchange,
      'address',p_parent||'/attempt:'||p_attempt||'/session:'||p_session||'/sub:'||chosen,
      'thread_id',child.thread_id,'position',pos);
  END IF;
  INSERT INTO mission_control.subagent_invocation VALUES(tenant,p_run_id,p_parent,p_attempt,p_session,p_actor,p_call,p_digest,result);
  RETURN result;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.apply_child_invocation FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.apply_control_command(p_run_id uuid,p_address text,p_attempt integer,p_generation integer,p_actor uuid,p_operation text,p_request text,p_kind text,p_payload jsonb,p_digest text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE cmd mission_control.addressed_command%ROWTYPE; phase text; actor_kind text; pos bigint;
        stop_reply jsonb; child record; pause_key text; state text:='applied';
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  IF NOT (CASE WHEN p_kind='raise_budget' THEN mission_control.budget_authorized(p_run_id,p_actor,p_operation) ELSE mission_control.steering_authorized(p_run_id,p_actor,p_operation) END) THEN RETURN '{"state":"unavailable"}'; END IF;
  SELECT kind INTO actor_kind FROM mission_control.principal WHERE id=p_actor;
  IF actor_kind<>'person' AND p_kind IN ('stop','resume','raise_budget') THEN RETURN '{"state":"unavailable"}'; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('command:'||p_actor||':'||p_request,0));
  SELECT * INTO cmd FROM mission_control.addressed_command WHERE actor=p_actor AND request_id=p_request AND tenant_id=mission_control.current_tenant();
  IF FOUND THEN
    IF cmd.digest<>p_digest THEN RETURN '{"state":"MCF01"}'; END IF;
  ELSE
    SELECT status INTO phase FROM mission_control.run WHERE id=p_run_id FOR UPDATE;
    IF p_attempt<>0 OR p_generation<>1 OR phase NOT IN ('active','paused') OR (
       p_address<>'' AND NOT EXISTS(SELECT 1 FROM mission_control.unit WHERE run_id=p_run_id AND address=p_address)) OR EXISTS(
       SELECT 1 FROM mission_control.run_journal WHERE run_id=p_run_id AND event_type='run.stop_requested') THEN state:='stale';
    ELSIF p_kind='pause' AND EXISTS(SELECT 1 FROM mission_control.run_control_fence WHERE run_id=p_run_id AND prefix=p_address AND cleared IS NULL) THEN state:='stale';
    ELSIF p_kind='resume' AND EXISTS(
      SELECT 1 FROM mission_control.sandbox_handoff h WHERE h.run_id=p_run_id
        AND h.pause_ref=p_payload->>'pause_ref' AND h.phase NOT IN ('agent_in_control','closed')
        AND NOT (h.phase='attaching_return' AND h.actor=p_actor AND p_request='resume:'||h.id::text)
    ) THEN state:='stale';
    ELSIF p_kind='resume' AND NOT EXISTS(SELECT 1 FROM mission_control.run_control_fence WHERE run_id=p_run_id AND prefix=p_address AND cleared IS NULL AND pause_ref=p_payload->>'pause_ref') THEN state:='stale';
    ELSIF EXISTS(SELECT 1 FROM mission_control.run_prefix_stop f WHERE f.run_id=p_run_id AND (p_address=f.prefix OR starts_with(p_address,f.prefix||'/'))) THEN state:='stale';
    ELSIF p_kind='raise_budget' THEN
      state:=mission_control.increase_run_money(p_run_id,p_actor,p_operation,p_payload);
      IF state='unavailable' THEN RETURN '{"state":"unavailable"}'; END IF;
    END IF;
    pos:=mission_control.command_event(p_run_id,p_address,0,CASE WHEN state='applied' THEN 'command.accepted' ELSE 'command.refused' END,
         jsonb_build_object('actor',p_actor,'request_id',p_request,'digest',p_digest,'kind',p_kind,'generation',p_generation));
    INSERT INTO mission_control.addressed_command(tenant_id,run_id,address,attempt,generation,actor,request_id,kind,payload,digest,received,disposition,operation)
       VALUES(mission_control.current_tenant(),p_run_id,p_address,0,p_generation,p_actor,p_request,p_kind,p_payload,p_digest,pos,state,p_operation) RETURNING * INTO cmd;
    IF state='applied' THEN
      IF p_kind='raise_budget' THEN
        PERFORM mission_control.release_budget_waiters(p_run_id,p_actor,p_request,p_payload->'waiters');
      ELSIF p_kind='stop' AND p_address<>'' THEN
        UPDATE mission_control.budget_waiter w SET state=CASE WHEN w.expires_at<=statement_timestamp() THEN 'expired' ELSE 'stopped' END
          WHERE w.run_id=p_run_id AND w.state IN ('parked','released') AND (address=p_address OR starts_with(address,p_address||'/'));
        INSERT INTO mission_control.run_prefix_stop VALUES(mission_control.current_tenant(),p_run_id,p_address,pos);
        UPDATE mission_control.addressed_command SET disposition='stopped',boundary='stop:'||pos
          WHERE run_id=p_run_id AND disposition='accepted' AND (address=p_address OR starts_with(address,p_address||'/'));
        FOR child IN SELECT DISTINCT s.parent,s.attempt FROM mission_control.subagent_session s WHERE s.run_id=p_run_id
          AND s.state<>'closed' AND (s.parent=p_address OR starts_with(s.parent,p_address||'/')) LOOP
          PERFORM mission_control.close_subagent_sessions(p_run_id,child.parent,child.attempt);
        END LOOP;
        WITH RECURSIVE children(id) AS (
          SELECT callee_run_id FROM mission_control.stage_call WHERE run_id=p_run_id
            AND (address=p_address OR starts_with(address,p_address||'/')) AND released_at IS NULL
          UNION ALL SELECT c.callee_run_id FROM mission_control.stage_call c JOIN children p ON c.run_id=p.id WHERE c.released_at IS NULL
        ), stopped AS (
          UPDATE mission_control.stage_call SET cancel_requested=true WHERE callee_run_id IN (SELECT id FROM children)
            AND NOT cancel_requested RETURNING callee_run_id
        ) UPDATE mission_control.run_head SET hint=true,hint_set_at=now() WHERE run_id IN (SELECT callee_run_id FROM stopped);
      ELSIF p_kind='stop' THEN
        stop_reply:=mission_control.request_run_stop(p_run_id,p_actor);
        IF stop_reply IS NULL THEN RAISE EXCEPTION 'stop owner refused active scoped command'; END IF;
      END IF;
      pos:=mission_control.command_event(p_run_id,p_address,0,'command.applied',jsonb_build_object('actor',p_actor,'request_id',p_request,'digest',p_digest,'kind',p_kind));
      IF p_kind='pause' THEN
        pause_key:=p_actor::text||':'||p_request;
        INSERT INTO mission_control.run_control_fence VALUES(mission_control.current_tenant(),p_run_id,p_address,pause_key,pos,NULL);
        IF p_address='' THEN UPDATE mission_control.run SET status='paused' WHERE id=p_run_id; END IF;
      ELSIF p_kind='resume' THEN
        UPDATE mission_control.run_control_fence SET cleared=pos WHERE run_id=p_run_id AND prefix=p_address AND pause_ref=p_payload->>'pause_ref' AND cleared IS NULL;
        IF p_address='' THEN UPDATE mission_control.run SET status='active' WHERE id=p_run_id; END IF;
      END IF;
      UPDATE mission_control.addressed_command SET seen=pos,applied=pos,boundary='run:'||pos WHERE actor=p_actor AND request_id=p_request RETURNING * INTO cmd;
      UPDATE mission_control.run_head SET position=pos,hint=true,hint_set_at=now() WHERE run_id=p_run_id;
    END IF;
  END IF;
  RETURN jsonb_build_object('state',CASE WHEN cmd.disposition='stale' THEN 'MCF02' ELSE cmd.disposition END,'kind',cmd.kind,
     'request_id',cmd.request_id,'actor',cmd.actor,'digest',cmd.digest,'received',cmd.received,'seen',cmd.seen,'applied',cmd.applied,'boundary',cmd.boundary,
     'scopes',(SELECT coalesce(jsonb_agg(h.scope ORDER BY h.scope),'[]'::jsonb) FROM mission_control.run_head h
           WHERE h.run_id=p_run_id AND (p_address='' OR h.scope='' OR h.scope=p_address OR starts_with(p_address,h.scope||'/') OR starts_with(h.scope,p_address||'/'))),
     'pause_ref',CASE WHEN cmd.kind='pause' AND cmd.disposition='applied' THEN cmd.actor::text||':'||cmd.request_id END,
     'target',jsonb_build_object('run_id',p_run_id,'address',cmd.address,'attempt',cmd.attempt,'generation',cmd.generation));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.apply_control_command FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.apply_decisions(p_run_id uuid, p_scope text, p_tick_id uuid,
                                                p_loaded_position bigint, p_decisions jsonb, p_plans jsonb,
                                                p_record jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_t0 timestamptz;
  v_granted timestamptz;
  v_lock_wait_ms integer;
  v_work jsonb;
  v_head bigint;
  v_status text;
  v_result text;
  v_decisions jsonb := COALESCE(p_decisions->'decisions', '[]'::jsonb);
  v_results jsonb;
  v_admits jsonb;
  v_complete jsonb;
  v_body jsonb;
  v_ordinal integer;
  v_inserted boolean := false;
  v_listed jsonb;
  v_ended text;
  v_container jsonb;
  v_created jsonb := '[]'::jsonb;
BEGIN
  -- 1. The tick lock.
  v_t0 := clock_timestamp();
  IF p_decisions->>'scheduler' IN ('scheduler@3','scheduler@4') THEN
    PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run_id, 0));
  END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('tick:' || p_run_id || ':' || p_scope, 0));
  v_granted := clock_timestamp();
  v_lock_wait_ms := (extract(epoch FROM v_granted - v_t0) * 1000)::integer;
  -- 2. Idempotency: the stored reply.
  SELECT work INTO v_work FROM mission_control.tick_record WHERE tick_id = p_tick_id;
  IF FOUND THEN
    RETURN jsonb_set(v_work, '{repeated}', 'true'::jsonb);
  END IF;
  -- 3. Guard: the head, locked first.
  SELECT position INTO v_head FROM mission_control.run_head
   WHERE run_id = p_run_id AND scope = p_scope
   FOR UPDATE;
  IF FOUND AND p_decisions->>'scheduler' IN ('scheduler@3','scheduler@4') THEN
    SELECT max(position) INTO v_head FROM mission_control.run_head WHERE run_id=p_run_id;
  END IF;
  IF v_head IS NULL OR v_head IS DISTINCT FROM p_loaded_position THEN
    RAISE EXCEPTION USING ERRCODE = 'MC501', MESSAGE = 'HEAD_MOVED',
      DETAIL = json_build_object('run_id', p_run_id, 'scope', p_scope, 'loaded_position', p_loaded_position,
                                 'head', v_head)::text;
  END IF;
  -- 4. Guard: the run is active, or ended with no decision.
  SELECT status, result INTO v_status, v_result FROM mission_control.run WHERE id = p_run_id;
  IF NOT (v_status IS NOT DISTINCT FROM 'active' OR (v_status='paused' AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v_decisions) d WHERE d->>'kind'='admit'))
          OR (v_status IS NOT DISTINCT FROM 'ended' AND jsonb_array_length(v_decisions) = 0)) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC502', MESSAGE = 'RUN_NOT_ACTIVE',
      DETAIL = json_build_object('run_id', p_run_id, 'status', v_status,
                                 'decisions', jsonb_array_length(v_decisions))::text;
  END IF;
  -- 5. Guard: the kinds built at step 2, and the argument's size.
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(v_decisions) AS e
              WHERE (e->>'kind') IS NULL OR e->>'kind' NOT IN ('decide', 'skip', 'route', 'admit', 'complete')
                    AND NOT (p_decisions->>'scheduler' IN ('scheduler@3','scheduler@4') AND e->>'kind' IN ('expand','iterate'))) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC505', MESSAGE = 'DECISION_NOT_BUILT',
      DETAIL = json_build_object('run_id', p_run_id, 'kinds',
        (SELECT jsonb_agg(DISTINCT e->>'kind') FROM jsonb_array_elements(v_decisions) AS e))::text;
  END IF;
  IF octet_length(p_decisions::text) > 4194304 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC510', MESSAGE = 'JOURNAL_ROW_TOO_LARGE',
      DETAIL = json_build_object('run_id', p_run_id, 'bytes', octet_length(p_decisions::text))::text;
  END IF;
  -- 6. The writes of the decisions.
  SELECT COALESCE(jsonb_agg(e ORDER BY n), '[]'::jsonb) INTO v_results
    FROM jsonb_array_elements(v_decisions) WITH ORDINALITY AS t(e, n)
   WHERE e->>'kind' IN ('decide', 'skip', 'route');
  SELECT COALESCE(jsonb_agg(e ORDER BY n), '[]'::jsonb) INTO v_admits
    FROM jsonb_array_elements(v_decisions) WITH ORDINALITY AS t(e, n)
   WHERE e->>'kind' = 'admit';
  SELECT e INTO v_complete FROM jsonb_array_elements(v_decisions) WITH ORDINALITY AS t(e, n)
   WHERE e->>'kind' = 'complete' ORDER BY n LIMIT 1;
  IF p_decisions->>'scheduler' IN ('scheduler@3','scheduler@4') THEN
    FOR v_body IN SELECT jsonb_build_object('scope',u.scope,'rows',jsonb_agg(e ORDER BY n))
      FROM jsonb_array_elements(v_results) WITH ORDINALITY AS d(e,n) JOIN mission_control.unit u
      ON u.run_id=p_run_id AND u.address=coalesce(e->>'address', e->>'upstream') GROUP BY u.scope LOOP
      PERFORM mission_control.decide_results(p_run_id,v_body->>'scope',v_body->'rows');
    END LOOP;
  ELSE
    PERFORM mission_control.decide_results(p_run_id, p_scope, v_results);
  END IF;
  FOR v_container IN SELECT e FROM jsonb_array_elements(v_decisions) AS e
      WHERE e->>'kind' IN ('expand','iterate') LOOP
    UPDATE mission_control.unit SET expansion=v_container->'expansion', updated_at=now()
      WHERE run_id=p_run_id AND scope=p_scope AND address=v_container->>'container' AND status='ready'
        AND (v_container->>'kind'='iterate' OR expansion IS NULL);
    IF NOT FOUND THEN
      RAISE EXCEPTION USING ERRCODE='MC511', MESSAGE='DECISION_CONFLICT';
    END IF;
    INSERT INTO mission_control.unit
      (tenant_id,run_id,address,stage,kind,parent,scope,product_hash,configuration_hash,item,
       status,held,attempt,wait_reason,updated_at)
      SELECT mission_control.current_tenant(),p_run_id,u->>'address',u->>'stage',u->>'kind',
        u->>'parent',coalesce(u->>'scope',p_scope),coalesce(u->>'product_hash',c.graph_hash),
        coalesce(u->>'configuration_hash',c.stage_configurations->>(u->>'stage')),u->'item',
        'blocked',false,0,'upstream',now()
      FROM jsonb_array_elements(v_container->'units') u CROSS JOIN mission_control.effective_run_configuration c
      WHERE c.run_id=p_run_id;
    v_created := v_created || (v_container->'units');
    INSERT INTO mission_control.run_head(tenant_id,run_id,scope,position,hint,hint_set_at)
      SELECT mission_control.current_tenant(),p_run_id,s,0,true,now()
      FROM jsonb_array_elements_text(coalesce(v_container->'scopes','[]'::jsonb)) s;
  END LOOP;
  IF jsonb_array_length(v_created)>0 THEN PERFORM mission_control.link_fork_heads(p_run_id); END IF;
  PERFORM mission_control.admit_units(p_run_id, p_scope, v_admits, p_plans);
  -- 7. The tick's decision row, when the decision set is not empty.
  IF jsonb_array_length(v_decisions) > 0 THEN
    v_body := jsonb_build_object(
      'created', v_created,
      'decisions', v_decisions,
      'plans', (SELECT COALESCE(jsonb_agg(jsonb_build_object('address', p->'address', 'attempt', p->'attempt',
                                                             'plan_hash', p->'plan_hash') ORDER BY n), '[]'::jsonb)
                  FROM jsonb_array_elements(COALESCE(p_plans, '[]'::jsonb)) WITH ORDINALITY AS t(p, n)),
      'next_wake', p_decisions->'next_wake',
      'more', p_decisions->'more');
    SELECT COALESCE(max(ordinal), 0) + 1 INTO v_ordinal FROM mission_control.run_journal
     WHERE run_id = p_run_id AND tx = txid_current();
    INSERT INTO mission_control.run_journal (tenant_id, run_id, tx, ordinal, position, kind, scope, source,
                                             tick_id, loaded_position, scheduler, body, body_hash, at)
    VALUES (mission_control.current_tenant(), p_run_id, txid_current(), v_ordinal, NULL, 'decision', p_scope,
            'tick', p_tick_id, p_loaded_position, p_decisions->>'scheduler', v_body,
            'sha256:' || encode(sha256(convert_to(v_body::text, 'UTF8')), 'hex'), now());
    v_inserted := true;
  END IF;
  -- 8. The work list, and the tick record.
  v_listed := mission_control.outstanding_work(p_run_id, p_scope, (p_decisions->>'silence_bound_s')::integer,
                                               v_complete IS NOT NULL);
  v_ended := CASE WHEN v_complete IS NOT NULL THEN v_complete->>'result'
                  WHEN v_status = 'ended' THEN v_result
                  ELSE NULL END;
  v_work := jsonb_build_object('start', v_listed->'start', 'cancel', v_listed->'cancel', 'ended', v_ended,
                               'next_wake', p_record->'next_wake', 'more', COALESCE(p_decisions->'more', 'false'),
                               'repeated', false);
  IF p_decisions->>'scheduler' IN ('scheduler@3','scheduler@4') THEN
    v_work := v_work || jsonb_build_object('scopes',(
      SELECT coalesce(jsonb_agg(h.scope ORDER BY h.scope),'[]'::jsonb)
      FROM mission_control.run_head h JOIN mission_control.unit u ON u.run_id=h.run_id
        AND u.address=regexp_replace(h.scope,'/scope:[0-9]+$','')
      WHERE h.run_id=p_run_id AND u.scope=p_scope AND h.ticked_at IS NULL
    ));
    IF p_scope<>'' AND NOT EXISTS (SELECT 1 FROM mission_control.unit u
      WHERE u.run_id=p_run_id AND u.scope=p_scope AND (u.held OR u.status NOT IN
      ('accepted','failed','rejected','cancelled','skipped','invalidated'))) THEN
      v_work := v_work || jsonb_build_object('ended','completed');
    END IF;
  END IF;
  INSERT INTO mission_control.tick_record (tenant_id, tick_id, run_id, scope, loaded_position, woke, started_at,
                                           lock_wait_ms, load_ms, step_ms, apply_ms, units_loaded, decided,
                                           admitted, starts_listed, cancels_listed, head_moved, work)
  VALUES (mission_control.current_tenant(), p_tick_id, p_run_id, p_scope, p_loaded_position,
          ARRAY(SELECT jsonb_array_elements_text(COALESCE(p_record->'woke', '[]'::jsonb))),
          (p_record->>'started_at')::timestamptz, v_lock_wait_ms,
          (p_record->>'load_ms')::integer, (p_record->>'step_ms')::integer,
          (extract(epoch FROM clock_timestamp() - v_granted) * 1000)::integer,
          (p_record->>'units_loaded')::integer, jsonb_array_length(v_decisions), jsonb_array_length(v_admits),
          jsonb_array_length(v_listed->'start'), jsonb_array_length(v_listed->'cancel'),
          (p_record->>'head_moved')::integer, v_work);
  -- 9. The run's end, after the unit_attempt rows, immediately before the last statement.
  IF v_complete IS NOT NULL THEN
    PERFORM mission_control.complete_run(p_run_id, v_complete->>'result', (v_complete->>'accepted')::boolean);
  END IF;
  -- 10. The last statement: number the transaction's rows of the run and move the head.
  IF v_inserted THEN
    WITH pending AS (
      SELECT j.tx, j.ordinal, row_number() OVER (ORDER BY j.ordinal) AS n
        FROM mission_control.run_journal j
       WHERE j.run_id = p_run_id AND j.tx = txid_current() AND j.position IS NULL
    ), taken AS (
      SELECT mission_control.take_positions(p_run_id, (SELECT count(*)::integer FROM pending)) AS first
    ), numbered AS (
      UPDATE mission_control.run_journal j
         SET position = taken.first + pending.n - 1
        FROM pending, taken
       WHERE j.run_id = p_run_id AND j.tx = pending.tx AND j.ordinal = pending.ordinal
      RETURNING j.position, j.kind, j.scope
    )
    UPDATE mission_control.run_head h
       SET position = (SELECT max(numbered.position) FROM numbered
                        WHERE numbered.kind = 'decision' AND numbered.scope = p_scope),
           ticked_at = now()
     WHERE h.run_id = p_run_id AND h.scope = p_scope;
  END IF;
  IF v_complete IS NOT NULL AND v_complete ? 'reviewed_exports' THEN
    PERFORM mission_control.freeze_export_selections(p_run_id, v_complete);
  END IF;
  RETURN v_work;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.apply_decisions FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.apply_request_answer(p_request_ref uuid, p_version integer, p_actor uuid, p_choice text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE q mission_control.stage_request%ROWTYPE; pos bigint; origin uuid; prefix text; active boolean;
  run_state text; terminal boolean; target jsonb := '{}'::jsonb;
BEGIN
  SELECT s.run_id,s.request_kind='terminal_hold',u.scope INTO origin,terminal,prefix
    FROM mission_control.stage_request s
    JOIN mission_control.unit u ON u.run_id=s.run_id AND u.address=s.address
    JOIN mission_control.principal p
    ON p.id=s.reviewer AND p.tenant_id=s.tenant_id AND p.kind='person'
   WHERE s.request_kind<>'budget' AND s.request_ref=p_request_ref AND s.reviewer=p_actor AND s.tenant_id=mission_control.current_tenant()
     AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now());
  IF NOT FOUND THEN RETURN jsonb_build_object('state','unavailable'); END IF;
  IF terminal THEN
    PERFORM pg_advisory_xact_lock(hashtextextended('tick:'||origin||':'||prefix,0));
    PERFORM 1 FROM mission_control.run_head WHERE run_id=origin AND scope=prefix FOR UPDATE;
    target := jsonb_build_object('wake',jsonb_build_object('run_id',origin,'scope',prefix));
  END IF;
  SELECT status INTO run_state FROM mission_control.run WHERE id=origin FOR UPDATE;
  SELECT * INTO STRICT q FROM mission_control.stage_request WHERE request_ref=p_request_ref FOR UPDATE;
  IF p_version<>q.version OR NOT (q.choices ? p_choice) THEN RETURN jsonb_build_object('state','refused'); END IF;
  IF q.answer_ref IS NOT NULL THEN
    IF q.choice<>p_choice THEN RETURN jsonb_build_object('state','already_decided'); END IF;
    RETURN jsonb_build_object('state','answered','answer_ref',q.answer_ref,'position',q.position) || target;
  END IF;
  SELECT u.scope, u.attempt=q.attempt AND CASE WHEN q.request_kind='terminal_hold'
     THEN run_state IN ('active','paused') AND a.decided_at IS NOT NULL AND u.wait_reason='person'
          AND ((u.status='rejected' AND u.held) OR (u.status='waiting' AND u.wait_detail='fault'))
     ELSE u.status='running' AND a.settled_at IS NULL END INTO prefix,active
    FROM mission_control.unit u JOIN mission_control.unit_attempt a ON a.run_id=u.run_id AND a.address=u.address AND a.attempt=q.attempt
   WHERE u.run_id=q.run_id AND u.address=q.address FOR UPDATE OF u,a;
  IF active IS DISTINCT FROM true THEN RETURN jsonb_build_object('state','stale'); END IF;
  q.answer_ref := gen_random_uuid();
  IF q.request_kind='terminal_hold' THEN
    IF p_choice <> 'final_fail' THEN RETURN jsonb_build_object('state','refused'); END IF;
    UPDATE mission_control.unit SET status='failed', held=false, wait_reason=NULL, wait_detail=NULL,
      updated_at=now() WHERE run_id=q.run_id AND address=q.address AND attempt=q.attempt;
    PERFORM mission_control.append_event(q.run_id,prefix,'stage.failed',q.address,q.attempt,
      jsonb_build_object('request_ref',q.request_ref,'answer_ref',q.answer_ref,'actor',p_actor));
    pos := mission_control.take_positions(q.run_id,1);
    UPDATE mission_control.run_journal SET position=pos WHERE run_id=q.run_id AND tx=txid_current()
      AND position IS NULL AND event_type='stage.failed';
  END IF;
  PERFORM mission_control.append_event(q.run_id,prefix,'request.answered',q.address,q.attempt,
    jsonb_build_object('request_ref',q.request_ref,'answer_ref',q.answer_ref,'actor',p_actor,'basis','direct_person','version',q.version));
  pos := mission_control.take_positions(q.run_id,1);
  UPDATE mission_control.run_journal SET position=pos WHERE run_id=q.run_id AND tx=txid_current() AND position IS NULL AND event_type='request.answered';
  UPDATE mission_control.stage_request SET choice=p_choice, answered_by=p_actor, position=pos, answer_ref=q.answer_ref WHERE request_ref=q.request_ref;
  IF terminal THEN
    UPDATE mission_control.run_head SET position=pos,hint=true,hint_set_at=now()
      WHERE run_id=origin AND scope=prefix;
  END IF;
  RETURN jsonb_build_object('state','answered','answer_ref',q.answer_ref,'position',pos) || target;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.apply_request_answer FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.approval_effective_state(p_kind text, p_state text, p_lapses_at timestamptz, p_at timestamptz) RETURNS text
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF ((p_kind = 'one_start' AND p_state IN ('pending', 'approved'))
      OR (p_kind = 'standing' AND p_state IN ('pending', 'active')))
     AND p_at >= p_lapses_at THEN
    RETURN 'lapsed';
  END IF;
  RETURN p_state;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.approval_effective_state FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.approve_item_definitions(p_tenant_id uuid, p_ref text, p_tool_definitions jsonb, p_definitions_hash text, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.catalog_item%ROWTYPE;
  v_changed boolean;
  v_generation text;
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF p_ref IS NULL OR p_ref !~ '^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]{0,127}@(0|[1-9][0-9]*|[0-9]+[a-z][0-9a-z]*)(\.(0|[1-9][0-9]*|[0-9a-z]*[a-z][0-9a-z]*))*$' OR char_length(split_part(p_ref, '@', 2)) > 64 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'ref', 'ref', p_ref)::text;
  END IF;
    IF jsonb_typeof(p_tool_definitions) IS DISTINCT FROM 'array' OR p_definitions_hash IS NULL
       OR p_definitions_hash !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'definitions', 'ref', p_ref)::text;
    END IF;
    IF EXISTS (SELECT FROM jsonb_array_elements(p_tool_definitions) d
       WHERE CASE WHEN jsonb_typeof(d) <> 'object' THEN true ELSE
         d - ARRAY['name', 'description', 'input_schema'] <> '{}'::jsonb
         OR jsonb_typeof(d->'name') IS DISTINCT FROM 'string' OR jsonb_typeof(d->'description') IS DISTINCT FROM 'string'
         OR jsonb_typeof(d->'input_schema') IS DISTINCT FROM 'object' END) THEN
      RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'definitions', 'ref', p_ref)::text;
    END IF;
  IF num_nonnulls(p_operation, p_audit_id, p_subject_id, p_actor_chain, p_authority, p_request_id) <> 6 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'act', DETAIL = '{"reason":"act"}';
  END IF;
  SELECT * INTO v_row FROM mission_control.catalog_item WHERE tenant_id = p_tenant_id AND ref = p_ref FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC803', MESSAGE = 'ITEM_NOT_FOUND', DETAIL = json_build_object('ref', p_ref)::text;
  END IF;
  IF v_row.kind <> 'mcp_server' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC805', MESSAGE = 'ITEM_KIND_MISMATCH', DETAIL = json_build_object('ref', p_ref, 'kind', v_row.kind)::text;
  END IF;
  IF v_row.state = 'revoked' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC804', MESSAGE = 'ITEM_STATE_REFUSED',
      DETAIL = json_build_object('ref', p_ref, 'from', v_row.state, 'to', v_row.state)::text;
  END IF;
  v_changed := v_row.definitions_hash IS DISTINCT FROM p_definitions_hash;
  IF v_changed THEN
    UPDATE mission_control.catalog_item SET tool_definitions = p_tool_definitions,
      definitions_hash = p_definitions_hash, definitions_changed_at = now(), definitions_changed_by = p_subject_id
      WHERE tenant_id = p_tenant_id AND ref = p_ref;
    PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
        p_authority, NULL, NULL, NULL, 'definitions_approved', jsonb_build_object('ref', p_ref, 'definitions_hash', p_definitions_hash), NULL);
    v_generation := mission_control.bump_catalog_generation(p_tenant_id)::text;
  ELSE
    v_generation := coalesce((SELECT generation FROM mission_control.catalog_head WHERE tenant_id = p_tenant_id), 0)::text;
  END IF;
  RETURN jsonb_build_object('ref', p_ref, 'definitions_hash', p_definitions_hash, 'generation', v_generation, 'changed', v_changed);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.approve_item_definitions FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.archive_secret(p_tenant_id uuid, p_name text, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_state text;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF p_name IS NULL OR p_name !~ '^[a-z][a-z0-9_]{0,63}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'name')::text;
  END IF;
  IF p_operation IS NULL OR p_audit_id IS NULL OR p_subject_id IS NULL OR p_actor_chain IS NULL OR p_authority IS NULL
     OR p_request_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'act', DETAIL = '{}';
  END IF;
  SELECT state INTO v_state FROM mission_control.secret
  WHERE tenant_id = p_tenant_id AND name = p_name FOR UPDATE;
  IF v_state IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA02', MESSAGE = 'SECRET_NOT_FOUND',
      DETAIL = json_build_object('name', p_name)::text;
  END IF;
  -- A repeat writes nothing.
  IF v_state = 'active' THEN
    UPDATE mission_control.secret
    SET state = 'archived', sealed = NULL, key_id = NULL, changed_at = now(), changed_by = p_subject_id
    WHERE tenant_id = p_tenant_id AND name = p_name;
    PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id,
      p_actor_chain, p_authority, NULL, NULL, NULL, 'secret_archived', jsonb_build_object('name', p_name), NULL);
  END IF;
  RETURN jsonb_build_object('name', p_name, 'state', 'archived');
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.archive_secret FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.cancel_covered_call(p_run_id uuid,p_address text,p_attempt integer)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE child uuid;
BEGIN
  PERFORM 1 FROM mission_control.run WHERE id=p_run_id AND tenant_id=mission_control.current_tenant() FOR UPDATE;
  UPDATE mission_control.stage_call s SET cancel_requested=true
    WHERE s.run_id=p_run_id AND s.address=p_address AND s.attempt=p_attempt
      AND EXISTS (SELECT 1 FROM mission_control.unit u WHERE u.run_id=p_run_id
        AND u.address=p_address AND (u.status='cancelled' OR u.attempt>p_attempt))
    RETURNING callee_run_id INTO child;
  IF child IS NOT NULL THEN
    UPDATE mission_control.run_head SET hint=true,hint_set_at=now() WHERE run_id=child;
  END IF;
  RETURN child;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.cancel_covered_call FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.catalog_describe(p_tenant_id uuid, p_principal_id uuid, p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_head text;
  v_missing jsonb;
  v_offset integer := coalesce((p_request->>'offset')::integer, 0);
  v_children integer := coalesce((p_request->>'children_offset')::integer, 0);
BEGIN
  v_head := mission_control.read_catalog_items(p_tenant_id, p_principal_id, ARRAY[]::text[])->>'generation';
  IF v_offset < 0 OR v_children < 0 OR p_request->>'ref' IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"after"}';
  END IF;
  v_missing := mission_control.catalog_search_missing(p_tenant_id, p_principal_id);
  IF v_missing IS NOT NULL THEN
    RETURN jsonb_build_object('missing', v_missing);
  END IF;
  RETURN jsonb_build_object('generation', v_head, 'reply', (WITH visible AS MATERIALIZED (
    SELECT d.* FROM mission_control.catalog_item i
    JOIN mission_control.catalog_search_doc d ON d.tenant_id = i.tenant_id AND d.item_ref = i.ref
      AND d.hash = i.hash AND d.definitions_hash IS NOT DISTINCT FROM i.definitions_hash
    WHERE i.tenant_id = p_tenant_id AND i.state = 'active' AND i.admitted AND i.runnable
      AND mission_control.catalog_item_granted(p_tenant_id, p_principal_id, i.kind, i.item)
      AND (d.doc_ref = p_request->>'ref' OR d.parent_ref = p_request->>'ref')
  )
  SELECT jsonb_build_object(
    'doc', jsonb_build_object('ref', v.doc_ref, 'item', v.item_ref, 'parent', v.parent_ref,
      'family', v.family, 'kind', v.kind, 'title', v.title, 'summary', v.summary, 'hash', v.hash,
      'definitions_hash', v.definitions_hash, 'facets', v.facets - 'title_key'),
    'body', substr(v.body, v_offset + 1, 2000),
    'length', length(v.body),
    'children_total', (SELECT count(*) FROM visible c WHERE c.parent_ref = v.doc_ref),
    'children', coalesce((SELECT jsonb_agg(jsonb_build_object('ref', c.doc_ref, 'family', c.family,
        'kind', c.kind, 'title', c.title, 'summary', left(c.summary, 160)) ORDER BY c.doc_ref COLLATE "C")
      FROM (SELECT * FROM visible c WHERE c.parent_ref = v.doc_ref ORDER BY c.doc_ref COLLATE "C"
        OFFSET v_children LIMIT 20) c), '[]'::jsonb))
  FROM visible v WHERE v.doc_ref = p_request->>'ref'));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.catalog_describe FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.catalog_find(p_tenant_id uuid, p_principal_id uuid, p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_head text;
  v_missing jsonb;
  v_reply jsonb;
  v_limit integer := coalesce((p_request->>'limit')::integer, 10);
  v_group text := coalesce(p_request->>'group', 'none');
  v_collapse boolean := coalesce((p_request->>'collapse')::boolean, true);
  v_browse boolean := coalesce((p_request->>'browse')::boolean, false);
  v_and tsquery;
  v_or tsquery;
  v_q tsquery;
  v_term text;
  v_parts text[] := ARRAY[]::text[];
BEGIN
  v_head := mission_control.read_catalog_items(p_tenant_id, p_principal_id, ARRAY[]::text[])->>'generation';
  IF v_limit NOT BETWEEN 1 AND 10 OR v_group NOT IN ('none', 'item')
    OR jsonb_typeof(coalesce(p_request->'terms', '[]'::jsonb)) <> 'array'
    OR jsonb_array_length(coalesce(p_request->'terms', '[]'::jsonb)) > 32 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"limit"}';
  END IF;
  v_missing := mission_control.catalog_search_missing(p_tenant_id, p_principal_id);
  IF v_missing IS NOT NULL THEN
    RETURN jsonb_build_object('missing', v_missing);
  END IF;
  -- Each word matches as a prefix of a stemmed lexeme; a word that is only punctuation or a stop
  -- word adds nothing. `v_and` needs every word, `v_or` any.
  FOR v_term IN SELECT regexp_replace(t, '[^[:alnum:]]', '', 'g')
      FROM jsonb_array_elements_text(coalesce(p_request->'terms', '[]'::jsonb)) t LOOP
    CONTINUE WHEN v_term = '';
    v_q := to_tsquery('english'::regconfig, v_term || ':*');
    CONTINUE WHEN numnode(v_q) = 0;  -- a stop word: neither a lexeme nor a part of a word
    IF char_length(v_term) >= 3 THEN
      v_parts := v_parts || lower(v_term);
    END IF;
    v_and := CASE WHEN v_and IS NULL THEN v_q ELSE v_and && v_q END;
    v_or := CASE WHEN v_or IS NULL THEN v_q ELSE v_or || v_q END;
  END LOOP;
  WITH visible AS MATERIALIZED (
    SELECT d.* FROM mission_control.catalog_item i
    JOIN mission_control.catalog_search_doc d ON d.tenant_id = i.tenant_id AND d.item_ref = i.ref
      AND d.hash = i.hash AND d.definitions_hash IS NOT DISTINCT FROM i.definitions_hash
    WHERE i.tenant_id = p_tenant_id AND i.state = 'active' AND i.admitted AND i.runnable
      AND mission_control.catalog_item_granted(p_tenant_id, p_principal_id, i.kind, i.item)
  ), filtered AS (
    SELECT v.* FROM visible v
    WHERE (p_request->'families' IS NULL OR jsonb_typeof(p_request->'families') = 'null'
        OR p_request->'families' ? v.family)
      AND (p_request->'kinds' IS NULL OR jsonb_typeof(p_request->'kinds') = 'null'
        OR p_request->'kinds' ? v.kind)
      AND (p_request->>'collection' IS NULL OR v.facets->>'collection' = p_request->>'collection')
      AND (p_request->>'provider' IS NULL OR v.facets->>'provider' = p_request->>'provider')
      AND (p_request->>'server' IS NULL OR (v.kind = 'tool' AND v.parent_ref = p_request->>'server'))
      AND (p_request->>'uses' IS NULL OR v.facets->'uses' ? (p_request->>'uses'))
  ), scored AS (
    SELECT f.*,
      CASE WHEN lower(f.doc_ref) = p_request->>'fold' THEN 5
        WHEN coalesce(p_request->>'normal', '') <> '' AND f.facets->>'title_key' = p_request->>'normal' THEN 4
        WHEN v_and IS NOT NULL AND f.terms @@ v_and THEN 3
        WHEN v_or IS NOT NULL AND f.terms @@ v_or THEN 2
        WHEN v_browse THEN 1
        WHEN cardinality(v_parts) > 0 AND EXISTS (SELECT FROM unnest(v_parts) w
          WHERE strpos(lower(f.title || ' ' || f.summary || ' ' || f.keywords), w) > 0) THEN 1
        ELSE 0 END AS score,
      CASE WHEN v_or IS NULL THEN 0 ELSE ts_rank_cd(f.terms, v_or, 1) END AS rank
    FROM filtered f
  ), matched AS (
    SELECT s.*, count(*) OVER (PARTITION BY s.item_ref) AS hits,
      row_number() OVER (PARTITION BY s.item_ref ORDER BY s.score DESC, s.rank DESC, s.doc_ref COLLATE "C") AS in_item
    FROM scored s WHERE s.score > 0
  ), grouped AS (
    SELECT m.*, row_number() OVER (PARTITION BY m.facets->>'collection'
      ORDER BY m.score DESC, m.rank DESC, m.doc_ref COLLATE "C") AS in_collection
    FROM matched m WHERE v_group = 'none' OR m.in_item = 1
  ), shown AS (
    SELECT g.* FROM grouped g
    WHERE NOT v_collapse OR g.facets->>'collection' IS NULL OR g.in_collection <= 3
  ), ordered AS (
    SELECT sh.*, CASE sh.score WHEN 5 THEN 'exact ref' WHEN 4 THEN 'exact title'
        WHEN 3 THEN 'all words' WHEN 2 THEN 'some words'
        WHEN 1 THEN CASE WHEN v_browse THEN 'browse' ELSE 'inside a word' END END AS basis,
      row_number() OVER (ORDER BY sh.score DESC, sh.rank DESC, sh.doc_ref COLLATE "C") AS n
    FROM shown sh
  ), anchor AS (
    SELECT CASE WHEN p_request->>'after' IS NULL THEN 0 ELSE
      (SELECT o.n FROM ordered o WHERE encode(sha256(convert_to((p_request->>'prefix')
        || to_json(o.doc_ref)::text || ']', 'UTF8')), 'hex') = p_request->>'after') END AS pos
  ), page AS (
    SELECT o.* FROM ordered o, anchor a WHERE o.n > a.pos ORDER BY o.n LIMIT v_limit
  )
  SELECT jsonb_build_object(
    'total', (SELECT count(*) FROM ordered),
    'start', (SELECT pos FROM anchor),
    'rows', coalesce((SELECT jsonb_agg(jsonb_build_object('ref', p.doc_ref, 'item', p.item_ref,
        'parent', p.parent_ref, 'family', p.family, 'kind', p.kind, 'title', p.title,
        'summary', left(p.summary, 300), 'basis', p.basis, 'hash', p.hash,
        'definitions_hash', p.definitions_hash, 'hits', CASE WHEN v_group = 'item' THEN p.hits ELSE 1 END,
        'collection', p.facets->>'collection') ORDER BY p.n) FROM page p), '[]'::jsonb),
    'counts', coalesce((SELECT jsonb_agg(jsonb_build_object('family', family, 'kind', kind, 'count', c)
        ORDER BY family COLLATE "C", kind COLLATE "C")
      FROM (SELECT family, kind, count(*) AS c FROM matched GROUP BY 1, 2) k), '[]'::jsonb),
    'collapsed', coalesce((SELECT jsonb_agg(jsonb_build_object('collection', collection, 'more', c)
        ORDER BY collection COLLATE "C")
      FROM (SELECT facets->>'collection' AS collection, count(*) AS c FROM grouped
        WHERE v_collapse AND facets->>'collection' IS NOT NULL AND in_collection > 3 GROUP BY 1) h), '[]'::jsonb))
  INTO v_reply;
  RETURN jsonb_build_object('generation', v_head, 'reply', v_reply);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.catalog_find FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.catalog_item_granted(p_tenant_id uuid, p_principal_id uuid, p_kind text, p_item text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
SELECT EXISTS (
  SELECT FROM mission_control.principal p
  WHERE p_tenant_id = mission_control.current_tenant() AND p.tenant_id = p_tenant_id AND p.id = p_principal_id
    AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at > now())
    AND (p.catalog_items IS NULL OR p_kind || ':' || p_item = ANY(p.catalog_items))
);
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.catalog_item_granted FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.catalog_orient(p_tenant_id uuid, p_principal_id uuid, p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_head text;
  v_missing jsonb;
BEGIN
  v_head := mission_control.read_catalog_items(p_tenant_id, p_principal_id, ARRAY[]::text[])->>'generation';
  v_missing := mission_control.catalog_search_missing(p_tenant_id, p_principal_id);
  IF v_missing IS NOT NULL THEN
    RETURN jsonb_build_object('missing', v_missing);
  END IF;
  RETURN (WITH visible AS MATERIALIZED (
    SELECT d.family, d.kind, d.parent_ref, d.facets FROM mission_control.catalog_item i
    JOIN mission_control.catalog_search_doc d ON d.tenant_id = i.tenant_id AND d.item_ref = i.ref
      AND d.hash = i.hash AND d.definitions_hash IS NOT DISTINCT FROM i.definitions_hash
    WHERE i.tenant_id = p_tenant_id AND i.state = 'active' AND i.admitted AND i.runnable
      AND mission_control.catalog_item_granted(p_tenant_id, p_principal_id, i.kind, i.item)
  )
  SELECT jsonb_build_object('generation', v_head, 'reply', jsonb_build_object(
    'kinds', coalesce((SELECT jsonb_agg(jsonb_build_object('family', family, 'kind', kind, 'count', n)
      ORDER BY family COLLATE "C", kind COLLATE "C") FROM (SELECT family, kind, count(*) AS n FROM visible
      GROUP BY 1, 2) k), '[]'::jsonb),
    'collections', coalesce((SELECT jsonb_agg(jsonb_build_object('value', v, 'count', n) ORDER BY v COLLATE "C")
      FROM (SELECT facets->>'collection' AS v, count(*) AS n FROM visible
      WHERE facets->>'collection' IS NOT NULL GROUP BY 1 LIMIT 200) c), '[]'::jsonb),
    'providers', coalesce((SELECT jsonb_agg(jsonb_build_object('value', v, 'count', n) ORDER BY v COLLATE "C")
      FROM (SELECT facets->>'provider' AS v, count(*) AS n FROM visible
      WHERE facets->>'provider' IS NOT NULL GROUP BY 1 LIMIT 200) p), '[]'::jsonb),
    'servers', coalesce((SELECT jsonb_agg(jsonb_build_object('value', v, 'count', n) ORDER BY v COLLATE "C")
      FROM (SELECT parent_ref AS v, count(*) AS n FROM visible WHERE kind = 'tool'
      GROUP BY 1 LIMIT 200) s), '[]'::jsonb))));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.catalog_orient FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.change_workflow_right(p_workflow_id uuid,p_actor uuid,p_person uuid,p_right text,p_enable boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM workflow w JOIN principal p ON p.id=p_person AND p.tenant_id=w.tenant_id
   WHERE w.id=p_workflow_id AND w.tenant_id=current_tenant() AND w.owner_id=p_actor AND p.kind='person' AND p.revoked_at IS NULL)
 THEN RETURN NULL; END IF;
 IF p_enable THEN INSERT INTO workflow_right(tenant_id,workflow_id,person,right_name,granted_by)
     VALUES(current_tenant(),p_workflow_id,p_person,p_right,p_actor) ON CONFLICT DO NOTHING;
 ELSE DELETE FROM workflow_right WHERE workflow_id=p_workflow_id AND person=p_person AND right_name=p_right; END IF;
 RETURN jsonb_build_object('state',CASE WHEN p_enable THEN 'granted' ELSE 'revoked' END,'workflow',p_workflow_id,'person',p_person,'right',p_right);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.change_workflow_right FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.choose_fork_line(p_group uuid,p_run uuid,p_generation integer,p_actor uuid,p_operation text,p_act uuid,p_key uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE g_ fork_group%ROWTYPE; r_ run%ROWTYPE; complete_ jsonb;
BEGIN
 SELECT * INTO g_ FROM fork_group WHERE id=p_group AND tenant_id=current_tenant() FOR UPDATE;
 IF NOT FOUND OR NOT steering_authorized(g_.source_run,p_actor,p_operation) OR NOT record_permitted(p_run,p_actor,'')
   OR NOT EXISTS(SELECT FROM fork_line WHERE group_id=p_group AND run_id=p_run)
   OR NOT EXISTS(SELECT FROM person_page_act WHERE id=p_act AND person=p_actor AND passkey=p_key AND expires_at>now()
    AND operation=p_operation AND fields=jsonb_build_object('group',p_group,'destination',p_run,'expected_generation',p_generation))
   THEN RETURN NULL; END IF;
 IF g_.selection_act=p_act AND g_.selected=p_run THEN RETURN jsonb_build_object('state','selected','generation',g_.generation); END IF;
 IF g_.generation<>p_generation THEN RETURN jsonb_build_object('state','stale_generation','code','MCF02');END IF;
 UPDATE fork_group SET selected=p_run,generation=generation+1,selection_act=p_act WHERE id=p_group;
 UPDATE run_head SET hint=true,hint_set_at=now() WHERE run_id=p_run;
 SELECT * INTO r_ FROM run WHERE id=p_run AND tenant_id=g_.tenant_id FOR UPDATE;
 IF r_.status='ended' AND r_.accepted THEN
   SELECT d INTO complete_ FROM run_journal j CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') d
     WHERE j.run_id=p_run AND j.kind='decision' AND d->>'kind'='complete' ORDER BY j.position DESC LIMIT 1;
   IF complete_ ? 'reviewed_exports' THEN PERFORM freeze_export_selections(p_run,complete_); END IF;
 END IF;
 RETURN jsonb_build_object('state','selected','generation',p_generation+1,'previous',g_.selected,'selected',p_run,'act',p_act);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.choose_fork_line FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.claim_commands(p_run_id uuid,p_address text,p_attempt integer,p_generation integer,p_claimant uuid,p_drive integer,p_retry integer,p_known text[]) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE cmd mission_control.addressed_command%ROWTYPE; pos bigint; items jsonb:='[]'; driver_key integer[]:=ARRAY[p_drive,p_retry];
BEGIN
  IF NOT EXISTS(SELECT 1 FROM mission_control.addressed_command WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt
      AND generation=p_generation AND disposition IN ('accepted','applied') AND NOT(received::text=ANY(p_known))) THEN RETURN items; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  IF NOT mission_control.steering_live(p_run_id,p_address,p_attempt,p_generation) THEN RETURN items; END IF;
  FOR cmd IN SELECT * FROM mission_control.addressed_command WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt
    AND generation=p_generation AND disposition IN ('accepted','applied') AND NOT(received::text=ANY(p_known)) ORDER BY received LIMIT 16 FOR UPDATE LOOP
    IF NOT mission_control.steering_authorized(p_run_id,cmd.actor,cmd.operation) THEN
      IF cmd.disposition='accepted' THEN
        pos:=mission_control.command_event(p_run_id,p_address,p_attempt,'command.refused',jsonb_build_object('digest',cmd.digest,'reason','revoked'));
        UPDATE mission_control.addressed_command SET disposition='revoked' WHERE run_id=p_run_id AND received=cmd.received;
      END IF;
      CONTINUE;
    END IF;
    IF cmd.kind IN ('relay','interrupt') AND mission_control.native_child_drive(p_run_id,p_address,p_attempt) THEN
      IF cmd.disposition='accepted' THEN
        pos:=mission_control.command_event(p_run_id,p_address,p_attempt,'command.refused',jsonb_build_object('digest',cmd.digest,'reason','unsupported_target'));
        UPDATE mission_control.addressed_command SET disposition='unsupported_target' WHERE run_id=p_run_id AND received=cmd.received;
      END IF;
      CONTINUE;
    END IF;
    IF cmd.driver>driver_key THEN RETURN '{"state":"stale_claimant"}'; END IF;
    IF cmd.disposition='accepted' AND cmd.claimant IS DISTINCT FROM p_claimant THEN
      IF cmd.driver=driver_key AND cmd.expires_at>clock_timestamp() THEN RETURN '{"state":"busy"}'; END IF;
      pos:=mission_control.command_event(p_run_id,p_address,p_attempt,'command.claimed',jsonb_build_object('digest',cmd.digest,'claimant',p_claimant,'generation',p_generation));
      UPDATE mission_control.addressed_command SET claimant=p_claimant,driver=driver_key,expires_at=clock_timestamp()+interval '30 seconds',seen=pos
        WHERE run_id=p_run_id AND received=cmd.received;
    END IF;
    items:=items||jsonb_build_array(jsonb_build_object('request_id',cmd.request_id,'actor',cmd.actor,'digest',cmd.digest,'kind',cmd.kind,
       'payload',cmd.payload,'received',cmd.received,'state',cmd.disposition,
       'sender_kind',(SELECT kind FROM mission_control.principal WHERE id=cmd.actor)));
  END LOOP;
  RETURN items;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.claim_commands FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.claim_export_delivery(p_target text,p_pin text,p_claim uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE chosen_ bigint; recovering_ boolean;
BEGIN
 SELECT d.selection,(d.claim_id IS NOT NULL OR d.state='reconciling') INTO chosen_,recovering_
 FROM export_delivery d JOIN export_selection s ON s.seq=d.selection
 WHERE d.tenant_id=current_tenant() AND s.target=p_target AND s.pin=p_pin
 AND d.state IN ('pending','reconciling') AND d.retry_at<=clock_timestamp()
 ORDER BY d.retry_at,d.selection LIMIT 1 FOR UPDATE OF d SKIP LOCKED;
 IF NOT FOUND THEN RETURN NULL; END IF;
 UPDATE export_delivery SET claim_id=p_claim,retry_at=clock_timestamp()+interval '90 seconds' WHERE selection=chosen_;
 RETURN (SELECT jsonb_build_object('key',d.key,'run',s.run_id,'workflow',s.workflow_id,'export',s.export_name,
   'target',s.target,'pin',s.pin,'sponsor',s.sponsor_id,'revision_id',v.revision_id,'address',v.address,
   'attempt',v.attempt,'output',v.output,'hash',v.hash,'size',v.size,'media_type',v.media_type,
   'candidate_revision_id',o.revision_id,'candidate_receipt',oc.receipt,'candidate_key',oc.registration_key,
   'stated',o.stated,'claims',CASE WHEN c.revision_id IS NOT NULL THEN jsonb_build_object(
     'revision_id',c.revision_id,'address',c.address,'output',c.output,'hash',c.hash,'size',c.size,
     'media_type',c.media_type) END,'guards',s.guards,'terminal_position',s.terminal_position,'recovery',recovering_)
 FROM export_delivery d JOIN export_selection s ON s.seq=d.selection
 JOIN output_revision v ON v.revision_id=s.revision_id JOIN output_revision o ON o.revision_id=s.origin_revision_id
 LEFT JOIN output_revision c ON c.revision_id=s.claims_id
 LEFT JOIN output_candidate oc ON oc.revision_id=o.revision_id AND oc.target=oc.intent->>'target' AND oc.state='registered'
 WHERE d.selection=chosen_);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.claim_export_delivery FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.claim_hint(p_run_id uuid, p_address text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  UPDATE mission_control.run_head SET hint = true, hint_set_at = now()
    FROM mission_control.unit
   WHERE unit.run_id = p_run_id AND unit.address = p_address
     AND run_head.run_id = p_run_id AND run_head.scope = unit.scope
     AND run_head.hint = false;
  RETURN FOUND;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.claim_hint FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.claim_operator_result(p_run_id uuid, p_address text, p_attempt integer, p_key text, p_pin text, p_inputs jsonb, p_params_hash text, p_holder uuid, p_script boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid;
  v_row mission_control.operator_result%ROWTYPE;
BEGIN
  SELECT r.tenant_id INTO STRICT v_tenant FROM mission_control.run r
    JOIN mission_control.unit u ON u.run_id=r.id JOIN mission_control.unit_attempt a
    ON (a.run_id,a.address,a.attempt)=(u.run_id,u.address,u.attempt)
    WHERE r.id=p_run_id AND u.kind='operator' AND u.status='running' AND a.settled_at IS NULL
      AND u.address=p_address AND u.attempt=p_attempt FOR SHARE OF u,a;
  INSERT INTO mission_control.operator_result
    (tenant_id,cache_key,pin,inputs,params_hash,run_id,address,attempt,holder,expires_at,state)
    VALUES (v_tenant,p_key,p_pin,p_inputs,p_params_hash,p_run_id,p_address,
        p_attempt,p_holder,now()+interval '30 seconds','claimed') ON CONFLICT DO NOTHING;
  SELECT * INTO STRICT v_row FROM mission_control.operator_result
    WHERE tenant_id=v_tenant AND cache_key=p_key FOR UPDATE;
  IF v_row.pin<>p_pin OR v_row.inputs<>p_inputs OR v_row.params_hash<>p_params_hash THEN
    RAISE EXCEPTION USING ERRCODE='MC511', MESSAGE='DECISION_CONFLICT';
  END IF;
  IF v_row.state<>'claimed' THEN
    RETURN jsonb_build_object('state',v_row.state,'result_hash',v_row.result_hash,'failure',v_row.failure);
  END IF;
  IF v_row.holder=p_holder THEN RETURN '{"state":"claimed"}'::jsonb; END IF;
  IF v_row.expires_at>now() THEN RETURN '{"state":"busy"}'::jsonb; END IF;
  IF p_script THEN RETURN '{"state":"uncertain"}'::jsonb; END IF;
  UPDATE mission_control.operator_result SET holder=p_holder, expires_at=now()+interval '30 seconds',
      run_id=p_run_id,address=p_address,attempt=p_attempt WHERE tenant_id=v_tenant AND cache_key=p_key;
  RETURN '{"state":"claimed"}'::jsonb;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.claim_operator_result FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.claim_output_candidate(p_target text, p_claim_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE job mission_control.output_candidate%ROWTYPE;
BEGIN
  SELECT c.* INTO job FROM mission_control.output_candidate c
   WHERE c.target=p_target AND c.state IN ('pending','reconciling') AND c.retry_at<=clock_timestamp()
   ORDER BY c.retry_at,c.revision_id FOR UPDATE SKIP LOCKED LIMIT 1;
  IF NOT FOUND THEN RETURN NULL; END IF;
  UPDATE mission_control.output_candidate SET claim_id=p_claim_id,state='reconciling',
         retry_at=clock_timestamp()+interval '30 seconds'
   WHERE revision_id=job.revision_id AND target=p_target;
  RETURN (SELECT jsonb_build_object('revision',r.revision_id,'run',r.run_id,'address',r.address,'attempt',r.attempt,
          'hash',r.hash,'size',r.size,'registrationKey',job.registration_key,'intent',job.intent,'stated',r.stated)
          FROM mission_control.output_revision r WHERE r.revision_id=job.revision_id);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.claim_output_candidate FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.claim_provider_session(p_thread_id text, p_driver_drive integer,
  p_driver_attempt integer) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := mission_control.current_tenant();
  v_inserted text;
  v_drive integer;
  v_attempt integer;
BEGIN
  IF p_thread_id IS NULL OR char_length(p_thread_id) NOT BETWEEN 1 AND 64
     OR p_driver_drive IS NULL OR p_driver_drive < 1 OR p_driver_attempt IS NULL OR p_driver_attempt < 1 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC603', MESSAGE = 'checkpoint_key_invalid',
      DETAIL = json_build_object('thread_id', p_thread_id, 'driver_drive', p_driver_drive,
        'driver_attempt', p_driver_attempt)::text;
  END IF;

  -- inserted with the driver when there is none
  INSERT INTO mission_control.provider_session (tenant_id, thread_id, driver_drive, driver_attempt)
  VALUES (v_tenant, p_thread_id, p_driver_drive, p_driver_attempt)
  ON CONFLICT (tenant_id, thread_id) DO NOTHING
  RETURNING thread_id INTO v_inserted;
  IF v_inserted IS NOT NULL THEN
    RETURN true;
  END IF;

  SELECT driver_drive, driver_attempt INTO v_drive, v_attempt
  FROM mission_control.provider_session
  WHERE tenant_id = v_tenant AND thread_id = p_thread_id
  FOR UPDATE;
  IF (v_drive, v_attempt) > (p_driver_drive, p_driver_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC604', MESSAGE = 'checkpoint_driver_superseded',
      DETAIL = json_build_object('thread_id', p_thread_id, 'driver', json_build_array(v_drive, v_attempt),
        'given', json_build_array(p_driver_drive, p_driver_attempt))::text;
  END IF;
  IF (v_drive, v_attempt) = (p_driver_drive, p_driver_attempt) THEN
    RETURN false;
  END IF;

  -- the given driver is newer: its driver and claimed_at replaced
  UPDATE mission_control.provider_session
  SET driver_drive = p_driver_drive, driver_attempt = p_driver_attempt, claimed_at = now()
  WHERE tenant_id = v_tenant AND thread_id = p_thread_id;
  RETURN true;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.claim_provider_session FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.claim_sandbox(p_tenant_id uuid, p_id text, p_provider text, p_run_id uuid, p_unit_address text, p_attempt integer, p_recipe_hash text, p_size text, p_network text, p_hosts text[], p_grants jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.sandbox%ROWTYPE;
  v_created boolean := false;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF p_id IS NULL OR p_provider IS NULL OR p_run_id IS NULL OR p_unit_address IS NULL OR p_attempt IS NULL
     OR p_recipe_hash IS NULL OR p_size IS NULL OR p_network IS NULL OR p_hosts IS NULL OR p_grants IS NULL
     OR p_id !~ '^mc-[0-9a-f]{32}$'
     OR p_provider !~ '^[a-z][a-z0-9_]{0,31}$'
     OR p_recipe_hash !~ '^sha256:[0-9a-f]{64}$'
     OR p_attempt < 1
     OR p_size NOT IN ('small', 'medium', 'large')
     OR p_network NOT IN ('locked', 'networked')
     OR cardinality(p_hosts) > 64
     OR (p_network = 'locked' AND cardinality(p_hosts) > 0)
     OR EXISTS (SELECT 1 FROM unnest(p_hosts) AS h(host)
                WHERE h.host IS NULL OR char_length(h.host) > 253 OR h.host !~ '^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$')
     OR jsonb_typeof(p_grants) IS DISTINCT FROM 'array' OR jsonb_array_length(p_grants) > 16
     OR EXISTS (SELECT 1 FROM jsonb_array_elements(p_grants) AS g(grant_value)
                WHERE jsonb_typeof(g.grant_value) IS DISTINCT FROM 'object'
                   OR (SELECT array_agg(k ORDER BY k COLLATE "C") FROM jsonb_object_keys(g.grant_value) AS k)
                      IS DISTINCT FROM ARRAY['format', 'header', 'hosts', 'name']
                   OR jsonb_typeof(g.grant_value -> 'name') IS DISTINCT FROM 'string'
                   OR (g.grant_value ->> 'name') !~ '^[a-z][a-z0-9_]{0,63}$'
                   OR jsonb_typeof(g.grant_value -> 'header') IS DISTINCT FROM 'string'
                   OR jsonb_typeof(g.grant_value -> 'format') IS DISTINCT FROM 'string'
                   OR jsonb_typeof(g.grant_value -> 'hosts') IS DISTINCT FROM 'array'
                   OR jsonb_array_length(g.grant_value -> 'hosts') NOT BETWEEN 1 AND 8
                   OR EXISTS (SELECT 1 FROM jsonb_array_elements(g.grant_value -> 'hosts') AS gh(host)
                              WHERE jsonb_typeof(gh.host) IS DISTINCT FROM 'string'
                                 OR char_length(gh.host #>> '{}') > 253
                                 OR (gh.host #>> '{}') !~ '^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$')) THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'sandbox', DETAIL = '{}';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM mission_control.unit_attempt
                 WHERE tenant_id = p_tenant_id AND run_id = p_run_id AND address = p_unit_address
                   AND attempt = p_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'attempt', DETAIL = '{}';
  END IF;
  SELECT * INTO v_row FROM mission_control.sandbox WHERE tenant_id = p_tenant_id AND id = p_id;
  IF FOUND AND (v_row.recipe_hash <> p_recipe_hash OR v_row.run_id <> p_run_id
                OR v_row.unit_address <> p_unit_address OR v_row.attempt <> p_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'recipe', DETAIL = '{}';
  END IF;
  IF NOT FOUND THEN
    INSERT INTO mission_control.sandbox (tenant_id, id, provider, run_id, unit_address, attempt, recipe_hash, size,
      network, hosts, grants, state, created_at)
    VALUES (p_tenant_id, p_id, p_provider, p_run_id, p_unit_address, p_attempt, p_recipe_hash, p_size, p_network,
      p_hosts, p_grants, 'starting', now())
    ON CONFLICT (tenant_id, id) DO NOTHING;
    v_created := FOUND;
    SELECT * INTO v_row FROM mission_control.sandbox WHERE tenant_id = p_tenant_id AND id = p_id;
  END IF;
  RETURN jsonb_build_object('id', v_row.id, 'provider', v_row.provider, 'state', v_row.state,
    'recipe_hash', v_row.recipe_hash, 'created', v_created);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.claim_sandbox FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.clear_hint(p_run_id uuid, p_scope text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  UPDATE mission_control.run_head SET hint = false, hint_cleared_at = now()
   WHERE run_id = p_run_id AND scope = p_scope;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.clear_hint FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.compare_fork_judge(p_left uuid,p_right uuid,p_snapshot uuid,p_actor uuid,p_judge uuid,p_left_output uuid,p_right_output uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE g_ fork_group%ROWTYPE; id_ uuid; snap_ jsonb; cutoff_ bigint; prefix_ numeric; left_ numeric; right_ numeric;
  judge_ numeric := 0; verdict_ record; left_ref_ output_revision%ROWTYPE; right_ref_ output_revision%ROWTYPE;
  expected_ text; inputs_ jsonb; judge_stage_ jsonb; jpos_ bigint; jr_ run%ROWTYPE; evaluator_ jsonb; producer_ uuid;
BEGIN
 SELECT g.* INTO g_ FROM fork_group g JOIN fork_line l ON l.group_id=g.id JOIN fork_line r ON r.group_id=g.id
   WHERE l.run_id=p_left AND r.run_id=p_right AND l.run_id<>r.run_id AND g.tenant_id=current_tenant();
 IF NOT FOUND OR NOT record_permitted(g_.source_run,p_actor,'') OR NOT record_permitted(p_left,p_actor,'')
   OR NOT record_permitted(p_right,p_actor,'') THEN RETURN NULL; END IF;
 IF p_snapshot IS NOT NULL THEN
  SELECT id,snapshot INTO id_,snap_ FROM fork_comparison WHERE id=p_snapshot AND left_run=p_left AND right_run=p_right AND group_id=g_.id;
  IF NOT FOUND OR (snap_ ? 'judge' AND NOT record_permitted((snap_#>>'{judge,run}')::uuid,p_actor,'')) THEN RETURN NULL; END IF;
 ELSE
  PERFORM id FROM run WHERE id IN (g_.source_run,p_left,p_right,p_judge) ORDER BY id FOR SHARE;
  IF p_judge IS NOT NULL THEN
   SELECT * INTO jr_ FROM run WHERE id=p_judge AND tenant_id=g_.tenant_id AND accepted AND sponsor_id=g_.actor;
   IF NOT FOUND OR NOT record_permitted(p_judge,p_actor,'') OR p_judge IN (g_.source_run,p_left,p_right)
     THEN RETURN NULL; END IF;
   SELECT o.* INTO left_ref_ FROM output_revision o JOIN accepted_head_history h USING(revision_id)
     WHERE o.revision_id=p_left_output AND o.run_id=p_left AND h.run_id=p_left LIMIT 1;
   SELECT o.* INTO right_ref_ FROM output_revision o JOIN accepted_head_history h USING(revision_id)
     WHERE o.revision_id=p_right_output AND o.run_id=p_right AND h.run_id=p_right LIMIT 1;
   IF left_ref_.revision_id IS NULL OR right_ref_.revision_id IS NULL THEN RETURN NULL; END IF;
   SELECT inputs,graph::jsonb->'stages'->(graph::jsonb#>>'{order,0}') INTO inputs_,judge_stage_
     FROM effective_run_configuration WHERE run_id=p_judge AND jsonb_array_length(graph::jsonb->'order')=1;
   expected_ := 'sha256:'||encode(sha256(convert_to(p_left_output::text||'|'||p_right_output::text,'UTF8')),'hex');
   IF NOT FOUND OR judge_stage_#>>'{kind_fields,role}' IS DISTINCT FROM 'judge'
      OR NOT inputs_ @> jsonb_build_array(jsonb_build_object('name','subject','hash',expected_),
        jsonb_build_object('name','left','hash',left_ref_.hash),jsonb_build_object('name','right','hash',right_ref_.hash))
      THEN RETURN NULL; END IF;
   SELECT o.revision_id,o.hash,o.stated INTO verdict_ FROM accepted_head_history h JOIN output_revision o USING(revision_id)
     WHERE h.run_id=p_judge AND o.stated ? 'assessment' ORDER BY h.decision_tx DESC LIMIT 1;
   IF NOT FOUND THEN RETURN NULL; END IF;
   SELECT document::jsonb->'body' INTO evaluator_ FROM catalog_item WHERE tenant_id=g_.tenant_id
     AND ref=judge_stage_#>>'{environment,values,model,value}' AND hash=verdict_.stated#>>'{assessment,evaluator}';
   IF NOT FOUND THEN RETURN NULL; END IF;
   FOR producer_ IN WITH RECURSIVE lineage(revision_id) AS (
       SELECT unnest(ARRAY[p_left_output,p_right_output])
       UNION
       SELECT parent.revision_id FROM lineage x JOIN output_revision rev USING(revision_id)
       JOIN unit_attempt a ON (a.run_id,a.address,a.attempt)=(rev.run_id,rev.address,rev.attempt)
       CROSS JOIN LATERAL jsonb_array_elements(a.plan->'entries') binding
       CROSS JOIN LATERAL jsonb_array_elements(binding->'sources') source
       JOIN output_revision parent ON parent.revision_id=CASE WHEN source->>'revision_id' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN (source->>'revision_id')::uuid END AND parent.tenant_id=g_.tenant_id
     )
     SELECT revision_id FROM lineage
   LOOP
     IF EXISTS (SELECT 1 FROM output_revision rev
       JOIN unit u ON (u.run_id,u.address)=(rev.run_id,rev.address) AND u.kind='agent'
       JOIN effective_run_configuration cfg ON cfg.run_id=u.run_id
       LEFT JOIN catalog_item m ON m.tenant_id=g_.tenant_id AND m.ref=(cfg.graph::jsonb->'stages'->u.stage)#>>'{environment,values,model,value}'
       WHERE rev.revision_id=producer_ AND (m.ref IS NULL OR coalesce(evaluator_->>'vendor',evaluator_->>'base_url') IS NOT DISTINCT FROM
         coalesce(m.document::jsonb#>>'{body,vendor}',m.document::jsonb#>>'{body,base_url}')
         OR coalesce(evaluator_->>'family',evaluator_->>'model') IS NOT DISTINCT FROM
         coalesce(m.document::jsonb#>>'{body,family}',m.document::jsonb#>>'{body,model}'))
     ) THEN RETURN NULL; END IF;
   END LOOP;
   SELECT position INTO jpos_ FROM run WHERE id=p_judge;
  END IF;
  SELECT posting_watermark INTO cutoff_ FROM sponsor_money_account WHERE payer=g_.actor AND tenant_id=g_.tenant_id FOR SHARE;
  SELECT coalesce(sum(amount_usd) FILTER(WHERE run_id=g_.source_run AND position<=(g_.plan#>>'{source,position}')::bigint),0),
    coalesce(sum(amount_usd) FILTER(WHERE run_id=p_left),0),coalesce(sum(amount_usd) FILTER(WHERE run_id=p_right),0)
    INTO prefix_,left_,right_ FROM money_posting WHERE tenant_id=g_.tenant_id AND payer=g_.actor AND watermark<=cutoff_;
  IF p_judge IS NOT NULL THEN
    SELECT coalesce(sum(amount_usd),0) INTO judge_ FROM money_posting WHERE run_id=p_judge
      AND payer=g_.actor AND tenant_id=g_.tenant_id AND watermark<=cutoff_ AND position<=jpos_;
  END IF;
  SELECT jsonb_build_object('split',g_.plan->'source','generation',g_.generation,'selected',g_.selected,
   'watermark',cutoff_,'payer',g_.actor,'currency','USD','prefix_actual',prefix_,'left_actual',left_,
   'right_actual',right_,'total',prefix_+left_+right_+judge_,'source_cutoff',(g_.plan#>>'{source,position}')::bigint,
   'source_elapsed_seconds',(SELECT extract(epoch FROM e.recorded_at-r0.started_at) FROM run r0 JOIN entry e ON e.run_id=r0.id
     WHERE r0.id=g_.source_run AND e.position=(g_.plan#>>'{source,position}')::bigint),
   'estimates',(SELECT jsonb_object_agg(v->>'name',v->'incremental_estimate') FROM jsonb_array_elements(g_.plan->'variants') v),'subtotal',prefix_+left_+right_,'lines',jsonb_agg(jsonb_build_object('run',r.id,'name',l.name,
   'position',r.position,'allocated',l.allocation_usd,'unspent',l.allocation_usd-CASE WHEN r.id=p_left THEN left_ ELSE right_ END,'elapsed_seconds',extract(epoch FROM coalesce(r.ended_at,now())-r.started_at),
   'outputs',(SELECT coalesce(jsonb_agg(jsonb_build_object('address',q.address,'output',q.output,'revision',q.revision_id,'hash',q.hash)
     ORDER BY q.address,q.output),'[]') FROM (SELECT DISTINCT ON(h.address,h.output) h.address,h.output,h.revision_id,o.hash
     FROM accepted_head_history h JOIN output_revision o USING(revision_id) JOIN run_journal j ON j.run_id=h.run_id AND j.tx=h.decision_tx
       AND (j.kind='decision' OR j.event_type='output.edited') WHERE h.run_id=r.id ORDER BY h.address,h.output,j.position DESC) q))
    ORDER BY l.name)) INTO snap_ FROM run r JOIN fork_line l ON l.run_id=r.id WHERE r.id IN (p_left,p_right);
  IF p_judge IS NOT NULL THEN snap_ := snap_ || jsonb_build_object('judge_actual',judge_,'judge',jsonb_build_object(
    'run',p_judge,'position',jpos_,'elapsed_seconds',extract(epoch FROM jr_.ended_at-jr_.started_at),
    'revision',verdict_.revision_id,'hash',verdict_.hash,'assessment',verdict_.stated->'assessment','left',p_left_output,'right',p_right_output)); END IF;
  INSERT INTO fork_comparison(tenant_id,group_id,left_run,right_run,snapshot) VALUES(g_.tenant_id,g_.id,p_left,p_right,snap_) RETURNING id INTO id_;
 END IF;
 RETURN jsonb_build_object('state','available','snapshot_ref',id_,'snapshot',snap_);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.compare_fork_judge FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.compare_fork_lines(p_left uuid,p_right uuid,p_snapshot uuid,p_actor uuid) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT mission_control.compare_fork_judge(p_left,p_right,p_snapshot,p_actor,NULL,NULL,NULL);
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.compare_fork_lines FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.configure_money_policy(p_actor uuid,p_expected bigint,p_maximum text,p_price_ref text,p_rate text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE prior mission_control.sponsor_money_account%ROWTYPE; allocated numeric;
BEGIN
  IF NOT EXISTS(SELECT 1 FROM mission_control.principal WHERE id=p_actor AND tenant_id=mission_control.current_tenant()
      AND kind='person' AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now())) THEN RETURN '{"state":"unavailable"}'; END IF;
  IF p_maximum !~ '^(0|[1-9][0-9]{0,10})(\.[0-9]{1,6})?$' OR p_rate !~ '^(0|[1-9][0-9]{0,8})(\.[0-9]{1,8})?$'
     OR length(p_price_ref) NOT BETWEEN 1 AND 128 THEN RETURN '{"state":"invalid"}'; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('sponsor:'||p_actor,0));
  SELECT * INTO prior FROM mission_control.sponsor_money_account WHERE tenant_id=mission_control.current_tenant() AND payer=p_actor FOR UPDATE;
  IF FOUND AND prior.maximum_usd=p_maximum::numeric AND prior.price_ref=p_price_ref AND prior.usd_per_token=p_rate::numeric THEN
     RETURN jsonb_build_object('state','configured','version',prior.version);
  END IF;
  IF coalesce(prior.version,0)<>p_expected THEN RETURN '{"state":"MCF02"}'; END IF;
  SELECT coalesce(sum(CASE WHEN r.status='ended' THEN
     (SELECT coalesce(sum(x.amount_usd),0) FROM mission_control.money_posting x WHERE x.run_id=a.run_id)
     ELSE a.maximum_usd END),0) INTO allocated FROM mission_control.run_money_account a JOIN mission_control.run r ON r.id=a.run_id
    WHERE a.payer=p_actor AND a.tenant_id=mission_control.current_tenant();
  IF allocated>p_maximum::numeric OR (prior.price_ref<>p_price_ref AND EXISTS (SELECT FROM mission_control.run_money_account a JOIN mission_control.run r ON r.id=a.run_id WHERE a.payer=p_actor AND r.status<>'ended')) THEN RETURN '{"state":"allocation_in_use"}'; END IF;
  INSERT INTO mission_control.sponsor_money_account(tenant_id,payer,maximum_usd,price_ref,usd_per_token,version)
   VALUES(mission_control.current_tenant(),p_actor,p_maximum::numeric,p_price_ref,p_rate::numeric,p_expected+1)
   ON CONFLICT(tenant_id,payer) DO UPDATE SET maximum_usd=excluded.maximum_usd,price_ref=excluded.price_ref,
     usd_per_token=excluded.usd_per_token,version=excluded.version;
  RETURN jsonb_build_object('state','configured','version',p_expected+1);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.configure_money_policy FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.confirm_output_edit(p_request uuid,p_actor uuid,p_parent uuid,
   p_hash text,p_size integer,p_contract text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE grant_ jsonb; parent_ output_revision%ROWTYPE; original entry%ROWTYPE; q stage_request%ROWTYPE;
  fresh uuid:=gen_random_uuid(); curr uuid; active boolean; seq_ integer; rev integer; pos bigint;
  prefix text; key_ text; reply_ jsonb;
BEGIN
  grant_:=inspect_output_edit(p_request,p_actor,p_parent,p_hash);
  IF grant_->>'state' IS DISTINCT FROM 'approved' THEN RETURN COALESCE(grant_,jsonb_build_object('state','unavailable')); END IF;
  SELECT * INTO STRICT parent_ FROM output_revision WHERE revision_id=p_parent;
  prefix:=grant_->>'scope';
  PERFORM pg_advisory_xact_lock(hashtextextended('tick:'||parent_.run_id||':'||prefix,0));
  PERFORM 1 FROM run_head WHERE run_id=parent_.run_id AND scope=prefix FOR UPDATE;
  SELECT * INTO STRICT q FROM stage_request WHERE request_ref=p_request FOR UPDATE;
  grant_:=inspect_output_edit(p_request,p_actor,p_parent,p_hash);
  IF grant_->>'state' IS DISTINCT FROM 'approved' THEN RETURN COALESCE(grant_,jsonb_build_object('state','unavailable')); END IF;
  -- The review packet must already include this source. A reviewer of another output cannot edit it.
  SELECT u.status='running' AND u.attempt=q.attempt AND a.settled_at IS NULL AND run.status='active'
      AND jsonb_path_exists(a.plan,'$.entries[*].sources[*] ? (@.revision_id == $rid)',
                            jsonb_build_object('rid',p_parent::text))
    INTO active FROM unit u JOIN unit_attempt a ON (a.run_id,a.address,a.attempt)=(u.run_id,u.address,q.attempt)
    JOIN run ON run.id=u.run_id WHERE u.run_id=q.run_id AND u.address=q.address FOR UPDATE OF u,a;
  IF active IS DISTINCT FROM true THEN RETURN jsonb_build_object('state','stale_review'); END IF;
  reply_:=commit_reviewed_edit(p_parent,p_actor,p_request,q.answer_ref,p_hash,p_size,p_contract,prefix);
  IF reply_->>'state'<>'edited' THEN RETURN reply_; END IF;
  fresh:=(reply_->>'revision_id')::uuid;
  INSERT INTO output_edit(tenant_id,request_ref,actor,parent,revision_id,argument_hash,reply)
    VALUES(q.tenant_id,p_request,p_actor,p_parent,fresh,p_hash,reply_);
  RETURN reply_ || jsonb_build_object('wake_scope',prefix);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.confirm_output_edit FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.confirm_person_passkey(p_key uuid,p_person uuid,p_challenge text,p_purpose text,p_count bigint,p_success boolean,p_act uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE k person_passkey%ROWTYPE;
BEGIN
 SELECT * INTO k FROM person_passkey WHERE id=p_key AND person=p_person AND tenant_id=current_tenant() FOR UPDATE;
 IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM principal p WHERE p.id=p_person AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())) THEN RETURN false; END IF;
 INSERT INTO person_challenge(tenant_id,hash,person,purpose,accepted) VALUES(current_tenant(),p_challenge,p_person,p_purpose,
     p_success AND (k.counter=0 OR p_count>k.counter)) ON CONFLICT DO NOTHING;
 IF NOT FOUND OR NOT p_success OR (k.counter>0 AND p_count<=k.counter) THEN RETURN false; END IF;
 IF p_purpose='confirm' THEN
    UPDATE person_page_act SET passkey=p_key WHERE id=p_act AND person=p_person AND tenant_id=current_tenant() AND expires_at>now() AND reply IS NULL;
    IF NOT FOUND THEN RETURN false; END IF;
 END IF;
 UPDATE person_passkey SET counter=p_count WHERE id=k.id;
 RETURN true;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.confirm_person_passkey FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.contract_version() RETURNS text
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  RETURN '2.2.1';
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.contract_version FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.copy_provider_point(
  p_run_id uuid, p_unit_address text, p_attempt integer, p_source_session integer,
  p_source_thread text, p_namespace text, p_checkpoint text,
  p_destination_session integer, p_destination_thread text) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT mission_control.restore_fork_point(p_run_id,p_unit_address,p_attempt,p_source_session,p_source_thread,
   p_namespace,p_checkpoint,p_destination_session,p_destination_thread,p_run_id,p_attempt)
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.copy_provider_point FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.copy_provider_thread(p_from_thread_id text, p_to_thread_id text,
  p_upto_checkpoint_id text, p_unit_address text, p_attempt integer, p_session integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := mission_control.current_tenant();
  v_point_at timestamptz;
  v_key_ns text[];
  v_key_id text[];
  v_row record;
  v_count integer := 0;
BEGIN
  SELECT created_at INTO v_point_at
  FROM mission_control.provider_checkpoint
  WHERE tenant_id = v_tenant AND thread_id = p_from_thread_id AND checkpoint_ns = ''
    AND checkpoint_id = p_upto_checkpoint_id;
  IF NOT FOUND OR p_to_thread_id IS NULL OR char_length(p_to_thread_id) NOT BETWEEN 1 AND 64
     OR p_attempt IS NULL OR p_attempt < 1 OR p_session IS NULL OR p_session < 1 OR p_unit_address IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC606', MESSAGE = 'checkpoint_copy_invalid',
      DETAIL = json_build_object('from_thread_id', p_from_thread_id, 'to_thread_id', p_to_thread_id,
        'upto_checkpoint_id', p_upto_checkpoint_id, 'point_found', FOUND, 'attempt', p_attempt,
        'session', p_session)::text;
  END IF;

  -- the point of the namespace "" and every ancestor, followed by parent_checkpoint_id; and, of every other
  -- namespace, each row not later than the point
  WITH RECURSIVE chain (checkpoint_id, parent_checkpoint_id) AS (
    SELECT c.checkpoint_id, c.parent_checkpoint_id
    FROM mission_control.provider_checkpoint c
    WHERE c.tenant_id = v_tenant AND c.thread_id = p_from_thread_id AND c.checkpoint_ns = ''
      AND c.checkpoint_id = p_upto_checkpoint_id
    UNION
    SELECT c.checkpoint_id, c.parent_checkpoint_id
    FROM mission_control.provider_checkpoint c
    JOIN chain ON c.checkpoint_id = chain.parent_checkpoint_id
    WHERE c.tenant_id = v_tenant AND c.thread_id = p_from_thread_id AND c.checkpoint_ns = ''
  ),
  keys (checkpoint_ns, checkpoint_id) AS (
    SELECT '', checkpoint_id FROM chain
    UNION
    SELECT c.checkpoint_ns, c.checkpoint_id
    FROM mission_control.provider_checkpoint c
    WHERE c.tenant_id = v_tenant AND c.thread_id = p_from_thread_id AND c.checkpoint_ns <> ''
      AND c.created_at <= v_point_at
  )
  SELECT array_agg(checkpoint_ns), array_agg(checkpoint_id) INTO v_key_ns, v_key_id FROM keys;

  -- reading: a row that names a hash forms a holder id under the target thread for 07's use_blob, bounded at
  -- 1,000 characters; a copy whose holder id would pass it is checkpoint_copy_invalid before anything is written,
  -- so that 07's BLOB_INVALID cannot rise inside this function (the completeness review of MCB-5, CO-15).
  IF EXISTS (
    SELECT 1 FROM mission_control.provider_checkpoint c
    JOIN unnest(v_key_ns, v_key_id) AS k (checkpoint_ns, checkpoint_id)
      ON k.checkpoint_ns = c.checkpoint_ns AND k.checkpoint_id = c.checkpoint_id
    WHERE c.tenant_id = v_tenant AND c.thread_id = p_from_thread_id AND c.body_hash IS NOT NULL
      AND char_length(p_to_thread_id) + 2 + char_length(c.checkpoint_ns) + char_length(c.checkpoint_id) > 1000
  ) OR EXISTS (
    SELECT 1 FROM mission_control.provider_checkpoint_write w
    JOIN unnest(v_key_ns, v_key_id) AS k (checkpoint_ns, checkpoint_id)
      ON k.checkpoint_ns = w.checkpoint_ns AND k.checkpoint_id = w.checkpoint_id
    WHERE w.tenant_id = v_tenant AND w.thread_id = p_from_thread_id AND w.value_hash IS NOT NULL
      AND char_length(p_to_thread_id) + 4 + char_length(w.checkpoint_ns) + char_length(w.checkpoint_id)
        + char_length(w.task_id) + char_length(w.idx::text) > 1000
  ) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC606', MESSAGE = 'checkpoint_copy_invalid',
      DETAIL = json_build_object('to_thread_id', p_to_thread_id, 'field', 'holder_id')::text;
  END IF;

  -- the checkpoints; rows of the target that exist are left
  FOR v_row IN
    INSERT INTO mission_control.provider_checkpoint (tenant_id, thread_id, checkpoint_ns, checkpoint_id,
      parent_checkpoint_id, run_id, unit_address, attempt, session, body, body_hash, body_type, metadata, created_at)
    SELECT c.tenant_id, p_to_thread_id, c.checkpoint_ns, c.checkpoint_id, c.parent_checkpoint_id, c.run_id,
      p_unit_address, p_attempt, p_session, c.body, c.body_hash, c.body_type, c.metadata, now()
    FROM mission_control.provider_checkpoint c
    JOIN unnest(v_key_ns, v_key_id) AS k (checkpoint_ns, checkpoint_id)
      ON k.checkpoint_ns = c.checkpoint_ns AND k.checkpoint_id = c.checkpoint_id
    WHERE c.tenant_id = v_tenant AND c.thread_id = p_from_thread_id
    ON CONFLICT (tenant_id, thread_id, checkpoint_ns, checkpoint_id) DO NOTHING
    RETURNING checkpoint_ns, checkpoint_id, body_hash
  LOOP
    v_count := v_count + 1;
    IF v_row.body_hash IS NOT NULL THEN
      PERFORM mission_control.use_blob(v_tenant, v_row.body_hash, 'provider_checkpoint',
        p_to_thread_id || '/' || v_row.checkpoint_ns || '/' || v_row.checkpoint_id);
    END IF;
  END LOOP;

  -- their writes
  FOR v_row IN
    INSERT INTO mission_control.provider_checkpoint_write (tenant_id, thread_id, checkpoint_ns, checkpoint_id,
      task_id, task_path, idx, channel, value, value_hash, value_type)
    SELECT w.tenant_id, p_to_thread_id, w.checkpoint_ns, w.checkpoint_id, w.task_id, w.task_path, w.idx,
      w.channel, w.value, w.value_hash, w.value_type
    FROM mission_control.provider_checkpoint_write w
    JOIN unnest(v_key_ns, v_key_id) AS k (checkpoint_ns, checkpoint_id)
      ON k.checkpoint_ns = w.checkpoint_ns AND k.checkpoint_id = w.checkpoint_id
    WHERE w.tenant_id = v_tenant AND w.thread_id = p_from_thread_id
    ON CONFLICT (tenant_id, thread_id, checkpoint_ns, checkpoint_id, task_id, idx) DO NOTHING
    RETURNING checkpoint_ns, checkpoint_id, task_id, idx, value_hash
  LOOP
    IF v_row.value_hash IS NOT NULL THEN
      PERFORM mission_control.use_blob(v_tenant, v_row.value_hash, 'provider_checkpoint_write',
        p_to_thread_id || '/' || v_row.checkpoint_ns || '/' || v_row.checkpoint_id || '/' || v_row.task_id
        || '/' || v_row.idx::text);
    END IF;
  END LOOP;

  RETURN v_count;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.copy_provider_thread FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.create_tenant(p_id uuid, p_application text, p_slug text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_id uuid;
BEGIN
  -- guard 1: not null
  IF p_id IS NULL OR p_application IS NULL OR p_slug IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC003', MESSAGE = 'tenant_invalid',
      DETAIL = json_build_object('guard', 1, 'id', p_id, 'application', p_application, 'slug', p_slug)::text;
  END IF;
  -- guard 2: the patterns
  IF p_application !~ '^[a-z][a-z0-9-]{0,31}$' OR p_slug !~ '^[a-z][a-z0-9-]{0,62}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC003', MESSAGE = 'tenant_invalid',
      DETAIL = json_build_object('guard', 2, 'application', p_application, 'slug', p_slug)::text;
  END IF;
  -- guard 3: an id taken by another (application, slug)
  IF EXISTS (
    SELECT 1 FROM mission_control.tenant
    WHERE id = p_id AND (application <> p_application OR slug <> p_slug)
  ) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC002', MESSAGE = 'tenant_id_taken',
      DETAIL = json_build_object('id', p_id)::text;
  END IF;
  INSERT INTO mission_control.tenant (id, application, slug)
  VALUES (p_id, p_application, p_slug)
  ON CONFLICT (application, slug) DO NOTHING
  RETURNING id INTO v_id;
  IF v_id IS NULL THEN
    SELECT id INTO v_id FROM mission_control.tenant
    WHERE application = p_application AND slug = p_slug;
  END IF;
  RETURN v_id;
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.create_tenant FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.delete_provider_thread(p_thread_id text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := mission_control.current_tenant();
  v_count integer;
BEGIN
  DELETE FROM mission_control.provider_checkpoint_write WHERE tenant_id = v_tenant AND thread_id = p_thread_id;
  DELETE FROM mission_control.provider_checkpoint WHERE tenant_id = v_tenant AND thread_id = p_thread_id;
  GET DIAGNOSTICS v_count = ROW_COUNT;
  DELETE FROM mission_control.provider_session WHERE tenant_id = v_tenant AND thread_id = p_thread_id;
  RETURN v_count;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.delete_provider_thread FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.effect_intent(p_run uuid,p_address text,p_attempt integer,p_target text,p_digest text,p_plan text,
 p_key uuid,p_confirm jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE t_ uuid:=current_tenant(); origin_ uuid; row_ effect_invocation%ROWTYPE; pos_ bigint;
        created_ boolean:=false; event_ boolean:=false; probe_ jsonb;
BEGIN
 -- Parallel effects can hold the same control fence. A stop, pause, or scheduling
 -- decision takes it exclusively. Do not upgrade a run SHARE lock when advancing
 -- its position: two siblings would wait on one another after the supplier call.
 PERFORM pg_advisory_xact_lock_shared(hashtextextended('scopes:' || p_run,0));
 PERFORM 1 FROM run WHERE id=p_run AND tenant_id=t_ FOR KEY SHARE;
 IF NOT FOUND OR EXISTS(SELECT 1 FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_
     AND j.event_type='run.stop_requested') THEN RETURN jsonb_build_object('state','stale'); END IF;
 PERFORM 1 FROM unit u JOIN unit_attempt a ON (a.run_id,a.address,a.attempt)=(u.run_id,u.address,u.attempt)
    JOIN run r ON r.id=u.run_id WHERE u.tenant_id=t_ AND u.run_id=p_run AND u.address=p_address AND u.attempt=p_attempt
      AND u.kind='effect' AND u.status='running' AND r.status='active' AND a.plan_hash=p_plan AND a.settled_at IS NULL
    FOR SHARE OF u,a;
 IF NOT FOUND THEN RETURN jsonb_build_object('state','stale'); END IF;
 -- This order is shared with the selection transaction. Only the selected ancestor can mint a new key.
 PERFORM 1 FROM fork_group g WHERE g.tenant_id=t_ AND g.id IN (WITH RECURSIVE ancestors(r) AS (
    SELECT p_run UNION ALL SELECT p.source_run FROM ancestors a JOIN fork_line l ON l.run_id=a.r JOIN fork_group p ON p.id=l.group_id
 ) SELECT l.group_id FROM ancestors a JOIN fork_line l ON l.run_id=a.r UNION SELECT id FROM fork_group WHERE source_run=p_run)
 ORDER BY g.id FOR SHARE;
 IF NOT selected_effect_line(p_run) THEN RETURN jsonb_build_object('state','not_chosen_line');END IF;
 WITH RECURSIVE ancestors(r) AS(SELECT p_run UNION ALL SELECT g.source_run FROM ancestors a JOIN fork_line l ON l.run_id=a.r
  JOIN fork_group g ON g.id=l.group_id) SELECT r INTO STRICT origin_ FROM ancestors a WHERE NOT EXISTS(SELECT FROM fork_line l WHERE l.run_id=a.r);
 -- A person-requested observation gets a new unit attempt, never a new supplier intent.
 SELECT j.body->'ids' INTO probe_ FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_
    AND j.event_type='effect.probe_requested' AND j.body->>'address'=p_address
    AND j.body->'ids'->>'probe_attempt'=p_attempt::text;
 IF p_key IS NULL AND probe_ IS NULL THEN
  INSERT INTO effect_invocation(tenant_id,origin,address,run_id,attempt,target,input_hash,plan_hash)
    VALUES(t_,origin_,p_address,p_run,p_attempt,p_target,p_digest,p_plan) ON CONFLICT DO NOTHING;
  created_:=FOUND;
 END IF;
 SELECT * INTO row_ FROM effect_invocation WHERE tenant_id=t_ AND origin=origin_ AND address=p_address AND target=p_target FOR UPDATE;
 IF NOT FOUND OR (row_.run_id,row_.input_hash) IS DISTINCT FROM (p_run,p_digest)
    OR (p_key IS NOT NULL AND row_.key<>p_key) THEN RETURN jsonb_build_object('state','conflict'); END IF;
 IF probe_ IS NULL THEN
    IF (row_.attempt,row_.plan_hash) IS DISTINCT FROM (p_attempt,p_plan) THEN
       RETURN jsonb_build_object('state','conflict'); END IF;
 ELSIF NOT (probe_ @> jsonb_build_object('key',row_.key,'original_attempt',row_.attempt,
     'target',p_target,'input_hash',p_digest,'plan_hash',row_.plan_hash))
     OR (p_confirm IS NOT NULL AND p_confirm->>'observed_via' IS DISTINCT FROM 'probe')
     OR NOT EXISTS (SELECT 1 FROM unit_attempt a JOIN unit_attempt prior
         ON (prior.run_id,prior.address,prior.attempt)=(p_run,p_address,row_.attempt)
         WHERE a.run_id=p_run AND a.address=p_address AND a.attempt=p_attempt
         AND prior.plan_hash=row_.plan_hash AND prior.configuration_hash=a.configuration_hash
         AND (prior.plan-'attempt'-'hash')=(a.plan-'attempt'-'hash')) THEN
    RETURN jsonb_build_object('state','conflict');
 END IF;
 IF created_ THEN
  PERFORM append_event(p_run,'','effect.prepared',p_address,p_attempt,
     jsonb_build_object('target',p_target,'input_hash',p_digest,'key',row_.key,'plan_hash',p_plan));
  event_:=true;
 ELSIF p_key IS NOT NULL AND p_confirm IS NOT NULL AND row_.confirmed IS NULL THEN
  IF p_confirm->>'key' IS DISTINCT FROM row_.key::text OR p_confirm->>'input_hash' IS DISTINCT FROM p_digest
     OR p_confirm->>'state' IS DISTINCT FROM 'confirmed' THEN RETURN jsonb_build_object('state','unconfirmed'); END IF;
  UPDATE effect_invocation SET confirmed=p_confirm WHERE key=p_key;
  PERFORM append_event(p_run,'','effect.confirmed',p_address,p_attempt,p_confirm||jsonb_build_object('target',p_target));
  row_.confirmed:=p_confirm;
  event_:=true;
 END IF;
 IF event_ THEN
  pos_:=take_positions(p_run,1);
  UPDATE run_journal SET position=pos_ WHERE run_id=p_run AND tx=txid_current() AND position IS NULL;
  UPDATE run_head SET position=pos_ WHERE run_id=p_run AND scope='';
 END IF;
 RETURN jsonb_build_object('state',CASE WHEN row_.confirmed IS NOT NULL THEN 'confirmed'
    WHEN created_ THEN 'dispatch' WHEN p_key IS NOT NULL THEN 'fenced' ELSE 'reconcile' END,
     'key',row_.key,'confirmation',row_.confirmed);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.effect_intent FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.enable_agent_subscription(p_tenant uuid,p_sponsor uuid,p_agent uuid,p_before text[]) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  sponsor_ principal%ROWTYPE;
  agent_ principal%ROWTYPE;
  next_ text[];
BEGIN
  SELECT * INTO sponsor_ FROM principal WHERE tenant_id=p_tenant AND id=p_sponsor
    AND kind='person' AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now())
    AND 'run_subscription'=ANY(operations) AND EXISTS (
      SELECT FROM person_passkey WHERE tenant_id=p_tenant AND person=p_sponsor) FOR SHARE;
  IF NOT FOUND THEN RETURN 'unavailable'; END IF;
  SELECT * INTO agent_ FROM principal WHERE tenant_id=p_tenant AND id=p_agent AND kind='agent'
    AND issuer=sponsor_.issuer AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now())
    AND written_by='installer' AND 'launch_submit'=ANY(operations)
    AND operations <@ sponsor_.operations AND catalog_items <@ sponsor_.catalog_items FOR UPDATE;
  IF NOT FOUND OR p_before IS NULL OR 'run_subscription'=ANY(p_before)
    OR array_position(p_before,NULL) IS NOT NULL THEN RETURN 'unavailable'; END IF;
  SELECT array_agg(op ORDER BY op COLLATE "C") INTO next_
    FROM unnest(array_append(p_before,'run_subscription')) op;
  IF agent_.operations=next_ THEN RETURN 'unchanged'; END IF;
  IF agent_.operations<>p_before THEN RETURN 'conflict'; END IF;
  UPDATE principal SET operations=next_ WHERE tenant_id=p_tenant AND id=p_agent;
  INSERT INTO agent_subscription_revision(tenant_id,agent,sponsor,prior_operations,new_operations)
    VALUES(p_tenant,p_agent,p_sponsor,p_before,next_);
  RETURN 'updated';
END $$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.enable_agent_subscription FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.enrol_person_passkey(p_person uuid,p_token_hash text,p_credential text,p_public_key text,p_counter bigint) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE result uuid;
BEGIN
 UPDATE person_enrolment SET used=true WHERE tenant_id=current_tenant() AND person=p_person AND token_hash=p_token_hash AND NOT used AND expires_at>now();
 IF NOT FOUND THEN RETURN NULL; END IF;
 INSERT INTO person_passkey(tenant_id,person,credential,public_key,counter)
 VALUES(current_tenant(),p_person,p_credential,p_public_key,p_counter) RETURNING id INTO result;
 RETURN result;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.enrol_person_passkey FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.extend_agent_catalog(p_tenant uuid,p_sponsor uuid,p_agent uuid,p_before text[],p_after text[]) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  sponsor_ principal%ROWTYPE;
  prior_ text[];
BEGIN
  SELECT * INTO sponsor_ FROM principal WHERE tenant_id=p_tenant AND id=p_sponsor
    AND kind='person' AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now())
    AND catalog_items IS NOT NULL AND EXISTS (
      SELECT FROM person_passkey WHERE tenant_id=p_tenant AND person=p_sponsor)
    AND EXISTS (SELECT FROM agent_subscription_revision
      WHERE tenant_id=p_tenant AND sponsor=p_sponsor AND agent=p_agent) FOR SHARE;
  IF NOT FOUND OR p_before IS NULL OR p_after IS NULL OR cardinality(p_after)>128
    OR NOT p_before <@ p_after OR NOT p_after <@ sponsor_.catalog_items
    OR p_after IS DISTINCT FROM ARRAY(SELECT DISTINCT item COLLATE "C" FROM unnest(p_after) item ORDER BY 1)
    OR EXISTS (SELECT FROM unnest(p_after) item WHERE item IS NULL OR
      (NOT item=ANY(p_before) AND item !~ '^(skill|agent_profile):[a-z0-9][a-z0-9_-]{0,127}$'))
  THEN RETURN 'unavailable'; END IF;
  SELECT catalog_items INTO prior_ FROM principal WHERE tenant_id=p_tenant AND id=p_agent
    AND kind='agent' AND issuer=sponsor_.issuer AND written_by='installer'
    AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now())
    AND operations <@ sponsor_.operations AND 'launch_submit'=ANY(operations) FOR UPDATE;
  IF NOT FOUND OR prior_ IS NULL THEN RETURN 'unavailable'; END IF;
  IF prior_=p_after THEN RETURN 'unchanged'; END IF;
  IF prior_<>p_before THEN RETURN 'conflict'; END IF;
  UPDATE principal SET catalog_items=p_after WHERE id=p_agent AND tenant_id=p_tenant;
  INSERT INTO agent_catalog_revision(tenant_id,agent,sponsor,old_items,new_items)
    VALUES(p_tenant,p_agent,p_sponsor,prior_,p_after);
  RETURN 'updated';
END $$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.extend_agent_catalog FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.extend_container_limit(p_run_id uuid,p_address text,p_position bigint,p_limit integer,p_actor uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE holder mission_control.unit%ROWTYPE; old_limit integer; pos bigint; current_pos bigint;
        receipt jsonb; origin jsonb;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run_id,0));
  IF NOT EXISTS (SELECT 1 FROM mission_control.principal WHERE id=p_actor
       AND tenant_id=mission_control.current_tenant() AND kind='person' AND revoked_at IS NULL
       AND (expires_at IS NULL OR expires_at>now())) THEN RETURN NULL; END IF;
  SELECT j.body->'ids'||jsonb_build_object('position',j.position) INTO receipt
    FROM mission_control.run_journal j WHERE j.run_id=p_run_id AND j.event_type='container.limit_extended'
      AND j.body->>'address'=p_address AND (j.body->'ids'->>'observed')::bigint=p_position
      AND (j.body->'ids'->>'limit')::integer=p_limit AND j.body->'ids'->>'person'=p_actor::text;
  IF FOUND THEN RETURN receipt; END IF;
  SELECT position INTO current_pos FROM mission_control.run WHERE id=p_run_id AND status='active' FOR UPDATE;
  IF current_pos IS DISTINCT FROM p_position THEN RETURN NULL; END IF;
  SELECT * INTO holder FROM mission_control.unit WHERE run_id=p_run_id AND address=p_address FOR UPDATE;
  IF NOT FOUND OR NOT holder.held OR holder.status<>'rejected' OR NOT
      ((holder.kind='map' AND holder.wait_detail='MAP_ITEM_LIMIT') OR
       (holder.kind='loop' AND holder.wait_detail='max_iterations')) THEN RETURN NULL; END IF;
  IF holder.kind='loop' THEN
    old_limit:=(holder.expansion->>'max_iterations')::integer;
  ELSE
    SELECT (c.graph::jsonb->'stages'->holder.stage->'kind_fields'->>'max_items')::integer INTO old_limit
      FROM mission_control.effective_run_configuration c WHERE c.run_id=p_run_id;
    SELECT d->'witness'->'source' INTO origin FROM mission_control.run_journal j
      CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') d
      WHERE j.run_id=p_run_id AND j.kind='decision' AND d->>'address'=p_address
        AND d->>'wait_detail'='MAP_ITEM_LIMIT' ORDER BY j.position DESC LIMIT 1;
    SELECT greatest(old_limit,max((j.body->'ids'->>'limit')::integer)) INTO old_limit
      FROM mission_control.run_journal j WHERE j.run_id=p_run_id AND j.event_type='container.limit_extended'
      AND j.body->>'address'=p_address;
    IF origin IS NULL THEN RETURN NULL; END IF;
  END IF;
  IF p_limit IS NULL OR old_limit IS NULL OR p_limit<=old_limit THEN RETURN NULL; END IF;
  receipt:=jsonb_build_object('run_id',p_run_id,'address',p_address,'scope',holder.scope,'target',holder.kind,
      'observed',p_position,'previous',old_limit,'limit',p_limit,'person',p_actor,'source',origin);
  UPDATE mission_control.unit SET status='ready',held=false,wait_reason=NULL,wait_detail=NULL,
      release_result='release',updated_at=now(), expansion=CASE WHEN kind='loop'
          THEN expansion||jsonb_build_object('max_iterations',p_limit) ELSE expansion END
    WHERE run_id=p_run_id AND address=p_address;
  PERFORM mission_control.append_event(p_run_id,holder.scope,'container.limit_extended',p_address,holder.attempt,receipt);
  pos:=mission_control.take_positions(p_run_id,1);
  UPDATE mission_control.run_journal SET position=pos WHERE run_id=p_run_id AND tx=txid_current() AND position IS NULL;
  UPDATE mission_control.run_head SET position=pos,hint=true,hint_set_at=now()
    WHERE run_id=p_run_id AND scope=holder.scope;
  RETURN receipt||jsonb_build_object('position',pos);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.extend_container_limit FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.fence_export_delivery(p_key uuid,p_claim uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE run_ uuid;
BEGIN
 SELECT s.run_id INTO run_ FROM export_delivery d JOIN export_selection s ON s.seq=d.selection
 JOIN run r ON r.id=s.run_id AND r.status='ended' AND r.accepted
 JOIN launch_decision l ON l.run_id=r.id AND l.kind='person' AND l.sponsor_id=s.sponsor_id
 JOIN approval a ON a.id=l.approval_id AND a.run_id=r.id AND a.kind='one_start' AND a.state='used'
   AND a.configuration_hash=r.configuration_hash
 JOIN principal p ON p.id=s.sponsor_id AND p.kind='person' AND p.revoked_at IS NULL
   AND (p.expires_at IS NULL OR p.expires_at>clock_timestamp())
 JOIN catalog_item i ON i.tenant_id=s.tenant_id AND i.ref=s.effect AND i.hash=s.effect_hash
   AND i.state='active' AND i.runnable AND i.admitted
 WHERE d.tenant_id=current_tenant() AND d.key=p_key AND d.claim_id=p_claim
   AND d.state IN ('pending','reconciling') AND d.retry_at>clock_timestamp()
   AND catalog_item_granted(s.tenant_id,p.id,i.kind,i.item)
 FOR UPDATE OF d FOR SHARE OF p,i,r,l,a;
 IF NOT FOUND THEN RETURN false; END IF;
 RETURN selected_effect_line(run_);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.fence_export_delivery FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.find_ceremony_person(p_kind text,p_value text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT jsonb_build_object('id',p.id,'tenant',p.tenant_id,'application',t.application,'name',p.issuer_subject,
    'issuer',p.issuer,'passkey',k.id,'public_key',k.public_key,'counter',k.counter)
 FROM principal p JOIN tenant t ON t.id=p.tenant_id
 LEFT JOIN person_passkey k ON p_kind='credential' AND k.person=p.id AND k.credential=p_value
 WHERE p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now()) AND p.kind='person'
 AND ((p_kind='credential' AND k.id IS NOT NULL) OR (p_kind='enrol' AND EXISTS
    (SELECT 1 FROM person_enrolment e WHERE e.token_hash=p_value AND e.person=p.id AND NOT e.used AND e.expires_at>now())))
 AND (SELECT count(*) FROM person_challenge f WHERE f.person=p.id AND NOT f.accepted AND f.used_at>now()-interval '15 minutes')<10
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.find_ceremony_person FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.find_principal(p_issuer text, p_subject text)
RETURNS TABLE (id uuid, kind text, tenant_id uuid, application text, revoked boolean, operations text[])
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
#variable_conflict use_column
BEGIN
  RETURN QUERY
  SELECT p.id, p.kind, p.tenant_id, t.application,
         (p.revoked_at IS NOT NULL OR (p.expires_at IS NOT NULL AND p.expires_at <= now())), p.operations
  FROM mission_control.principal p
  JOIN mission_control.tenant t ON t.id = p.tenant_id
  WHERE p.issuer = p_issuer AND p.issuer_subject = p_subject;
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.find_principal FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.finish_export_delivery(p_key uuid,p_claim uuid,p_state text,p_receipt jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 IF p_state IS NULL OR p_state NOT IN ('delivered','refused','reconciling')
 OR jsonb_typeof(p_receipt) IS DISTINCT FROM 'object' OR octet_length(p_receipt::text)>1048576
 THEN RETURN false; END IF;
 UPDATE export_delivery SET state=p_state,receipt=p_receipt,claim_id=NULL,retry_at=clock_timestamp()+interval '10 seconds'
 WHERE tenant_id=current_tenant() AND key=p_key AND claim_id=p_claim AND state IN ('pending','reconciling');
 RETURN FOUND;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.finish_export_delivery FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.finish_operator_result(p_run_id uuid, p_address text, p_attempt integer, p_key text, p_holder uuid, p_hash text, p_failure jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.operator_result%ROWTYPE;
BEGIN
  SELECT * INTO v_row FROM mission_control.operator_result WHERE cache_key=p_key AND run_id=p_run_id
      AND address=p_address AND attempt=p_attempt AND holder=p_holder FOR UPDATE;
  IF NOT FOUND THEN RETURN false; END IF;
  IF v_row.state <> 'claimed' THEN
    RETURN v_row.result_hash IS NOT DISTINCT FROM p_hash AND v_row.failure IS NOT DISTINCT FROM p_failure;
  END IF;
  IF (p_hash IS NULL) = (p_failure IS NULL) THEN RAISE EXCEPTION 'Expected a result or failure'; END IF;
  IF p_hash IS NOT NULL THEN
    PERFORM mission_control.use_blob(mission_control.current_tenant(),p_hash,'unit_attempt',
       p_run_id::text||'/'||p_address||'/'||p_attempt::text||'/operator/'||p_key);
  END IF;
  UPDATE mission_control.operator_result SET state=CASE WHEN p_hash IS NULL THEN 'refused' ELSE 'committed' END,
      result_hash=p_hash,failure=p_failure WHERE cache_key=p_key AND holder=p_holder AND tenant_id=v_row.tenant_id;
  RETURN true;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.finish_operator_result FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.fork_group_start(p_ref uuid,p_hash text,p_actor uuid,p_operation text,p_start_operation text,p_act uuid,p_key uuid,
 p_signed jsonb,p_plan_text text,p_launches jsonb,p_chain jsonb,p_authority jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE preview_ fork_preview%ROWTYPE; group_ fork_group%ROWTYPE; c_ effective_run_configuration%ROWTYPE;
 d_ effective_run_configuration%ROWTYPE; account_ run_money_account%ROWTYPE; plan_ jsonb; src_ jsonb; line_ jsonb;
 variant_ jsonb; out_ jsonb:='[]'; grant_ jsonb; copy_ jsonb; amount_ numeric; required_ numeric; available_ numeric;
 call_ jsonb; point_ jsonb; target_ uuid; t_ uuid:=current_tenant(); reviewed_ boolean;
BEGIN
 SELECT * INTO preview_ FROM fork_preview WHERE tenant_id=t_ AND id=p_ref FOR UPDATE;
 IF NOT FOUND OR NOT steering_authorized(preview_.run_id,p_actor,p_operation) OR NOT record_permitted(preview_.run_id,p_actor,'')
   OR p_hash<>preview_.plan_hash OR NOT EXISTS(SELECT 1 FROM person_page_act WHERE id=p_act AND tenant_id=t_
     AND person=p_actor AND passkey=p_key AND operation=p_operation AND expires_at>now()
     AND fields=jsonb_build_object('plan_ref',p_ref,'plan_hash',p_hash,'destinations',p_signed)) THEN RETURN NULL; END IF;
 SELECT * INTO group_ FROM fork_group WHERE id=p_ref;
 IF FOUND THEN
   IF group_.signed_destinations IS DISTINCT FROM p_signed THEN RETURN jsonb_build_object('state','conflict'); END IF;
   RETURN jsonb_build_object('state','started','group',p_ref,'destinations',p_signed,'starts',(SELECT jsonb_agg(jsonb_build_object('run_id',l.run_id,'origin',l.point_copy) ORDER BY l.name) FROM fork_line l WHERE l.group_id=p_ref));
 END IF;
 IF preview_.expires_at<=now() OR 'sha256:'||encode(sha256(convert_to(p_plan_text,'UTF8')),'hex')<>p_hash THEN
   RETURN jsonb_build_object('state','stale_plan'); END IF;
 plan_:=p_plan_text::jsonb;src_:=plan_->'source';point_:=src_#>'{point,handle}';
 IF src_->>'run_id'<>preview_.run_id::text OR jsonb_typeof(p_signed)<>'array'
    OR jsonb_array_length(p_signed)<>jsonb_array_length(plan_->'variants') THEN RETURN jsonb_build_object('state','invalid');END IF;
 PERFORM 1 FROM run WHERE id=preview_.run_id FOR UPDATE;
 -- A reviewed snapshot is restored from its review point, never from a provider thread. Once the source line
 -- has frozen a publication there is nothing left to choose between, so it is refused.
 reviewed_:=src_#>>'{point,kind}'='reviewed snapshot';
 IF reviewed_ THEN
   IF NOT EXISTS(SELECT FROM review_point WHERE tenant_id=t_ AND run_id=preview_.run_id AND address=src_->>'address'
       AND round=(src_->>'generation')::integer AND position=(src_->>'position')::bigint
       AND act::text=src_#>>'{point,act}' AND packet_hash=src_#>>'{point,packet_hash}') THEN
     RETURN jsonb_build_object('state','point_unavailable','code','MCF04'); END IF;
   IF EXISTS(SELECT FROM export_selection WHERE tenant_id=t_ AND run_id=preview_.run_id) THEN
     RETURN jsonb_build_object('state','source_published'); END IF;
 END IF;
 IF EXISTS(SELECT FROM effect_invocation WHERE run_id=preview_.run_id AND address IN
     (SELECT x->>'address' FROM jsonb_array_elements(plan_->'frontier') x)) THEN
   RETURN jsonb_build_object('state','effect_already_started'); END IF;
 SELECT * INTO STRICT c_ FROM effective_run_configuration WHERE run_id=preview_.run_id;
 PERFORM 1 FROM sponsor_money_account WHERE tenant_id=t_ AND payer=p_actor FOR UPDATE;
 SELECT * INTO account_ FROM run_money_account WHERE run_id=preview_.run_id AND payer=p_actor FOR UPDATE;
 IF NOT FOUND THEN RETURN jsonb_build_object('state','funding_required'); END IF;
 SELECT sum((v#>>'{allocation,USD}')::numeric) INTO required_ FROM jsonb_array_elements(plan_->'variants') v;
 SELECT account.maximum_usd - coalesce((SELECT sum(CASE WHEN r.status='ended' THEN
    (SELECT coalesce(sum(m.amount_usd),0) FROM money_posting m WHERE m.run_id=a.run_id)
    ELSE a.maximum_usd END) FROM run_money_account a JOIN run r ON r.id=a.run_id WHERE a.payer=p_actor),0)
    INTO available_ FROM sponsor_money_account account WHERE tenant_id=t_ AND payer=p_actor;
 IF required_>available_ THEN RETURN jsonb_build_object('state','budget_wait','available_usd',available_,'required_usd',required_); END IF;
 FOR variant_ IN SELECT v FROM jsonb_array_elements(plan_->'variants') v ORDER BY v->>'name' LOOP
   SELECT x INTO line_ FROM jsonb_array_elements(p_signed) x WHERE x->>'name'=variant_->>'name';
   IF line_ IS NULL OR line_->>'diff_hash' IS DISTINCT FROM variant_->>'diff_hash' THEN RETURN jsonb_build_object('state','wrong_diff'); END IF;
   target_:=(line_->>'run_id')::uuid;
   SELECT ec.* INTO d_ FROM effective_run_configuration ec JOIN run r ON r.id=ec.run_id WHERE r.status='pending' AND r.id=target_
     AND ec.tenant_id=t_ AND ec.workflow_id=c_.workflow_id AND ec.hash=line_->>'configuration_hash' FOR UPDATE OF r;
   IF NOT FOUND OR (d_.graph::jsonb#>>'{ceilings,run_usd_micros}')::bigint IS DISTINCT FROM
       ((variant_#>>'{allocation,USD}')::numeric*1000000)::bigint OR d_.stage_configurations IS DISTINCT FROM c_.stage_configurations OR d_.graph::jsonb#-'{ceilings,run_usd_micros}'
      IS DISTINCT FROM c_.graph::jsonb#-'{ceilings,run_usd_micros}' OR d_.lock_hash<>c_.lock_hash OR d_.scheduler<>c_.scheduler
      OR NOT EXISTS(SELECT 1 FROM approval WHERE run_id=target_ AND configuration_hash=d_.hash AND tenant_id=t_
           AND state='approved' AND answered_by=p_actor AND answer='yes' AND lapses_at>now())
     THEN RETURN jsonb_build_object('state','pending_authority_required');END IF;
 END LOOP;
 INSERT INTO fork_group(tenant_id,id,source_run,actor,act,plan_hash,plan,signed_destinations)
   VALUES(t_,p_ref,preview_.run_id,p_actor,p_act,p_hash,plan_,p_signed);
 FOR variant_ IN SELECT v FROM jsonb_array_elements(plan_->'variants') v ORDER BY v->>'name' LOOP
   SELECT x INTO STRICT line_ FROM jsonb_array_elements(p_signed) x WHERE x->>'name'=variant_->>'name';
   target_:=(line_->>'run_id')::uuid;amount_:=(variant_#>>'{allocation,USD}')::numeric;
   SELECT x INTO STRICT call_ FROM jsonb_array_elements(p_launches) x WHERE x->>'run_id'=target_::text;
   INSERT INTO fork_line VALUES(t_,target_,p_ref,variant_->>'name',amount_,'{}');
   grant_:=start_run(target_,(call_->>'decision')::uuid,p_start_operation,(call_->>'audit')::uuid,p_actor,p_chain,p_authority,call_->>'request');
   IF grant_->>'sponsor_id' IS DISTINCT FROM p_actor::text THEN RAISE EXCEPTION 'fork launch payer changed'; END IF;
   UPDATE run_money_account SET maximum_usd=amount_ WHERE run_id=target_ AND payer=p_actor;
   IF NOT FOUND THEN PERFORM open_run_money(target_,p_actor,(amount_*1000000)::bigint); END IF;
   IF reviewed_ THEN
     copy_:=jsonb_build_object('restore_level','reviewed snapshot','run_id',preview_.run_id,'address',src_->>'address',
       'round',(src_->>'generation')::integer,'position',(src_->>'position')::bigint);
   ELSE
     copy_:=restore_fork_point(preview_.run_id,src_->>'address',(src_->>'attempt')::integer,(src_->>'generation')::integer,
        point_->>'thread_id',point_->>'checkpoint_ns',point_->>'checkpoint_id',1,call_->>'thread',target_,1);
   END IF;
   UPDATE fork_line SET point_copy=copy_ WHERE run_id=target_;
   PERFORM link_fork_heads(target_);
   out_:=out_||jsonb_build_array(line_||jsonb_build_object('origin',copy_,'start',grant_));
 END LOOP;
 RETURN jsonb_build_object('state','started','group',p_ref,'destinations',p_signed,'starts',out_);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.fork_group_start FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.index_catalog_search(p_tenant_id uuid, p_principal_id uuid, p_ref text, p_hash text, p_definitions_hash text, p_docs jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF NOT EXISTS (SELECT FROM mission_control.catalog_item i WHERE i.tenant_id = p_tenant_id
    AND i.ref = p_ref AND i.hash = p_hash AND i.definitions_hash IS NOT DISTINCT FROM p_definitions_hash
    AND i.admitted AND i.runnable AND i.state = 'active'
    AND mission_control.catalog_item_granted(p_tenant_id, p_principal_id, i.kind, i.item) FOR SHARE) THEN
    RETURN false;
  END IF;
  IF p_docs->>'version' IS DISTINCT FROM '3' OR jsonb_typeof(p_docs->'docs') IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"search_version"}';
  END IF;
  IF EXISTS (SELECT e->>'doc_ref' FROM jsonb_array_elements(p_docs->'docs') e GROUP BY 1 HAVING count(*) > 1)
    OR (SELECT count(*) FROM jsonb_array_elements(p_docs->'docs') e WHERE e->>'doc_ref' = p_ref) <> 1 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"search_duplicate"}';
  END IF;
  -- One indexer at a time for an item; a second finds the rows written and changes nothing.
  PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant_id::text || ' ' || p_ref, 0));
  IF EXISTS (SELECT FROM mission_control.catalog_search_doc d WHERE d.tenant_id = p_tenant_id
    AND d.doc_ref = p_ref AND d.hash = p_hash AND d.definitions_hash IS NOT DISTINCT FROM p_definitions_hash) THEN
    RETURN true;
  END IF;
  DELETE FROM mission_control.catalog_search_doc WHERE tenant_id = p_tenant_id AND item_ref = p_ref;
  INSERT INTO mission_control.catalog_search_doc (tenant_id, doc_ref, item_ref, hash, definitions_hash,
      parent_ref, family, kind, title, summary, body, keywords, facets)
    SELECT p_tenant_id, d.doc_ref, p_ref, p_hash, p_definitions_hash,
      CASE WHEN d.doc_ref = p_ref THEN NULL ELSE coalesce(d.parent_ref, p_ref) END,
      d.family, d.kind, d.title, coalesce(d.summary, ''), coalesce(d.body, ''),
      coalesce(d.keywords, ''), coalesce(d.facets, '{}'::jsonb)
    FROM jsonb_to_recordset(p_docs->'docs') AS d(doc_ref text, parent_ref text, family text, kind text,
      title text, summary text, body text, keywords text, facets jsonb);
  RETURN true;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.index_catalog_search FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.inspect_output_edit(p_request uuid,p_actor uuid,p_parent uuid,p_hash text)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT CASE WHEN ed.request_ref IS NOT NULL THEN
      CASE WHEN ed.actor=p_actor AND ed.parent=p_parent AND ed.argument_hash=p_hash THEN ed.reply || jsonb_build_object('wake_scope',u.scope)
           ELSE jsonb_build_object('state','operation_conflict') END
    WHEN q.choice IS DISTINCT FROM ('edit:'||p_parent::text||':'||p_hash) OR r.revision_id IS NULL
      THEN jsonb_build_object('state','not_approved')
    ELSE jsonb_build_object('state','approved','run_id',q.run_id,'address',r.address,'attempt',r.attempt,
           'output',r.output,'configuration_hash',a.configuration_hash,'contract_hash',r.contract_hash,
           'media_type',r.media_type,'scope',u.scope,'stated',r.stated-'assessment')
    END
  FROM stage_request q JOIN principal p ON p.id=q.reviewer AND p.kind='person' AND p.revoked_at IS NULL
    AND (p.expires_at IS NULL OR p.expires_at>now())
  LEFT JOIN output_edit ed ON ed.request_ref=q.request_ref
  LEFT JOIN output_revision r ON r.revision_id=p_parent AND r.run_id=q.run_id
  LEFT JOIN unit_attempt a ON (a.run_id,a.address,a.attempt)=(r.run_id,r.address,r.attempt)
  LEFT JOIN unit u ON (u.run_id,u.address)=(r.run_id,r.address)
  WHERE q.tenant_id=current_tenant() AND q.request_ref=p_request AND q.reviewer=p_actor
    AND q.answered_by=p_actor AND q.answer_ref IS NOT NULL
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.inspect_output_edit FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.issue_person_enrolment(p_tenant uuid,p_person uuid,p_issuer text,p_name text,p_operations text[],p_items text[],p_hash text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM tenant WHERE id=p_tenant) OR p_operations IS NULL OR cardinality(p_operations)=0
    OR p_items IS NULL OR p_hash !~ '^[a-f0-9]{64}$' THEN RETURN false; END IF;
 INSERT INTO principal(id,tenant_id,kind,issuer,issuer_subject,operations,catalog_items,written_by)
    VALUES(p_person,p_tenant,'person',p_issuer,p_name,p_operations,p_items,'installer')
    ON CONFLICT(id) DO NOTHING;
 PERFORM 1 FROM principal WHERE id=p_person AND tenant_id=p_tenant AND kind='person' AND issuer=p_issuer
    AND issuer_subject=p_name AND operations=p_operations AND catalog_items=p_items AND revoked_at IS NULL FOR UPDATE;
 IF NOT FOUND OR EXISTS(SELECT 1 FROM person_passkey WHERE person=p_person) THEN RETURN false; END IF;
 UPDATE person_enrolment SET used=true WHERE person=p_person AND NOT used;
 INSERT INTO person_enrolment(tenant_id,person,token_hash,expires_at) VALUES(p_tenant,p_person,p_hash,now()+interval '24 hours');
 RETURN true;
END $$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.issue_person_enrolment FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.load_state(p_run_id uuid, p_scope text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
    SELECT CASE WHEN r.id IS NULL OR h.run_id IS NULL THEN jsonb_build_object('run', NULL) ELSE jsonb_build_object(
      'run', jsonb_build_object('status', r.status, 'result', r.result, 'position', r.position),
      'head', (SELECT max(position) FROM mission_control.run_head WHERE run_id=p_run_id),
      'units', (
        SELECT COALESCE(jsonb_agg(
                 (to_jsonb(u) - 'tenant_id' - 'run_id') || CASE WHEN u.kind='effect' THEN jsonb_build_object(
                   'expansion',coalesce(u.expansion,'{}')||jsonb_build_object('line_selected',mission_control.selected_effect_line(p_run_id)))
                   ELSE '{}'::jsonb END || jsonb_build_object(
                   'pending', (a.attempt IS NOT NULL AND a.settled_at IS NULL),
                   'holds_slot', (u.kind IN ('agent','call') AND u.status IN ('running', 'paused', 'waiting')
                                  AND a.attempt IS NOT NULL AND a.settled_at IS NULL),
                   'start_listed', (a.start_listed_at IS NOT NULL),
                   'session_started', (a.session_started_at IS NOT NULL),
                   'admitted_at',a.admitted_at,'first_model_call_at',a.first_model_call_at,
                   'last_mark_at', greatest(a.start_listed_at, a.session_started_at, a.alive_at))
                 ORDER BY u.address COLLATE "C"), '[]'::jsonb)
          FROM mission_control.unit u
          LEFT JOIN mission_control.unit_attempt a
                 ON a.run_id = u.run_id AND a.address = u.address AND a.attempt = u.attempt
         WHERE u.run_id = p_run_id),
      'facts', (
        SELECT COALESCE(jsonb_agg(jsonb_build_object('address', f.address, 'name', f.name, 'value', f.value,
                                                     'attempt', f.attempt)
                                  ORDER BY f.address COLLATE "C", f.attempt, f.name), '[]'::jsonb)
          FROM mission_control.fact f WHERE f.run_id = p_run_id),
      'edge_outcomes', (
        SELECT COALESCE(jsonb_agg(jsonb_build_object('upstream', e.upstream, 'consumer', e.consumer,
                                                     'form', e.form, 'outcome', e.outcome)
                                  ORDER BY e.upstream COLLATE "C", e.consumer COLLATE "C", e.form),
                        '[]'::jsonb)
          FROM mission_control.edge_outcome e WHERE e.run_id = p_run_id),
      'accepted_heads', (
        SELECT COALESCE(jsonb_agg(jsonb_build_object('address', ah.address, 'output', ah.output, 'hash', ah.hash,
                                                     'size', ah.size, 'media_type', ah.media_type,
                                                     'attempt', ah.attempt) ||
                                  CASE WHEN selected.revision_id IS NULL THEN '{}'::jsonb ELSE
                                    jsonb_strip_nulls(jsonb_build_object('revision_id',selected.revision_id,
                                        'revision',selected.revision,'assessment',selected.stated->'assessment')) END
                                  ORDER BY ah.address COLLATE "C", ah.attempt, ah.output), '[]'::jsonb)
          FROM mission_control.accepted_head ah LEFT JOIN LATERAL (
            -- A line's own decision wins; a head it has none of was linked from its parent at the fork.
            SELECT x.revision_id,x.revision,x.stated FROM (
              (SELECT r.revision_id,r.revision,r.stated,0 AS rank FROM mission_control.accepted_head_history h
                JOIN mission_control.output_revision r USING (revision_id)
                JOIN mission_control.run_journal j ON j.run_id=h.run_id AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
               WHERE h.run_id=ah.run_id AND h.address=ah.address AND h.output=ah.output
               ORDER BY j.position DESC LIMIT 1)
              UNION ALL
              (SELECT r.revision_id,r.revision,r.stated,1 FROM mission_control.accepted_head_history h
                JOIN mission_control.output_revision r ON r.revision_id=h.revision_id AND r.run_id<>h.run_id
               WHERE h.run_id=ah.run_id AND h.address=ah.address AND h.output=ah.output
               ORDER BY h.decision_tx DESC LIMIT 1)) x
            ORDER BY x.rank LIMIT 1
          ) selected ON TRUE WHERE ah.run_id = p_run_id),
      'settlements', (
        SELECT COALESCE(jsonb_agg(jsonb_build_object('address', a.address, 'attempt', a.attempt,
                                                     'settlement', a.settlement, 'saved_result', a.saved_result,
                                                     'result_hash', a.result_hash)
                                  ORDER BY a.address COLLATE "C", a.attempt), '[]'::jsonb)
          FROM mission_control.unit_attempt a
          JOIN mission_control.unit u ON u.run_id = a.run_id AND u.address = a.address
         WHERE a.run_id = p_run_id AND u.scope = p_scope
           AND a.settled_at IS NOT NULL AND a.decided_at IS NULL),
      'conditions', (
        SELECT COALESCE(jsonb_agg(jsonb_build_object('address', a.address, 'attempt', a.attempt,
                                                     'session', a.conditions->-1->'session',
                                                     'wait_id', a.conditions->-1->'wait_id',
                                                     'condition', a.conditions->-1->'condition',
                                                     'index', jsonb_array_length(a.conditions) - 1)
                                  ORDER BY a.address COLLATE "C", a.attempt), '[]'::jsonb)
          FROM mission_control.unit_attempt a
          JOIN mission_control.unit u ON u.run_id = a.run_id AND u.address = a.address
         WHERE a.run_id = p_run_id AND u.scope = p_scope
           AND a.settled_at IS NULL AND jsonb_array_length(a.conditions) > a.conditions_decided),
      'allocated_slots', (SELECT l.allocated_slots FROM mission_control.stage_call l WHERE l.callee_run_id=r.id),
      'commands', CASE WHEN EXISTS (SELECT 1 FROM mission_control.stage_call l
                                    WHERE l.callee_run_id=r.id AND l.cancel_requested)
                            OR EXISTS (SELECT 1 FROM mission_control.run_journal j WHERE j.run_id=r.id
                                       AND j.event_type='run.stop_requested')
                   THEN '[{"kind":"stop"}]'::jsonb ELSE '[]'::jsonb END ||
         (SELECT coalesce(jsonb_agg(jsonb_build_object('kind','stop','prefix',f.prefix) ORDER BY f.position),'[]'::jsonb)
            FROM mission_control.run_prefix_stop f WHERE f.run_id=r.id) ||
         (SELECT coalesce(jsonb_agg(jsonb_build_object('kind','pause','prefix',f.prefix) ORDER BY f.applied),'[]'::jsonb)
            FROM mission_control.run_control_fence f WHERE f.run_id=r.id AND f.cleared IS NULL) ||
         (SELECT coalesce(jsonb_agg(j.body->'ids'||'{"kind":"limit_extended"}'::jsonb ORDER BY j.position),'[]'::jsonb)
          FROM mission_control.run_journal j WHERE j.run_id=r.id AND j.event_type='container.limit_extended'),
      'timers', '[]'::jsonb) END
      FROM (SELECT 1) AS one
      LEFT JOIN mission_control.run r ON r.id = p_run_id
      LEFT JOIN mission_control.run_head h ON h.run_id = p_run_id AND h.scope = p_scope
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.load_state FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.mark_blob_lost(p_hash text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := current_tenant();
  v_state text;
BEGIN
  IF p_hash IS NULL OR p_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC708', MESSAGE = 'BLOB_INVALID',
      DETAIL = json_build_object('hash', p_hash)::text;
  END IF;
  UPDATE blob SET state = 'lost', state_at = now()
  WHERE tenant_id = v_tenant AND hash = p_hash AND state = 'present'
  RETURNING state INTO v_state;
  IF NOT FOUND THEN
    SELECT state INTO v_state FROM blob WHERE tenant_id = v_tenant AND hash = p_hash;
  END IF;
  RETURN v_state;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.mark_blob_lost FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.mark_command_applied(p_run_id uuid,p_address text,p_attempt integer,p_generation integer,p_received bigint,p_claimant uuid,p_boundary text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE cmd mission_control.addressed_command%ROWTYPE; pos bigint; state text:='applied';
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  SELECT * INTO cmd FROM mission_control.addressed_command WHERE run_id=p_run_id AND address=p_address
    AND attempt=p_attempt AND generation=p_generation AND received=p_received FOR UPDATE;
  IF NOT FOUND THEN RETURN '{"state":"unavailable"}'; END IF;
  IF cmd.claimant IS DISTINCT FROM p_claimant THEN RETURN '{"state":"stale_claimant"}'; END IF;
  IF cmd.disposition<>'accepted' THEN RETURN jsonb_build_object('state',cmd.disposition,'applied',cmd.applied); END IF;
  IF cmd.expires_at<=clock_timestamp() THEN RETURN '{"state":"stale_claimant"}'; END IF;
  IF NOT mission_control.steering_live(p_run_id,p_address,p_attempt,p_generation) THEN state:='stale';
  ELSIF NOT mission_control.steering_authorized(p_run_id,cmd.actor,cmd.operation) THEN state:='revoked';
  ELSIF cmd.kind IN ('relay','interrupt') AND mission_control.native_child_drive(p_run_id,p_address,p_attempt) THEN state:='unsupported_target'; END IF;
  pos:=mission_control.command_event(p_run_id,p_address,p_attempt,CASE WHEN state='applied' THEN 'command.applied' ELSE 'command.refused' END,
    jsonb_build_object('digest',cmd.digest,'request_id',cmd.request_id,'generation',p_generation,'boundary',p_boundary,'claimant',p_claimant,'disposition',state));
  UPDATE mission_control.addressed_command SET applied=CASE WHEN state='applied' THEN pos END,disposition=state,boundary=p_boundary
    WHERE run_id=p_run_id AND received=p_received;
  RETURN jsonb_build_object('state',state,'position',pos);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.mark_command_applied FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.park_budget_unit(p_run_id uuid,p_address text,p_attempt integer,p_session integer,p_wait_id text,p_snapshot text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  PERFORM mission_control.use_blob(mission_control.current_tenant(),p_snapshot,'budget_workspace',
      p_run_id||'/'||p_address||'/'||p_attempt||'/'||p_session||'/'||p_wait_id);
  INSERT INTO mission_control.budget_workspace VALUES(mission_control.current_tenant(),p_run_id,p_address,
    p_attempt,p_session,p_wait_id,p_snapshot) ON CONFLICT DO NOTHING;
  IF NOT EXISTS(SELECT 1 FROM mission_control.budget_workspace WHERE run_id=p_run_id AND address=p_address
     AND attempt=p_attempt AND session=p_session AND wait_id=p_wait_id AND snapshot_hash=p_snapshot) THEN
     RAISE EXCEPTION USING ERRCODE='MC599',MESSAGE='budget_workspace_changed'; END IF;
  RETURN mission_control.record_unit_condition(p_run_id,p_address,p_attempt,p_session,p_wait_id,'paused');
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.park_budget_unit FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.person_act(p_mode text,p_person uuid,p_actor uuid,p_id uuid,p_request text,p_name text,p_fields jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE a person_page_act%ROWTYPE;
BEGIN
 IF p_mode='request' THEN
   INSERT INTO person_page_act(tenant_id,person,creator,request_id,operation,fields)
    VALUES(current_tenant(),p_person,p_actor,p_request,p_name,p_fields)
    ON CONFLICT(tenant_id,creator,request_id) DO NOTHING;
   SELECT * INTO a FROM person_page_act WHERE tenant_id=current_tenant() AND creator=p_actor AND request_id=p_request;
   IF a.operation<>p_name OR a.fields<>p_fields OR a.person<>p_person THEN RETURN jsonb_build_object('state','conflict'); END IF;
 ELSE
   SELECT * INTO a FROM person_page_act WHERE tenant_id=current_tenant() AND id=p_id AND person=p_person AND person=p_actor;
   IF NOT FOUND OR a.expires_at<=now() THEN RETURN NULL; END IF;
   IF p_mode='finish' THEN
     UPDATE person_page_act SET reply=coalesce(reply,p_fields) WHERE id=a.id AND passkey IS NOT NULL RETURNING * INTO a;
     IF NOT FOUND THEN RETURN NULL; END IF;
   END IF;
 END IF;
 RETURN jsonb_build_object('state',CASE WHEN a.reply IS NULL THEN 'pending' ELSE 'settled' END,
    'id',a.id,'person',a.person,'operation',a.operation,'fields',a.fields,'passkey',a.passkey,'reply',a.reply);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.person_act FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.pin_session_memory(p_run_id uuid,p_address text,p_attempt integer,p_session integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE tenant uuid:=mission_control.current_tenant(); note mission_control.entry%ROWTYPE; v bigint;
BEGIN
 IF NOT mission_control.steering_live(p_run_id,p_address,p_attempt,p_session) OR NOT EXISTS(
    SELECT 1 FROM mission_control.unit_attempt a WHERE a.tenant_id=tenant AND a.run_id=p_run_id AND
      a.address=p_address AND a.attempt=p_attempt) THEN RETURN NULL; END IF;
 IF EXISTS(SELECT 1 FROM mission_control.run_memory_policy p WHERE p.run_id=p_run_id AND NOT p.enabled) THEN
    RETURN NULL;
 END IF;
 SELECT e.* INTO note FROM mission_control.entry e WHERE e.tenant_id=tenant AND e.run_id=p_run_id
   AND e.unit_address=p_address AND e.attempt=p_attempt AND e.session=p_session-1 AND e.sub=''
   AND e.kind='relay' AND e.state='closed' AND e.body_hash IS NOT NULL ORDER BY e.position DESC LIMIT 1;
 IF NOT FOUND THEN RETURN NULL; END IF;
 INSERT INTO mission_control.memory_version VALUES(tenant,p_run_id,p_address,p_attempt,note.position,note.session,note.body_hash)
 ON CONFLICT DO NOTHING;
 INSERT INTO mission_control.memory_use VALUES(tenant,p_run_id,p_address,p_attempt,p_session,note.position)
 ON CONFLICT DO NOTHING;
 SELECT u.version INTO v FROM mission_control.memory_use u WHERE u.run_id=p_run_id AND u.address=p_address AND
    u.attempt=p_attempt AND u.session=p_session;
 RETURN (SELECT jsonb_build_object('version',m.version,'source_session',m.session,'hash',m.body_hash,
    'source',p_address,'attempt',p_attempt) FROM mission_control.memory_version m WHERE
    (m.run_id,m.address,m.attempt,m.version)=(p_run_id,p_address,p_attempt,v));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.pin_session_memory FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.previous_workflow_export(p_workflow uuid,p_owner uuid,p_export text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT jsonb_build_object('run',s.run_id,'terminal_position',s.terminal_position,'address',v.address,'output',v.output,
  'revision_id',v.revision_id,'revision',v.revision,'attempt',v.attempt,'hash',v.hash,'size',v.size,'media_type',v.media_type)
 FROM workflow w JOIN export_selection s ON s.workflow_id=w.id JOIN output_revision v ON v.revision_id=s.revision_id
 WHERE w.tenant_id=current_tenant() AND w.id=p_workflow AND w.owner_id=p_owner AND s.export_name=p_export
 AND selected_effect_line(s.run_id) ORDER BY s.seq DESC LIMIT 1
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.previous_workflow_export FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.put_catalog_item(p_tenant_id uuid, p_ref text, p_hash text, p_document text, p_admitted boolean, p_runnable boolean, p_tool_definitions jsonb, p_definitions_hash text, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text, p_replace boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_kind text := split_part(p_ref, ':', 1);
  v_item text := split_part(split_part(p_ref, ':', 2), '@', 1);
  v_version text := split_part(p_ref, '@', 2);
  v_document jsonb;
  v_row mission_control.catalog_item%ROWTYPE;
  v_created boolean;
  v_generation text;
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF p_ref IS NULL OR p_ref !~ '^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]{0,127}@(0|[1-9][0-9]*|[0-9]+[a-z][0-9a-z]*)(\.(0|[1-9][0-9]*|[0-9a-z]*[a-z][0-9a-z]*))*$' OR char_length(split_part(p_ref, '@', 2)) > 64 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'ref', 'ref', p_ref)::text;
  END IF;
  IF v_kind NOT IN ('schema', 'check', 'contract_profile', 'operator', 'effect', 'rubric', 'transfer_profile', 'provider', 'model', 'workflow', 'skill', 'mcp_server', 'hook', 'plugin', 'instruction_part', 'agent_profile', 'harness_profile', 'workflow_profile', 'content_type') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'kind', 'ref', p_ref)::text;
  END IF;
  IF p_authority->>'grant' = 'scoped' AND NOT mission_control.catalog_item_granted(
      p_tenant_id, (p_actor_chain->-1->>'principal')::uuid, v_kind, v_item) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_NOT_FOUND',
      DETAIL = json_build_object('ref', p_ref)::text;
  END IF;
  IF p_hash IS NULL OR p_hash !~ '^sha256:[0-9a-f]{64}$' OR p_hash <> 'sha256:' || encode(sha256(convert_to(p_document, 'UTF8')), 'hex') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'hash', 'ref', p_ref)::text;
  END IF;
  BEGIN
    IF octet_length(p_document) <= 1048576 THEN
      v_document := p_document::jsonb;
    END IF;
  EXCEPTION WHEN data_exception THEN
    v_document := NULL;
  END;
  IF jsonb_typeof(v_document) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'document', 'ref', p_ref)::text;
  END IF;
  IF v_document - ARRAY['ref','body'] <> '{}'::jsonb OR v_document->>'ref' IS DISTINCT FROM p_ref
     OR jsonb_typeof(v_document->'body') IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'document', 'ref', p_ref)::text;
  END IF;
  IF p_admitted IS NULL OR p_runnable IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'flags', 'ref', p_ref)::text;
  END IF;
  IF v_kind = 'mcp_server' THEN
    IF jsonb_typeof(p_tool_definitions) IS DISTINCT FROM 'array' OR p_definitions_hash IS NULL
       OR p_definitions_hash !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'definitions', 'ref', p_ref)::text;
    END IF;
    IF EXISTS (SELECT FROM jsonb_array_elements(p_tool_definitions) d
       WHERE CASE WHEN jsonb_typeof(d) <> 'object' THEN true ELSE
         d - ARRAY['name', 'description', 'input_schema'] <> '{}'::jsonb
         OR jsonb_typeof(d->'name') IS DISTINCT FROM 'string' OR jsonb_typeof(d->'description') IS DISTINCT FROM 'string'
         OR jsonb_typeof(d->'input_schema') IS DISTINCT FROM 'object' END) THEN
      RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'definitions', 'ref', p_ref)::text;
    END IF;
  ELSIF p_tool_definitions IS NOT NULL OR p_definitions_hash IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'definitions', 'ref', p_ref)::text;
  END IF;
  IF num_nonnulls(p_operation, p_audit_id, p_subject_id, p_actor_chain, p_authority, p_request_id) NOT IN (0, 6)
     OR p_replace IS NULL OR (p_replace AND p_subject_id IS NOT NULL) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'act', DETAIL = '{"reason":"act"}';
  END IF;
  INSERT INTO mission_control.catalog_item (tenant_id, kind, item, version, version_key, ref, hash, document, state,
      admitted, runnable, tool_definitions, definitions_hash, publisher_id)
    VALUES (p_tenant_id, v_kind, v_item, v_version, mission_control.catalog_version_key(v_version), p_ref,
      p_hash, p_document, 'active', p_admitted, p_runnable, p_tool_definitions, p_definitions_hash, p_subject_id)
    -- Both unique indexes name the same version. A racing insert can encounter either.
    ON CONFLICT DO NOTHING;
  v_created := FOUND;
  IF v_created THEN
    IF p_subject_id IS NOT NULL THEN
      PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
        p_authority, NULL, NULL, NULL, 'item_put', jsonb_build_object('ref', p_ref, 'hash', p_hash), NULL);
    END IF;
  ELSE
    SELECT * INTO STRICT v_row FROM mission_control.catalog_item WHERE tenant_id = p_tenant_id AND ref = p_ref FOR UPDATE;
    IF p_replace AND (v_row.hash <> p_hash OR v_row.state <> 'active') THEN
      UPDATE mission_control.catalog_item SET hash = p_hash, document = p_document, state = 'active',
        state_changed_at = NULL, state_changed_by = NULL, admitted = p_admitted, runnable = p_runnable,
        tool_definitions = p_tool_definitions, definitions_hash = p_definitions_hash WHERE tenant_id = p_tenant_id AND ref = p_ref;
      v_created := true;
    ELSIF v_row.hash <> p_hash THEN
      RAISE EXCEPTION USING ERRCODE = 'MC802', MESSAGE = 'ITEM_VERSION_EXISTS', DETAIL = json_build_object('ref', p_ref, 'hash', v_row.hash)::text;
    END IF;
  END IF;
  v_generation := CASE WHEN v_created THEN mission_control.bump_catalog_generation(p_tenant_id)::text ELSE coalesce((SELECT generation FROM mission_control.catalog_head WHERE tenant_id = p_tenant_id), 0)::text END;
  IF p_authority->>'grant' = 'scoped' THEN
    v_generation := mission_control.read_catalog_items(p_tenant_id,
      (p_actor_chain->-1->>'principal')::uuid, ARRAY[]::text[])->>'generation';
  END IF;
  RETURN jsonb_build_object('ref', p_ref, 'hash', p_hash, 'generation', v_generation, 'created', v_created);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.put_catalog_item FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.put_principal(p_id uuid, p_tenant uuid, p_kind text, p_issuer text, p_subject text, p_expires_at timestamptz) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.principal%ROWTYPE;
  v_other uuid;
BEGIN
  -- Guard 1.
  IF p_id IS NULL OR p_tenant IS NULL OR p_kind IS NULL OR p_issuer IS NULL OR p_subject IS NULL
     OR p_issuer = '' OR p_subject = '' OR char_length(p_subject) > 255 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_invalid',
      DETAIL = json_build_object('id', p_id, 'tenant', p_tenant)::text;
  END IF;
  -- Guard 2: a `run` row is written only by decide_launch.
  IF p_kind NOT IN ('person', 'agent', 'service') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_kind_refused',
      DETAIL = json_build_object('id', p_id, 'kind', p_kind)::text;
  END IF;
  -- Guard 3.
  IF NOT EXISTS (SELECT 1 FROM mission_control.tenant WHERE id = p_tenant) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'tenant_unknown',
      DETAIL = json_build_object('tenant', p_tenant)::text;
  END IF;
  -- Guard 4.
  SELECT * INTO v_row FROM mission_control.principal WHERE id = p_id;
  IF FOUND AND (v_row.tenant_id <> p_tenant OR v_row.kind <> p_kind OR v_row.issuer <> p_issuer
                OR v_row.issuer_subject <> p_subject OR v_row.expires_at IS DISTINCT FROM p_expires_at) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_id_taken',
      DETAIL = json_build_object('id', p_id)::text;
  END IF;
  -- Guard 5.
  SELECT id INTO v_other FROM mission_control.principal
  WHERE issuer = p_issuer AND issuer_subject = p_subject AND id <> p_id;
  IF v_other IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_subject_taken',
      DETAIL = json_build_object('id', p_id, 'issuer', p_issuer, 'subject', p_subject)::text;
  END IF;
  -- Writes: one row; when a row with p_id and the same values exists, nothing.
  -- reading: a concurrent first call can insert between guard 4 and here; its unique violation is judged again
  -- against the committed row: the same values write nothing and return p_id (04's idempotency); another
  -- row with p_id is principal_id_taken, another id with (p_issuer, p_subject) principal_subject_taken
  IF v_row.id IS NULL THEN
    BEGIN
      INSERT INTO mission_control.principal (id, tenant_id, kind, issuer, issuer_subject, expires_at, written_by, created_at)
      VALUES (p_id, p_tenant, p_kind, p_issuer, p_subject, p_expires_at, 'installer', now());
    EXCEPTION WHEN unique_violation THEN
      SELECT * INTO v_row FROM mission_control.principal WHERE id = p_id;
      IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_subject_taken',
          DETAIL = json_build_object('id', p_id, 'issuer', p_issuer, 'subject', p_subject)::text;
      END IF;
      IF v_row.tenant_id <> p_tenant OR v_row.kind <> p_kind OR v_row.issuer <> p_issuer
         OR v_row.issuer_subject <> p_subject OR v_row.expires_at IS DISTINCT FROM p_expires_at THEN
        RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_id_taken',
          DETAIL = json_build_object('id', p_id)::text;
      END IF;
    END;
  END IF;
  RETURN p_id;
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.put_principal FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.put_provider_checkpoint(p_thread_id text, p_checkpoint_ns text, p_checkpoint_id text,
  p_parent_checkpoint_id text, p_run_id uuid, p_unit_address text, p_attempt integer, p_session integer,
  p_body bytea, p_body_hash text, p_body_type text, p_metadata jsonb, p_driver_drive integer,
  p_driver_attempt integer) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := mission_control.current_tenant();
  v_drive integer;
  v_attempt integer;
  v_inserted boolean;
BEGIN
  -- guard 1: exactly one of body and body hash; a body at most 1,048,576 bytes
  -- reading: a body type outside the table's four tags and a null metadata are checkpoint_body_invalid too, so
  -- that no error outside the class MC rises from the columns (01 8: every guard raises a SQLSTATE of class MC)
  IF (p_body IS NULL) = (p_body_hash IS NULL)
     OR (p_body IS NOT NULL AND octet_length(p_body) > 1048576)
     OR p_body_type IS NULL OR p_body_type NOT IN ('msgpack', 'bytes', 'bytearray', 'null')
     OR p_metadata IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC601', MESSAGE = 'checkpoint_body_invalid',
      DETAIL = json_build_object('thread_id', p_thread_id, 'checkpoint_id', p_checkpoint_id,
        'body_bytes', octet_length(p_body), 'body_hash', p_body_hash, 'body_type', p_body_type,
        'metadata_given', p_metadata IS NOT NULL)::text;
  END IF;
  -- guard 2: a body hash names a present blob of the tenant
  IF p_body_hash IS NOT NULL AND NOT mission_control.blob_present(v_tenant, p_body_hash) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC602', MESSAGE = 'checkpoint_blob_missing',
      DETAIL = json_build_object('body_hash', p_body_hash)::text;
  END IF;
  -- guard 3: attempt and session at least 1; thread id 1 to 64 characters
  -- reading: a null namespace, checkpoint id, run id or unit address is checkpoint_key_invalid too (no error
  -- outside the class MC); and so is a key, given with a body hash, whose holder id
  -- '<thread_id>/<checkpoint_ns>/<checkpoint_id>' would exceed 07's 1,000 characters, so that 07's MC708
  -- BLOB_INVALID never rises inside this function. A row with an inline body forms no holder id, so the bound
  -- holds only where a hash is given, taken with the given thread id's own length.
  IF p_attempt IS NULL OR p_attempt < 1 OR p_session IS NULL OR p_session < 1
     OR p_thread_id IS NULL OR char_length(p_thread_id) NOT BETWEEN 1 AND 64
     OR p_checkpoint_ns IS NULL OR p_checkpoint_id IS NULL OR p_run_id IS NULL OR p_unit_address IS NULL
     OR (p_body_hash IS NOT NULL
         AND char_length(p_thread_id) + 2 + char_length(p_checkpoint_ns) + char_length(p_checkpoint_id)
             > 1000) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC603', MESSAGE = 'checkpoint_key_invalid',
      DETAIL = json_build_object('guard', 3, 'thread_id', p_thread_id, 'attempt', p_attempt,
        'session', p_session, 'checkpoint_ns_length', char_length(p_checkpoint_ns),
        'checkpoint_id_length', char_length(p_checkpoint_id))::text;
  END IF;
  -- guard 4: the session's row holds this driver
  -- FOR SHARE: a newer driver's claim (which holds the row FOR UPDATE) waits for this put, and this put waits
  -- for a claim in flight, so an older driver's put cannot pass after a newer claim (06 15.2)
  SELECT driver_drive, driver_attempt INTO v_drive, v_attempt
  FROM mission_control.provider_session
  WHERE tenant_id = v_tenant AND thread_id = p_thread_id
  FOR SHARE;
  IF FOUND AND (v_drive, v_attempt) > (p_driver_drive, p_driver_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC604', MESSAGE = 'checkpoint_driver_superseded',
      DETAIL = json_build_object('thread_id', p_thread_id, 'driver', json_build_array(v_drive, v_attempt),
        'given', json_build_array(p_driver_drive, p_driver_attempt))::text;
  END IF;
  IF NOT FOUND OR (v_drive, v_attempt) IS DISTINCT FROM (p_driver_drive, p_driver_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC603', MESSAGE = 'checkpoint_key_invalid',
      DETAIL = json_build_object('guard', 4, 'thread_id', p_thread_id,
        'driver', CASE WHEN v_drive IS NULL THEN NULL ELSE json_build_array(v_drive, v_attempt) END,
        'given', json_build_array(p_driver_drive, p_driver_attempt))::text;
  END IF;

  -- write: one row; on a conflict of the key, replace body, body hash, body type, metadata and parent
  INSERT INTO mission_control.provider_checkpoint AS c (tenant_id, thread_id, checkpoint_ns, checkpoint_id,
    parent_checkpoint_id, run_id, unit_address, attempt, session, body, body_hash, body_type, metadata)
  VALUES (v_tenant, p_thread_id, p_checkpoint_ns, p_checkpoint_id, p_parent_checkpoint_id, p_run_id,
    p_unit_address, p_attempt, p_session, p_body, p_body_hash, p_body_type, p_metadata)
  ON CONFLICT (tenant_id, thread_id, checkpoint_ns, checkpoint_id) DO UPDATE
    SET body = EXCLUDED.body,
        body_hash = EXCLUDED.body_hash,
        body_type = EXCLUDED.body_type,
        metadata = EXCLUDED.metadata,
        parent_checkpoint_id = EXCLUDED.parent_checkpoint_id
  RETURNING (c.xmax = 0) INTO v_inserted;

  -- then the blob's use, in the same transaction
  IF p_body_hash IS NOT NULL THEN
    PERFORM mission_control.use_blob(v_tenant, p_body_hash, 'provider_checkpoint',
      p_thread_id || '/' || p_checkpoint_ns || '/' || p_checkpoint_id);
  END IF;

  RETURN v_inserted;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.put_provider_checkpoint FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.put_provider_checkpoint_writes(p_thread_id text, p_checkpoint_ns text,
  p_checkpoint_id text, p_task_id text, p_task_path text, p_writes jsonb, p_driver_drive integer,
  p_driver_attempt integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := mission_control.current_tenant();
  v_elem jsonb;
  v_index integer := 0;
  v_has_value boolean;
  v_has_hash boolean;
  v_bytes bytea;
  v_drive integer;
  v_attempt integer;
  v_replace boolean;
  v_count integer := 0;
  v_written integer;
BEGIN
  -- guard on the writes: an array of objects, each with exactly one of value and value_hash, a value at most
  -- 1,048,576 bytes, a value_hash present for the tenant
  -- reading: a JSON null counts as absent; p_writes not an array, an element not an object, an idx that is not
  -- an integer, a missing channel or value_type, or a value that is not base64 are also checkpoint_write_invalid
  -- reading: a null namespace or checkpoint id is checkpoint_key_invalid, as in put_provider_checkpoint, and a
  -- null task id or task path is checkpoint_write_invalid, so that no error outside the class MC rises
  IF p_checkpoint_ns IS NULL OR p_checkpoint_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC603', MESSAGE = 'checkpoint_key_invalid',
      DETAIL = json_build_object('thread_id', p_thread_id, 'checkpoint_ns', p_checkpoint_ns,
        'checkpoint_id', p_checkpoint_id)::text;
  END IF;
  IF p_task_id IS NULL OR p_task_path IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
      DETAIL = json_build_object('field', 'task', 'task_id', p_task_id, 'task_path', p_task_path)::text;
  END IF;
  IF p_writes IS NULL OR jsonb_typeof(p_writes) <> 'array' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
      DETAIL = json_build_object('field', 'writes')::text;
  END IF;
  FOR v_elem IN SELECT value FROM jsonb_array_elements(p_writes) LOOP
    -- reading: an idx outside the range of integer is checkpoint_write_invalid (tested as a numeric before the
    -- cast)
    IF jsonb_typeof(v_elem) <> 'object'
       OR NOT (CASE WHEN jsonb_typeof(v_elem -> 'idx') = 'number' AND (v_elem ->> 'idx') ~ '^-?[0-9]+$'
                    THEN (v_elem ->> 'idx')::numeric BETWEEN -2147483648 AND 2147483647
                    ELSE false END)
       OR jsonb_typeof(v_elem -> 'channel') IS DISTINCT FROM 'string'
       OR jsonb_typeof(v_elem -> 'value_type') IS DISTINCT FROM 'string' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
        DETAIL = json_build_object('index', v_index, 'field', 'element')::text;
    END IF;
    v_has_value := coalesce(jsonb_typeof(v_elem -> 'value'), 'null') <> 'null';
    v_has_hash := coalesce(jsonb_typeof(v_elem -> 'value_hash'), 'null') <> 'null';
    IF v_has_value = v_has_hash THEN
      RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
        DETAIL = json_build_object('index', v_index, 'field', 'value')::text;
    END IF;
    -- reading: an element given with a value_hash whose holder id
    -- '<thread_id>/<checkpoint_ns>/<checkpoint_id>/<task_id>/<idx>' would exceed 07's 1,000 characters is
    -- checkpoint_write_invalid, so that 07's MC708 never rises here; an element with an inline value forms no
    -- holder id, so the bound holds only where a hash is given, taken with the given thread id's own length
    IF v_has_hash
       AND char_length(p_thread_id) + 4 + char_length(p_checkpoint_ns) + char_length(p_checkpoint_id)
           + char_length(p_task_id) + char_length(v_elem ->> 'idx') > 1000 THEN
      RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
        DETAIL = json_build_object('index', v_index, 'field', 'holder_id',
          'holder_id_length', char_length(p_thread_id) + 4 + char_length(p_checkpoint_ns)
            + char_length(p_checkpoint_id) + char_length(p_task_id) + char_length(v_elem ->> 'idx'))::text;
    END IF;
    IF v_has_value THEN
      BEGIN
        v_bytes := decode(v_elem ->> 'value', 'base64');
      EXCEPTION WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
          DETAIL = json_build_object('index', v_index, 'field', 'value', 'reason', 'base64')::text;
      END;
      IF octet_length(v_bytes) > 1048576 THEN
        RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
          DETAIL = json_build_object('index', v_index, 'field', 'value', 'bytes', octet_length(v_bytes))::text;
      END IF;
    ELSIF NOT mission_control.blob_present(v_tenant, v_elem ->> 'value_hash') THEN
      RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
        DETAIL = json_build_object('index', v_index, 'field', 'value_hash',
          'value_hash', v_elem ->> 'value_hash')::text;
    END IF;
    v_index := v_index + 1;
  END LOOP;

  -- guard on the driver, as guard 4 of put_provider_checkpoint
  -- FOR SHARE, as in put_provider_checkpoint: a newer claim cannot commit between this read and the writes
  SELECT driver_drive, driver_attempt INTO v_drive, v_attempt
  FROM mission_control.provider_session
  WHERE tenant_id = v_tenant AND thread_id = p_thread_id
  FOR SHARE;
  IF FOUND AND (v_drive, v_attempt) > (p_driver_drive, p_driver_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC604', MESSAGE = 'checkpoint_driver_superseded',
      DETAIL = json_build_object('thread_id', p_thread_id, 'driver', json_build_array(v_drive, v_attempt),
        'given', json_build_array(p_driver_drive, p_driver_attempt))::text;
  END IF;
  IF NOT FOUND OR (v_drive, v_attempt) IS DISTINCT FROM (p_driver_drive, p_driver_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC603', MESSAGE = 'checkpoint_key_invalid',
      DETAIL = json_build_object('thread_id', p_thread_id,
        'driver', CASE WHEN v_drive IS NULL THEN NULL ELSE json_build_array(v_drive, v_attempt) END,
        'given', json_build_array(p_driver_drive, p_driver_attempt))::text;
  END IF;

  -- the rule of a conflict: replace only when every element's channel is a special one
  v_replace := jsonb_array_length(p_writes) > 0 AND NOT EXISTS (
    SELECT 1 FROM jsonb_array_elements(p_writes) AS e(value)
    WHERE e.value ->> 'channel' NOT IN ('__error__', '__scheduled__', '__interrupt__', '__resume__'));

  FOR v_elem IN SELECT value FROM jsonb_array_elements(p_writes) LOOP
    v_has_value := coalesce(jsonb_typeof(v_elem -> 'value'), 'null') <> 'null';
    IF v_replace THEN
      INSERT INTO mission_control.provider_checkpoint_write (tenant_id, thread_id, checkpoint_ns, checkpoint_id,
        task_id, task_path, idx, channel, value, value_hash, value_type)
      VALUES (v_tenant, p_thread_id, p_checkpoint_ns, p_checkpoint_id, p_task_id, p_task_path,
        (v_elem ->> 'idx')::integer, v_elem ->> 'channel',
        CASE WHEN v_has_value THEN decode(v_elem ->> 'value', 'base64') END,
        CASE WHEN v_has_value THEN NULL ELSE v_elem ->> 'value_hash' END,
        v_elem ->> 'value_type')
      ON CONFLICT (tenant_id, thread_id, checkpoint_ns, checkpoint_id, task_id, idx) DO UPDATE
        SET task_path = EXCLUDED.task_path,
            channel = EXCLUDED.channel,
            value = EXCLUDED.value,
            value_hash = EXCLUDED.value_hash,
            value_type = EXCLUDED.value_type;
    ELSE
      INSERT INTO mission_control.provider_checkpoint_write (tenant_id, thread_id, checkpoint_ns, checkpoint_id,
        task_id, task_path, idx, channel, value, value_hash, value_type)
      VALUES (v_tenant, p_thread_id, p_checkpoint_ns, p_checkpoint_id, p_task_id, p_task_path,
        (v_elem ->> 'idx')::integer, v_elem ->> 'channel',
        CASE WHEN v_has_value THEN decode(v_elem ->> 'value', 'base64') END,
        CASE WHEN v_has_value THEN NULL ELSE v_elem ->> 'value_hash' END,
        v_elem ->> 'value_type')
      ON CONFLICT (tenant_id, thread_id, checkpoint_ns, checkpoint_id, task_id, idx) DO NOTHING;
    END IF;
    GET DIAGNOSTICS v_written = ROW_COUNT;
    v_count := v_count + v_written;
    -- the use of a value held in Blob custody, for each row written
    IF v_written > 0 AND NOT v_has_value THEN
      PERFORM mission_control.use_blob(v_tenant, v_elem ->> 'value_hash', 'provider_checkpoint_write',
        p_thread_id || '/' || p_checkpoint_ns || '/' || p_checkpoint_id || '/' || p_task_id || '/'
        || (v_elem ->> 'idx'));
    END IF;
  END LOOP;

  RETURN v_count;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.put_provider_checkpoint_writes FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.put_scoped_principal(p_id uuid, p_tenant uuid, p_kind text, p_issuer text, p_subject text, p_operations text[], p_items text[]) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  existing mission_control.principal%ROWTYPE;
BEGIN
  IF p_kind NOT IN ('agent', 'person') OR p_kind IS NULL
     OR (p_kind = 'person' AND NOT p_operations <@ ARRAY['catalog_put','catalog_show','catalog_list'])
     OR p_operations IS NULL OR (p_items IS NULL AND p_kind <> 'agent') OR cardinality(p_operations) = 0
     OR EXISTS (SELECT FROM unnest(p_operations) op WHERE op IS NULL OR op !~ '^[a-z][a-z0-9_]*$')
     OR EXISTS (SELECT FROM unnest(p_items) it WHERE it IS NULL OR it !~ '^[a-z_]+:[a-z0-9][a-z0-9_-]{0,127}$') THEN
    RAISE EXCEPTION 'Invalid scoped agent grant';
  END IF;
  -- Serialize installation with other principal inserts even before the row exists.
  LOCK TABLE mission_control.principal IN SHARE ROW EXCLUSIVE MODE;
  SELECT * INTO existing FROM mission_control.principal WHERE id = p_id;
  IF FOUND AND (existing.operations IS DISTINCT FROM p_operations OR existing.catalog_items IS DISTINCT FROM p_items) THEN
    RAISE EXCEPTION 'Agent exists with different grants';
  END IF;
  PERFORM mission_control.put_principal(p_id, p_tenant, p_kind, p_issuer, p_subject, NULL);
  UPDATE mission_control.principal SET operations = p_operations, catalog_items = p_items WHERE id = p_id;
  RETURN p_id;
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.put_scoped_principal FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.put_secret(p_tenant_id uuid, p_name text, p_sealed bytea, p_key_id text, p_hosts text[], p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_created boolean;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  -- Guard 1: the name, the value, the hosts.
  IF p_name IS NULL OR p_name !~ '^[a-z][a-z0-9_]{0,63}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'name')::text;
  END IF;
  IF p_sealed IS NULL OR octet_length(p_sealed) NOT BETWEEN 29 AND 40000
     OR p_key_id IS NULL OR p_key_id = '' OR char_length(p_key_id) > 64 THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'value')::text;
  END IF;
  IF p_hosts IS NULL OR cardinality(p_hosts) NOT BETWEEN 1 AND 32
     OR EXISTS (SELECT 1 FROM unnest(p_hosts) AS h(host)
                WHERE h.host IS NULL
                   OR (h.host <> 'localhost'
                       AND (char_length(h.host) > 253 OR h.host !~ '^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$'))) THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'hosts')::text;
  END IF;
  -- Guard 2: the act.
  IF p_operation IS NULL OR p_audit_id IS NULL OR p_subject_id IS NULL OR p_actor_chain IS NULL OR p_authority IS NULL
     OR p_request_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'act', DETAIL = '{}';
  END IF;
  -- Guard 3: at most 500 secrets.
  IF NOT EXISTS (SELECT 1 FROM mission_control.secret WHERE tenant_id = p_tenant_id AND name = p_name)
     AND (SELECT count(*) FROM mission_control.secret WHERE tenant_id = p_tenant_id) >= 500 THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'too_many')::text;
  END IF;
  INSERT INTO mission_control.secret AS s (tenant_id, name, state, sealed, key_id, hosts, created_at, changed_at,
    changed_by)
  VALUES (p_tenant_id, p_name, 'active', p_sealed, p_key_id, p_hosts, now(), now(), p_subject_id)
  ON CONFLICT (tenant_id, name) DO UPDATE
    SET state = 'active', sealed = EXCLUDED.sealed, key_id = EXCLUDED.key_id, hosts = EXCLUDED.hosts,
        changed_at = now(), changed_by = EXCLUDED.changed_by
  RETURNING (s.xmax = 0) INTO v_created;
  PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
    p_authority, NULL, NULL, NULL, 'secret_put',
    jsonb_build_object('name', p_name, 'hosts', to_jsonb(p_hosts), 'sealed_length', octet_length(p_sealed),
      'sealed_hash', 'sha256:' || encode(sha256(p_sealed), 'hex')), NULL);
  RETURN jsonb_build_object('name', p_name, 'created', v_created, 'hosts', to_jsonb(p_hosts));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.put_secret FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_attempt_answers(p_run_id uuid,p_address text,p_attempt integer)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT coalesce(jsonb_agg(jsonb_build_object('request_ref',request_ref,'answer_ref',answer_ref,'position',position,
   'attachments','[]'::jsonb) ORDER BY position),'[]'::jsonb) FROM mission_control.stage_request
 WHERE tenant_id=mission_control.current_tenant() AND run_id=p_run_id AND address=p_address AND attempt=p_attempt AND answer_ref IS NOT NULL
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_attempt_answers FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_candidate_operation(p_run_id uuid,p_address text,p_attempt integer,
  p_output text,p_revision integer,p_target text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
 SELECT jsonb_build_object('operation',c.receipt->'handle','key',c.registration_key,
      'target',c.target,'input_digest',c.receipt->'effect'->>'semanticPayloadDigest',
      'disposition',c.receipt->>'outcome','evidence_ref',c.receipt->>'digest',
      'served_revision',r.revision_id,'artifact',c.receipt->'nativeReceiptRef',
      'registration_state',c.receipt#>'{details,state}',
      'postconditions',c.receipt#>'{details,postconditions}')
 FROM output_revision r JOIN output_candidate c USING (tenant_id,revision_id)
 WHERE r.tenant_id=current_tenant() AND r.run_id=p_run_id AND r.address=p_address AND r.attempt=p_attempt AND r.output=p_output
   AND r.revision=p_revision AND c.target=p_target AND c.state='registered'
   AND c.receipt->>'outcome'='applied' AND c.receipt->'effect'->>'effectKey'=c.registration_key
   AND c.registration_key=r.revision_id::text || '/' || p_target AND c.intent->>'target'=p_target
   AND c.receipt->'details'->>'servedRevision'=r.revision_id::text
   AND c.receipt->'nativeReceiptRef'->>'digest'=r.hash
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_candidate_operation FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.read_capacity() RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  RETURN (
    SELECT jsonb_object_agg(c.queue_class, COALESCE(w.free, 0) ORDER BY c.queue_class)
      FROM unnest(ARRAY['scheduler', 'agent', 'sandbox', 'compute', 'effect', 'maintenance']) AS c(queue_class)
      LEFT JOIN (SELECT queue_class, sum(free) AS free FROM mission_control.work_capacity
                  WHERE alive_at > now() - interval '180 seconds'
                  GROUP BY queue_class) AS w
             ON w.queue_class = c.queue_class
  );
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.read_capacity FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_catalog_items(p_tenant_id uuid, p_owner_id uuid, p_refs text[]) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF p_refs IS NULL OR EXISTS (SELECT FROM unnest(p_refs) AS refs(ref) WHERE ref IS NULL) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'refs', 'ref', NULL)::text;
  END IF;
  IF cardinality(p_refs) > 2000 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'too_many', 'ref', NULL)::text;
  END IF;
  IF p_owner_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'owner', 'ref', NULL)::text;
  END IF;
  RETURN (WITH resolved AS MATERIALIZED (
    SELECT refs.ref, i.ref AS exact FROM (SELECT DISTINCT unnest(p_refs) AS ref) refs
    LEFT JOIN mission_control.catalog_item i ON i.tenant_id = p_tenant_id
      AND i.ref = mission_control.resolve_catalog_ref(p_tenant_id, refs.ref)
      AND mission_control.catalog_item_granted(p_tenant_id, p_owner_id, i.kind, i.item)
  )
  SELECT jsonb_build_object(
    'generation', CASE WHEN EXISTS (SELECT FROM mission_control.principal p WHERE p.id = p_owner_id
      AND p.tenant_id = p_tenant_id AND p.catalog_items IS NULL)
      THEN coalesce((SELECT generation FROM mission_control.catalog_head WHERE tenant_id = p_tenant_id), 0)::text
      ELSE (SELECT encode(sha256(convert_to(coalesce(jsonb_agg(jsonb_build_array(i.ref, i.hash,
        i.state, i.admitted, i.runnable, i.definitions_hash) ORDER BY i.ref COLLATE "C")::text, '[]'),
        'UTF8')), 'hex') FROM mission_control.catalog_item i WHERE i.tenant_id = p_tenant_id
        AND mission_control.catalog_item_granted(p_tenant_id, p_owner_id, i.kind, i.item)) END,
    'resolved', coalesce((SELECT jsonb_object_agg(ref, exact) FROM resolved), '{}'::jsonb),
    'items', coalesce((SELECT jsonb_object_agg(i.ref, jsonb_build_object(
      'ref', i.ref, 'hash', i.hash, 'state', i.state, 'admitted', i.admitted, 'runnable', i.runnable,
      'granted', mission_control.catalog_item_granted(p_tenant_id, p_owner_id, i.kind, i.item),
      'document', i.document, 'tool_definitions', i.tool_definitions, 'definitions_hash', i.definitions_hash,
      'footprint', i.footprint, 'publisher_id', i.publisher_id))
      FROM mission_control.catalog_item i WHERE i.tenant_id = p_tenant_id AND i.ref IN (SELECT exact FROM resolved)), '{}'::jsonb)));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_catalog_items FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_child_exchange(
  p_run_id uuid,p_parent text,p_attempt integer,p_session integer,p_name text,p_exchange integer
) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT jsonb_build_object('name',s.name,'thread_id',coalesce(window_.thread_id,s.thread_id),'generation',coalesce(window_.generation,1),
    'summary_hash',window_.summary_hash,'source_exchange',window_.source_exchange,'plan_hash',a.plan_hash,'profile',s.profile,
    'profile_hash',s.profile_hash,'path',s.path,'state',s.state,'exchange',s.exchange,
    'request_hash',x.request_hash,'reply_kind',x.reply_kind,'reply_hash',x.reply_hash,
    'configuration_hash',a.configuration_hash)
  FROM mission_control.subagent_session s
  JOIN mission_control.subagent_exchange x ON
    (x.run_id,x.parent,x.attempt,x.session,x.name,x.number)=(s.run_id,s.parent,s.attempt,s.session,s.name,p_exchange)
  JOIN mission_control.unit_attempt a ON (a.run_id,a.address,a.attempt)=(s.run_id,s.parent,s.attempt)
  LEFT JOIN LATERAL (SELECT w.* FROM mission_control.subagent_window w WHERE
    (w.run_id,w.parent,w.attempt,w.session,w.name)=(s.run_id,s.parent,s.attempt,s.session,s.name)
    ORDER BY w.generation DESC LIMIT 1) window_ ON true
  WHERE s.tenant_id=mission_control.current_tenant()
    AND (s.run_id,s.parent,s.attempt,s.session,s.name)=(p_run_id,p_parent,p_attempt,p_session,p_name)
    AND mission_control.steering_live(p_run_id,p_parent,p_attempt,p_session)
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_child_exchange FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_command(p_run_id uuid,p_actor uuid,p_sender uuid,p_id text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT coalesce((SELECT jsonb_build_object('state',CASE WHEN c.disposition='stale' THEN 'MCF02' ELSE c.disposition END,
   'actor',c.actor,'request_id',c.request_id,'kind',c.kind,'digest',c.digest,'received',c.received,
   'seen',c.seen,'applied',c.applied,'boundary',c.boundary,'target',jsonb_build_object(
       'run_id',r.id,'address',c.address,'attempt',c.attempt,'generation',c.generation))
   FROM mission_control.addressed_command c JOIN mission_control.run r ON r.id=c.run_id AND r.tenant_id=c.tenant_id
   JOIN mission_control.principal p ON p.id=p_actor AND p.tenant_id=c.tenant_id
   WHERE c.run_id=p_run_id AND c.tenant_id=current_tenant() AND c.actor=p_sender AND c.request_id=p_id
     AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
     AND (p.id=r.sponsor_id OR (p.id=c.actor AND mission_control.steering_authorized(r.id,p.id,c.operation)))),
   '{"state":"unavailable"}'::jsonb)
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_command FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_covered_result(p_run_id uuid, p_address text, p_attempt integer) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
  SELECT jsonb_build_object('callee_run_id', r.id, 'status', r.status, 'result', r.result,
      'accepted', r.accepted, 'position', r.position,
      'caller_current', u.attempt=l.attempt AND u.status NOT IN ('cancelled','invalidated'),
      'caller_settlement', a.settlement,
      'terminal_cause', CASE WHEN r.status <> 'ended' THEN NULL
        WHEN r.result='stopped' THEN 'stopped'
        WHEN r.result='failed' THEN 'failed'
        WHEN r.result='completed' AND r.accepted THEN 'accepted'
        WHEN causes.failed THEN 'failed'
        WHEN causes.rejected THEN 'rejected'
        WHEN causes.upstream_cancelled THEN 'cancelled'
        ELSE 'inconsistent' END,
      'required_exports', (SELECT COALESCE(jsonb_agg(e->>'name'),'[]'::jsonb)
        FROM jsonb_array_elements(c.graph::jsonb->'exports') e
        WHERE COALESCE((e->>'required')::boolean,true)),
      'exports',
      CASE WHEN r.status='ended' AND r.accepted AND u.attempt=l.attempt
        AND u.status NOT IN ('cancelled','invalidated') THEN COALESCE((
        SELECT jsonb_object_agg(e->>'name', jsonb_build_object('address', v.address,
            'output', v.output,'attempt',v.attempt,'revision_id',v.revision_id,'revision',v.revision,
            'hash',v.hash,'size',v.size,'media_type',v.media_type,'form',e->>'form'))
          FROM jsonb_array_elements(c.graph::jsonb->'exports') e
          LEFT JOIN LATERAL (
            SELECT h.revision_id FROM mission_control.accepted_head_history h
              WHERE h.run_id=r.id AND h.address=e->>'source' AND h.output=e->>'output'
              ORDER BY h.decision_tx DESC LIMIT 1
          ) h ON NOT e ? 'after'
          LEFT JOIN LATERAL (
            SELECT (d->'reviewed_exports'->(e->>'name')->>'revision_id')::uuid revision_id
            FROM run_journal j CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') d
            WHERE j.run_id=r.id AND j.kind='decision' AND j.scope='' AND d->>'kind'='complete'
            ORDER BY j.position DESC LIMIT 1
          ) reviewed ON e ? 'after'
          JOIN mission_control.output_revision v ON v.revision_id=coalesce(reviewed.revision_id,h.revision_id)
        ), '{}'::jsonb) ELSE '{}'::jsonb END)
    FROM mission_control.stage_call l
    JOIN mission_control.run r ON r.id=l.callee_run_id AND r.parent_run_id=l.run_id
    JOIN mission_control.effective_run_configuration c ON c.run_id=r.id
    JOIN mission_control.unit u ON u.run_id=l.run_id AND u.address=l.address
    JOIN mission_control.unit_attempt a ON a.run_id=l.run_id AND a.address=l.address AND a.attempt=l.attempt
    LEFT JOIN LATERAL (
      SELECT bool_or(t.status='failed') AS failed, bool_or(t.status='rejected') AS rejected,
        bool_or(t.status='cancelled' AND t.reason='upstream_not_accepted') AS upstream_cancelled
      FROM mission_control.unit t
      WHERE r.status='ended' AND NOT r.accepted AND t.run_id=r.id AND t.parent='' AND NOT t.held
    ) causes ON true
    WHERE l.run_id=p_run_id AND l.address=p_address AND l.attempt=p_attempt AND u.kind='call'
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_covered_result FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_export_deliveries(p_run uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT coalesce(jsonb_agg(jsonb_build_object('export',s.export_name,'target',s.target,'pin',s.pin,
  'revision_id',s.revision_id,'candidate_revision_id',s.origin_revision_id,'claims_revision_id',s.claims_id,
  'terminal_position',s.terminal_position,'changed',s.changed,'hash',s.hash,'guards',s.guards,'key',d.key,
  'state',coalesce(d.state,'unchanged'),'receipt',d.receipt) ORDER BY s.seq),'[]'::jsonb)
 FROM export_selection s LEFT JOIN export_delivery d ON d.selection=s.seq
 WHERE s.tenant_id=current_tenant() AND s.run_id=p_run
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_export_deliveries FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_fork_source(p_run uuid,p_actor uuid,p_operation text,p_unit text,
  p_attempt integer,p_session integer,p_entry text,p_position bigint) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 -- A signed review is an exact source too: `<checkpoint>/review:<round>` at its resolved position, whose
 -- restore level is the reviewed snapshot (its heads and settled units), with no provider thread to copy.
 IF p_entry=p_unit||'/review:'||p_session THEN
 RETURN (SELECT jsonb_build_object('run_id',r.id,'line',r.id,'entry',p_entry,'position',rp.position,
   'address',u.address,'definition',u.stage,'attempt',p_attempt,'generation',rp.round,
   'point',jsonb_build_object('kind','reviewed snapshot','round',rp.round,'act',rp.act,'packet_hash',rp.packet_hash,
     'revisions',rp.revisions,'cutoff',rp.position,'held',rp.held,'settled',rp.settled),
   'scheduler',c.scheduler,'lock_hash',c.lock_hash,'graph',c.graph::jsonb,
   'graph_hash',c.graph_hash,'manifest_hash',c.manifest_hash,'configuration_hash',c.hash,
   'stage_configuration_hash',u.configuration_hash,'product_hash',u.product_hash,
   'price_pin',(SELECT jsonb_build_object('payer',payer,'version',policy_version,'ref',price_ref,'usd_per_token',usd_per_token::text)
     FROM mission_control.run_money_price WHERE run_id=r.id),'prior_heads',rp.heads)
 FROM mission_control.run r
 JOIN mission_control.effective_run_configuration c ON c.run_id=r.id AND c.tenant_id=r.tenant_id
 JOIN mission_control.unit u ON u.run_id=r.id AND u.address=p_unit AND u.kind='checkpoint' AND u.attempt=p_attempt
 JOIN mission_control.review_point rp ON rp.tenant_id=r.tenant_id AND rp.run_id=r.id AND rp.address=u.address
   AND rp.round=p_session AND rp.position=p_position
 WHERE r.id=p_run AND r.tenant_id=mission_control.current_tenant()
   AND mission_control.steering_authorized(r.id,p_actor,p_operation)
   AND mission_control.record_permitted(r.id,p_actor,''));
 END IF;
 RETURN (SELECT jsonb_build_object('run_id',r.id,'line',r.id,'entry',e.id,'position',e.position,
   'address',u.address,'definition',u.stage,'attempt',e.attempt,'generation',e.session,
   'point',e.facts,'scheduler',c.scheduler,'lock_hash',c.lock_hash,'graph',c.graph::jsonb,
   'graph_hash',c.graph_hash,'manifest_hash',c.manifest_hash,'configuration_hash',c.hash,
   'stage_configuration_hash',u.configuration_hash,'product_hash',u.product_hash,
   'price_pin',(SELECT jsonb_build_object('payer',payer,'version',policy_version,'ref',price_ref,'usd_per_token',usd_per_token::text)
     FROM mission_control.run_money_price WHERE run_id=r.id),'prior_heads',coalesce(heads.items,'[]'::jsonb))
 FROM mission_control.run r
 JOIN mission_control.effective_run_configuration c ON c.run_id=r.id AND c.tenant_id=r.tenant_id
 JOIN mission_control.unit u ON u.run_id=r.id AND u.address=p_unit
 JOIN mission_control.entry e ON e.run_id=r.id AND e.unit_address=u.address AND e.attempt=p_attempt
   AND e.session=p_session AND e.address||'/entry:'||e.seq=p_entry AND e.kind='point' AND e.state='closed' AND e.position=p_position
 JOIN mission_control.provider_checkpoint pc ON pc.tenant_id=r.tenant_id AND pc.run_id=r.id
   AND pc.unit_address=e.unit_address AND pc.attempt=e.attempt AND pc.session=e.session
   AND (pc.thread_id,pc.checkpoint_ns,pc.checkpoint_id)=
       (e.facts#>>'{handle,thread_id}',e.facts#>>'{handle,checkpoint_ns}',e.facts#>>'{handle,checkpoint_id}')
 LEFT JOIN LATERAL (
   SELECT jsonb_agg(to_jsonb(v) ORDER BY v.address,v.output) items FROM (
     SELECT DISTINCT ON(h.address,h.output) h.address,h.output,h.revision_id,o.attempt,o.hash,o.size,j.position,coalesce((SELECT d->'facts' FROM jsonb_array_elements(j.body->'decisions') d WHERE d->>'address'=h.address AND d->>'status'='accepted' LIMIT 1),'{}') facts
     FROM mission_control.accepted_head_history h JOIN mission_control.output_revision o
       ON o.tenant_id=h.tenant_id AND o.run_id=h.run_id AND o.revision_id=h.revision_id
     JOIN mission_control.run_journal j ON j.tenant_id=h.tenant_id AND j.run_id=h.run_id
       AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
     WHERE h.tenant_id=r.tenant_id AND h.run_id=r.id AND j.position<=p_position
     ORDER BY h.address,h.output,j.position DESC
   ) v
 ) heads ON true
 WHERE r.id=p_run AND r.tenant_id=mission_control.current_tenant()
   AND mission_control.steering_authorized(r.id,p_actor,p_operation)
   AND mission_control.record_permitted(r.id,p_actor,''));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_fork_source FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_money_account(p_run_id uuid,p_actor uuid,p_operation text,p_after bigint,p_through bigint)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 WITH account AS (
   SELECT a.*,s.maximum_usd AS sponsor_maximum, s.maximum_usd - COALESCE((SELECT SUM(CASE WHEN r.status='ended' THEN
       (SELECT coalesce(sum(p.amount_usd),0) FROM mission_control.money_posting p WHERE p.run_id=acc.run_id)
       ELSE acc.maximum_usd END) FROM mission_control.run_money_account acc JOIN mission_control.run r ON r.id=acc.run_id
       WHERE acc.tenant_id=a.tenant_id AND acc.payer=a.payer),0) AS sponsor_available, COALESCE(p_through,s.posting_watermark) AS through_,
     s.posting_watermark,price.price_ref,price.policy_version,price.usd_per_token
   FROM mission_control.run_money_account a
   JOIN mission_control.sponsor_money_account s USING(tenant_id,payer)
   JOIN mission_control.run_money_price price USING(tenant_id,run_id,payer)
   JOIN mission_control.principal person ON person.tenant_id=a.tenant_id AND person.id=p_actor
   WHERE a.tenant_id=mission_control.current_tenant() AND a.run_id=p_run_id AND mission_control.budget_authorized(p_run_id,p_actor,p_operation)
     AND person.kind='person' AND person.revoked_at IS NULL AND (person.expires_at IS NULL OR person.expires_at>now())
     AND p_after>=0 AND (p_through IS NULL OR p_through BETWEEN p_after AND s.posting_watermark)
 ), rows_ AS (
   SELECT p.source,p.receipt,p.unit_address,p.attempt,p.position,p.watermark,p.price_ref,
     p.quantity::text AS quantity,p.amount_usd::text AS amount_usd FROM account a
   JOIN mission_control.money_posting p USING(tenant_id,payer,run_id)
   WHERE p.watermark>p_after AND p.watermark<=a.through_ ORDER BY p.watermark LIMIT 100
 )
 SELECT coalesce((SELECT jsonb_build_object('state','found','run_id',a.run_id,'payer',a.payer,
   'maximum_usd',a.maximum_usd::text,'version',a.version,'sponsor_maximum_usd',a.sponsor_maximum::text,'sponsor_available_usd',a.sponsor_available::text,
   'through',a.through_,'price_ref',a.price_ref,'policy_version',a.policy_version,'usd_per_token',a.usd_per_token::text,
   'amount_usd',(SELECT coalesce(sum(p.amount_usd),0)::text FROM mission_control.money_posting p
     WHERE p.tenant_id=a.tenant_id AND p.run_id=a.run_id AND p.watermark<=a.through_),
   'waiters',(SELECT coalesce(jsonb_agg(to_jsonb(holds) ORDER BY holds.opened),'[]'::jsonb) FROM
      (SELECT w.state,w.opened,w.wake,w.consumed,w.display,w.signed_request,jsonb_build_object(
       'task',w.task,'origin',w.origin,'generation',w.generation,'display_hash',w.display_hash) AS selector
       FROM mission_control.budget_waiter w WHERE w.run_id=a.run_id ORDER BY (w.state='parked') DESC,w.opened DESC LIMIT 64) holds),
   'postings',(SELECT coalesce(jsonb_agg(to_jsonb(r) ORDER BY r.watermark),'[]'::jsonb) FROM rows_ r))
   FROM account a),'{"state":"unavailable"}'::jsonb);
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_money_account FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_output_revision(p_run_id uuid,p_address text,p_attempt integer,
  p_output text,p_revision integer,p_principal uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE result jsonb;
BEGIN
 SELECT jsonb_build_object('revision_id',r.revision_id,'revision',r.revision,'hash',r.hash,'size',r.size,
   'actor',e.actor,'edited_parent',e.facts->'edited_parent','media_type',r.media_type,'contract_hash',r.contract_hash,'checks',r.checks,'stated',r.stated,
   'submission_position',e.position,'acceptance_position',(SELECT min(j.position) FROM accepted_head_history h
       JOIN run_journal j ON j.run_id=h.run_id AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
       WHERE h.revision_id=r.revision_id),'availability',COALESCE(b.state,'lost'))
   ||CASE WHEN r.run_id=p_run_id THEN '{}'::jsonb ELSE jsonb_build_object('inherited',(
       SELECT jsonb_build_object('run_id',g.source_run,'position',(g.plan#>>'{source,position}')::bigint)
       FROM fork_line l JOIN fork_group g ON g.id=l.group_id WHERE l.run_id=p_run_id)) END
 INTO result FROM output_revision r JOIN entry e ON e.id=r.revision_id
 JOIN effective_run_configuration c ON c.run_id=r.run_id JOIN workflow w ON w.id=c.workflow_id
 JOIN blob_use bu ON bu.tenant_id=r.tenant_id AND bu.holder='entry' AND bu.holder_id=e.id::text AND bu.hash=r.hash
 LEFT JOIN blob b ON b.tenant_id=r.tenant_id AND b.hash=r.hash
 WHERE r.tenant_id=current_tenant() AND (r.run_id=p_run_id OR EXISTS(SELECT 1 FROM accepted_head_history link
     JOIN fork_line l ON l.run_id=link.run_id JOIN fork_group g ON g.id=l.group_id AND g.source_run=r.run_id
     WHERE link.run_id=p_run_id AND link.revision_id=r.revision_id AND link.address=r.address))
   AND r.address=p_address AND r.attempt=p_attempt
   AND r.output=p_output AND r.revision=p_revision AND (record_permitted(p_run_id,p_principal,e.address) OR EXISTS (
     SELECT 1 FROM run_journal j CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') d
     WHERE j.tenant_id=r.tenant_id AND j.run_id=r.run_id AND j.kind='decision'
       AND d->>'wait_detail'='checkpoint_review'
       AND d#>'{witness,packet,entries}' @> jsonb_build_array(jsonb_build_object('revision_id',r.revision_id))
       AND review_packet_for(p_run_id,d->>'address',(d#>>'{witness,packet,round}')::integer,p_principal) IS NOT NULL));
 RETURN result;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_output_revision FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_record_workspace(p_run_id uuid,p_reader uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT jsonb_build_object('source_run',r.id,'cutoff',r.position,'result',r.result,
    'accepted',r.accepted,'granted_by',g.granted_by,'granted_at',g.granted_at,
    'units',(SELECT coalesce(jsonb_agg(to_jsonb(u) ORDER BY u.address),'[]'::jsonb) FROM
       (SELECT u.address,u.status,u.attempt,u.reason,a.settlement FROM unit u LEFT JOIN unit_attempt a ON a.run_id=u.run_id AND a.address=u.address AND a.attempt=u.attempt WHERE u.run_id=r.id ORDER BY u.address LIMIT 100) u),
    'units_more',EXISTS(SELECT 1 FROM unit WHERE run_id=r.id OFFSET 100),
    'entries',page.items,'more',page.more)
 FROM run r JOIN record_reader_grant g ON g.run_id=r.id AND g.reader=p_reader
 JOIN principal p ON p.id=g.reader AND p.tenant_id=r.tenant_id
 CROSS JOIN LATERAL (
    SELECT coalesce(jsonb_agg(item ORDER BY pos) FILTER (WHERE n<=100),'[]'::jsonb) AS items,
      count(*)>100 AS more FROM (
       SELECT e.position pos,row_number() OVER (ORDER BY e.position) n,
       jsonb_strip_nulls(jsonb_build_object('position',e.position,'address',e.address||'/entry:'||e.seq,
        'kind',e.kind,'state',e.state,'output',e.facts->'name','code',e.facts->'code',
        'settlement',e.facts->'settlement','status',e.facts->'status','reason',e.facts->'reason','body_hash',e.body_hash)) AS item
       FROM entry e WHERE e.run_id=r.id AND e.position<=r.position AND e.kind IN
        ('fault','plan_delivered','output_submitted','output_refused','session_ended')
        AND e.data_class IS NULL AND e.terms IS NULL ORDER BY e.position LIMIT 101
      ) visible
 ) page
 WHERE r.id=p_run_id AND r.status='ended' AND r.tenant_id=current_tenant()
   AND g.purpose='archive' AND g.prefix='' AND p.revoked_at IS NULL
   AND (p.expires_at IS NULL OR p.expires_at>now())
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_record_workspace FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_review_packet(p_run_id uuid,p_address text,p_round integer,p_actor uuid)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT decision->'witness' FROM mission_control.run_journal j
 CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') decision
 JOIN mission_control.run r ON r.id=j.run_id
 JOIN mission_control.effective_run_configuration c ON c.run_id=r.id
 JOIN mission_control.workflow w ON w.id=c.workflow_id AND w.tenant_id=r.tenant_id
 JOIN mission_control.principal p ON p.id=w.owner_id AND p.tenant_id=r.tenant_id
 WHERE j.tenant_id=current_tenant() AND r.tenant_id=j.tenant_id AND j.run_id=p_run_id
 AND j.kind='decision' AND j.scheduler IN ('scheduler@3','scheduler@4') AND p.id=p_actor AND p.kind='person'
 AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
 AND decision->>'address'=p_address AND decision->>'wait_detail'='checkpoint_review'
 AND decision#>'{witness,packet,round}'=to_jsonb(p_round)
 AND decision#>'{witness,packet,reviewers}'='[]'::jsonb
 AND decision#>'{witness,packet,second_person}'='false'::jsonb
 ORDER BY j.position DESC LIMIT 1
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_review_packet FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_run_feed(p_run_id uuid,p_reader uuid,p_prefix text,p_mark uuid,p_limit integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  h bigint;
  previous bigint;
  resume_at bigint;
  mark uuid;
  beginning uuid;
  items jsonb;
  extra boolean;
BEGIN
  IF NOT record_permitted(p_run_id,p_reader,p_prefix) OR p_limit NOT BETWEEN 1 AND 100 THEN
    RETURN NULL;
  END IF;
  IF p_mark IS NOT NULL THEN
    SELECT position INTO previous FROM record_resume WHERE id=p_mark AND reader=p_reader
      AND run_id=p_run_id AND prefix=p_prefix AND tenant_id=current_tenant();
    IF NOT FOUND THEN RETURN jsonb_build_object('state','unknown_cursor'); END IF;
  ELSE
    -- The same scope can also replay from the start. This is one reusable mark, not
    -- another transcript. It remains available when a snapshot exceeds the page.
    SELECT id INTO beginning FROM record_resume
      WHERE run_id=p_run_id AND reader=p_reader AND prefix=p_prefix AND position=0 AND tenant_id=current_tenant();
    IF NOT FOUND THEN
      INSERT INTO record_resume(tenant_id,run_id,reader,prefix,position)
        VALUES(current_tenant(),p_run_id,p_reader,p_prefix,0)
        ON CONFLICT(run_id,reader,prefix,position) DO UPDATE SET position=EXCLUDED.position
        RETURNING id INTO beginning;
    END IF;
  END IF;
  -- H, the open entries and the suffix all come from one statement snapshot.
  WITH high AS (SELECT r.position FROM run r WHERE r.id=p_run_id AND r.tenant_id=current_tenant()),
  visible AS (
    SELECT e.position,record_descriptor(e.id) || jsonb_build_object('type','entry.opened') AS item
    FROM entry e WHERE previous IS NULL AND e.run_id=p_run_id AND e.state='open'
      AND e.kind<>'reasoning' AND e.data_class IS NULL AND e.terms IS NULL
      AND (p_prefix='' OR e.address=p_prefix OR starts_with(e.address,p_prefix||'/'))
    UNION ALL
    SELECT c.position,c.descriptor || jsonb_build_object('type',CASE WHEN c.descriptor->>'state'='open'
      THEN 'entry.opened' ELSE 'entry.closed' END) FROM record_change c
      WHERE previous IS NOT NULL AND c.run_id=p_run_id AND c.position>previous
      AND c.descriptor->>'kind'<>'reasoning' AND NOT c.descriptor ?| ARRAY['class','terms']
      AND (p_prefix='' OR c.address=p_prefix OR starts_with(c.address,p_prefix||'/'))
    UNION ALL
    -- Keep first snapshots small. Suffixes include public lifecycle transitions,
    -- never decision bodies, messages, actor names, credentials or command payloads.
    SELECT j.position,jsonb_build_object('type','event','kind',j.event_type,'address',j.body->>'address',
      'attempt',j.body->'attempt','plan_hash',j.body#>'{ids,plan_hash}') ||
      CASE WHEN previous IS NULL THEN '{}'::jsonb ELSE
        jsonb_strip_nulls(jsonb_build_object('at',j.at,
          'command',CASE WHEN j.event_type IN ('command.accepted','command.refused') AND
             j.body#>>'{ids,kind}' IN ('pause','resume','stop','tell','interrupt','relay','add_context','raise_budget')
             THEN j.body#>>'{ids,kind}' END,
          'generation',CASE WHEN jsonb_typeof(j.body#>'{ids,generation}')='number' THEN j.body#>'{ids,generation}' END,
          'exchange',CASE WHEN jsonb_typeof(j.body#>'{ids,exchange}')='number' THEN j.body#>'{ids,exchange}' END))
      END FROM run_journal j
      WHERE j.run_id=p_run_id AND j.position IS NOT NULL
      AND ((previous IS NULL AND j.event_type='stage.admitted') OR
           (previous IS NOT NULL AND j.position>previous AND j.event_type IN (
             'launch.waiting','launch.decided','run.started','run.ended','run.stop_requested',
             'stage.ready','stage.admitted','stage.waiting','stage.paused','stage.resumed','stage.skipped',
             'stage.accepted','stage.rejected','stage.failed','stage.cancelled','stage.invalidated',
             'command.accepted','command.claimed','command.applied','command.refused',
             'request.opened','request.answered','subagent.spawn','subagent.native_spawn',
             'subagent.begin','subagent.exchange_replied','subagent.ask_back','subagent.send',
             'subagent.report','subagent.closed','subagent.relayed')))
      AND (p_prefix='' OR j.body->>'address'=p_prefix OR starts_with(j.body->>'address',p_prefix||'/'))
  ), page AS (SELECT position,item FROM visible ORDER BY position LIMIT p_limit+1),
  kept AS (SELECT * FROM page ORDER BY position LIMIT p_limit)
  SELECT high.position,coalesce((SELECT jsonb_agg(item || jsonb_build_object('position',position)
    ORDER BY position) FROM kept),'[]'::jsonb),(SELECT count(*)>p_limit FROM page),
    (SELECT max(position) FROM kept) INTO h,items,extra,resume_at FROM high;
  IF previous IS NULL AND extra THEN
    RETURN jsonb_build_object('state','narrow_prefix','history_cursor',beginning,
      'run_id',p_run_id,'prefix',p_prefix);
  END IF;
  IF NOT extra THEN resume_at:=h; END IF;
  -- Do not rewrite a row on every idle poll or repeated export.
  SELECT id INTO mark FROM record_resume
    WHERE run_id=p_run_id AND reader=p_reader AND prefix=p_prefix AND position=resume_at AND tenant_id=current_tenant();
  IF NOT FOUND THEN
    INSERT INTO record_resume(tenant_id,run_id,reader,prefix,position)
      VALUES(current_tenant(),p_run_id,p_reader,p_prefix,resume_at)
      ON CONFLICT(run_id,reader,prefix,position) DO UPDATE SET position=EXCLUDED.position
      RETURNING id INTO mark;
  END IF;
  RETURN jsonb_build_object('state',CASE WHEN previous IS NULL THEN 'snapshot' ELSE 'changes' END,
    'cursor',mark,'items',items,'more',extra,'run_id',p_run_id,'line',p_run_id,'prefix',p_prefix,
    'high_water',CASE WHEN p_prefix='' THEN h END) ||
    CASE WHEN previous IS NULL THEN jsonb_build_object('history_cursor',beginning) ELSE '{}'::jsonb END;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_run_feed FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_run_subscription(p_run uuid,p_reader uuid,p_prefix text,p_view jsonb,p_cursor uuid,p_through uuid,p_history boolean,p_limit integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  audience_ bytea;
  salt_ uuid;
  start_ uuid;
  next_ uuid;
  end_ uuid;
  after_ bigint:=0;
  previous_ bigint:=0;
  bound_ bigint;
  h_ bigint;
  high_ bigint;
  last_ bigint;
  current_ bigint;
  snapshot_ boolean:=p_cursor IS NULL AND NOT p_history;
  items_ jsonb;
  more_ boolean;
  money_ boolean;
  submitter_ boolean:=coalesce(p_view->>'policy'='submitter-status/1',false);
BEGIN
  IF p_limit NOT BETWEEN 1 AND 100 OR p_limit IS NULL OR p_prefix IS NULL OR p_view IS NULL
     OR jsonb_typeof(p_view->'kinds') IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
  IF NOT submitter_ AND NOT record_permitted(p_run,p_reader,p_prefix) THEN RETURN NULL; END IF;
  audience_:=subscription_audience(p_run,p_reader,p_prefix,p_view);
  IF audience_ IS NULL THEN RETURN NULL; END IF;
  IF p_cursor IS NOT NULL THEN
    SELECT position,visible INTO after_,previous_ FROM subscription_mark WHERE id=p_cursor
      AND tenant_id=current_tenant() AND run_id=p_run AND reader=p_reader AND audience=audience_
      AND expires_at>clock_timestamp();
    IF NOT FOUND THEN RETURN jsonb_build_object('state','gap'); END IF;
  END IF;
  IF p_through IS NOT NULL THEN
    SELECT position INTO bound_ FROM subscription_mark WHERE id=p_through
      AND tenant_id=current_tenant() AND run_id=p_run AND reader=p_reader AND audience=audience_
      AND expires_at>clock_timestamp() AND position>=after_;
    IF NOT FOUND OR snapshot_ THEN RETURN jsonb_build_object('state','gap'); END IF;
  END IF;
  start_:=subscription_cursor(p_run,p_reader,audience_,0,0);
  SELECT salt INTO salt_ FROM subscription_mark WHERE id=start_ AND tenant_id=current_tenant();
  IF salt_ IS NULL THEN RETURN jsonb_build_object('state','gap'); END IF;
  money_:=NOT submitter_ AND budget_authorized(p_run,p_reader,p_view->>'budget_operation');

  -- H, open states and the suffix share a statement snapshot. Neither the private
  -- journal position nor the per-session entry ordinal belongs to this projection.
  WITH candidates AS (
    SELECT c.position,c.address,
      CASE WHEN c.descriptor->>'state'='open' THEN 'entry.opened' ELSE 'entry.closed' END AS kind,
      e.state='open' AND c.descriptor->>'state'='open'
        AND e.reopened=(c.descriptor->>'reopened')::integer AS present,
      c.descriptor->'at' AS at_,
      jsonb_strip_nulls(jsonb_build_object('entry',c.entry_id,'type',c.descriptor->'kind',
        'state',c.descriptor->'state','attempt',c.descriptor->'attempt','session',c.descriptor->'session',
        'reopened',c.descriptor->'reopened','generation',c.descriptor->'generation',
        'filled_in',c.opened_filled,'abandoned',c.descriptor->'abandoned_reason',
        'output',CASE WHEN c.descriptor->>'state'='closed' AND c.descriptor->>'kind'='output_submitted' THEN
          (SELECT jsonb_build_object('name',o.output,'revision',o.revision,'id',o.revision_id)
           FROM output_revision o WHERE o.run_id=p_run AND o.tenant_id=c.tenant_id
             AND o.revision_id=c.entry_id AND o.output ~ '^[a-z][a-z0-9_]{0,127}$') END,
        'usage',CASE WHEN money_ AND c.descriptor->>'state'='closed' THEN
          (SELECT jsonb_build_object('quantity',sum(m.quantity)::text,'usd',sum(m.amount_usd)::text)
           FROM money_posting m WHERE m.run_id=p_run AND m.tenant_id=c.tenant_id AND m.position=c.position
           HAVING count(*)>0) END)) AS payload
    FROM record_change c JOIN entry e ON e.id=c.entry_id AND e.run_id=c.run_id AND e.tenant_id=c.tenant_id
    WHERE NOT submitter_ AND c.tenant_id=current_tenant() AND c.run_id=p_run AND c.position>after_
      AND (bound_ IS NULL OR c.position<=bound_)
      AND e.kind<>'reasoning' AND e.data_class IS NULL AND e.terms IS NULL
      AND c.descriptor->>'kind'<>'reasoning' AND NOT c.descriptor ?| ARRAY['class','terms']
    UNION ALL
    SELECT j.position,j.body->>'address',j.event_type,j.event_type='stage.admitted',
      to_jsonb(to_char(j.at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"')),
      CASE WHEN submitter_ THEN jsonb_build_object('attempt',j.body->'attempt') ELSE
      jsonb_strip_nulls(jsonb_build_object('attempt',j.body->'attempt',
        'command',CASE WHEN j.event_type IN ('command.accepted','command.refused','command.applied') AND
           j.body#>>'{ids,kind}' IN ('pause','resume','stop','tell','interrupt','relay','add_context','raise_budget')
           THEN j.body#>>'{ids,kind}' END,
        'generation',CASE WHEN jsonb_typeof(j.body#>'{ids,generation}')='number' THEN j.body#>'{ids,generation}' END,
        'exchange',CASE WHEN jsonb_typeof(j.body#>'{ids,exchange}')='number' THEN j.body#>'{ids,exchange}' END,
        'revision',CASE WHEN j.event_type='output.edited' THEN j.body#>'{ids,revision_id}' END,
        'parent',CASE WHEN j.event_type='output.edited' THEN j.body#>'{ids,parent}' END)) END
    FROM run_journal j
    WHERE j.tenant_id=current_tenant() AND j.run_id=p_run AND j.position>after_
      AND (NOT submitter_ OR split_part(j.event_type,'.',1) IN
           ('launch','run','stage','request','review','budget','takeover','approval'))
      AND (bound_ IS NULL OR j.position<=bound_) AND j.event_type IN (
        -- BEGIN GENERATED JOURNAL KINDS
        'agent.retry_requested',
        'approval.revoked',
        'budget.readmitted',
        'budget.released',
        'budget.waiting',
        'command.accepted',
        'command.applied',
        'command.claimed',
        'command.refused',
        'container.limit_extended',
        'effect.confirmed',
        'effect.prepared',
        'effect.probe_requested',
        'launch.decided',
        'launch.waiting',
        'output.edited',
        'request.answered',
        'request.opened',
        'review.resolved',
        'run.ended',
        'run.started',
        'run.stop_requested',
        'stage.accepted',
        'stage.admitted',
        'stage.cancelled',
        'stage.failed',
        'stage.invalidated',
        'stage.paused',
        'stage.ready',
        'stage.rejected',
        'stage.resumed',
        'stage.skipped',
        'stage.waiting',
        'subagent.ask_back',
        'subagent.begin',
        'subagent.closed',
        'subagent.exchange_replied',
        'subagent.native_spawn',
        'subagent.relayed',
        'subagent.report',
        'subagent.send',
        'subagent.spawn',
        'takeover.held',
        'takeover.returned',
        'takeover.revoking_agent'
        -- END GENERATED JOURNAL KINDS
      )
  ), visible AS MATERIALIZED (
    SELECT *,previous_+row_number() OVER (ORDER BY position) AS seq FROM candidates
    WHERE p_view->'kinds' ? kind
      AND (p_prefix='' OR address=p_prefix OR starts_with(address,p_prefix||'/'))
      AND cardinality(string_to_array(address,'/'))-cardinality(string_to_array(p_prefix,'/'))
          <=(p_view->>'depth')::integer
  ), selected AS (
    SELECT * FROM visible WHERE NOT snapshot_ OR present ORDER BY position LIMIT p_limit+1
  ), page AS (SELECT * FROM selected ORDER BY position LIMIT p_limit)
  SELECT coalesce((SELECT max(position) FROM visible),after_),
         coalesce((SELECT max(seq) FROM visible),previous_),
         coalesce(max(position),after_),coalesce(max(seq),previous_),
         (SELECT count(*)>p_limit FROM selected),
         coalesce(jsonb_agg(jsonb_build_object('seq',seq,'kind',kind,'at',at_,
           'id',encode(sha256(convert_to(salt_::text||'/'||position::text,'UTF8')),'hex'),
           'payload',payload||jsonb_build_object('address',address))
           ORDER BY position),'[]'::jsonb)
    INTO h_,high_,last_,current_,more_,items_ FROM page;

  IF (NOT submitter_ AND NOT record_permitted(p_run,p_reader,p_prefix))
     OR subscription_audience(p_run,p_reader,p_prefix,p_view) IS DISTINCT FROM audience_ THEN RETURN NULL; END IF;
  IF snapshot_ THEN last_:=h_; current_:=high_; END IF;
  next_:=subscription_cursor(p_run,p_reader,audience_,current_,last_);
  end_:=subscription_cursor(p_run,p_reader,audience_,high_,h_);
  IF next_ IS NULL OR end_ IS NULL THEN RETURN jsonb_build_object('state','gap'); END IF;
  IF snapshot_ AND more_ THEN
    RETURN jsonb_build_object('state','narrow_prefix','history_cursor',start_,'cut_cursor',end_);
  END IF;
  RETURN jsonb_build_object('state',CASE WHEN snapshot_ THEN 'snapshot' ELSE 'changes' END,
    'scope',encode(sha256(uuid_send(salt_)),'hex'),'cursor',next_,'history_cursor',start_,
    'cut_cursor',end_,'from',previous_,'to',current_,'high_water',high_,'more',more_,'items',items_);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_run_subscription FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.read_sandbox_exit(p_address inet) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_result jsonb;
BEGIN
  IF p_address IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'sandbox', DETAIL = '{}';
  END IF;
  SELECT jsonb_build_object('tenant_id', s.tenant_id, 'application', t.application, 'id', s.id,
           'hosts', to_jsonb(s.hosts), 'grants', s.grants)
  INTO v_result
  FROM mission_control.sandbox AS s
  JOIN mission_control.tenant AS t ON t.id = s.tenant_id
  WHERE s.state = 'running' AND s.exit_address = p_address
  ORDER BY s.address_at DESC
  LIMIT 1;
  RETURN v_result;
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.read_sandbox_exit FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_secrets(p_tenant_id uuid, p_names text[]) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_result jsonb;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF p_names IS NULL OR cardinality(p_names) > 64
     OR EXISTS (SELECT 1 FROM unnest(p_names) AS n(name) WHERE n.name IS NULL OR n.name !~ '^[a-z][a-z0-9_]{0,63}$') THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA01', MESSAGE = 'SECRET_INVALID',
      DETAIL = json_build_object('reason', 'name')::text;
  END IF;
  SELECT coalesce(jsonb_object_agg(s.name, jsonb_build_object(
           'state', s.state, 'hosts', to_jsonb(s.hosts),
           'sealed', CASE WHEN s.sealed IS NULL THEN NULL ELSE translate(encode(s.sealed, 'base64'), E'\n', '') END,
           'key_id', s.key_id)), '{}'::jsonb)
  INTO v_result
  FROM mission_control.secret AS s
  WHERE s.tenant_id = p_tenant_id AND s.name = ANY (p_names);
  RETURN v_result;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_secrets FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_stage_hold(p_run_id uuid,p_address text,p_attempt integer,p_actor uuid)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT coalesce((SELECT jsonb_build_object('state',CASE WHEN s.answer_ref IS NULL THEN 'pending' ELSE 'answered' END,
     'request_ref',s.request_ref,'version',s.version,'question',s.question,'choices',s.choices,
     'attempt',s.attempt,'address',s.address,'answer_ref',s.answer_ref,'position',s.position)
   FROM mission_control.stage_request s JOIN mission_control.principal p ON p.id=s.reviewer AND p.tenant_id=s.tenant_id
   WHERE s.tenant_id=mission_control.current_tenant() AND s.run_id=p_run_id AND s.address=p_address
     AND s.attempt=p_attempt AND s.reviewer=p_actor AND s.request_kind='terminal_hold'
     AND NOT EXISTS(SELECT 1 FROM mission_control.run_journal j
          WHERE j.tenant_id=s.tenant_id AND j.run_id=s.run_id AND j.event_type='agent.retry_requested'
          AND j.body->'ids'->>'superseded_request'=s.request_ref::text)
     AND p.kind='person' AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())),
   '{"state":"unavailable"}'::jsonb)
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_stage_hold FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.read_workspace_snapshot(p_run_id uuid, p_address text, p_attempt integer)
RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
  SELECT jsonb_build_object('session',e.session,'snapshot_hash',e.body_hash)
  FROM mission_control.entry e
  WHERE e.tenant_id=mission_control.current_tenant() AND e.run_id=p_run_id
    AND e.unit_address=p_address AND e.attempt=p_attempt AND e.sub=''
    AND e.kind='workspace_snapshot' AND e.state='closed' AND e.body_hash IS NOT NULL
  ORDER BY e.position DESC LIMIT 1
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.read_workspace_snapshot FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.record_alive(p_run_id uuid, p_address text, p_attempt integer) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  RETURN mission_control.mark_alive(p_run_id, p_address, p_attempt, false);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.record_alive FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.record_approval(p_approval_id uuid, p_answer text, p_configuration_hash text, p_plan_hash text, p_renderer_version integer, p_lapses_at timestamptz, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  c_hash constant text := '^sha256:[0-9a-f]{64}$';
  v_run_id uuid;
  v_a mission_control.approval%ROWTYPE;
  v_last jsonb;
  v_yes integer;
  v_state text;
  v_result jsonb;
BEGIN
  -- Guard 1.
  -- reading: guard 1 reads no row, so it is made before the locks
  IF p_answer IS NULL OR p_answer NOT IN ('yes', 'no')
     OR coalesce(p_configuration_hash, '') !~ c_hash OR coalesce(p_plan_hash, '') !~ c_hash THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'approval_invalid',
      DETAIL = json_build_object('approval_id', p_approval_id)::text;
  END IF;
  -- The order of locks: the approval's run row first, then the approval's row.
  SELECT run_id INTO v_run_id FROM mission_control.approval WHERE id = p_approval_id;
  IF v_run_id IS NOT NULL THEN
    PERFORM 1 FROM mission_control.run WHERE id = v_run_id FOR UPDATE;
  END IF;
  SELECT * INTO v_a FROM mission_control.approval WHERE id = p_approval_id FOR UPDATE;
  -- Guard 2.
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_NOT_PENDING',
      DETAIL = json_build_object('reason', 'unknown', 'approval_id', p_approval_id)::text;
  END IF;
  -- reading: the row a standing approval renews (a standing row: no run) is locked with the locks, after the
  -- approval's own row and before any guard or write, so that every row this function writes is locked in one
  -- place in 04's order (the run, the approval, then the row it renews)
  IF v_a.kind = 'standing' AND v_a.renews IS NOT NULL THEN
    PERFORM 1 FROM mission_control.approval WHERE id = v_a.renews FOR UPDATE;
  END IF;
  -- Guard 3.
  IF jsonb_typeof(p_actor_chain) = 'array' THEN
    v_last := p_actor_chain -> -1;
  END IF;
  IF v_last IS NULL OR v_last ->> 'kind' IS DISTINCT FROM 'person' OR p_subject_id IS NULL
     OR v_last ->> 'principal' IS DISTINCT FROM p_subject_id::text
     OR NOT EXISTS (
       SELECT 1 FROM mission_control.principal
       WHERE id = p_subject_id AND kind = 'person' AND revoked_at IS NULL
         AND (expires_at IS NULL OR expires_at > now())) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'approver_not_person',
      DETAIL = json_build_object('subject_id', p_subject_id)::text;
  END IF;
  -- Guard 4: the repeat, judged before the state.
  IF v_a.approvals @> jsonb_build_array(jsonb_build_object('request_id', p_request_id,
       'principal', p_subject_id, 'answer', p_answer)) THEN
    SELECT to_jsonb(v) INTO v_result FROM (
      SELECT a.id AS approval_id, a.kind,
             mission_control.approval_effective_state(a.kind, a.state, a.lapses_at, now()) AS state,
             a.state AS stored_state, a.run_id, a.workflow_id, a.configuration_hash, a.plan_hash,
             a.renderer_version, a.short_code, a.opened_at, a.lapses_at, a.answered_by, a.answered_at,
             a.answer, a.used_at, a.revoked_by, a.revoked_at
      FROM mission_control.approval a WHERE a.id = p_approval_id) v;
    RETURN v_result;
  END IF;
  -- Guard 5.
  -- reading: lapse_reason names `unanswered` for `pending` and `unused` otherwise (`approved`, and `active` for standing)
  IF mission_control.approval_effective_state(v_a.kind, v_a.state, v_a.lapses_at, now()) = 'lapsed' THEN
    IF v_a.state = 'pending' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unanswered', 'approval_id', v_a.id, 'opened_at', v_a.opened_at)::text;
    ELSE
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unused', 'approval_id', v_a.id, 'answered_at', v_a.answered_at)::text;
    END IF;
  END IF;
  -- Guard 6.
  IF v_a.state <> 'pending' AND v_a.answer IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_NOT_PENDING',
      DETAIL = json_build_object('reason', 'answered', 'approval_id', v_a.id, 'answer', v_a.answer,
        'answered_by', v_a.answered_by, 'answered_at', v_a.answered_at)::text;
  END IF;
  IF v_a.state <> 'pending' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REVOKED',
      DETAIL = json_build_object('reason', 'revoked', 'approval_id', v_a.id, 'revoked_by', v_a.revoked_by,
        'revoked_at', v_a.revoked_at)::text;
  END IF;
  -- Guard 7.
  IF p_configuration_hash IS DISTINCT FROM
     (CASE WHEN v_a.kind = 'standing' THEN v_a.stable_hash ELSE v_a.configuration_hash END) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'CONFIGURATION_MISMATCH',
      DETAIL = json_build_object('reason', 'configuration',
        'approved_hash', CASE WHEN v_a.kind = 'standing' THEN v_a.stable_hash ELSE v_a.configuration_hash END,
        'named_hash', p_configuration_hash)::text;
  END IF;
  -- Guard 8.
  IF p_plan_hash IS DISTINCT FROM v_a.plan_hash OR p_renderer_version IS DISTINCT FROM v_a.renderer_version THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'CONFIGURATION_MISMATCH',
      DETAIL = json_build_object('reason', 'plan', 'named_plan_hash', p_plan_hash,
        'named_renderer_version', p_renderer_version, 'plan_hash', v_a.plan_hash,
        'renderer_version', v_a.renderer_version)::text;
  END IF;
  -- Guard 9.
  IF p_answer = 'yes' AND (p_lapses_at IS NULL OR p_lapses_at <= now() OR p_lapses_at > now() + interval '366 days') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'lapses_at_too_late',
      DETAIL = json_build_object('lapses_at', p_lapses_at)::text;
  END IF;

  -- Writes 1 and 2: the entry, and the first answer.
  v_a.approvals := v_a.approvals || jsonb_build_array(jsonb_build_object('principal', p_subject_id,
    'answer', p_answer, 'at', now(), 'configuration_hash', p_configuration_hash, 'plan_hash', p_plan_hash,
    'renderer_version', p_renderer_version, 'level', 1, 'request_id', p_request_id));
  v_state := v_a.state;
  IF p_answer = 'yes' THEN
    -- Write 3: the yes entries of level 1 reach required->'1'.
    SELECT count(*) INTO v_yes FROM jsonb_array_elements(v_a.approvals) e
    WHERE e.value ->> 'answer' = 'yes' AND (e.value ->> 'level') = '1';
    IF v_yes >= (v_a.required ->> '1')::integer THEN
      v_state := CASE WHEN v_a.kind = 'standing' THEN 'active' ELSE 'approved' END;
      v_a.lapses_at := p_lapses_at;
      -- reading: the renewed row moves to `lapsed` only from `active`, the one move 04's machine gives it
      -- ("active --> lapsed: ... its renewal becomes active"); a row already `lapsed`, or `revoked`, is left
      IF v_a.kind = 'standing' AND v_a.renews IS NOT NULL THEN
        UPDATE mission_control.approval SET state = 'lapsed'
        WHERE id = v_a.renews AND kind = 'standing' AND state = 'active';
      END IF;
    END IF;
  ELSE
    -- Write 4.
    v_state := 'revoked';
  END IF;
  UPDATE mission_control.approval SET
    approvals = v_a.approvals,
    answer = coalesce(answer, p_answer),
    answered_at = coalesce(answered_at, now()),
    answered_by = coalesce(answered_by, p_subject_id),
    state = v_state,
    lapses_at = v_a.lapses_at,
    revoked_at = CASE WHEN p_answer = 'no' THEN now() ELSE revoked_at END,
    revoked_by = CASE WHEN p_answer = 'no' THEN p_subject_id ELSE revoked_by END
  WHERE id = p_approval_id;
  -- Write 5.
  PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
    p_authority, NULL, NULL, NULL, CASE WHEN p_answer = 'yes' THEN 'approved' ELSE 'declined' END,
    jsonb_build_object('approval_id', p_approval_id, 'answer', p_answer,
      'configuration_hash', p_configuration_hash, 'plan_hash', p_plan_hash,
      'renderer_version', p_renderer_version), NULL);
  SELECT to_jsonb(v) INTO v_result FROM (
    SELECT a.id AS approval_id, a.kind,
           mission_control.approval_effective_state(a.kind, a.state, a.lapses_at, now()) AS state,
           a.state AS stored_state, a.run_id, a.workflow_id, a.configuration_hash, a.plan_hash,
           a.renderer_version, a.short_code, a.opened_at, a.lapses_at, a.answered_by, a.answered_at,
           a.answer, a.used_at, a.revoked_by, a.revoked_at
    FROM mission_control.approval a WHERE a.id = p_approval_id) v;
  RETURN v_result;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.record_approval FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.record_blob(p_hash text, p_size bigint, p_media_type text, p_data_class text, p_outside boolean) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := current_tenant();
  v_state text;
  v_size bigint;
BEGIN
  -- reading: a null p_outside is refused as BLOB_INVALID, so that no error outside the class MC rises from
  -- the column's NOT NULL; and so is a media type with an upper-case letter anywhere (its parameters too), so
  -- that BLOB_INVALID rises before the column's CHECK media_type = lower(media_type)
  IF p_hash IS NULL OR p_hash !~ '^sha256:[0-9a-f]{64}$'
     OR p_size IS NULL OR p_size < 0
     OR p_media_type IS NULL OR char_length(p_media_type) NOT BETWEEN 1 AND 255
     OR p_media_type !~ '^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*(;.*)?$'
     OR p_media_type <> lower(p_media_type)
     OR p_outside IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC708', MESSAGE = 'BLOB_INVALID',
      DETAIL = json_build_object('hash', p_hash, 'size', p_size, 'media_type', p_media_type,
                                 'outside', p_outside)::text;
  END IF;

  SELECT state, size INTO v_state, v_size FROM blob
  WHERE tenant_id = v_tenant AND hash = p_hash
  FOR UPDATE;
  IF FOUND AND v_size <> p_size THEN
    RAISE EXCEPTION USING ERRCODE = 'MC709', MESSAGE = 'BLOB_SIZE_CONFLICT',
      DETAIL = json_build_object('hash', p_hash, 'size', p_size, 'stored_size', v_size)::text;
  END IF;

  -- One statement. The WHERE of DO UPDATE keeps a repeat with the same values from writing, and lets a row
  -- of another size through so that its size is returned and refused below.
  INSERT INTO blob AS b (tenant_id, hash, size, media_type, data_class, outside, state, created_at, state_at)
  VALUES (v_tenant, p_hash, p_size, p_media_type, p_data_class, p_outside, 'present', now(), now())
  ON CONFLICT (tenant_id, hash) DO UPDATE SET
    state = 'present',
    state_at = CASE WHEN b.state <> 'present' THEN now() ELSE b.state_at END,
    outside = b.outside OR EXCLUDED.outside,
    data_class = coalesce(b.data_class, EXCLUDED.data_class)
  WHERE b.state <> 'present'
     OR (EXCLUDED.outside AND NOT b.outside)
     OR (b.data_class IS NULL AND EXCLUDED.data_class IS NOT NULL)
     OR b.size <> EXCLUDED.size
  RETURNING b.size INTO v_size;
  IF FOUND AND v_size <> p_size THEN
    RAISE EXCEPTION USING ERRCODE = 'MC709', MESSAGE = 'BLOB_SIZE_CONFLICT',
      DETAIL = json_build_object('hash', p_hash, 'size', p_size, 'stored_size', v_size)::text;
  END IF;

  RETURN v_state;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.record_blob FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.record_check(p_tenant_id uuid, p_workflow_id uuid, p_manifest_hash text,
  p_result_hash text, p_release text, p_catalog_generation text, p_provider_table_version text, p_outcome text,
  p_refusals jsonb, p_open_items jsonb, p_warnings jsonb, p_forecast_hash text, p_lock_hash text,
  p_lock_entries jsonb, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  c_hash constant text := '^sha256:[0-9a-f]{64}$';
  v_id uuid;
  v_refusal jsonb;
BEGIN
  -- guard 1: the hash pattern
  IF p_manifest_hash IS NULL OR p_manifest_hash !~ c_hash
     OR p_result_hash IS NULL OR p_result_hash !~ c_hash
     OR (p_forecast_hash IS NOT NULL AND p_forecast_hash !~ c_hash)
     OR (p_lock_hash IS NOT NULL AND p_lock_hash !~ c_hash) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 1, 'manifest_hash', p_manifest_hash, 'result_hash', p_result_hash,
        'forecast_hash', p_forecast_hash, 'lock_hash', p_lock_hash)::text;
  END IF;
  -- guard 2: ids not null; the world read's three values not null and not empty
  IF p_tenant_id IS NULL OR p_workflow_id IS NULL OR p_subject_id IS NULL
     OR p_release IS NULL OR p_release = ''
     OR p_catalog_generation IS NULL OR p_catalog_generation = ''
     OR p_provider_table_version IS NULL OR p_provider_table_version = '' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 2)::text;
  END IF;
  -- guard 3: the actor chain is an array of one or more; the authority is given
  IF p_actor_chain IS NULL OR jsonb_typeof(p_actor_chain) <> 'array' OR jsonb_array_length(p_actor_chain) < 1
     OR p_authority IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 3)::text;
  END IF;
  -- guard 4: the three lists are arrays
  IF p_refusals IS NULL OR jsonb_typeof(p_refusals) <> 'array'
     OR p_open_items IS NULL OR jsonb_typeof(p_open_items) <> 'array'
     OR p_warnings IS NULL OR jsonb_typeof(p_warnings) <> 'array' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 4)::text;
  END IF;
  -- guard 5: the outcome is one of three and agrees with the lists (constraints 2 to 4 of check_result)
  IF p_outcome IS NULL OR p_outcome NOT IN ('passed', 'refused', 'open')
     OR (p_outcome = 'passed' AND (jsonb_array_length(p_refusals) > 0 OR jsonb_array_length(p_open_items) > 0))
     OR (p_outcome = 'refused' AND jsonb_array_length(p_refusals) < 1)
     OR (p_outcome = 'open' AND (jsonb_array_length(p_refusals) > 0 OR jsonb_array_length(p_open_items) < 1)) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 5, 'outcome', p_outcome)::text;
  END IF;
  -- guard 6: the lock's hash and entries both null or both given, given exactly when passed
  IF (p_lock_hash IS NULL) <> (p_lock_entries IS NULL)
     OR (p_lock_hash IS NOT NULL) <> (p_outcome = 'passed') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 6, 'outcome', p_outcome, 'lock_hash', p_lock_hash)::text;
  END IF;

  -- write 1: the lock first, since check_result.lock_hash refers to it
  IF p_outcome = 'passed' THEN
    PERFORM mission_control.record_lock(p_tenant_id, p_lock_hash, p_lock_entries, 'draft_check', p_subject_id);
  END IF;

  -- write 2: one check_result row, or nothing on a conflict of the idempotency key
  INSERT INTO mission_control.check_result (id, tenant_id, workflow_id, manifest_hash, result_hash, release,
    catalog_generation, provider_table_version, outcome, refusals, open_items, warnings, forecast_hash, lock_hash,
    subject_id, actor_chain, authority)
  VALUES (gen_random_uuid(), p_tenant_id, p_workflow_id, p_manifest_hash, p_result_hash, p_release,
    p_catalog_generation, p_provider_table_version, p_outcome, p_refusals, p_open_items, p_warnings,
    p_forecast_hash, p_lock_hash, p_subject_id, p_actor_chain, p_authority)
  ON CONFLICT (tenant_id, manifest_hash, result_hash) DO NOTHING
  RETURNING id INTO v_id;

  -- write 3: the row's id, inserted or found; then the use of each blob it names
  IF v_id IS NULL THEN
    SELECT id INTO v_id FROM mission_control.check_result
    WHERE tenant_id = p_tenant_id AND manifest_hash = p_manifest_hash AND result_hash = p_result_hash;
  END IF;
  IF p_forecast_hash IS NOT NULL THEN
    PERFORM mission_control.use_blob(p_tenant_id, p_forecast_hash, 'check_result', v_id::text);
  END IF;
  -- reading: every stored refusal carries detail_ref (03 section 5.9); a missing one reaches use_blob as null
  -- and fails there with 07's BLOB_MISSING
  FOR v_refusal IN SELECT value FROM jsonb_array_elements(p_refusals) LOOP
    PERFORM mission_control.use_blob(p_tenant_id, v_refusal ->> 'detail_ref', 'check_result', v_id::text);
  END LOOP;

  -- write 4
  RETURN v_id;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.record_check FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.record_permitted(p_run_id uuid,p_reader uuid,p_prefix text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT EXISTS (
   SELECT 1 FROM run r JOIN workflow w ON w.id=r.workflow_id
   JOIN effective_run_configuration c ON c.run_id=r.id
   JOIN principal p ON p.id=p_reader AND p.tenant_id=r.tenant_id
   WHERE r.tenant_id=current_tenant() AND r.id=p_run_id AND p.revoked_at IS NULL
     AND (p.expires_at IS NULL OR p.expires_at>now())
     AND (p_reader IN (w.owner_id,c.sealed_by)
          OR EXISTS (SELECT 1 FROM approval a WHERE a.run_id=r.id
                     AND a.answered_by=p_reader AND a.state IN ('approved','used'))
          OR EXISTS (SELECT 1 FROM record_reader_grant g WHERE g.run_id=r.id AND g.reader=p_reader AND g.purpose='live'
                     AND (g.prefix='' OR g.prefix=p_prefix OR starts_with(p_prefix,g.prefix||'/')))))
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.record_permitted FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.record_session_started(p_run_id uuid, p_address text, p_attempt integer,
                                                       p_session integer, p_configuration_hash text,
                                                       p_instruction_hash text, p_tools_hash text,
                                                       p_placements jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_a mission_control.unit_attempt%ROWTYPE;
  v_el jsonb;
BEGIN
  SELECT * INTO v_a FROM mission_control.unit_attempt
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt)::text;
  END IF;
  IF v_a.settled_at IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC507', MESSAGE = 'ATTEMPT_SETTLED',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt)::text;
  END IF;
  SELECT e INTO v_el FROM jsonb_array_elements(v_a.sessions) AS e
   WHERE (e->>'session')::integer = p_session
   LIMIT 1;
  IF v_el IS NOT NULL THEN
    IF v_el->>'configuration_hash' IS NOT DISTINCT FROM p_configuration_hash
       AND v_el->>'instruction_hash' IS NOT DISTINCT FROM p_instruction_hash
       AND v_el->>'tools_hash' IS NOT DISTINCT FROM p_tools_hash
       AND v_el->'placements' IS NOT DISTINCT FROM p_placements THEN
      RETURN false;
    END IF;
    RAISE EXCEPTION USING ERRCODE = 'MC508', MESSAGE = 'SESSION_CONFLICT',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt,
                                 'session', p_session)::text;
  END IF;
  UPDATE mission_control.unit_attempt
     SET sessions = sessions || jsonb_build_array(jsonb_build_object(
           'session', p_session, 'configuration_hash', p_configuration_hash,
           'instruction_hash', p_instruction_hash, 'tools_hash', p_tools_hash,
           'placements', p_placements, 'started_at', now())),
         session_started_at = COALESCE(session_started_at, now()),
         alive_at = now()
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt;
  RETURN true;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.record_session_started FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.record_unit_condition(p_run_id uuid, p_address text, p_attempt integer,
                                                      p_session integer, p_wait_id text, p_condition text)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_a mission_control.unit_attempt%ROWTYPE;
BEGIN
  IF p_condition IS NULL OR p_condition NOT IN ('waiting', 'paused', 'resumed')
     OR p_wait_id IS NULL OR char_length(p_wait_id) NOT BETWEEN 1 AND 200 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC599', MESSAGE = 'condition_invalid',
      DETAIL = json_build_object('condition', p_condition, 'wait_id_length', char_length(p_wait_id))::text;
  END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  SELECT * INTO v_a FROM mission_control.unit_attempt
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt)::text;
  END IF;
  IF v_a.settled_at IS NOT NULL THEN
    RETURN false;
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(v_a.conditions) AS e
              WHERE (e->>'session')::integer IS NOT DISTINCT FROM p_session
                AND e->>'wait_id' = p_wait_id AND e->>'condition' = p_condition) THEN
    RETURN false;
  END IF;
  UPDATE mission_control.unit_attempt
     SET conditions = conditions || jsonb_build_array(jsonb_build_object(
           'session', p_session, 'wait_id', p_wait_id, 'condition', p_condition, 'at', now()))
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt;
  PERFORM mission_control.budget_wait_condition(p_run_id,p_address,p_attempt,p_session,p_wait_id,p_condition);
  RETURN true;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.record_unit_condition FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.register_steering_file(p_run_id uuid,p_address text,p_attempt integer,p_generation integer,p_actor uuid,p_operation text,p_ref text,p_hash text,p_commit boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE existing text;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  IF NOT mission_control.steering_authorized(p_run_id,p_actor,p_operation) THEN RETURN '{"state":"unavailable"}'; END IF;
  SELECT hash INTO existing FROM mission_control.steering_file WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt
    AND generation=p_generation AND actor=p_actor AND ref=p_ref;
  IF FOUND THEN RETURN jsonb_build_object('state',CASE WHEN existing=p_hash THEN 'granted' ELSE 'MCF01' END,'ref',p_ref,'hash',existing); END IF;
  IF NOT mission_control.steering_live(p_run_id,p_address,p_attempt,p_generation) THEN RETURN '{"state":"MCF02"}'; END IF;
  IF NOT p_commit THEN RETURN '{"state":"eligible"}'; END IF;
  IF p_ref !~ '^[A-Za-z][A-Za-z0-9_-]{0,63}$' OR NOT EXISTS (SELECT 1 FROM mission_control.blob WHERE
    tenant_id=mission_control.current_tenant() AND hash=p_hash AND size<=65536 AND state='present') THEN RETURN '{"state":"invalid"}'; END IF;
  INSERT INTO mission_control.steering_file VALUES(mission_control.current_tenant(),p_run_id,p_address,p_attempt,p_generation,p_actor,p_ref,p_hash);
  RETURN jsonb_build_object('state','granted','ref',p_ref,'hash',p_hash);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.register_steering_file FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.report_capacity(p_process text, p_queue_class text, p_slots integer,
                                                p_free integer) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  INSERT INTO mission_control.work_capacity (process, queue_class, slots, free, alive_at)
  VALUES (p_process, p_queue_class, p_slots, p_free, now())
  ON CONFLICT (process, queue_class) DO UPDATE
    SET slots = EXCLUDED.slots, free = EXCLUDED.free, alive_at = EXCLUDED.alive_at;
  DELETE FROM mission_control.work_capacity WHERE alive_at < now() - interval '1 day';
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.report_capacity FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.request_agent_retry(p_run uuid,p_address text,p_attempt integer,p_position bigint,p_actor uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE t_ uuid:=current_tenant(); pos_ bigint; receipt_ jsonb; prior_ unit_attempt%ROWTYPE;
        eligible_ boolean; hold_ uuid;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run,0));
 PERFORM pg_advisory_xact_lock(hashtextextended('tick:' || p_run || ':',0));
 PERFORM 1 FROM principal p JOIN run r ON r.sponsor_id=p.id AND r.tenant_id=p.tenant_id
    WHERE p.id=p_actor AND p.kind='person' AND p.tenant_id=t_ AND r.id=p_run
      AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now()) FOR SHARE OF p;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT position INTO pos_ FROM run WHERE id=p_run AND tenant_id=t_ AND sponsor_id=p_actor FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT j.body->'ids'||jsonb_build_object('position',j.position) INTO receipt_
    FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_ AND j.event_type='agent.retry_requested'
      AND j.body->>'address'=p_address AND (j.body->>'attempt')::integer=p_attempt
      AND (j.body->'ids'->>'observed')::bigint=p_position AND j.body->'ids'->>'person'=p_actor::text;
 IF FOUND THEN RETURN receipt_; END IF;
 IF p_position IS NULL OR pos_<>p_position OR p_attempt IS NULL OR p_attempt NOT BETWEEN 1 AND 2147483646
    OR NOT EXISTS(SELECT 1 FROM run WHERE id=p_run AND status='active')
    OR EXISTS(SELECT 1 FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_
              AND j.event_type='run.stop_requested') THEN RETURN NULL; END IF;
 PERFORM 1 FROM fork_group g WHERE g.tenant_id=t_ AND g.id IN (WITH RECURSIVE ancestors(r) AS (
    SELECT p_run UNION ALL SELECT p.source_run FROM ancestors a JOIN fork_line l ON l.run_id=a.r JOIN fork_group p ON p.id=l.group_id
 ) SELECT l.group_id FROM ancestors a JOIN fork_line l ON l.run_id=a.r UNION SELECT id FROM fork_group WHERE source_run=p_run)
 ORDER BY g.id FOR SHARE;
 IF NOT selected_effect_line(p_run) THEN RETURN NULL; END IF;
 IF EXISTS(SELECT 1 FROM run_control_fence f WHERE f.run_id=p_run AND f.cleared IS NULL
             AND (f.prefix='' OR p_address=f.prefix OR starts_with(p_address,f.prefix||'/')))
    OR EXISTS(SELECT 1 FROM run_prefix_stop s WHERE s.run_id=p_run
             AND (s.prefix='' OR p_address=s.prefix OR starts_with(p_address,s.prefix||'/')))
    THEN RETURN NULL; END IF;

 SELECT a.* INTO prior_ FROM unit u
 JOIN unit_attempt a ON (a.run_id,a.address,a.attempt,a.tenant_id)=(u.run_id,u.address,u.attempt,u.tenant_id)
 WHERE u.run_id=p_run AND u.address=p_address AND u.tenant_id=t_ AND u.attempt=p_attempt
    AND u.kind='agent' AND u.scope='' AND u.parent='' AND u.status='waiting'
    AND u.wait_reason='person' AND u.wait_detail='fault' AND a.settlement='fault'
    AND a.decided_at IS NOT NULL AND a.configuration_hash=u.configuration_hash
    AND a.saved_result->'outputs'='[]'::jsonb AND a.plan->>'context_version' IS NOT NULL
    AND a.plan->'verified_delivery'='true'::jsonb AND jsonb_array_length(a.sessions)=1
    AND jsonb_typeof(a.plan->'entries')='array'
 FOR UPDATE OF u;
 IF NOT FOUND THEN RETURN NULL; END IF;

 -- Only immutable launch inputs. A new resolution must never follow a moving head.
 IF EXISTS (SELECT 1 FROM jsonb_array_elements(prior_.plan->'entries') AS binding
    WHERE binding->>'form' IS DISTINCT FROM 'from'
       OR jsonb_array_length(binding->'sources') IS DISTINCT FROM 1
       OR (binding#>'{sources,0,unit}') IS DISTINCT FROM 'null'::jsonb
       OR NOT starts_with(COALESCE(binding#>>'{sources,0,binding_source}',''),'inputs.')
       OR binding#>>'{sources,0,hash}' IS NULL) THEN RETURN NULL; END IF;

 IF EXISTS (SELECT 1 FROM output_revision o WHERE o.run_id=p_run AND o.address=p_address)
    OR EXISTS (SELECT 1 FROM submit_outcome o WHERE o.run_id=p_run AND o.address=p_address AND o.revision_id IS NOT NULL)
    OR EXISTS (SELECT 1 FROM stage_request q WHERE q.run_id=p_run AND q.address=p_address
               AND q.request_kind<>'terminal_hold')
    OR EXISTS (SELECT 1 FROM addressed_command c WHERE c.run_id=p_run AND c.address=p_address
                 AND c.attempt=p_attempt AND c.disposition IN ('accepted','applied'))
    OR EXISTS (SELECT 1 FROM steering_file f WHERE f.run_id=p_run AND f.address=p_address AND f.attempt=p_attempt)
    THEN RETURN NULL; END IF;

 -- Only the sponsor's own unresolved fault decision can be superseded. Never
 -- answer it on their behalf. A competing final failure holds the same tick lock.
 SELECT q.request_ref INTO hold_ FROM stage_request q WHERE q.run_id=p_run AND q.address=p_address
    AND q.tenant_id=t_ AND q.attempt=p_attempt AND q.reviewer=p_actor AND q.version=1
    AND q.request_kind='terminal_hold' AND q.answer_ref IS NULL AND q.choices='["final_fail"]'::jsonb
 FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;

 -- A closed, gap-free provider session with no children or external tool calls.
 SELECT bool_or(kind='session_started' AND state='closed' AND facts->>'provider'='provider:deep_agents'
                AND facts#>>'{sandbox,network}'='locked')
    AND bool_or(kind='session_ended' AND state='closed' AND facts->>'settlement'='fault'
                AND facts->'complete'='true'::jsonb AND facts->'gap_count'='0'::jsonb)
    AND bool_or(kind='fault' AND state='closed')
    AND bool_and(session=1 AND sub='' AND kind IN
        ('session_started','session_ended','fault','point','plan_delivered','message','model_call',
         'tool_call','input_opened','output_refused')
        AND (kind<>'tool_call' OR COALESCE(facts->>'tool','') IN ('read_file','open_reference','submit_output')))
 INTO eligible_ FROM entry WHERE tenant_id=t_ AND run_id=p_run AND unit_address=p_address AND attempt=p_attempt;
 IF eligible_ IS NOT TRUE THEN RETURN NULL; END IF;

 receipt_:=jsonb_build_object('run_id',p_run,'scope','','address',p_address,'attempt',p_attempt,
    'next_attempt',p_attempt+1,'prior_plan_hash',prior_.plan_hash,'configuration_hash',prior_.configuration_hash,
    'observed',p_position,'person',p_actor,'superseded_request',hold_);
 UPDATE unit SET status='ready',wait_reason=NULL,wait_detail=NULL,ready_at=now(),updated_at=now()
     WHERE run_id=p_run AND address=p_address AND attempt=p_attempt;
 PERFORM append_event(p_run,'','agent.retry_requested',p_address,p_attempt,receipt_);
 pos_:=take_positions(p_run,1);
 UPDATE run_journal SET position=pos_ WHERE run_id=p_run AND tx=txid_current() AND position IS NULL;
 UPDATE run_head SET position=pos_,hint=true,hint_set_at=now() WHERE run_id=p_run AND scope='';
 RETURN receipt_||jsonb_build_object('position',pos_);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.request_agent_retry FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.request_effect_probe(p_run uuid,p_address text,p_attempt integer,p_position bigint,p_actor uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE t_ uuid:=current_tenant(); pos_ bigint; receipt_ jsonb; prior_ effect_invocation%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run,0));
 PERFORM 1 FROM principal p JOIN run r ON r.sponsor_id=p.id AND r.tenant_id=p.tenant_id
    WHERE p.id=p_actor AND p.kind='person' AND p.tenant_id=t_ AND r.id=p_run
      AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now()) FOR SHARE OF p;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT position INTO pos_ FROM run WHERE id=p_run AND tenant_id=t_ AND sponsor_id=p_actor FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT j.body->'ids'||jsonb_build_object('position',j.position) INTO receipt_
    FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_ AND j.event_type='effect.probe_requested'
      AND j.body->>'address'=p_address AND (j.body->>'attempt')::integer=p_attempt
      AND (j.body->'ids'->>'observed')::bigint=p_position AND j.body->'ids'->>'person'=p_actor::text;
 IF FOUND THEN RETURN receipt_; END IF;
 IF p_position IS NULL OR pos_<>p_position OR p_attempt IS NULL OR p_attempt NOT BETWEEN 1 AND 2147483646
    OR NOT EXISTS(SELECT 1 FROM run WHERE id=p_run AND status='active')
    OR EXISTS(SELECT 1 FROM run_journal j WHERE j.run_id=p_run AND j.tenant_id=t_
              AND j.event_type='run.stop_requested') THEN RETURN NULL; END IF;
 PERFORM 1 FROM fork_group g WHERE g.tenant_id=t_ AND g.id IN (WITH RECURSIVE ancestors(r) AS (
    SELECT p_run UNION ALL SELECT p.source_run FROM ancestors a JOIN fork_line l ON l.run_id=a.r JOIN fork_group p ON p.id=l.group_id
 ) SELECT l.group_id FROM ancestors a JOIN fork_line l ON l.run_id=a.r UNION SELECT id FROM fork_group WHERE source_run=p_run)
 ORDER BY g.id FOR SHARE;
 IF NOT selected_effect_line(p_run) THEN RETURN NULL; END IF;
 SELECT e.* INTO prior_ FROM unit u
 JOIN unit_attempt a ON (a.run_id,a.address,a.attempt)=(u.run_id,u.address,u.attempt)
 JOIN effect_invocation e ON (e.run_id,e.address,e.tenant_id)=(u.run_id,u.address,u.tenant_id)
 JOIN unit_attempt original ON (original.run_id,original.address,original.attempt)=(e.run_id,e.address,e.attempt)
 JOIN catalog_item c ON c.tenant_id=t_ AND c.ref=e.target AND c.kind='effect'
 WHERE u.run_id=p_run AND u.address=p_address AND u.tenant_id=t_ AND u.attempt=p_attempt
    AND u.kind='effect' AND u.status='waiting' AND u.wait_reason='person' AND u.wait_detail='uncertain'
    AND u.scope='' AND u.parent='' AND a.settlement='uncertain' AND a.decided_at IS NOT NULL
    AND original.plan_hash=e.plan_hash AND original.configuration_hash=u.configuration_hash
    AND a.configuration_hash=u.configuration_hash AND e.confirmed IS NULL
    AND e.attempt<=p_attempt AND (c.document::jsonb->'body'->'status_probe')='true'::jsonb
    AND (original.plan-'attempt'-'hash')=(a.plan-'attempt'-'hash')
 FOR UPDATE OF u,e;
 IF NOT FOUND THEN RETURN NULL; END IF;
 receipt_:=jsonb_build_object('run_id',p_run,'scope','','address',p_address,'attempt',p_attempt,
    'probe_attempt',p_attempt+1,'original_attempt',prior_.attempt,'key',prior_.key,
    'target',prior_.target,'input_hash',prior_.input_hash,'plan_hash',prior_.plan_hash,
    'observed',p_position,'person',p_actor);
 UPDATE unit SET status='ready',wait_reason=NULL,wait_detail=NULL,ready_at=now(),updated_at=now()
     WHERE run_id=p_run AND address=p_address AND attempt=p_attempt;
 PERFORM append_event(p_run,'','effect.probe_requested',p_address,p_attempt,receipt_);
 pos_:=take_positions(p_run,1);
 UPDATE run_journal SET position=pos_ WHERE run_id=p_run AND tx=txid_current() AND position IS NULL;
 UPDATE run_head SET position=pos_,hint=true,hint_set_at=now() WHERE run_id=p_run AND scope='';
 RETURN receipt_||jsonb_build_object('position',pos_);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.request_effect_probe FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.request_run_stop(p_run_id uuid, p_actor uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE pos bigint; st text; owners jsonb;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:' || p_run_id, 0));
  PERFORM 1 FROM mission_control.principal WHERE id=p_actor AND tenant_id=mission_control.current_tenant()
        AND kind='person' AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>now());
  IF NOT FOUND THEN RETURN NULL; END IF;
  SELECT r.status INTO st FROM mission_control.run r WHERE r.id=p_run_id
      AND r.tenant_id=mission_control.current_tenant() FOR UPDATE;
  IF NOT FOUND THEN RETURN NULL; END IF;
  SELECT j.position INTO pos FROM mission_control.run_journal j
    WHERE j.run_id=p_run_id AND j.event_type='run.stop_requested' ORDER BY position LIMIT 1;
  IF pos IS NULL THEN
    IF st NOT IN ('active','paused') OR NOT EXISTS (
      SELECT 1 FROM mission_control.effective_run_configuration c
      WHERE c.run_id=p_run_id AND c.scheduler IN ('scheduler@3','scheduler@4')) THEN RETURN NULL; END IF;
    PERFORM mission_control.append_event(p_run_id,'','run.stop_requested','',0,jsonb_build_object('person',p_actor));
    pos:=mission_control.take_positions(p_run_id,1);
    UPDATE mission_control.run_journal SET position=pos WHERE run_id=p_run_id AND tx=txid_current() AND position IS NULL;
    UPDATE mission_control.run_head SET position=pos,hint=true,hint_set_at=now() WHERE run_id=p_run_id;
    UPDATE mission_control.addressed_command SET disposition='stopped',boundary='stop:'||pos
      WHERE run_id=p_run_id AND disposition='accepted';
    UPDATE mission_control.budget_waiter SET state=CASE WHEN expires_at<=statement_timestamp() THEN 'expired' ELSE 'stopped' END
      WHERE run_id=p_run_id AND state IN ('parked','released');
    PERFORM mission_control.close_subagent_sessions(p_run_id,NULL,NULL);
    -- Commit the callee stop before returning the person's receipt, including indefinite waits.
    WITH RECURSIVE children(id) AS (
      SELECT p_run_id
      UNION ALL SELECT r.id FROM mission_control.run r JOIN children parent ON r.parent_run_id=parent.id
    ), stopped AS (
      UPDATE mission_control.stage_call c SET cancel_requested=true
        WHERE c.run_id IN (SELECT id FROM children) AND NOT c.cancel_requested AND c.released_at IS NULL
        RETURNING c.callee_run_id
    )
    UPDATE mission_control.run_head SET hint=true,hint_set_at=now()
      WHERE run_id IN (SELECT callee_run_id FROM stopped);
  END IF;
  SELECT jsonb_agg(scope ORDER BY scope) INTO owners FROM mission_control.run_head WHERE run_id=p_run_id;
  RETURN jsonb_build_object('run_id',p_run_id,'position',pos,'scopes',owners);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.request_run_stop FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.resolve_checkpoint(p_run uuid,p_address text,p_round integer,p_actor uuid,p_operation text,
  p_request text,p_hash text,p_display text,p_act uuid,p_key uuid,p_action text,p_payload jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  r mission_control.run%ROWTYPE;
  holder mission_control.unit%ROWTYPE;
  old_ mission_control.checkpoint_resolution%ROWTYPE;
  display_ jsonb;
  entries_ jsonb;
  control_ jsonb;
  edited_ jsonb;
  cand_ review_edit_candidate%ROWTYPE;
  item_ jsonb;
  receipt_ jsonb;
  next_ integer;
  pos_ bigint;
  held_ boolean;
BEGIN
  SELECT * INTO r FROM mission_control.run WHERE tenant_id=mission_control.current_tenant() AND id=p_run FOR UPDATE;
  display_:=mission_control.review_packet_for(p_run,p_address,p_round,p_actor);
  IF display_ IS NULL OR NOT EXISTS(SELECT 1 FROM mission_control.person_page_act WHERE tenant_id=r.tenant_id AND id=p_act
    AND person=p_actor AND passkey=p_key AND operation=p_operation AND expires_at>now()
    AND fields @> jsonb_build_object('kind','checkpoint','task',p_run::text||'/'||p_address,'round',p_round,
      'decision_id',p_request,'packet_hash',p_display,'action',p_action,'payload',p_payload))
    THEN RETURN NULL; END IF;
  SELECT * INTO old_ FROM mission_control.checkpoint_resolution
    WHERE tenant_id=r.tenant_id AND actor=p_actor AND request_id=p_request;
  IF FOUND THEN
    IF old_.argument_hash=p_hash THEN RETURN old_.receipt; END IF;
    RETURN jsonb_build_object('state','conflict');
  END IF;
  SELECT * INTO holder FROM mission_control.unit WHERE run_id=p_run AND address=p_address FOR UPDATE;
  IF r.status<>'active' OR holder.status<>'waiting' OR holder.wait_detail<>'checkpoint_review'
    OR coalesce((holder.expansion->>'review_round')::integer,1)<>p_round
    OR display_->>'packet_hash' IS DISTINCT FROM p_display OR EXISTS(
      SELECT 1 FROM mission_control.checkpoint_resolution WHERE run_id=p_run AND address=p_address AND round=p_round)
    THEN RETURN jsonb_build_object('state','stale_display'); END IF;
  entries_:=display_#>'{packet,entries}';
  held_:=EXISTS(SELECT 1 FROM mission_control.run_control_fence f WHERE f.run_id=p_run AND f.cleared IS NULL
    AND f.prefix<>'' AND (p_address=f.prefix OR starts_with(p_address,f.prefix||'/')));
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(entries_) v WHERE NOT EXISTS(
      SELECT 1 FROM mission_control.accepted_head h WHERE h.run_id=p_run AND h.address=v->>'address'
      AND h.output=v->>'output' AND h.hash=v->>'hash' AND h.attempt=(v->>'attempt')::integer
      AND (v->>'revision_id')::uuid=(
        SELECT history.revision_id FROM accepted_head_history history JOIN run_journal j
          ON j.run_id=history.run_id AND j.tx=history.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
        WHERE history.run_id=h.run_id AND history.address=h.address AND history.output=h.output
        ORDER BY j.position DESC LIMIT 1)))
    THEN RETURN jsonb_build_object('state','stale_head'); END IF;
  IF p_action='accept' THEN
    IF p_payload->'revisions' IS DISTINCT FROM (SELECT jsonb_agg(v->'revision_id') FROM jsonb_array_elements(entries_) v)
      THEN RETURN jsonb_build_object('state','wrong_subject'); END IF;
    IF NOT held_ THEN
      UPDATE mission_control.unit SET status='accepted',wait_reason=NULL,wait_detail=NULL,
        release_result='release',updated_at=now() WHERE run_id=p_run AND address=p_address;
    END IF;
  ELSIF p_action IN ('revise','redo') THEN
    SELECT v INTO item_ FROM jsonb_array_elements(entries_) v WHERE v->>'address'=p_payload->>'producer';
    IF item_ IS NULL OR (p_action='revise' AND item_->>'revision_id' IS DISTINCT FROM p_payload->>'revision')
      OR (p_action='redo' AND p_payload->>'initial_boundary' IS DISTINCT FROM item_->>'address'||'/attempt:'||(item_->>'attempt'))
      THEN RETURN jsonb_build_object('state','wrong_subject'); END IF;
    IF EXISTS(SELECT 1 FROM mission_control.unit_attempt a WHERE a.run_id=p_run
        AND EXISTS(SELECT 1 FROM jsonb_array_elements(a.plan->'entries') b,
                   jsonb_array_elements(b->'sources') s WHERE s->>'revision_id'=item_->>'revision_id'))
      THEN RETURN jsonb_build_object('state','rewind_required'); END IF;
    next_:=p_round+1;
    UPDATE mission_control.unit SET status='ready',wait_reason=NULL,wait_detail=NULL,
      release_result='release',ready_at=now(),updated_at=now(),
      expansion=coalesce(expansion,'{}')||jsonb_build_object('review',jsonb_build_object(
      'kind',p_action,'feedback',coalesce(p_payload->>'feedback',''),'prior',item_,
      'round',next_,'task',p_address,'clean',coalesce(p_payload->'clean','false')))
      WHERE run_id=p_run AND address=item_->>'address' AND status='accepted' AND attempt=(item_->>'attempt')::integer;
    IF NOT FOUND THEN RETURN jsonb_build_object('state','stale_head'); END IF;
    UPDATE mission_control.unit SET status='blocked',release_result=NULL,wait_reason='upstream',
      wait_detail=item_->>'address',updated_at=now(),expansion=coalesce(expansion,'{}')||
      jsonb_build_object('review_round',next_,'prior_packet',p_display) WHERE run_id=p_run AND address=p_address;
  ELSIF p_action='edit_it_yourself' THEN
    SELECT * INTO cand_ FROM review_edit_candidate WHERE id=(p_payload->>'edited_ref')::uuid AND actor=p_actor AND run_id=p_run
      AND address=p_address AND round=p_round AND parent=(p_payload->>'parent')::uuid AND hash=p_payload->>'digest';
    IF NOT FOUND OR p_payload->>'parent' IS DISTINCT FROM p_payload->>'expected_head'
       OR NOT entries_ @> jsonb_build_array(jsonb_build_object('revision_id',cand_.parent)) THEN RETURN jsonb_build_object('state','wrong_subject'); END IF;
    edited_:=commit_reviewed_edit(cand_.parent,p_actor,cand_.id,p_act,cand_.hash,cand_.size::integer,cand_.contract_hash,holder.scope);
    IF edited_->>'state'<>'edited' THEN RETURN edited_; END IF;
    IF NOT held_ THEN
      UPDATE unit SET status='accepted',wait_reason=NULL,wait_detail=NULL,release_result='release',updated_at=now() WHERE run_id=p_run AND address=p_address;
    END IF;
  ELSIF p_action IN ('go_back','stop') THEN
    control_:=review_control_preview(p_run,p_address,p_round,p_actor,p_action,p_payload->>'stage');
    IF (control_->'payload') IS DISTINCT FROM p_payload THEN RETURN jsonb_build_object('state','stale_frontier'); END IF;
    IF p_action='stop' THEN
      IF holder.scope<>'' THEN RETURN jsonb_build_object('state','scope_unavailable'); END IF;
      PERFORM request_run_stop(p_run,p_actor);
    ELSE
      DELETE FROM fact WHERE run_id=p_run AND address IN (SELECT v->>'address' FROM jsonb_array_elements(control_->'frontier') v);
      DELETE FROM accepted_head WHERE run_id=p_run AND address IN (SELECT v->>'address' FROM jsonb_array_elements(control_->'frontier') v);
      DELETE FROM edge_outcome WHERE run_id=p_run AND consumer IN (SELECT v->>'address' FROM jsonb_array_elements(control_->'frontier') v);
      UPDATE unit SET status='blocked',wait_reason='upstream',wait_detail=NULL,held=false,reason=NULL,reason_detail=NULL,
        ready_at=NULL,release_result=NULL,updated_at=now(),expansion=NULL WHERE run_id=p_run AND address IN
          (SELECT v->>'address' FROM jsonb_array_elements(control_->'frontier') v);
      UPDATE unit SET expansion=jsonb_build_object('review_round',p_round+1,'prior_packet',p_display,'cycle',(p_payload->>'cycle')::integer+1)
        WHERE run_id=p_run AND address=p_address;
    END IF;
  ELSE RETURN jsonb_build_object('state','action_unavailable'); END IF;
  IF held_ AND p_action IN ('accept','edit_it_yourself') THEN
    UPDATE unit SET status='ready',wait_reason='paused',wait_detail='held_review',release_result=NULL,
      ready_at=now(),updated_at=now(),expansion=coalesce(expansion,'{}')||jsonb_build_object(
      'review_round',p_round+1,'prior_packet',p_display) WHERE run_id=p_run AND address=p_address;
  ELSE
    held_:=NULL;
  END IF;
  receipt_:=jsonb_build_object('state','effective','actor',p_actor,'passkey',p_key,'act',p_act,'run_id',p_run,
    'address',p_address,'round',p_round,'action',p_action,'packet_hash',p_display,'request_id',p_request,
    'payload',p_payload,'scope',holder.scope)||jsonb_strip_nulls(jsonb_build_object('edited',edited_,'control',control_,'held',held_));
  IF p_action IN ('accept','edit_it_yourself') AND EXISTS (
    SELECT FROM effective_run_configuration c, jsonb_array_elements(c.graph::jsonb->'exports') e
    WHERE c.run_id=p_run AND e->'after' ? p_address
  ) THEN
    UPDATE unit SET expansion=coalesce(expansion,'{}')||jsonb_build_object('signed_review',jsonb_build_object(
      'round',p_round,'act',p_act,'packet_hash',p_display,'revisions',(
        SELECT jsonb_agg(CASE WHEN edited_->>'parent'=v->>'revision_id' THEN edited_->'revision_id'
          ELSE v->'revision_id' END ORDER BY ordinal)
        FROM jsonb_array_elements(entries_) WITH ORDINALITY AS item(v,ordinal))))
    WHERE run_id=p_run AND address=p_address;
  END IF;
  PERFORM mission_control.append_event(p_run,holder.scope,'review.resolved',p_address,holder.attempt,receipt_);
  pos_:=mission_control.take_positions(p_run,1);
  UPDATE mission_control.run_journal SET position=pos_ WHERE run_id=p_run AND tx=txid_current() AND position IS NULL;
  UPDATE mission_control.run_head SET position=pos_,hint=true,hint_set_at=now() WHERE run_id=p_run AND scope=holder.scope;
  receipt_:=receipt_||jsonb_build_object('position',pos_);
  -- The reviewed snapshot at this position: its signed act, the heads and the other settled units.
  INSERT INTO mission_control.review_point(tenant_id,run_id,address,round,act,packet_hash,revisions,heads,settled,held,position)
  SELECT r.tenant_id,p_run,p_address,p_round,p_act,p_display,u.expansion#>'{signed_review,revisions}',
    coalesce((SELECT jsonb_agg(to_jsonb(v) ORDER BY v.address,v.output) FROM (
      SELECT DISTINCT ON(h.address,h.output) h.address,h.output,h.revision_id,o.attempt,o.hash,o.size,j.position,
        coalesce((SELECT d->'facts' FROM jsonb_array_elements(j.body->'decisions') d
          WHERE d->>'address'=h.address AND d->>'status'='accepted' LIMIT 1),'{}') facts
      FROM accepted_head_history h JOIN output_revision o
        ON o.tenant_id=h.tenant_id AND o.run_id=h.run_id AND o.revision_id=h.revision_id
      JOIN run_journal j ON j.tenant_id=h.tenant_id AND j.run_id=h.run_id
        AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
      WHERE h.tenant_id=r.tenant_id AND h.run_id=p_run AND j.position<=pos_
      ORDER BY h.address,h.output,j.position DESC) v),'[]'),
    coalesce((SELECT jsonb_object_agg(s.address,jsonb_strip_nulls(jsonb_build_object('status',s.status,
        'attempt',s.attempt,'reason',s.reason,'release_result',s.release_result)))
      FROM unit s WHERE s.run_id=p_run AND s.address<>p_address
        AND s.status IN ('accepted','rejected','failed','cancelled','skipped','invalidated') AND NOT s.held),'{}'),
    coalesce(held_,false),pos_
  FROM unit u WHERE u.run_id=p_run AND u.address=p_address AND u.expansion#>>'{signed_review,round}'=p_round::text
    AND u.expansion#>>'{signed_review,act}'=p_act::text;
  INSERT INTO mission_control.checkpoint_resolution VALUES(r.tenant_id,p_run,p_address,p_round,p_actor,p_request,p_hash,receipt_);
  RETURN receipt_;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.resolve_checkpoint FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.resolve_latest_of(p_tenant_id uuid, p_kind text, p_item text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
SELECT ref FROM mission_control.catalog_item
WHERE tenant_id = p_tenant_id AND kind = p_kind AND item = p_item
ORDER BY (state = 'active' AND admitted) DESC, version_key COLLATE "C" DESC LIMIT 1;
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.resolve_latest_of FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.review_control_preview(p_run uuid,p_task text,p_round integer,p_actor uuid,p_action text,p_stage text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE holder_ unit%ROWTYPE; display_ jsonb; frontier_ jsonb; binding_ jsonb;
BEGIN
 IF p_action NOT IN ('go_back','stop') THEN RETURN NULL; END IF;
 display_:=review_packet_for(p_run,p_task,p_round,p_actor);
 IF display_ IS NULL THEN RETURN NULL; END IF;
 SELECT * INTO holder_ FROM unit WHERE run_id=p_run AND address=p_task;
 IF holder_.status<>'waiting' OR coalesce((holder_.expansion->>'review_round')::integer,1)<>p_round OR holder_.wait_detail<>'checkpoint_review' THEN RETURN NULL; END IF;
 IF p_action='go_back' AND NOT EXISTS(SELECT FROM jsonb_array_elements(display_#>'{packet,entries}') v WHERE v->>'address'=p_stage) THEN RETURN NULL;END IF;
 -- A local rewind requires an exact mapping of graph definitions to the requested concrete scope.
 WITH RECURSIVE targets(address,stage) AS(
   SELECT u.address,u.stage FROM unit u WHERE u.run_id=p_run AND u.scope=holder_.scope AND (p_action='stop' OR u.address=p_stage)
   UNION
   SELECT u.address,u.stage FROM targets t JOIN unit u ON u.run_id=p_run AND u.scope=holder_.scope
    AND u.parent=(SELECT parent FROM unit x WHERE x.run_id=p_run AND x.address=t.address)
    JOIN effective_run_configuration c ON c.run_id=p_run WHERE EXISTS
     (SELECT FROM jsonb_array_elements(c.graph::jsonb->'stages'->u.stage->'incoming') edge WHERE edge->>'source'=t.stage)
 )
 SELECT jsonb_agg(jsonb_build_object('address',u.address,'attempt',u.attempt,'status',u.status,'kind',u.kind)
    ORDER BY u.address) INTO frontier_ FROM targets t JOIN unit u ON u.run_id=p_run AND u.address=t.address;
 IF frontier_ IS NULL OR (p_action='go_back' AND (NOT frontier_ @> jsonb_build_array(jsonb_build_object('address',p_task))
    OR EXISTS(SELECT FROM jsonb_array_elements(frontier_) v WHERE v->>'status' IN ('running','paused') OR
      (v->>'kind' IN ('effect','call','map','loop','subgraph') AND v->>'status'<>'blocked')))) THEN RETURN NULL; END IF;
 binding_:=jsonb_build_object('scope',holder_.scope,'line',p_run,'cycle',coalesce((holder_.expansion->>'cycle')::integer,1),
     'generation',p_round)||CASE WHEN p_action='go_back' THEN jsonb_build_object('stage',p_stage) ELSE '{}'::jsonb END;
 RETURN jsonb_build_object('frontier',frontier_,'payload',binding_||jsonb_build_object('frontier_hash',
     'sha256:'||encode(sha256(convert_to(jsonb_build_array(display_->>'packet_hash',binding_,frontier_)::text,'UTF8')),'hex')));
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.review_control_preview FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.review_edit_input(p_run uuid,p_task text,p_round integer,p_actor uuid,p_parent uuid,
 p_hash text,p_size integer) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE display_ jsonb; h_ record; win_ record; candidate_ uuid;
BEGIN
 display_:=review_packet_for(p_run,p_task,p_round,p_actor);
 IF display_ IS NULL OR NOT EXISTS(SELECT FROM jsonb_array_elements(display_#>'{packet,entries}') x WHERE x->>'revision_id'=p_parent::text)
    OR NOT EXISTS(SELECT FROM unit u JOIN run r ON r.id=u.run_id WHERE u.run_id=p_run AND u.address=p_task
      AND r.status='active' AND u.status='waiting' AND u.wait_detail='checkpoint_review' AND coalesce((u.expansion->>'review_round')::integer,1)=p_round)
 THEN RETURN NULL; END IF;
 SELECT o.*,a.configuration_hash INTO STRICT h_ FROM output_revision o JOIN unit_attempt a ON
  (a.run_id,a.address,a.attempt)=(o.run_id,o.address,o.attempt) WHERE o.revision_id=p_parent;
 -- A loop's projected export is checked as its winning iteration's producer wrote it: that attempt's seal,
 -- contract and stated claims, through the sealed loop_selection binding the export freeze follows.
 SELECT w.output,w.contract_hash,w.stated,wa.configuration_hash INTO win_ FROM unit_attempt a
   JOIN output_revision w ON w.run_id=a.run_id AND w.hash=h_.hash
     AND w.revision_id=(a.plan#>>ARRAY['loop_selection',h_.output,'revision_id'])::uuid
   JOIN unit_attempt wa ON (wa.run_id,wa.address,wa.attempt)=(w.run_id,w.address,w.attempt)
   WHERE (a.run_id,a.address,a.attempt)=(h_.run_id,h_.address,h_.attempt);
 IF display_#>>'{packet,rejudge_edit}'='true' THEN RETURN jsonb_build_object('state','rejudge_required'); END IF;
 IF p_hash IS NULL THEN RETURN jsonb_build_object('state','editable',
     'contract_hash',coalesce(win_.contract_hash,h_.contract_hash),'media_type',h_.media_type,
     'output',coalesce(win_.output,h_.output),'configuration_hash',coalesce(win_.configuration_hash,h_.configuration_hash),
     'stated',coalesce(win_.stated,h_.stated)-'assessment'); END IF;
 IF NOT EXISTS(SELECT FROM blob WHERE tenant_id=current_tenant() AND hash=p_hash AND size=p_size AND state='present') THEN RETURN NULL; END IF;
 INSERT INTO review_edit_candidate(tenant_id,run_id,address,round,actor,parent,hash,size,contract_hash)
   VALUES(current_tenant(),p_run,p_task,p_round,p_actor,p_parent,p_hash,p_size,h_.contract_hash)
   ON CONFLICT DO NOTHING RETURNING id INTO candidate_;
 IF candidate_ IS NULL THEN SELECT id INTO candidate_ FROM review_edit_candidate WHERE run_id=p_run AND address=p_task
    AND round=p_round AND actor=p_actor AND parent=p_parent AND hash=p_hash; END IF;
 PERFORM use_blob(current_tenant(),p_hash,'review_edit_candidate',candidate_::text);
 RETURN jsonb_build_object('state','prepared','edited_ref',candidate_,'digest',p_hash,'parent',p_parent,'expected_head',p_parent);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.review_edit_input FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.review_packet_for(p_run uuid,p_address text,p_round integer,p_actor uuid)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 RETURN (SELECT d->'witness' FROM mission_control.run_journal j
 CROSS JOIN LATERAL jsonb_array_elements(j.body->'decisions') d
 CROSS JOIN LATERAL (SELECT d#>'{witness,packet}' packet) display
 JOIN mission_control.run r ON r.id=p_run AND r.tenant_id=mission_control.current_tenant()
 JOIN mission_control.workflow w ON w.id=r.workflow_id AND w.tenant_id=r.tenant_id
 JOIN mission_control.principal owner_ ON owner_.id=w.owner_id
 JOIN mission_control.principal p ON p.id=p_actor AND p.tenant_id=r.tenant_id AND p.kind='person'
 WHERE j.run_id=r.id AND j.tenant_id=r.tenant_id AND j.kind='decision' AND j.scheduler IN ('scheduler@3','scheduler@4')
 AND d->>'address'=p_address AND d->>'wait_detail'='checkpoint_review' AND packet->'round'=to_jsonb(p_round)
 AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
 AND (packet->'second_person'<>'true'::jsonb OR p.id<>r.sponsor_id)
 AND ((packet->'reviewers'='[]'::jsonb AND p.id=w.owner_id) OR
      (p.issuer=owner_.issuer AND EXISTS(SELECT 1 FROM jsonb_array_elements_text(packet->'reviewers') n
         WHERE lower(n)=lower(p.issuer_subject))
         AND mission_control.workflow_person_right(w.id,p.id,'review')))
 ORDER BY j.position DESC LIMIT 1);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.review_packet_for FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.revoke_approval(p_approval_id uuid, p_reason text, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_run_id uuid;
  v_a mission_control.approval%ROWTYPE;
  v_last jsonb;
  v_result jsonb;
BEGIN
  -- The order of locks: the approval's run row first, then the approval's row.
  SELECT run_id INTO v_run_id FROM mission_control.approval WHERE id = p_approval_id;
  IF v_run_id IS NOT NULL THEN
    PERFORM 1 FROM mission_control.run WHERE id = v_run_id FOR UPDATE;
  END IF;
  SELECT * INTO v_a FROM mission_control.approval WHERE id = p_approval_id FOR UPDATE;
  -- Guard 1.
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_NOT_PENDING',
      DETAIL = json_build_object('reason', 'unknown', 'approval_id', p_approval_id)::text;
  END IF;
  -- Guard 2: as guard 3 of record_approval.
  IF jsonb_typeof(p_actor_chain) = 'array' THEN
    v_last := p_actor_chain -> -1;
  END IF;
  IF v_last IS NULL OR v_last ->> 'kind' IS DISTINCT FROM 'person' OR p_subject_id IS NULL
     OR v_last ->> 'principal' IS DISTINCT FROM p_subject_id::text
     OR NOT EXISTS (
       SELECT 1 FROM mission_control.principal
       WHERE id = p_subject_id AND kind = 'person' AND revoked_at IS NULL
         AND (expires_at IS NULL OR expires_at > now())) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'actor_not_person',
      DETAIL = json_build_object('subject_id', p_subject_id)::text;
  END IF;
  -- Guard 3.
  -- reading: lapse_reason names `unanswered` for `pending` and `unused` otherwise
  IF mission_control.approval_effective_state(v_a.kind, v_a.state, v_a.lapses_at, now()) = 'lapsed' THEN
    IF v_a.state = 'pending' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unanswered', 'approval_id', v_a.id, 'opened_at', v_a.opened_at)::text;
    ELSE
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unused', 'approval_id', v_a.id, 'answered_at', v_a.answered_at)::text;
    END IF;
  END IF;
  -- Guard 4.
  -- reading: APPROVAL_USED has no reason; its detail carries its three keys alone
  IF v_a.state = 'used' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_USED',
      DETAIL = json_build_object('approval_id', v_a.id, 'run_id', v_a.run_id, 'used_at', v_a.used_at)::text;
  END IF;

  IF v_a.state <> 'revoked' THEN
    UPDATE mission_control.approval SET state = 'revoked', revoked_at = now(), revoked_by = p_subject_id
    WHERE id = p_approval_id;
    PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id,
      p_actor_chain, p_authority, NULL, NULL, NULL, 'revoked',
      jsonb_build_object('approval_id', p_approval_id, 'reason', p_reason), NULL);
  END IF;
  SELECT to_jsonb(v) INTO v_result FROM (
    SELECT a.id AS approval_id, a.kind,
           mission_control.approval_effective_state(a.kind, a.state, a.lapses_at, now()) AS state,
           a.state AS stored_state, a.run_id, a.workflow_id, a.configuration_hash, a.plan_hash,
           a.renderer_version, a.short_code, a.opened_at, a.lapses_at, a.answered_by, a.answered_at,
           a.answer, a.used_at, a.revoked_by, a.revoked_at
    FROM mission_control.approval a WHERE a.id = p_approval_id) v;
  -- reading: a standing approval names no run; its event is 17's, so the event and its position are written for a one-start row only
  IF v_a.state <> 'revoked' AND v_a.run_id IS NOT NULL THEN
    -- calls: 07-record
    PERFORM mission_control.append_event(v_a.run_id, '', 'approval.revoked', '', 0,
      jsonb_build_object('approval', p_approval_id));
    -- The last statement (calls: 05-engine).
    UPDATE mission_control.run_journal SET position = mission_control.take_positions(v_a.run_id, 1)
    WHERE run_id = v_a.run_id AND tx = txid_current() AND position IS NULL;
  END IF;
  RETURN v_result;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.revoke_approval FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.revoke_principal(p_principal_id uuid, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_last jsonb;
  v_revoked_at timestamptz;
  v_found boolean;
BEGIN
  -- Guard 1: the last actor is a person, the subject is it, and it is a live person row of the tenant.
  IF jsonb_typeof(p_actor_chain) = 'array' THEN
    v_last := p_actor_chain -> -1;
  END IF;
  IF v_last IS NULL OR v_last ->> 'kind' IS DISTINCT FROM 'person' OR p_subject_id IS NULL
     OR v_last ->> 'principal' IS DISTINCT FROM p_subject_id::text
     OR NOT EXISTS (
       SELECT 1 FROM mission_control.principal
       WHERE id = p_subject_id AND kind = 'person' AND revoked_at IS NULL
         AND (expires_at IS NULL OR expires_at > now())) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'actor_not_person',
      DETAIL = json_build_object('subject_id', p_subject_id)::text;
  END IF;
  -- Write 1: the row in the tenant; none: nothing, {"found": false}.
  SELECT true, revoked_at INTO v_found, v_revoked_at FROM mission_control.principal
  WHERE id = p_principal_id FOR UPDATE;
  IF v_found IS NULL THEN
    RETURN jsonb_build_object('found', false);
  END IF;
  -- Write 2: not yet revoked; write 3: already revoked, nothing.
  IF v_revoked_at IS NULL THEN
    UPDATE mission_control.principal SET revoked_at = now(), revoked_by = p_subject_id
    WHERE id = p_principal_id;
    v_revoked_at := now();
    PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id,
      p_actor_chain, p_authority, NULL, NULL, NULL, 'principal_revoked',
      jsonb_build_object('principal_id', p_principal_id), NULL);
  END IF;
  RETURN jsonb_build_object('found', true, 'principal_id', p_principal_id, 'revoked_at', v_revoked_at);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.revoke_principal FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.rotate_child_window(p_run_id uuid,p_parent text,p_attempt integer,p_session integer,p_name text,p_exchange integer,p_generation integer,p_summary text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE c mission_control.subagent_session%ROWTYPE; w mission_control.subagent_window%ROWTYPE; address_ text;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  SELECT * INTO c FROM mission_control.subagent_session s WHERE s.tenant_id=current_tenant() AND
    (s.run_id,s.parent,s.attempt,s.session,s.name)=(p_run_id,p_parent,p_attempt,p_session,p_name) FOR UPDATE;
  IF NOT FOUND OR c.state<>'running' OR c.exchange<>p_exchange OR c.path<>'tool' THEN RETURN '{"state":"stale"}'; END IF;
  address_:=p_parent||'/attempt:'||p_attempt||'/session:'||p_session||'/sub:'||p_name;
  SELECT * INTO w FROM mission_control.subagent_window s WHERE
    (s.run_id,s.parent,s.attempt,s.session,s.name,s.generation)=(p_run_id,p_parent,p_attempt,p_session,p_name,p_generation+1);
  IF NOT FOUND THEN
    IF NOT mission_control.steering_live(p_run_id,address_,p_attempt,p_generation)
      OR NOT mission_control.blob_present(c.tenant_id,p_summary) OR NOT EXISTS(SELECT 1 FROM mission_control.addressed_command d
        WHERE d.run_id=p_run_id AND d.address=address_ AND d.attempt=p_attempt AND d.generation=p_generation
        AND d.kind='relay' AND d.disposition='applied') THEN RETURN '{"state":"stale"}'; END IF;
    INSERT INTO mission_control.subagent_window VALUES(c.tenant_id,p_run_id,p_parent,p_attempt,p_session,p_name,p_generation+1,gen_random_uuid(),p_summary,p_exchange)
      RETURNING * INTO w;
    PERFORM mission_control.command_event(p_run_id,p_parent,p_attempt,'subagent.relayed',jsonb_build_object('name',p_name,
      'generation',w.generation,'source_exchange',w.source_exchange,'thread_id',w.thread_id,'summary_hash',w.summary_hash));
  ELSIF w.source_exchange<>p_exchange OR w.summary_hash<>p_summary THEN RETURN '{"state":"conflict"}'; END IF;
  RETURN jsonb_build_object('state','rotated','generation',w.generation,'thread_id',w.thread_id,'summary_hash',w.summary_hash);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.rotate_child_window FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.run_memory_enabled(p_run_id uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT coalesce(p.enabled,true) FROM mission_control.run r LEFT JOIN mission_control.run_memory_policy p ON p.run_id=r.id
 WHERE r.id=p_run_id AND r.tenant_id=mission_control.current_tenant()
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.run_memory_enabled FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.sandbox_transfer(p_mode text,p_actor uuid,p_operation text,p_steer_operation text,p_act uuid,p_fields jsonb,p_observed jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE t jsonb:=p_fields->'target'; r uuid:=(t->>'run_id')::uuid; addr text:=t->>'address';
 att integer:=(t->>'attempt')::integer; gen integer:=(t->>'generation')::integer;
 wk uuid:=(p_fields->>'sandbox')::uuid; epoch integer:=(p_fields->>'expected_epoch')::integer;
 h sandbox_handoff%ROWTYPE; f run_control_fence%ROWTYPE; live boolean; result jsonb; pos bigint; args jsonb;
BEGIN
 IF NOT steering_authorized(r,p_actor,p_steer_operation) THEN RETURN '{"state":"unavailable"}'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||r,0));
 SELECT * INTO h FROM sandbox_handoff WHERE tenant_id=current_tenant() AND sandbox=wk AND run_id=r AND address=addr
   AND attempt=att AND generation=gen ORDER BY begin_position DESC LIMIT 1 FOR UPDATE;
 IF p_mode IN ('inspect','notebook') THEN
   IF p_mode='inspect' AND h.id IS NULL THEN RETURN '{"state":"agent_in_control"}'; END IF;
   IF h.actor IS DISTINCT FROM p_actor OR (p_mode='notebook' AND (h.phase<>'held_by_person'
     OR h.id::text<>p_fields->>'handoff' OR h.initial_epoch+1<>epoch OR EXISTS
        (SELECT 1 FROM run WHERE id=r AND status NOT IN ('active','paused')) OR EXISTS
        (SELECT 1 FROM run_journal WHERE run_id=r AND event_type='run.stop_requested'))) THEN RETURN '{"state":"MCF06"}'; END IF;
 ELSE
   IF NOT EXISTS(SELECT 1 FROM person_page_act a WHERE a.tenant_id=current_tenant() AND a.id=p_act AND a.person=p_actor
      AND a.passkey IS NOT NULL AND a.fields=p_fields
      AND a.operation=p_operation)
   THEN RETURN '{"state":"unavailable"}'; END IF;
   SELECT EXISTS(SELECT 1 FROM unit_attempt a JOIN run ON run.id=a.run_id WHERE a.run_id=r AND a.address=addr
     AND a.attempt=att AND a.settled_at IS NULL AND (a.sessions->-1->>'session')::integer=gen AND run.status IN ('active','paused')
     AND NOT EXISTS(SELECT 1 FROM run_journal WHERE run_id=r AND event_type='run.stop_requested')) INTO live;
   IF p_mode='begin' AND (h.id IS NULL OR h.phase='agent_in_control' AND h.id<>p_act) THEN
     SELECT * INTO f FROM run_control_fence WHERE run_id=r AND pause_ref=p_fields->>'pause_ref' AND cleared IS NULL
       AND (prefix='' OR prefix=addr OR left(addr,length(prefix)+1)=prefix||'/');
     IF NOT live OR f.pause_ref IS NULL OR epoch<>(p_observed->>'epoch')::integer OR NOT EXISTS (
       SELECT 1 FROM unit_attempt WHERE run_id=r AND address=addr AND attempt=att
       AND conditions->-1->>'condition'='paused' AND (conditions->-1->>'session')::integer=gen)
     THEN RETURN '{"state":"MCF06"}'; END IF;
     pos:=command_event(r,addr,att,'takeover.revoking_agent',jsonb_build_object('handoff',p_act,'epoch',epoch,'pause',f.applied));
     INSERT INTO sandbox_handoff(tenant_id,id,run_id,address,attempt,generation,sandbox,actor,pause_ref,pause_prefix,
        initial_epoch,phase,begin_position,before_hash) VALUES(current_tenant(),p_act,r,addr,att,gen,wk,p_actor,
        f.pause_ref,f.prefix,epoch,'revoking_agent',pos,p_observed->>'workspace_hash') RETURNING * INTO h;
   ELSIF p_mode IN ('begin','held') THEN
     IF h.id IS DISTINCT FROM p_act OR h.actor<>p_actor THEN RETURN '{"state":"MCF06"}'; END IF;
     IF p_mode='held' AND h.phase='revoking_agent' AND live THEN
        PERFORM command_event(r,addr,att,'takeover.held',jsonb_build_object('handoff',h.id,'epoch',epoch+1));
        UPDATE sandbox_handoff SET phase='held_by_person' WHERE id=h.id RETURNING * INTO h;
     END IF;
   ELSE
     IF h.id IS NULL OR h.id::text<>p_fields->>'handoff' OR h.actor<>p_actor OR h.initial_epoch+1<>epoch
        OR h.return_act IS NOT NULL AND h.return_act<>p_act THEN RETURN '{"state":"MCF06"}'; END IF;
     IF p_mode='return' AND h.phase='held_by_person' AND live THEN
        UPDATE sandbox_handoff SET phase='revoking_person',return_act=p_act,file_name=p_fields->>'filename',
          file_hash=p_fields->>'digest' WHERE id=h.id RETURNING * INTO h;
     ELSIF p_mode='attach' AND h.phase='revoking_person' AND live THEN
       IF NOT EXISTS(SELECT 1 FROM blob WHERE tenant_id=current_tenant() AND hash=h.file_hash AND state='present') THEN RETURN '{"state":"unavailable"}'; END IF;
       args:=jsonb_build_object('attachments',jsonb_build_array(jsonb_build_object('ref',h.file_name,'hash',h.file_hash,'purpose','source')));
       pos:=command_event(r,addr,att,'command.accepted',jsonb_build_object('kind','add_context','actor',p_actor,'handoff',h.id,'digest',p_observed->>'command_hash'));
       INSERT INTO addressed_command(tenant_id,run_id,address,attempt,generation,actor,request_id,kind,payload,digest,received,disposition,operation)
        VALUES(current_tenant(),r,addr,att,gen,p_actor,h.addition_id::text,'add_context',args,p_observed->>'command_hash',pos,'accepted',p_steer_operation);
       UPDATE sandbox_handoff SET phase='attaching_return',after_hash=p_observed->>'workspace_hash',addition_position=pos WHERE id=h.id RETURNING * INTO h;
     ELSIF p_mode='resume' AND h.phase='attaching_return' THEN
       IF NOT live THEN RETURN '{"state":"MCF06"}'; END IF;
       result:=apply_control_command(r,h.pause_prefix,0,1,p_actor,p_steer_operation,'resume:'||h.id,'resume',
          jsonb_build_object('pause_ref',h.pause_ref),p_observed->>'resume_hash');
       IF result->>'state'<>'applied' THEN RETURN '{"state":"MCF06"}'; END IF;
       UPDATE sandbox_handoff SET resume_position=(result->>'applied')::bigint WHERE id=h.id RETURNING * INTO h;
       IF EXISTS (SELECT 1 FROM run_control_fence WHERE run_id=r AND cleared IS NULL AND (prefix='' OR prefix=addr OR left(addr,length(prefix)+1)=prefix||'/')) THEN
          RETURN jsonb_build_object('state','other_pause','addition_id',h.addition_id,'resume_position',h.resume_position);
       END IF;
     ELSIF p_mode IN ('admitted','finish') AND h.phase='attaching_return' AND h.resume_position IS NOT NULL THEN
       IF NOT live OR EXISTS(SELECT 1 FROM run_control_fence remaining WHERE remaining.run_id=r AND remaining.cleared IS NULL
         AND (remaining.prefix='' OR remaining.prefix=addr OR starts_with(addr,remaining.prefix||'/'))) THEN
         RETURN '{"state":"MCF06"}'; END IF;
       SELECT jsonb_build_object('released',a.conditions->-1,'unit_status',u.status,'tick',d.tick_id,'loaded_position',d.loaded_position)
         INTO result FROM unit_attempt a JOIN unit u USING(run_id,address)
         JOIN LATERAL (SELECT tick_id,loaded_position FROM tick_record j WHERE j.run_id=r AND j.scope=u.scope
           AND j.loaded_position>=h.resume_position ORDER BY j.started_at DESC LIMIT 1) d ON true
         WHERE a.run_id=r AND a.address=addr AND a.attempt=att AND u.attempt=att
           AND a.conditions->-1->>'condition'='resumed' AND (a.conditions->-1->>'session')::integer=gen;
       IF result IS NULL THEN RETURN '{"state":"pending_admission"}'; END IF;
       IF p_mode='admitted' THEN RETURN jsonb_build_object('state','admitted','admission',result); END IF;
       pos:=command_event(r,addr,att,'takeover.returned',jsonb_build_object('handoff',h.id,'resume',h.resume_position,'addition',h.addition_id,'admission',result));
       UPDATE sandbox_handoff SET phase='agent_in_control',end_position=pos WHERE id=h.id RETURNING * INTO h;
     END IF;
   END IF;
 END IF;
 RETURN jsonb_build_object('state',h.phase,'handoff',h.id,'sandbox',wk,'actor',h.actor,'pause_ref',h.pause_ref,'initial_epoch',h.initial_epoch,
    'before_hash',h.before_hash,'after_hash',h.after_hash,'begin_position',h.begin_position,'end_position',h.end_position,
    'addition_id',h.addition_id,'addition_position',h.addition_position,'resume_position',h.resume_position);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.sandbox_transfer FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.seal_configuration(p_run_id uuid, p_approval_id uuid, p_short_code text, p_workflow_id uuid, p_owner uuid, p_version text, p_hash text, p_stable_hash text, p_per_run_hash text, p_document_hash text, p_plan_hash text, p_renderer_version integer, p_manifest_hash text, p_lock_hash text, p_check_result_id uuid, p_graph_hash text, p_compile_product_hash text, p_forecast_hash text, p_scheduler text, p_scope_width integer, p_silence_bound_s integer, p_reconcile_interval_s integer, p_admission_batch integer, p_fairness text, p_blobs text[], p_parent_run_id uuid, p_root_run_id uuid, p_graph text, p_stage_configurations jsonb, p_inputs jsonb, p_lapses_at timestamptz, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text, p_audit_inputs jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  c_hash constant text := '^sha256:[0-9a-f]{64}$';
  v_blob text;
  v_result jsonb;
  v_constraint text;
  v_moved jsonb;
BEGIN
  -- Guard 1.
  IF coalesce(p_hash, '') !~ c_hash OR coalesce(p_stable_hash, '') !~ c_hash
     OR coalesce(p_per_run_hash, '') !~ c_hash OR coalesce(p_document_hash, '') !~ c_hash
     OR coalesce(p_plan_hash, '') !~ c_hash OR coalesce(p_manifest_hash, '') !~ c_hash
     OR coalesce(p_lock_hash, '') !~ c_hash OR coalesce(p_graph_hash, '') !~ c_hash
     OR coalesce(p_compile_product_hash, '') !~ c_hash
     OR (p_forecast_hash IS NOT NULL AND p_forecast_hash !~ c_hash)
     OR coalesce(p_version, '') !~ '^[0-9]+\.[0-9]+$'
     OR coalesce(p_renderer_version, 0) < 1 OR coalesce(p_scope_width, 0) < 1
     OR coalesce(p_silence_bound_s, 0) < 1 OR coalesce(p_reconcile_interval_s, 0) < 1
     OR coalesce(p_admission_batch, 0) < 1
     OR p_fairness IS DISTINCT FROM 'by_address'
     OR coalesce(p_scheduler, '') = '' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'seal_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'guard', 1)::text;
  END IF;
  -- Guard 2.
  IF coalesce(p_short_code, '') !~ '^[0-9A-HJKMNP-TV-Z]{6,12}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'seal_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'guard', 2)::text;
  END IF;
  -- Guard 3.
  IF p_blobs IS NULL OR NOT (p_blobs @> ARRAY[p_document_hash, p_plan_hash, p_compile_product_hash]) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'seal_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'guard', 3)::text;
  END IF;
  -- Guard 4: bytes, then rows.
  FOREACH v_blob IN ARRAY p_blobs LOOP
    IF NOT coalesce(mission_control.blob_present(mission_control.current_tenant(), v_blob), false) THEN
      RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'blob_missing',
        DETAIL = json_build_object('hash', v_blob)::text;
    END IF;
  END LOOP;
  -- Guard 5.
  IF jsonb_typeof(p_actor_chain) IS DISTINCT FROM 'array' OR jsonb_array_length(p_actor_chain) < 1
     OR jsonb_typeof(p_authority) IS DISTINCT FROM 'object' OR p_subject_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'seal_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'guard', 5)::text;
  END IF;
  -- Guard 6.
  IF p_graph IS NULL
     OR 'sha256:' || encode(sha256(convert_to(p_graph, 'UTF8')), 'hex') <> p_graph_hash
     OR jsonb_typeof(p_stage_configurations) IS DISTINCT FROM 'object'
     OR jsonb_path_exists(p_stage_configurations,
          '$.* ? (@.type() != "string" || !(@ like_regex "^sha256:[0-9a-f]{64}$"))')
     OR jsonb_typeof(p_inputs) IS DISTINCT FROM 'array'
     OR jsonb_path_exists(p_inputs,
          '$[*] ? (@.type() != "object" || !exists(@.name) || !exists(@.hash) || !exists(@.size) || !exists(@.media_type))') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'seal_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'guard', 6)::text;
  END IF;
  -- Guard 7: one wide bound against a defect.
  IF p_lapses_at IS NULL OR p_lapses_at <= now() OR p_lapses_at > now() + interval '366 days' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'lapses_at_too_late',
      DETAIL = json_build_object('lapses_at', p_lapses_at)::text;
  END IF;


  -- Write 0.
  PERFORM pg_advisory_xact_lock(hashtextextended(p_workflow_id::text, 4));
  -- Write 1: the first seal stands.
  SELECT jsonb_build_object('run_id', c.run_id, 'approval_id', a.id, 'short_code', a.short_code,
           'configuration_hash', c.hash, 'plan_hash', c.plan_hash, 'created', false)
  INTO v_result
  FROM mission_control.effective_run_configuration c
  LEFT JOIN mission_control.approval a ON a.run_id = c.run_id AND a.kind = 'one_start'
  WHERE c.run_id = p_run_id;
  IF v_result IS NOT NULL THEN
    RETURN v_result;
  END IF;
  -- Guard 8 follows the repeat test so a repeated submit keeps its first seal.
  SELECT mission_control.lock_moved(mission_control.current_tenant(),
      CASE WHEN p_authority->>'grant' = 'scoped' THEN (p_actor_chain->-1->>'principal')::uuid ELSE p_owner END,
      l.entries)
    INTO STRICT v_moved FROM mission_control.lock l
    WHERE l.tenant_id = mission_control.current_tenant() AND l.hash = p_lock_hash;
  IF v_moved <> '[]'::jsonb THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'CATALOG_MOVED',
      DETAIL = json_build_object('reason', NULL, 'moved', v_moved)::text;
  END IF;
  -- Write 2.
  IF EXISTS (SELECT 1 FROM mission_control.approval WHERE short_code = p_short_code AND state = 'pending') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'short_code_taken',
      DETAIL = json_build_object('short_code', p_short_code)::text;
  END IF;
  -- Write 3.
  PERFORM mission_control.open_workflow(p_workflow_id, p_owner);
  -- Write 4.
  INSERT INTO mission_control.effective_run_configuration (run_id, tenant_id, workflow_id, version, hash,
    stable_hash, per_run_hash, document_hash, plan_hash, renderer_version, manifest_hash, lock_hash,
    check_result_id, graph_hash, compile_product_hash, forecast_hash, scheduler, scope_width, silence_bound_s,
    reconcile_interval_s, admission_batch, fairness, graph, stage_configurations, inputs, blobs, sealed_at,
    sealed_by)
  VALUES (p_run_id, mission_control.current_tenant(), p_workflow_id, p_version, p_hash, p_stable_hash,
    p_per_run_hash, p_document_hash, p_plan_hash, p_renderer_version, p_manifest_hash, p_lock_hash,
    p_check_result_id, p_graph_hash, p_compile_product_hash, p_forecast_hash, p_scheduler, p_scope_width,
    p_silence_bound_s, p_reconcile_interval_s, p_admission_batch, p_fairness, p_graph, p_stage_configurations,
    p_inputs, p_blobs, now(), p_subject_id);
  INSERT INTO mission_control.run_memory_policy VALUES(mission_control.current_tenant(), p_run_id,
    coalesce((p_audit_inputs->>'memory_enabled')::boolean,true) AND NOT EXISTS(
      SELECT 1 FROM mission_control.run_memory_policy p WHERE p.run_id=p_parent_run_id AND NOT p.enabled));
  -- Write 5 (calls: 05-engine).
  PERFORM mission_control.create_pending_run(p_run_id, p_workflow_id, p_hash, p_parent_run_id, p_root_run_id);
  -- Write 6.
  -- reading: write 2's check is serialised only per workflow (write 0), so a seal of another workflow can take
  -- the short code between write 2 and here; the unique key's violation is then raised as write 2's
  -- MC499 short_code_taken, so that the handler draws again and no 23505 rises
  BEGIN
    INSERT INTO mission_control.approval (id, tenant_id, kind, state, workflow_id, run_id, configuration_hash,
      plan_hash, renderer_version, short_code, opened_at, opened_by, lapses_at, required, approvals, request_id)
    VALUES (p_approval_id, mission_control.current_tenant(), 'one_start', 'pending', p_workflow_id, p_run_id,
      p_hash, p_plan_hash, p_renderer_version, p_short_code, now(), p_subject_id, p_lapses_at,
      '{"1": 1}'::jsonb, '[]'::jsonb, p_request_id);
  EXCEPTION WHEN unique_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint = 'approval_pending_short_code' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'short_code_taken',
        DETAIL = json_build_object('short_code', p_short_code)::text;
    END IF;
    RAISE;
  END;
  -- Write 7 (calls: 07-record).
  FOREACH v_blob IN ARRAY p_blobs LOOP
    PERFORM mission_control.use_blob(mission_control.current_tenant(), v_blob, 'effective_run_configuration', p_run_id::text);
  END LOOP;
  -- Write 8.
  PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
    p_authority, NULL, NULL, NULL, 'sealed', p_audit_inputs, NULL);
  -- Write 9 (calls: 07-record).
  PERFORM mission_control.append_event(p_run_id, '', 'launch.waiting', '', 0,
    jsonb_build_object('approval', p_approval_id));
  v_result := jsonb_build_object('run_id', p_run_id, 'approval_id', p_approval_id, 'short_code', p_short_code,
    'configuration_hash', p_hash, 'plan_hash', p_plan_hash, 'created', true);
  -- Write 10, the last statement (calls: 05-engine).
  UPDATE mission_control.run_journal SET position = mission_control.take_positions(p_run_id, 1)
  WHERE run_id = p_run_id AND tx = txid_current() AND position IS NULL;
  RETURN v_result;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.seal_configuration FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.set_catalog_item_state(p_tenant_id uuid, p_ref text, p_state text, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.catalog_item%ROWTYPE;
  v_changed boolean;
  v_generation text;
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF p_ref IS NULL OR p_ref !~ '^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]{0,127}@(0|[1-9][0-9]*|[0-9]+[a-z][0-9a-z]*)(\.(0|[1-9][0-9]*|[0-9a-z]*[a-z][0-9a-z]*))*$' OR char_length(split_part(p_ref, '@', 2)) > 64 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'ref', 'ref', p_ref)::text;
  END IF;
  IF p_state IS NULL OR p_state NOT IN ('retired', 'revoked') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'state', 'ref', p_ref)::text;
  END IF;
  IF num_nonnulls(p_operation, p_audit_id, p_subject_id, p_actor_chain, p_authority, p_request_id) <> 6 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'act', DETAIL = '{"reason":"act"}';
  END IF;
  SELECT * INTO v_row FROM mission_control.catalog_item WHERE tenant_id = p_tenant_id AND ref = p_ref FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC803', MESSAGE = 'ITEM_NOT_FOUND', DETAIL = json_build_object('ref', p_ref)::text;
  END IF;
  IF v_row.state = 'revoked' AND p_state = 'retired' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC804', MESSAGE = 'ITEM_STATE_REFUSED',
      DETAIL = json_build_object('ref', p_ref, 'from', v_row.state, 'to', p_state)::text;
  END IF;
  v_changed := v_row.state <> p_state;
  IF v_changed THEN
    UPDATE mission_control.catalog_item SET state = p_state, state_changed_at = now(), state_changed_by = p_subject_id
      WHERE tenant_id = p_tenant_id AND ref = p_ref;
    PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
        p_authority, NULL, NULL, NULL, 'item_' || p_state, jsonb_build_object('ref', p_ref), NULL);
    v_generation := mission_control.bump_catalog_generation(p_tenant_id)::text;
  ELSE
    v_generation := coalesce((SELECT generation FROM mission_control.catalog_head WHERE tenant_id = p_tenant_id), 0)::text;
  END IF;
  RETURN jsonb_build_object('ref', p_ref, 'state', p_state, 'generation', v_generation, 'changed', v_changed);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.set_catalog_item_state FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.set_host_ceiling(p_tenant_id uuid, p_hosts text[], p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF p_hosts IS NULL
     OR EXISTS (SELECT 1 FROM unnest(p_hosts) AS h(host)
                WHERE h.host IS NULL
                   OR NOT ((h.host = '*' AND cardinality(p_hosts) = 1)
                           OR (char_length(h.host) <= 253 AND h.host ~ '^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$'))) THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA03', MESSAGE = 'HOST_CEILING_INVALID',
      DETAIL = json_build_object('reason', 'pattern')::text;
  END IF;
  IF cardinality(p_hosts) > 256 THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA03', MESSAGE = 'HOST_CEILING_INVALID',
      DETAIL = json_build_object('reason', 'too_many')::text;
  END IF;
  IF p_operation IS NULL OR p_audit_id IS NULL OR p_subject_id IS NULL OR p_actor_chain IS NULL OR p_authority IS NULL
     OR p_request_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'act', DETAIL = '{}';
  END IF;
  INSERT INTO mission_control.host_ceiling (tenant_id, hosts, changed_at, changed_by)
  VALUES (p_tenant_id, p_hosts, now(), p_subject_id)
  ON CONFLICT (tenant_id) DO UPDATE SET hosts = EXCLUDED.hosts, changed_at = now(), changed_by = EXCLUDED.changed_by;
  PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id,
    p_actor_chain, p_authority, NULL, NULL, NULL, 'host_ceiling_set', jsonb_build_object('hosts', to_jsonb(p_hosts)),
    NULL);
  RETURN jsonb_build_object('hosts', to_jsonb(p_hosts));
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.set_host_ceiling FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.set_launch_delegation(p_person uuid,p_act uuid,p_key uuid,p_operation text,p_fields jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  tenant_ uuid := current_tenant();
  agent_ uuid := (p_fields->>'agent')::uuid;
  rule_ text := 'delegate-' || left(encode(sha256(convert_to(p_person::text || ':' || agent_::text,'UTF8')),'hex'),48);
  prior_ launch_policy_rule%ROWTYPE;
  started_ timestamptz;
  expires_ timestamptz;
  enabling_ boolean := p_fields->>'action'='allow_new_uncapped_paid_runs_for_24_hours';
  version_ integer;
  result_ jsonb;
BEGIN
  IF p_operation IS DISTINCT FROM 'access_launch_delegation' OR agent_ IS NULL OR
     (p_fields->>'action') NOT IN ('allow_new_uncapped_paid_runs_for_24_hours','revoke') OR
     enabling_ IS NULL OR jsonb_typeof(p_fields->'expected_version') IS DISTINCT FROM 'number' OR
     NOT EXISTS (SELECT FROM person_page_act a
       JOIN person_passkey k ON k.id=a.passkey AND k.person=a.person AND k.tenant_id=a.tenant_id
       JOIN principal p ON p.id=a.person AND p.tenant_id=a.tenant_id
       WHERE a.tenant_id=tenant_ AND a.id=p_act AND a.person=p_person AND a.passkey=p_key
         AND a.operation=p_operation AND a.fields=p_fields AND a.expires_at>clock_timestamp()
         AND p.kind='person' AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>clock_timestamp())
         AND p_operation=ANY(p.operations) AND (NOT enabling_ OR
           (a.creator=agent_ AND p.operations @> ARRAY['launch_approve','launch_submit','launch_start'])))
    THEN RETURN NULL; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended(rule_,0));
  SELECT conditions->'receipt' INTO result_ FROM launch_policy_rule
   WHERE tenant_id=tenant_ AND rule_id=rule_ AND written_by=p_person AND conditions->>'act'=p_act::text;
  IF FOUND THEN RETURN result_; END IF;
  SELECT * INTO prior_ FROM launch_policy_rule WHERE tenant_id=tenant_ AND rule_id=rule_
    ORDER BY version DESC LIMIT 1 FOR UPDATE;
  version_:=coalesce(prior_.version,0)+1;
  IF (p_fields->>'expected_version')::integer IS DISTINCT FROM version_-1 OR
     (NOT enabling_ AND (prior_.effect IS DISTINCT FROM 'permit' OR prior_.retired))
    THEN RETURN '{"state":"conflict"}'::jsonb; END IF;
  IF NOT EXISTS (SELECT FROM principal WHERE tenant_id=tenant_ AND id=agent_ AND kind='agent'
    AND issuer_subject='agent:'||(p_fields->>'agent_name') AND (NOT enabling_ OR
      (revoked_at IS NULL AND (expires_at IS NULL OR expires_at>clock_timestamp())
       AND operations @> ARRAY['launch_submit','launch_start','access_request']))) THEN RETURN NULL; END IF;
  started_:=clock_timestamp();
  expires_:=CASE WHEN enabling_ THEN started_+interval '24 hours' ELSE started_ END;
  result_:=jsonb_build_object('state',CASE WHEN enabling_ THEN 'enabled' ELSE 'revoked' END,
    'rule_id',rule_,'version',version_,'agent',agent_,'sponsor',p_person,'signed_at',started_,'expires_at',expires_);
  UPDATE launch_policy_rule SET retired=true WHERE tenant_id=tenant_ AND rule_id=rule_ AND NOT retired;
  INSERT INTO launch_policy_rule(tenant_id,rule_id,version,effect,principals,action,resource,conditions,written_by,written_at)
    VALUES(tenant_,rule_,version_,CASE WHEN enabling_ THEN 'permit' ELSE 'deny' END,
      jsonb_build_array(agent_),'launch','{"workflow":"new_seals_by_agent","versions":[null,null]}'::jsonb,
      jsonb_build_object('act',p_act,'receipt',result_,'fields',p_fields),p_person,started_);
  RETURN result_;
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.set_launch_delegation FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.set_record_grant(p_run_id uuid,p_person uuid,p_reader uuid,p_prefix text,p_enabled boolean,p_purpose text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 IF p_purpose NOT IN ('archive','live') OR NOT EXISTS (
   SELECT 1 FROM run r JOIN workflow w ON w.id=r.workflow_id
   JOIN principal p ON p.id=p_person AND p.tenant_id=r.tenant_id
   JOIN principal target ON target.id=p_reader AND target.tenant_id=p.tenant_id
   WHERE r.id=p_run_id AND r.tenant_id=current_tenant() AND p.kind='person' AND (p_purpose='live' OR (r.status='ended' AND p_prefix=''))
     AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
     AND (w.owner_id=p_person OR EXISTS (SELECT 1 FROM approval a WHERE a.run_id=r.id
          AND a.answered_by=p_person AND a.state IN ('approved','used'))))
 THEN RETURN NULL; END IF;
 IF p_enabled THEN
   INSERT INTO record_reader_grant(tenant_id,run_id,reader,prefix,purpose,granted_by)
     VALUES(current_tenant(),p_run_id,p_reader,p_prefix,p_purpose,p_person) ON CONFLICT DO NOTHING;
 ELSE
   DELETE FROM record_reader_grant WHERE run_id=p_run_id AND reader=p_reader AND prefix=p_prefix AND purpose=p_purpose;
 END IF;
 RETURN jsonb_build_object('state',CASE WHEN p_enabled THEN 'granted' ELSE 'revoked' END,
   'run_id',p_run_id,'reader',p_reader,'prefix',p_prefix,'purpose',p_purpose);
END $$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.set_record_grant FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.set_sandbox_state(p_tenant_id uuid, p_id text, p_state text, p_exit_address inet) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_state text;
  v_address inet;
BEGIN
  -- The first guard: the tenant is the transaction's.
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'tenant', DETAIL = '{}';
  END IF;
  IF p_id IS NULL OR p_state IS NULL OR p_state NOT IN ('running', 'stopped', 'released', 'failed') THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'sandbox', DETAIL = '{}';
  END IF;
  SELECT state INTO v_state FROM mission_control.sandbox WHERE tenant_id = p_tenant_id AND id = p_id FOR UPDATE;
  IF v_state IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'sandbox', DETAIL = '{}';
  END IF;
  IF v_state IN ('released', 'failed') AND p_state <> v_state THEN
    RAISE EXCEPTION USING ERRCODE = 'MCA99', MESSAGE = 'state', DETAIL = '{}';
  END IF;
  v_address := CASE WHEN p_state = 'running' THEN p_exit_address END;
  UPDATE mission_control.sandbox
  SET state = p_state,
      exit_address = v_address,
      address_at = CASE WHEN v_address IS NULL THEN NULL
                        WHEN exit_address IS NOT DISTINCT FROM v_address AND address_at IS NOT NULL THEN address_at
                        ELSE now() END,
      started_at = CASE WHEN p_state = 'running' AND started_at IS NULL THEN now() ELSE started_at END,
      released_at = CASE WHEN p_state IN ('released', 'failed') AND released_at IS NULL THEN now()
                         ELSE released_at END
  WHERE tenant_id = p_tenant_id AND id = p_id;
  RETURN jsonb_build_object('id', p_id, 'state', p_state);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.set_sandbox_state FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.settle_output_candidate(p_revision_id uuid, p_target text, p_claim_id uuid, p_state text, p_receipt jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_state NOT IN ('registered','refused','reconciling') OR jsonb_typeof(p_receipt) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION 'invalid candidate disposition';
  END IF;
  UPDATE mission_control.output_candidate SET receipt=p_receipt,state=p_state,claim_id=NULL
   WHERE revision_id=p_revision_id AND target=p_target AND claim_id=p_claim_id AND state='reconciling';
  RETURN FOUND;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.settle_output_candidate FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.settle_unit_attempt(p_run_id uuid, p_address text, p_attempt integer,
                                                    p_settlement text, p_saved_result jsonb,
                                                    p_result_hash text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_status text;
  v_held boolean;
  v_current_attempt integer;
  v_a mission_control.unit_attempt%ROWTYPE;
  v_unit_settled boolean;
  v_output jsonb;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('scopes:'||p_run_id,0));
  -- 1. The unit's row, read and locked before the attempt is written.
  SELECT status, held, attempt INTO v_status, v_held, v_current_attempt FROM mission_control.unit
   WHERE run_id = p_run_id AND address = p_address
   FOR SHARE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address)::text;
  END IF;
  -- 2. Guard: the attempt row exists.
  SELECT * INTO v_a FROM mission_control.unit_attempt
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC506', MESSAGE = 'UNIT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt)::text;
  END IF;
  -- The original reservation can outlive an invalidation, tick settlement or caller replacement.
  UPDATE mission_control.stage_call SET released_at=now()
    WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt AND released_at IS NULL
      AND EXISTS (SELECT 1 FROM mission_control.run r WHERE r.id=callee_run_id AND r.status='ended');
  -- 3. Settled by the tick: a repeat, whatever the arguments.
  IF v_a.settled_by = 'tick' THEN
    RETURN false;
  END IF;
  -- 4. Guard: the class, and a settlement the unit side wrote before.
  IF p_settlement IS NULL OR p_settlement NOT IN ('complete', 'incomplete', 'declined', 'cut_short', 'refused',
                                                  'uncertain', 'stopped', 'fault') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC509', MESSAGE = 'SETTLEMENT_CONFLICT',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt,
                                 'settlement', p_settlement)::text;
  END IF;
  IF v_a.settled_by = 'unit' THEN
    IF v_a.settlement = p_settlement AND v_a.result_hash IS NOT DISTINCT FROM p_result_hash THEN
      RETURN false;
    END IF;
    RAISE EXCEPTION USING ERRCODE = 'MC509', MESSAGE = 'SETTLEMENT_CONFLICT',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt,
                                 'settlement', p_settlement, 'stored_settlement', v_a.settlement,
                                 'result_hash', p_result_hash, 'stored_hash', v_a.result_hash)::text;
  END IF;
  -- reading: a saved result that is not an object whose `outputs` is an array of objects (unit_attempt's CHECK),
  -- or a null saved result or result hash (all null or all set, 05 8 Table `unit_attempt`, with the settlement
  -- set here), or a result hash outside the column's form, is a defect: MC599 saved_result_invalid, raised before
  -- any write, so that no error outside the class MC rises from the columns (01 8; 05 8).
  IF p_saved_result IS NULL OR p_result_hash IS NULL
     OR jsonb_typeof(p_saved_result) <> 'object'
     OR jsonb_typeof(p_saved_result -> 'outputs') IS DISTINCT FROM 'array'
     OR jsonb_path_exists(p_saved_result, '$.outputs[*] ? (@.type() != "object")')
     OR p_result_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC599', MESSAGE = 'saved_result_invalid',
      DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'attempt', p_attempt,
                                 'saved_result_type', jsonb_typeof(p_saved_result),
                                 'outputs_type', jsonb_typeof(p_saved_result -> 'outputs'),
                                 'result_hash', p_result_hash)::text;
  END IF;
  -- 5. The settlement; decided at once when the unit is already settled.
  v_unit_settled := v_current_attempt <> p_attempt
                    OR v_status IN ('accepted', 'skipped', 'cancelled', 'invalidated')
                    OR (v_status IN ('rejected', 'failed') AND NOT v_held);
  UPDATE mission_control.unit_attempt
     SET settlement = p_settlement, settled_by = 'unit', saved_result = p_saved_result,
         result_hash = p_result_hash, settled_at = now(),
         decided_at = CASE WHEN v_unit_settled THEN now() ELSE NULL END
   WHERE run_id = p_run_id AND address = p_address AND attempt = p_attempt;
  UPDATE mission_control.budget_waiter SET state=CASE WHEN expires_at<=statement_timestamp() THEN 'expired'
      WHEN p_settlement='stopped' THEN 'stopped' ELSE 'replaced' END
    WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt AND state IN ('parked','released');
  -- 6. Each output's use of its blob, through 07's use_blob.
  PERFORM mission_control.close_subagent_sessions(p_run_id,p_address,p_attempt);
  FOR v_output IN SELECT e FROM jsonb_array_elements(COALESCE(p_saved_result->'outputs', '[]'::jsonb)) AS e LOOP
    PERFORM mission_control.use_blob(mission_control.current_tenant(), v_output->>'hash', 'unit_attempt',
                                     p_run_id::text || '/' || p_address || '/' || p_attempt::text || '/'
                                     || (v_output->>'name'));
  END LOOP;
  RETURN true;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.settle_unit_attempt FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.start_covered_call(p_run_id uuid, p_address text, p_attempt integer,
  p_plan_hash text, p_configuration_hash text, p_child uuid, p_decision uuid, p_operation text, p_audit uuid,
  p_document_hash text, p_plan_blob text, p_per_run_hash text, p_hash text, p_inputs jsonb)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  tenant uuid := mission_control.current_tenant();
  parent mission_control.run%ROWTYPE;
  authority_row mission_control.launch_decision%ROWTYPE;
  source_config mission_control.effective_run_configuration%ROWTYPE;
  parent_config mission_control.effective_run_configuration%ROWTYPE;
  pin mission_control.catalog_item%ROWTYPE;
  calling mission_control.unit%ROWTYPE;
  sealed mission_control.unit_attempt%ROWTYPE;
  source_body jsonb; memory_source uuid;
  bound_inputs jsonb;
  child uuid;
  blob_hash text;
  decision jsonb;
  caller_environment jsonb;
BEGIN
  SELECT * INTO STRICT parent FROM mission_control.run WHERE id=p_run_id AND tenant_id=tenant FOR UPDATE;
  SELECT callee_run_id INTO child FROM mission_control.stage_call
    WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt;
  IF FOUND THEN
    IF child IS DISTINCT FROM p_child OR NOT EXISTS (
      SELECT 1 FROM mission_control.unit_attempt a
      JOIN mission_control.effective_run_configuration c ON c.run_id=child
      JOIN mission_control.launch_decision d ON d.run_id=child
      WHERE a.run_id=p_run_id AND a.address=p_address AND a.attempt=p_attempt
      AND a.plan_hash=p_plan_hash AND a.configuration_hash=p_configuration_hash AND d.id=p_decision
      AND c.document_hash=p_document_hash AND c.plan_hash=p_plan_blob AND c.per_run_hash=p_per_run_hash
      AND c.hash=p_hash AND c.inputs=p_inputs
    ) THEN RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_replay_mismatch'; END IF;
    RETURN child;
  END IF;
  SELECT * INTO STRICT calling FROM mission_control.unit WHERE run_id=p_run_id AND address=p_address FOR UPDATE;
  SELECT * INTO STRICT sealed FROM mission_control.unit_attempt
    WHERE run_id=p_run_id AND address=p_address AND attempt=p_attempt;
  IF parent.status <> 'active' OR calling.kind <> 'call' OR calling.status <> 'running'
    OR calling.attempt <> p_attempt OR sealed.settled_at IS NOT NULL OR sealed.plan_hash <> p_plan_hash
    OR sealed.configuration_hash <> p_configuration_hash
    OR EXISTS (SELECT 1 FROM mission_control.run_journal j WHERE j.run_id=p_run_id
               AND j.event_type='run.stop_requested')
    OR EXISTS (SELECT 1 FROM mission_control.run_prefix_stop f WHERE f.run_id=p_run_id AND (p_address=f.prefix OR starts_with(p_address,f.prefix||'/')))
    OR EXISTS (SELECT 1 FROM mission_control.stage_call s WHERE s.callee_run_id=p_run_id
               AND s.cancel_requested) THEN
    RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_attempt_ineligible';
  END IF;
  SELECT * INTO STRICT parent_config FROM mission_control.effective_run_configuration WHERE run_id=p_run_id;
  SELECT i.* INTO STRICT pin FROM mission_control.lock l, jsonb_each(l.entries) e,
    mission_control.catalog_item i WHERE l.hash=parent_config.lock_hash AND l.tenant_id=tenant
    AND e.value->>'exact'=parent_config.graph::jsonb->'stages'->calling.stage->'kind_fields'->>'workflow'
    AND i.ref=e.value->>'exact' AND i.hash=e.value->>'hash' AND i.tenant_id=tenant
    AND i.kind='workflow' AND i.state='active' AND i.admitted AND i.runnable LIMIT 1;
  source_body := pin.document::jsonb->'body';
  SELECT * INTO STRICT source_config FROM mission_control.effective_run_configuration
    WHERE run_id=(source_body->>'configuration_run_id')::uuid AND tenant_id=tenant
      AND hash=source_body->>'configuration_hash' AND document_hash=source_body->>'configuration_document_hash'
      AND graph_hash=source_body->>'graph_hash' AND compile_product_hash=source_body->>'compile_product_hash';
  caller_environment := parent_config.graph::jsonb->'stages'->calling.stage->'environment'->'values';
  IF EXISTS (SELECT 1 FROM jsonb_each(source_config.graph::jsonb->'stages') t
      WHERE NOT (coalesce(caller_environment->'capabilities'->'value','[]'::jsonb)
        @> coalesce(t.value->'environment'->'values'->'capabilities'->'value','[]'::jsonb))
      OR NOT (coalesce(t.value->'environment'->'values'->'gated_tool_classes'->'value','[]'::jsonb)
        @> coalesce(caller_environment->'gated_tool_classes'->'value','[]'::jsonb))) THEN
    RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_authority_widening';
  END IF;
  SELECT * INTO STRICT authority_row FROM mission_control.launch_decision
    WHERE run_id=p_run_id AND approval_id IS NOT NULL AND configuration_hash=parent.configuration_hash;

  IF EXISTS (SELECT 1 FROM jsonb_array_elements(sealed.plan->'entries') e
             WHERE jsonb_array_length(e->'sources')<>1 OR e->'sources'->0->>'hash' IS NULL
             OR e->>'select' IS NOT NULL) THEN
    RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_binding_invalid';
  END IF;
  SELECT coalesce(jsonb_agg(jsonb_build_object('name',e->>'binding','hash',s->'hash',
    'size',s->'size','media_type',s->'media_type','selected',s) ORDER BY e->>'binding' COLLATE "C"),'[]'::jsonb)
    INTO bound_inputs FROM jsonb_array_elements(sealed.plan->'entries') e,
      LATERAL (SELECT e->'sources'->0 AS s) src;
  IF p_inputs IS DISTINCT FROM bound_inputs THEN
    RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_input_mismatch';
  END IF;
  FOR blob_hash IN SELECT unnest(ARRAY[p_document_hash,p_plan_blob]) LOOP
    IF NOT EXISTS (SELECT 1 FROM mission_control.blob b WHERE b.tenant_id=tenant AND b.hash=blob_hash
                   AND b.state='present') THEN
      RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_blob_missing';
    END IF;
  END LOOP;
  source_config.blobs := ARRAY(SELECT DISTINCT v FROM (
    SELECT unnest(ARRAY[p_document_hash,p_plan_blob,source_config.compile_product_hash]) v
    UNION ALL SELECT value FROM jsonb_each_text(source_config.stage_configurations)
    UNION ALL SELECT t->>'hash' FROM jsonb_array_elements(bound_inputs) t) refs ORDER BY v);
  memory_source := source_config.run_id;
  source_config.run_id := p_child;
  source_config.per_run_hash := p_per_run_hash;
  source_config.hash := p_hash;
  source_config.document_hash := p_document_hash;
  source_config.plan_hash := p_plan_blob;
  source_config.inputs := bound_inputs;
  source_config.sealed_at := now();
  source_config.sealed_by := p_run_id;
  INSERT INTO mission_control.effective_run_configuration SELECT source_config.*;
  INSERT INTO mission_control.run_memory_policy VALUES(tenant,p_child,NOT EXISTS(
      SELECT 1 FROM mission_control.run_memory_policy p WHERE p.run_id IN (p_run_id,memory_source) AND NOT p.enabled));
  PERFORM mission_control.create_pending_run(p_child,source_config.workflow_id,p_hash,p_run_id,parent.root_run_id);
  INSERT INTO mission_control.stage_call(tenant_id,run_id,address,attempt,callee_run_id,parent_decision_id,
      workflow_ref,workflow_hash,inputs,allocated_slots)
    VALUES(tenant,p_run_id,p_address,p_attempt,p_child,authority_row.id,pin.ref,pin.hash,bound_inputs,1);
  FOREACH blob_hash IN ARRAY source_config.blobs LOOP
    PERFORM mission_control.use_blob(tenant,blob_hash,'effective_run_configuration',p_child::text);
  END LOOP;
  decision := mission_control.start_run(p_child,p_decision,p_operation,p_audit,p_run_id,
    jsonb_build_array(jsonb_build_object('principal',p_run_id,'kind','run')),
    jsonb_build_object('grant','covered','parent_decision',authority_row.id),
    'covered:'||p_child);
  IF decision->>'decision_kind' IS DISTINCT FROM 'covered' THEN
    RAISE EXCEPTION USING ERRCODE='MC599', MESSAGE='covered_decision_missing';
  END IF;
  RETURN p_child;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.start_covered_call FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.start_run(p_run_id uuid, p_decision_id uuid, p_operation text, p_audit_id uuid,
                                          p_subject_id uuid,
                                          p_actor_chain jsonb, p_authority jsonb, p_request_id text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v record;
  v_run mission_control.run%ROWTYPE;
  v_graph jsonb;
  v_stage_configurations jsonb;
  v_address text;
  v_stage jsonb;
  v_created jsonb := '[]'::jsonb;
  v_body jsonb;
  v_ordinal integer;
  v_started_at timestamptz;
BEGIN
  -- 1. 04's part: every check and write of the Launch gate.
  SELECT d.repeated, d.decision_id, d.decision_kind, d.sponsor_id INTO v
    FROM mission_control.decide_launch(p_run_id, p_decision_id, p_operation, p_audit_id, p_subject_id, p_actor_chain,
                                       p_authority, p_request_id) AS d;
  -- 2. A repeat: write nothing, return the first result.
  IF v.repeated THEN
    SELECT * INTO v_run FROM mission_control.run WHERE id = p_run_id;
    RETURN jsonb_build_object('run_id', p_run_id, 'decision_id', v.decision_id, 'decision_kind', v.decision_kind,
                              'sponsor_id', v.sponsor_id, 'status', v_run.status, 'started_at', v_run.started_at,
                              'repeated', true);
  END IF;
  -- 3. Guard: the run is pending.
  SELECT * INTO v_run FROM mission_control.run WHERE id = p_run_id;
  IF NOT FOUND OR v_run.status <> 'pending' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC599', MESSAGE = 'run_not_pending',
      DETAIL = json_build_object('run_id', p_run_id, 'status', v_run.status)::text;
  END IF;
  -- 4. 04's sealed graph and stage configurations.
  SELECT c.graph::jsonb, c.stage_configurations INTO v_graph, v_stage_configurations
    FROM mission_control.effective_run_configuration c WHERE c.run_id = p_run_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC599', MESSAGE = 'configuration_missing',
      DETAIL = json_build_object('run_id', p_run_id)::text;
  END IF;
  -- 5. The run active.
  v_started_at := now();
  UPDATE mission_control.run SET status = 'active', sponsor_id = v.sponsor_id, started_at = v_started_at
   WHERE id = p_run_id;
  PERFORM mission_control.open_run_money(p_run_id,v.sponsor_id,(v_graph->'ceilings'->>'run_usd_micros')::bigint);
  -- 6. One unit for each stage of the root graph, in the graph's order.
  FOR v_address IN SELECT a FROM jsonb_array_elements_text(v_graph->'order') WITH ORDINALITY AS t(a, n)
                    WHERE position('/' in a) = 0 ORDER BY n LOOP
    v_stage := v_graph->'stages'->v_address;
    INSERT INTO mission_control.unit (tenant_id, run_id, address, stage, kind, parent, scope, configuration_hash,
                                      status, held, attempt, wait_reason, updated_at, product_hash)
    VALUES (mission_control.current_tenant(), p_run_id, v_address, v_address, v_stage->>'kind', '', '',
            v_stage_configurations->>v_address, 'blocked', false, 0, 'upstream', now(),
            (SELECT graph_hash FROM mission_control.effective_run_configuration WHERE run_id=p_run_id));
    v_created := v_created || jsonb_build_array(jsonb_build_object('address', v_address, 'stage', v_address,
                                                                   'kind', v_stage->>'kind', 'parent', ''));
  END LOOP;
  -- 7. The root head, with its hint set so that the first tick runs at once.
  INSERT INTO mission_control.run_head (tenant_id, run_id, scope, position, hint, hint_set_at)
  VALUES (mission_control.current_tenant(), p_run_id, '', 0, true, now());
  -- 8. The start's decision row.
  v_body := jsonb_build_object('created', v_created, 'decisions', '[]'::jsonb, 'plans', '[]'::jsonb,
                               'next_wake', NULL, 'more', false);
  SELECT COALESCE(max(ordinal), 0) + 1 INTO v_ordinal FROM mission_control.run_journal
   WHERE run_id = p_run_id AND tx = txid_current();
  INSERT INTO mission_control.run_journal (tenant_id, run_id, tx, ordinal, position, kind, scope, source, body,
                                           body_hash, at)
  VALUES (mission_control.current_tenant(), p_run_id, txid_current(), v_ordinal, NULL, 'decision', '', 'start',
          v_body, 'sha256:' || encode(sha256(convert_to(v_body::text, 'UTF8')), 'hex'), now());
  -- 9. The event run.started, through 07's Event writer.
  PERFORM mission_control.append_event(p_run_id, '', 'run.started', '', 0,
                                       jsonb_build_object('launch_decision', v.decision_id));
  -- 10. The last statement: number the transaction's rows of the run, in ordinal order, and move the head.
  WITH pending AS (
    SELECT j.tx, j.ordinal, row_number() OVER (ORDER BY j.ordinal) AS n
      FROM mission_control.run_journal j
     WHERE j.run_id = p_run_id AND j.tx = txid_current() AND j.position IS NULL
  ), taken AS (
    SELECT mission_control.take_positions(p_run_id, (SELECT count(*)::integer FROM pending)) AS first
  ), numbered AS (
    UPDATE mission_control.run_journal j
       SET position = taken.first + pending.n - 1
      FROM pending, taken
     WHERE j.run_id = p_run_id AND j.tx = pending.tx AND j.ordinal = pending.ordinal
    RETURNING j.position, j.kind, j.scope
  )
  UPDATE mission_control.run_head h
     SET position = (SELECT max(numbered.position) FROM numbered
                      WHERE numbered.kind = 'decision' AND numbered.scope = ''),
         ticked_at = now()
   WHERE h.run_id = p_run_id AND h.scope = '';
  RETURN jsonb_build_object('run_id', p_run_id, 'decision_id', v.decision_id, 'decision_kind', v.decision_kind,
                            'sponsor_id', v.sponsor_id, 'status', 'active', 'started_at', v_started_at,
                            'repeated', false);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.start_run FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.store_fork_preview(p_run uuid,p_actor uuid,p_operation text,p_request text,
  p_request_hash text,p_plan_hash text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE
  tenant_ uuid:=mission_control.current_tenant();
  row_ mission_control.fork_preview%ROWTYPE;
BEGIN
  IF NOT mission_control.steering_authorized(p_run,p_actor,p_operation) OR
     NOT mission_control.record_permitted(p_run,p_actor,'') THEN RETURN NULL; END IF;
  IF p_request IS NULL OR length(p_request) NOT BETWEEN 1 AND 128 OR p_request_hash IS NULL OR
     p_request_hash !~ '^sha256:[a-f0-9]{64}$' OR NOT mission_control.blob_present(tenant_,p_plan_hash) THEN
     RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='fork_preview_invalid'; END IF;
  INSERT INTO mission_control.fork_preview(tenant_id,run_id,actor,request_id,request_hash,plan_hash,expires_at)
    VALUES (tenant_,p_run,p_actor,p_request,p_request_hash,p_plan_hash,now()+interval '30 minutes')
    ON CONFLICT (tenant_id,actor,request_id) DO NOTHING RETURNING * INTO row_;
  IF FOUND THEN
    PERFORM mission_control.use_blob(tenant_,p_plan_hash,'fork_preview',row_.id::text);
  ELSE
    SELECT * INTO row_ FROM mission_control.fork_preview WHERE tenant_id=tenant_ AND actor=p_actor AND request_id=p_request;
    IF (row_.run_id,row_.request_hash,row_.plan_hash) IS DISTINCT FROM (p_run,p_request_hash,p_plan_hash) THEN
      RETURN jsonb_build_object('state','conflict'); END IF;
  END IF;
  RETURN jsonb_build_object('state',CASE WHEN row_.expires_at>now() THEN 'prepared' ELSE 'expired' END,
    'plan_ref',row_.id,'hash',row_.plan_hash,'expires_at',row_.expires_at);
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.store_fork_preview FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.tenant_application(p_tenant_id uuid) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_application text;
BEGIN
  SELECT application INTO v_application FROM tenant WHERE id = p_tenant_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC712', MESSAGE = 'TENANT_UNKNOWN',
      DETAIL = json_build_object('tenant_id', p_tenant_id)::text;
  END IF;
  RETURN v_application;
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.tenant_application FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.update_person_catalog(p_tenant uuid,p_person uuid,p_before text[],p_after text[]) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE old_ops text[];
BEGIN
 SELECT catalog_items INTO old_ops FROM principal p WHERE p.id=p_person AND p.tenant_id=p_tenant
 AND p.kind='person' AND p.revoked_at IS NULL AND EXISTS(SELECT 1 FROM person_passkey WHERE person=p.id) FOR UPDATE;
 IF NOT FOUND OR old_ops IS NULL OR p_before IS NULL OR p_after IS NULL OR cardinality(p_after)>128 OR
  p_after IS DISTINCT FROM ARRAY(SELECT DISTINCT op FROM unnest(p_after) op ORDER BY op) OR
  EXISTS(SELECT FROM unnest(p_after) op WHERE op IS NULL OR op !~ '^[a-z_]+:[a-z0-9][a-z0-9_-]{0,127}$')
 THEN RETURN 'unavailable'; END IF;
 IF old_ops=p_after THEN RETURN 'unchanged'; END IF;
 IF old_ops<>p_before THEN RETURN 'conflict'; END IF;
 UPDATE principal SET catalog_items=p_after WHERE tenant_id=p_tenant AND id=p_person;
 INSERT INTO person_catalog_revision(tenant_id,person,old_items,new_items) VALUES(p_tenant,p_person,old_ops,p_after);
 RETURN 'updated';
END $$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.update_person_catalog FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.update_person_operations(p_tenant uuid,p_person uuid,p_before text[],p_after text[]) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE old_ops text[];
BEGIN
 SELECT operations INTO old_ops FROM principal p WHERE p.id=p_person AND p.tenant_id=p_tenant
 AND p.kind='person' AND p.revoked_at IS NULL AND EXISTS(SELECT 1 FROM person_passkey WHERE person=p.id) FOR UPDATE;
 IF NOT FOUND OR old_ops IS NULL OR p_before IS NULL OR p_after IS NULL OR cardinality(p_after)>128 OR
  p_after IS DISTINCT FROM ARRAY(SELECT DISTINCT op COLLATE "C" FROM unnest(p_after) op ORDER BY 1) OR
  EXISTS(SELECT FROM unnest(p_after) op WHERE op IS NULL OR op !~ '^[a-z][a-z0-9_]{0,63}$')
 THEN RETURN 'unavailable'; END IF;
 IF old_ops=p_after THEN RETURN 'unchanged'; END IF;
 IF old_ops<>p_before THEN RETURN 'conflict'; END IF;
 UPDATE principal SET operations=p_after WHERE tenant_id=p_tenant AND id=p_person;
 INSERT INTO person_grant_revision(tenant_id,person,old_operations,new_operations) VALUES(p_tenant,p_person,old_ops,p_after);
 RETURN 'updated';
END $$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.update_person_operations FROM PUBLIC;
-- role: mc_owner
CREATE FUNCTION mission_control.workflow_person_right(p_workflow_id uuid,p_principal uuid,p_right text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT EXISTS(SELECT 1 FROM workflow w JOIN principal p ON w.tenant_id=p.tenant_id
    WHERE w.tenant_id=current_tenant() AND w.id=p_workflow_id AND p.id=p_principal AND p.kind='person'
    AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
    AND (p.id=w.owner_id OR EXISTS(SELECT 1 FROM workflow_right g WHERE g.workflow_id=w.id
         AND g.person=p.id AND g.right_name=p_right)))
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.workflow_person_right FROM PUBLIC;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.accept_command TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.admit_catalog_item TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.apply_control_command TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.apply_request_answer TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.approval_effective_state TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.approve_item_definitions TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.archive_secret TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.catalog_describe TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.catalog_find TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.catalog_item_granted TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.catalog_orient TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.change_workflow_right TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.choose_fork_line TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.compare_fork_judge TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.compare_fork_lines TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.configure_money_policy TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.confirm_output_edit TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.confirm_person_passkey TO mc_api;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.enrol_person_passkey TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.extend_container_limit TO mc_api;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.find_ceremony_person TO mc_api;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.find_principal TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.fork_group_start TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.index_catalog_search TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.inspect_output_edit TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.mark_blob_lost TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.person_act TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.previous_workflow_export TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.put_catalog_item TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.put_secret TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_catalog_items TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_command TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_export_deliveries TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_fork_source TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_money_account TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_output_revision TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_record_workspace TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_review_packet TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_run_feed TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_run_subscription TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_secrets TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_stage_hold TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.record_approval TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.record_blob TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.record_check TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.record_permitted TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.register_steering_file TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.request_agent_retry TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.request_effect_probe TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.request_run_stop TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.resolve_checkpoint TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.resolve_latest_of TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.review_control_preview TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.review_edit_input TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.review_packet_for TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.revoke_approval TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.revoke_principal TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.sandbox_transfer TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.seal_configuration TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.set_catalog_item_state TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.set_host_ceiling TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.set_launch_delegation TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.set_record_grant TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.start_run TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.store_fork_preview TO mc_api;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.tenant_application TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.workflow_person_right TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.accepted_head TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.approval TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.blob TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.catalog_item TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.check_result TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.edge_outcome TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.effective_run_configuration TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.entry TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.fact TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.host_ceiling TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.launch_decision TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.lock TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.principal TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.provider_checkpoint TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.run TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.run_journal TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.secret TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.tick_record TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.unit TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.unit_attempt TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.workflow TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.apply_decisions TO mc_decider;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.clear_hint TO mc_decider;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_decider;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_decider;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.load_state TO mc_decider;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.mark_blob_lost TO mc_decider;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.read_capacity TO mc_decider;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_workspace_snapshot TO mc_decider;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.record_blob TO mc_decider;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.tenant_application TO mc_decider;
-- role: mc_owner
GRANT SELECT ON mission_control.blob TO mc_decider;
-- role: mc_owner
GRANT SELECT ON mission_control.effective_run_configuration TO mc_decider;
-- role: mc_owner
GRANT SELECT ON mission_control.tick_record TO mc_decider;
-- role: mc_owner
GRANT SELECT ON mission_control.unit_attempt TO mc_decider;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.append_entries TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.apply_child_invocation TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.cancel_covered_call TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.claim_commands TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.claim_export_delivery TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.claim_hint TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.claim_operator_result TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.claim_output_candidate TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.claim_provider_session TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.claim_sandbox TO mc_unit;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.copy_provider_point TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.copy_provider_thread TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.effect_intent TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.fence_export_delivery TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.finish_export_delivery TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.finish_operator_result TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.mark_blob_lost TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.mark_command_applied TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.park_budget_unit TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.pin_session_memory TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.put_provider_checkpoint TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.put_provider_checkpoint_writes TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_attempt_answers TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_candidate_operation TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_child_exchange TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_covered_result TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_secrets TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.record_alive TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.record_blob TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.record_session_started TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.record_unit_condition TO mc_unit;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.report_capacity TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.rotate_child_window TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.run_memory_enabled TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.set_sandbox_state TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.settle_output_candidate TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.settle_unit_attempt TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.start_covered_call TO mc_unit;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.tenant_application TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.accepted_head_history TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.blob TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.budget_waiter TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.entry TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.host_ceiling TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.money_posting TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.output_revision TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.provider_checkpoint TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.provider_checkpoint_write TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.run TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.run_control_fence TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.run_journal TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.run_money_account TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.run_prefix_stop TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.sandbox TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.sandbox_handoff TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.secret TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.unit TO mc_unit;
-- role: mc_owner
GRANT SELECT ON mission_control.unit_attempt TO mc_unit;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_dispatcher;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_dispatcher;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.delete_provider_thread TO mc_dispatcher;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_views;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_views;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_drainer;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_drainer;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_ingress;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_ingress;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.append_exit_events TO mc_exit;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_exit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_exit;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.read_sandbox_exit TO mc_exit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.read_secrets TO mc_exit;
-- role: mc_owner
GRANT SELECT ON mission_control.host_ceiling TO mc_exit;
-- role: mc_owner
GRANT INSERT ON mission_control.agent_catalog_revision TO mc_installation;
-- role: mc_owner
GRANT INSERT, SELECT ON mission_control.agent_subscription_revision TO mc_installation;
-- role: mc_owner
GRANT INSERT ON mission_control.person_catalog_revision TO mc_installation;
-- role: mc_owner
GRANT SELECT ON mission_control.person_challenge TO mc_installation;
-- role: mc_owner
GRANT INSERT, SELECT, UPDATE ON mission_control.person_enrolment TO mc_installation;
-- role: mc_owner
GRANT INSERT ON mission_control.person_grant_revision TO mc_installation;
-- role: mc_owner
GRANT SELECT ON mission_control.person_passkey TO mc_installation;
-- role: mc_owner
GRANT INSERT, SELECT, UPDATE ON mission_control.principal TO mc_installation;
-- role: mc_owner
GRANT SELECT ON mission_control.sandbox TO mc_installation;
-- role: mc_owner
GRANT INSERT, SELECT ON mission_control.tenant TO mc_installation;
-- role: mc_owner
GRANT DELETE, INSERT, SELECT, UPDATE ON mission_control.work_capacity TO mc_installation;
