-- Offline status migrations are independent of launch policy and person decisions.
CREATE TABLE mission_control.agent_subscription_revision (
  tenant_id uuid NOT NULL,
  agent uuid NOT NULL REFERENCES mission_control.principal(id),
  sponsor uuid NOT NULL REFERENCES mission_control.principal(id),
  prior_operations text[] NOT NULL,
  new_operations text[] NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, agent)
);
