-- 05-engine, section 8, Table `fact`: a declared fact of an accepted unit, as its accepted output carries it.
CREATE TABLE mission_control.fact (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  name text NOT NULL,
  value jsonb NOT NULL CHECK (
    jsonb_typeof(value) IN ('boolean', 'number', 'string')
    OR (jsonb_typeof(value) = 'array' AND NOT jsonb_path_exists(value, '$[*] ? (@.type() != "string")'))
  ),
  attempt integer NOT NULL,
  decided_at timestamptz NOT NULL,
  PRIMARY KEY (run_id, address, name),
  FOREIGN KEY (run_id, address) REFERENCES mission_control.unit (run_id, address)
);
