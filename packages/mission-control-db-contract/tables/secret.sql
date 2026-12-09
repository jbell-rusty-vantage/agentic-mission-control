-- 10-sandbox-and-environment, section 8, Table `secret`: one row for each named secret of one tenant (R-10-34). No row is ever deleted.
CREATE TABLE mission_control.secret (
  tenant_id uuid NOT NULL,
  name text NOT NULL CHECK (name ~ '^[a-z][a-z0-9_]{0,63}$'),
  state text NOT NULL CHECK (state IN ('active', 'archived')),
  sealed bytea CHECK (sealed IS NULL OR octet_length(sealed) BETWEEN 29 AND 40000),
  key_id text CHECK (key_id IS NULL OR char_length(key_id) <= 64),
  -- reading: "1 to 32 elements, each the host pattern or localhost" is held by put_secret; the column bounds the count
  hosts text[] NOT NULL CHECK (cardinality(hosts) BETWEEN 1 AND 32),
  created_at timestamptz NOT NULL,
  changed_at timestamptz NOT NULL,
  changed_by uuid NOT NULL,
  CONSTRAINT secret_pkey PRIMARY KEY (tenant_id, name),
  CHECK ((state = 'active') = (sealed IS NOT NULL)),
  CHECK ((sealed IS NULL) = (key_id IS NULL))
);
