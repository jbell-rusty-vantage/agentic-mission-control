CREATE TABLE mission_control.workflow_right (
  tenant_id uuid NOT NULL,
  workflow_id uuid NOT NULL REFERENCES mission_control.workflow(id),
  person uuid NOT NULL REFERENCES mission_control.principal(id),
  right_name text NOT NULL CHECK(right_name IN ('read','review','steer')),
  granted_by uuid NOT NULL REFERENCES mission_control.principal(id),
  PRIMARY KEY(workflow_id,person,right_name)
);
