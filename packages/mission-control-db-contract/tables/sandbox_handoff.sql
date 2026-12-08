CREATE TABLE mission_control.sandbox_handoff (
 tenant_id uuid NOT NULL, id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES mission_control.run(id),
 address text NOT NULL, attempt integer NOT NULL, generation integer NOT NULL, sandbox uuid NOT NULL,
 actor uuid NOT NULL, pause_ref text NOT NULL, pause_prefix text NOT NULL, initial_epoch integer NOT NULL,
 phase text NOT NULL, begin_position bigint NOT NULL, end_position bigint,
 before_hash text NOT NULL, after_hash text, return_act uuid, file_name text, file_hash text,
 addition_id uuid NOT NULL DEFAULT gen_random_uuid(), addition_position bigint, resume_position bigint
);
CREATE UNIQUE INDEX sandbox_single_handoff ON mission_control.sandbox_handoff(sandbox)
 WHERE phase NOT IN ('agent_in_control','closed');
