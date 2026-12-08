-- One chapter 14 task and one durable release for a parked session's USD wind-down.
CREATE TABLE mission_control.budget_waiter (
  tenant_id uuid NOT NULL, task uuid PRIMARY KEY REFERENCES mission_control.stage_request(request_ref),
  origin uuid NOT NULL UNIQUE, run_id uuid NOT NULL, address text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, wait_id text NOT NULL, generation integer NOT NULL CHECK(generation>0),
  display jsonb NOT NULL, display_hash text NOT NULL, expires_at timestamptz NOT NULL,
  state text NOT NULL CHECK(state IN ('parked','released','consumed','stopped','expired','replaced')),
  opened bigint NOT NULL, wake bigint, consumed bigint, signed_request text,
  UNIQUE(run_id,address,attempt,session,wait_id), UNIQUE(run_id,address,attempt,generation),
  FOREIGN KEY(run_id,address,attempt) REFERENCES mission_control.unit_attempt(run_id,address,attempt)
);
