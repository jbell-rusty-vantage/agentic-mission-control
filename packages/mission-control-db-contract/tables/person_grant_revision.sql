-- An offline installation change preserves the exact prior and successor grants.
CREATE TABLE mission_control.person_grant_revision (
 tenant_id uuid NOT NULL, person uuid NOT NULL REFERENCES mission_control.principal(id),
 revision bigint GENERATED ALWAYS AS IDENTITY, old_operations text[] NOT NULL,
 new_operations text[] NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (tenant_id,person,revision)
);
