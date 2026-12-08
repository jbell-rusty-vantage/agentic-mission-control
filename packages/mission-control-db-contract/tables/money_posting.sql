-- 15 §8. Each authoritative provider or supplier usage receipt is posted once per payer.
CREATE TABLE mission_control.money_posting (
  tenant_id uuid NOT NULL,
  payer uuid NOT NULL,
  run_id uuid NOT NULL,
  source text NOT NULL,
  receipt text NOT NULL,
  unit_address text NOT NULL,
  attempt integer NOT NULL,
  position bigint NOT NULL,
  watermark bigint NOT NULL CHECK(watermark > 0),
  price_ref text NOT NULL,
  quantity numeric(18,6) NOT NULL CHECK(quantity >= 0),
  amount_usd numeric(18,6) NOT NULL CHECK(amount_usd >= 0),
  PRIMARY KEY(tenant_id,payer,source,receipt),
  UNIQUE(tenant_id,payer,watermark),
  FOREIGN KEY(tenant_id,run_id) REFERENCES mission_control.run_money_account(tenant_id,run_id)
);
