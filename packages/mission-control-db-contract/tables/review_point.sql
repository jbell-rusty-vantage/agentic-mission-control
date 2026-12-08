-- 15 §5.2 and 13 §9: the signed review of a checkpoint guarding an export, kept as an exact fork source.
-- reading: `heads` are the accepted heads at `position` and `settled` the other units settled there, each as
-- read_fork_source returned them; a line forked here inherits both without rerunning their producers.
CREATE TABLE mission_control.review_point (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  address text NOT NULL,
  round integer NOT NULL CHECK (round > 0),
  act uuid NOT NULL,
  packet_hash text NOT NULL,
  revisions jsonb NOT NULL,
  heads jsonb NOT NULL,
  settled jsonb NOT NULL,
  held boolean NOT NULL,
  position bigint NOT NULL,
  PRIMARY KEY (tenant_id, run_id, address, round)
);
