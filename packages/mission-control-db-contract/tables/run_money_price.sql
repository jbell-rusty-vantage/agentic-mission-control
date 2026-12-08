-- 15 §8. The price binding observed during admission stays with late usage.
CREATE TABLE mission_control.run_money_price (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  payer uuid NOT NULL,
  policy_version bigint NOT NULL,
  price_ref text NOT NULL,
  usd_per_token numeric(18,8) NOT NULL,
  PRIMARY KEY(tenant_id,run_id),
  FOREIGN KEY(tenant_id,run_id) REFERENCES mission_control.run_money_account(tenant_id,run_id)
);
