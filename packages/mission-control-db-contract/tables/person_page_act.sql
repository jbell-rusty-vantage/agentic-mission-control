CREATE TABLE mission_control.person_page_act (
  tenant_id uuid NOT NULL,
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  person uuid NOT NULL REFERENCES mission_control.principal(id),
  creator uuid NOT NULL REFERENCES mission_control.principal(id),
  request_id text NOT NULL,
  operation text NOT NULL,
  fields jsonb NOT NULL CHECK(jsonb_typeof(fields)='object' AND octet_length(fields::text)<=65536),
  expires_at timestamptz NOT NULL DEFAULT (now()+interval '24 hours'),
  passkey uuid REFERENCES mission_control.person_passkey(id),
  reply jsonb,
  UNIQUE(tenant_id,creator,request_id)
);
