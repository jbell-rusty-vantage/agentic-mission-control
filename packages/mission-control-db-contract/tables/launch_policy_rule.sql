-- 04-launch, section 8, Table `launch_policy_rule`: a tenant's launch policy, one row for each version of a rule.
CREATE TABLE mission_control.launch_policy_rule (
  tenant_id uuid NOT NULL,
  rule_id text NOT NULL CHECK (rule_id ~ '^[a-z][a-z0-9-]{0,62}$'),
  version integer NOT NULL,
  effect text NOT NULL CHECK (effect IN ('permit', 'deny')),
  principals jsonb NOT NULL CHECK (jsonb_typeof(principals) = 'array'),
  action text NOT NULL CHECK (action = 'launch'),
  resource jsonb NOT NULL,
  conditions jsonb NOT NULL,
  retired boolean NOT NULL DEFAULT false,
  -- reading: "a `person`" is 22's writer's; the column holds the foreign key
  written_by uuid NOT NULL REFERENCES mission_control.principal (id),
  written_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, rule_id, version)
);
