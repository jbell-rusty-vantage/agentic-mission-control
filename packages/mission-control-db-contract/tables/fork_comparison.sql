CREATE TABLE mission_control.fork_comparison(
 tenant_id uuid NOT NULL,id uuid PRIMARY KEY DEFAULT gen_random_uuid(),group_id uuid NOT NULL REFERENCES mission_control.fork_group(id),
 left_run uuid NOT NULL,right_run uuid NOT NULL, snapshot jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
