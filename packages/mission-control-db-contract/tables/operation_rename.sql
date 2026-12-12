-- The operations renamed by contract 2.1.0, written for each tenant that existed at the cut: how a
-- reader of an old audit row or grant learns what the operation is called now. A tenant created
-- after the cut has no rows and needs none (PROPOSAL decision 13).
CREATE TABLE mission_control.operation_rename (
  tenant_id uuid NOT NULL,
  old_name text NOT NULL CHECK (old_name ~ '^[a-z][a-z0-9_]{0,39}$'),
  new_name text NOT NULL CHECK (new_name ~ '^[a-z][a-z0-9_]{0,39}$'),
  renamed_in text NOT NULL CHECK (renamed_in ~ '^[0-9]+\.[0-9]+\.[0-9]+$'),
  PRIMARY KEY (tenant_id, old_name),
  CHECK (old_name <> new_name)
);
