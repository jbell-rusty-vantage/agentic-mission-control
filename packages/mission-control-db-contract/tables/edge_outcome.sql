-- 05-engine, section 8, Table `edge_outcome`: the outcome of each route edge, decided once.
CREATE TABLE mission_control.edge_outcome (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  upstream text NOT NULL,
  consumer text NOT NULL,
  form text NOT NULL CHECK (form IN ('route', 'on_reject', 'on_fail')),
  outcome text NOT NULL CHECK (outcome IN ('taken', 'not_taken')),
  decided_at timestamptz NOT NULL,
  PRIMARY KEY (run_id, upstream, consumer, form),
  FOREIGN KEY (run_id, upstream) REFERENCES mission_control.unit (run_id, address),
  FOREIGN KEY (run_id, consumer) REFERENCES mission_control.unit (run_id, address)
);
