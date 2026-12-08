-- 15 §8. Receipt for restoring an exact provider namespace into a fresh session.
CREATE TABLE mission_control.provider_point_copy (
  tenant_id uuid NOT NULL,
  destination_thread text NOT NULL,
  selection jsonb NOT NULL,
  receipt jsonb NOT NULL,
  PRIMARY KEY (tenant_id, destination_thread)
);
