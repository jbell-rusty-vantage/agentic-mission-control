-- Keep exact before and after grants separately from the person's grant history.
CREATE TABLE mission_control.agent_catalog_revision (
  tenant_id uuid NOT NULL,
  agent uuid NOT NULL REFERENCES mission_control.principal(id),
  sponsor uuid NOT NULL REFERENCES mission_control.principal(id),
  revision bigint GENERATED ALWAYS AS IDENTITY,
  old_items text[] NOT NULL,
  new_items text[] NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id,agent,revision)
);
