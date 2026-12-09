-- 21-search-navigation-and-authoring, the search index (owner, 2026-12-09): one row for each
-- searchable thing of an immutable item version (the item, a tool, a file, a stage, an example, a
-- feature, a capability). Derived: rebuilt from the item by index_catalog_search, never edited.
CREATE TABLE mission_control.catalog_search_doc (
  tenant_id uuid NOT NULL,
  doc_ref text NOT NULL CHECK (char_length(doc_ref) BETWEEN 1 AND 600),
  item_ref text NOT NULL,
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  definitions_hash text CHECK (definitions_hash ~ '^sha256:[0-9a-f]{64}$'),
  parent_ref text,
  family text NOT NULL CHECK (family IN ('component', 'tool', 'capability', 'workflow', 'example')),
  kind text NOT NULL CHECK (kind ~ '^[a-z][a-z0-9_]{0,63}$'),
  title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 300),
  summary text NOT NULL CHECK (char_length(summary) <= 2000),
  body text NOT NULL CHECK (octet_length(body) <= 1048576),
  keywords text NOT NULL CHECK (char_length(keywords) <= 4000),
  facets jsonb NOT NULL CHECK (jsonb_typeof(facets) = 'object'),
  terms tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english'::regconfig, title), 'A')
    || setweight(to_tsvector('english'::regconfig, summary), 'B')
    || setweight(to_tsvector('english'::regconfig, left(body, 200000)), 'C')
    || setweight(to_tsvector('english'::regconfig, keywords), 'D')
  ) STORED,
  CHECK (doc_ref = item_ref OR starts_with(doc_ref, item_ref || '#')),
  CHECK ((parent_ref IS NULL) = (doc_ref = item_ref)),
  PRIMARY KEY (tenant_id, doc_ref),
  FOREIGN KEY (tenant_id, item_ref) REFERENCES mission_control.catalog_item (tenant_id, ref)
);
CREATE INDEX catalog_search_doc_terms_idx ON mission_control.catalog_search_doc USING gin (terms);
CREATE INDEX catalog_search_doc_item_idx ON mission_control.catalog_search_doc (tenant_id, item_ref);
CREATE INDEX catalog_search_doc_parent_idx ON mission_control.catalog_search_doc (tenant_id, parent_ref);
CREATE INDEX catalog_search_doc_facets_idx ON mission_control.catalog_search_doc USING gin (facets jsonb_path_ops);
