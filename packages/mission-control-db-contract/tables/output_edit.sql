-- 13 §5.1: one confirmed person act consumes one reviewed, versioned invitation.
CREATE TABLE mission_control.output_edit (
  tenant_id uuid NOT NULL, request_ref uuid PRIMARY KEY REFERENCES mission_control.stage_request(request_ref),
  actor uuid NOT NULL REFERENCES mission_control.principal(id),
  parent uuid NOT NULL REFERENCES mission_control.output_revision(revision_id),
  revision_id uuid NOT NULL UNIQUE REFERENCES mission_control.output_revision(revision_id),
  argument_hash text NOT NULL, reply jsonb NOT NULL
);
