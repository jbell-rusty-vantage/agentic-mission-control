-- 21-search-navigation-and-authoring, scoped component projection.
CREATE TABLE mission_control.catalog_projection (
  tenant_id uuid NOT NULL,
  ref text NOT NULL,
  hash text NOT NULL,
  definitions_hash text,
  entries jsonb NOT NULL CHECK (jsonb_typeof(entries) = 'array'),
  PRIMARY KEY (tenant_id, ref),
  FOREIGN KEY (tenant_id, ref) REFERENCES mission_control.catalog_item (tenant_id, ref)
);
