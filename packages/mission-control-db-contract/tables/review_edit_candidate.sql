CREATE TABLE mission_control.review_edit_candidate(
 tenant_id uuid NOT NULL,id uuid PRIMARY KEY DEFAULT gen_random_uuid(),run_id uuid NOT NULL REFERENCES mission_control.run(id),
 address text NOT NULL,round integer NOT NULL, actor uuid NOT NULL,parent uuid NOT NULL REFERENCES mission_control.output_revision(revision_id),
 hash text NOT NULL,size bigint NOT NULL,contract_hash text NOT NULL,
 UNIQUE(run_id,address,round,actor,parent,hash)
);
