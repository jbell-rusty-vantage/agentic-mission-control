-- One originating action gets one stable external target key across fork selections.
CREATE TABLE mission_control.effect_invocation(
 tenant_id uuid NOT NULL, key uuid PRIMARY KEY DEFAULT gen_random_uuid(), origin uuid NOT NULL, address text NOT NULL,
 run_id uuid NOT NULL REFERENCES mission_control.run(id), attempt integer NOT NULL, target text NOT NULL,
 input_hash text NOT NULL, plan_hash text NOT NULL, confirmed jsonb, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,origin,address,target)
);
