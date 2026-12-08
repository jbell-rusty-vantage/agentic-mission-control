-- Each person-approved result freezes one immutable reviewed selection per destination.
CREATE TABLE mission_control.export_selection (
 tenant_id uuid NOT NULL, seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 run_id uuid NOT NULL REFERENCES mission_control.run(id), workflow_id uuid NOT NULL,
 export_name text NOT NULL, target text NOT NULL, pin text NOT NULL,
 effect text NOT NULL, effect_hash text NOT NULL, revision_id uuid NOT NULL REFERENCES mission_control.output_revision(revision_id),
 origin_revision_id uuid NOT NULL REFERENCES mission_control.output_revision(revision_id),
 claims_id uuid REFERENCES mission_control.output_revision(revision_id),
 terminal_position bigint NOT NULL, sponsor_id uuid NOT NULL, guards jsonb NOT NULL,
 hash text NOT NULL, changed boolean NOT NULL,
 UNIQUE(tenant_id,run_id,export_name,target)
);
CREATE INDEX export_selection_previous ON mission_control.export_selection(tenant_id,workflow_id,export_name,target,pin,seq DESC);
