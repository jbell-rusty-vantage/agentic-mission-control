CREATE TABLE mission_control.fork_line(
 tenant_id uuid NOT NULL, run_id uuid PRIMARY KEY REFERENCES mission_control.run(id),
 group_id uuid NOT NULL REFERENCES mission_control.fork_group(id), name text NOT NULL, allocation_usd numeric(18,6) NOT NULL,
 point_copy jsonb NOT NULL, UNIQUE(group_id,name)
);
