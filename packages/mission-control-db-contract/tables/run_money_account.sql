-- 15 §8. One carved-out USD allocation for a real consuming run.
CREATE TABLE mission_control.run_money_account (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  payer uuid NOT NULL,
  maximum_usd numeric(18,6) NOT NULL CHECK(maximum_usd >= 0),
  version bigint NOT NULL CHECK(version > 0),
  PRIMARY KEY(tenant_id,run_id),
  FOREIGN KEY (tenant_id,payer) REFERENCES mission_control.sponsor_money_account(tenant_id,payer)
);
