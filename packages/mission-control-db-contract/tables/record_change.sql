-- Frozen public descriptors of provider entry transitions, in the run's journal order.
CREATE TABLE mission_control.record_change (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  position bigint NOT NULL,
  entry_id uuid NOT NULL REFERENCES mission_control.entry(id),
  address text NOT NULL,
  descriptor jsonb NOT NULL,
  -- Preserve the origin of an opening across abandonment and later reopens.
  opened_filled boolean,
  -- This batch withdrew earlier facts. Never expose this list in a descriptor.
  withdrawn_kinds text[],
  PRIMARY KEY (run_id, position)
);
CREATE INDEX record_change_entry ON mission_control.record_change (entry_id, position);
CREATE INDEX record_change_withdrawal ON mission_control.record_change (run_id, position)
  WHERE withdrawn_kinds IS NOT NULL;
