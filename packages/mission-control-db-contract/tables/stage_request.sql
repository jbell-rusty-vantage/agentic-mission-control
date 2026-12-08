-- 13 §5.3 / 14 §5.3: a versioned decision request and the authenticated person's answer.
CREATE TABLE mission_control.stage_request (
  tenant_id uuid NOT NULL, request_ref uuid PRIMARY KEY, run_id uuid NOT NULL, address text NOT NULL,
  attempt integer NOT NULL CHECK (attempt > 0), reviewer uuid NOT NULL, version integer NOT NULL CHECK (version > 0),
  question text NOT NULL, choices jsonb NOT NULL CHECK (jsonb_typeof(choices)='array' AND jsonb_array_length(choices)>0),
  request_kind text NOT NULL DEFAULT 'question' CHECK (request_kind IN ('question','terminal_hold','budget')),
  answer_ref uuid UNIQUE, choice text, answered_by uuid, position bigint,
  FOREIGN KEY (run_id,address,attempt) REFERENCES mission_control.unit_attempt (run_id,address,attempt),
  CHECK (num_nonnulls(answer_ref,choice,answered_by,position) IN (0,4))
);
CREATE UNIQUE INDEX stage_terminal_hold_attempt
  ON mission_control.stage_request(run_id,address,attempt) WHERE request_kind='terminal_hold';
