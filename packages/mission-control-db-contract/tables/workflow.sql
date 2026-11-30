-- 04-launch, section 8, Table `workflow`: one row for each workflow, by the id it keeps for good.
CREATE TABLE mission_control.workflow (
  id uuid NOT NULL,
  tenant_id uuid NOT NULL,
  owner_id uuid NOT NULL REFERENCES mission_control.principal (id),
  opened_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);
