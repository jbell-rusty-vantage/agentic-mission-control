-- 08-agent-configuration, section 8, Table `catalog_head`: the generation visible to catalog readers.
CREATE TABLE mission_control.catalog_head (
  tenant_id uuid NOT NULL,
  generation bigint NOT NULL CHECK (generation >= 1),
  changed_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id)
);
