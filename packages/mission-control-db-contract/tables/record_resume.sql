-- Opaque marks are meaningful only to the same reader, target and filter.
CREATE TABLE mission_control.record_resume (
  tenant_id uuid NOT NULL,
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  reader uuid NOT NULL REFERENCES mission_control.principal(id),
  prefix text NOT NULL,
  position bigint NOT NULL,
  UNIQUE(run_id,reader,prefix,position)
);
