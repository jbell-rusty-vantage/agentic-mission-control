-- Each grant covers one reader, source run and structural subtree.
CREATE TABLE mission_control.record_reader_grant (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  reader uuid NOT NULL REFERENCES mission_control.principal(id),
  prefix text NOT NULL,
  purpose text NOT NULL CHECK (purpose IN ('live','archive')),
  granted_by uuid NOT NULL REFERENCES mission_control.principal(id),
  granted_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(run_id,reader,prefix,purpose)
);
