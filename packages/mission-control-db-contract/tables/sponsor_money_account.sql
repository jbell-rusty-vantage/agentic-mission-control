-- 15 §8. The sponsor's shared, versioned USD policy, including its pinned fixture price.
CREATE TABLE mission_control.sponsor_money_account (
  tenant_id uuid NOT NULL,
  payer uuid NOT NULL REFERENCES mission_control.principal(id),
  maximum_usd numeric(18,6) NOT NULL CHECK(maximum_usd >= 0),
  price_ref text NOT NULL,
  usd_per_token numeric(18,8) NOT NULL CHECK(usd_per_token >= 0),
  version bigint NOT NULL CHECK(version > 0),
  posting_watermark bigint NOT NULL DEFAULT 0,
  PRIMARY KEY(tenant_id,payer)
);
