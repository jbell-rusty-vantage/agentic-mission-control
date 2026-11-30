-- 01-architecture, section 8, Table `tenant`: one row for each tenant of the installation.
CREATE TABLE mission_control.tenant (
  id uuid NOT NULL,
  application text NOT NULL CHECK (application ~ '^[a-z][a-z0-9-]{0,31}$'),
  slug text NOT NULL CHECK (slug ~ '^[a-z][a-z0-9-]{0,62}$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (application, slug)
);
