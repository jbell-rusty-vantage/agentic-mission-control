-- 05-engine, section 8, Table `run_journal`: the run's one journal, ordered by the run's position, with two kinds of row: a decision row and an event row.
-- reading: "Unique (run_id, position) where position is not null" is a plain UNIQUE constraint, which never
-- compares nulls, so it holds the same rule as a partial unique index.
CREATE TABLE mission_control.run_journal (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run (id),
  tx bigint NOT NULL,
  ordinal integer NOT NULL CHECK (ordinal >= 1),
  position bigint,
  kind text NOT NULL CHECK (kind IN ('decision', 'event')),
  scope text NOT NULL,
  source text,
  tick_id uuid,
  loaded_position bigint,
  scheduler text,
  body jsonb NOT NULL,
  body_hash text NOT NULL CHECK (body_hash ~ '^sha256:[0-9a-f]{64}$'),
  event_type text,
  at timestamptz NOT NULL,
  PRIMARY KEY (run_id, tx, ordinal),
  UNIQUE (run_id, position),
  CHECK (CASE WHEN kind = 'decision' THEN COALESCE(source IN ('start', 'tick'), false)
              ELSE source IS NULL END),
  CHECK ((tick_id IS NOT NULL) = (kind = 'decision' AND source IS NOT DISTINCT FROM 'tick')),
  CHECK ((loaded_position IS NOT NULL) = (kind = 'decision' AND source IS NOT DISTINCT FROM 'tick')),
  CHECK ((scheduler IS NOT NULL) = (kind = 'decision' AND source IS NOT DISTINCT FROM 'tick')),
  CHECK ((event_type IS NOT NULL) = (kind = 'event'))
);
