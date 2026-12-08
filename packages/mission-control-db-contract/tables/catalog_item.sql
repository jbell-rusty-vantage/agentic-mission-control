-- 08-agent-configuration, section 8, Table `catalog_item`: one exact item version per tenant.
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
  PRIMARY KEY (tenant_id, kind, item, version)
);
CREATE UNIQUE INDEX catalog_item_ref_key ON mission_control.catalog_item (tenant_id, ref);
CREATE INDEX catalog_item_order_idx ON mission_control.catalog_item (tenant_id, kind, item, version_key COLLATE "C");
