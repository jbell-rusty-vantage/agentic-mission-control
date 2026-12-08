-- 13-transfer-and-outputs, section 8: join decision_tx to the committed scope decision position.
CREATE TABLE mission_control.accepted_head_history (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  output text NOT NULL,
  revision_id uuid NOT NULL REFERENCES mission_control.output_revision (revision_id),
  decision_tx bigint NOT NULL,
  PRIMARY KEY (run_id, address, output, decision_tx)
);
