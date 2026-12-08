-- Inputs and results are immutable custody refs. Settlement belongs to the exchange.
CREATE TABLE mission_control.subagent_exchange (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, parent text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, name text NOT NULL, number integer NOT NULL, request_hash text NOT NULL,
  reply_kind text CHECK(reply_kind IN ('report','question','interrupted','closed','fault')),
  reply_hash text, delivered bigint, consumed text,
  PRIMARY KEY(run_id,parent,attempt,session,name,number),
  FOREIGN KEY(run_id,parent,attempt,session,name)
    REFERENCES mission_control.subagent_session(run_id,parent,attempt,session,name)
);
