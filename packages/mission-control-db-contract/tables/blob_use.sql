-- 07-record, section 8, Table `blob_use`: one row for each row that names a blob (FV-D110 RT-55): the blob, and the kind and key of the naming row.
CREATE TABLE mission_control.blob_use (
  tenant_id uuid NOT NULL,
  hash text NOT NULL,
  holder text NOT NULL CHECK (holder ~ '^[a-z][a-z0-9_]{0,62}$'),
  holder_id text NOT NULL CHECK (char_length(holder_id) BETWEEN 1 AND 1000),
  created_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, hash, holder, holder_id),
  FOREIGN KEY (tenant_id, hash) REFERENCES mission_control.blob (tenant_id, hash)
);
CREATE INDEX blob_use_holder ON mission_control.blob_use (tenant_id, holder, holder_id);
