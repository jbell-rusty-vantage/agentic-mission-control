-- The zero mark supplies a private salt. Only the random cursor leaves this store.
CREATE TABLE mission_control.subscription_mark (
  tenant_id uuid NOT NULL,
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  reader uuid NOT NULL REFERENCES mission_control.principal(id),
  audience bytea NOT NULL CHECK (octet_length(audience)=32),
  salt uuid NOT NULL DEFAULT gen_random_uuid(),
  visible bigint NOT NULL CHECK (visible>=0),
  position bigint NOT NULL CHECK (position>=0),
  issued_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL DEFAULT now()+interval '24 hours',
  UNIQUE(tenant_id,run_id,reader,audience,visible)
);
