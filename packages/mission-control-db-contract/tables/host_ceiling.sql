-- 10-sandbox-and-environment, section 8, Table `host_ceiling`: at most one row for a tenant, its host ceiling (R-10-76). No row means the ceiling `*`.
CREATE TABLE mission_control.host_ceiling (
  tenant_id uuid NOT NULL,
  -- reading: "the one element * or 0 to 256 host patterns" is held by set_host_ceiling; the column bounds the count
  hosts text[] NOT NULL CHECK (cardinality(hosts) <= 256),
  changed_at timestamptz NOT NULL,
  changed_by uuid NOT NULL,
  CONSTRAINT host_ceiling_pkey PRIMARY KEY (tenant_id)
);
