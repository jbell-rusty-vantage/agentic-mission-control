-- The schema mission_control, in the order of the cut (02, section 8).
-- role: mc_owner
CREATE FUNCTION mission_control.current_tenant() RETURNS uuid
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_setting text := current_setting('mc.tenant_id', true);
BEGIN
  IF v_setting IS NULL OR v_setting = '' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC001', MESSAGE = 'tenant_unbound', DETAIL = '{}';
  END IF;
  RETURN v_setting::uuid;
END
$$;
-- role: mc_owner
REVOKE EXECUTE ON FUNCTION mission_control.current_tenant FROM PUBLIC;
-- role: mc_owner
CREATE TABLE mission_control.tenant (
  id uuid NOT NULL,
  application text NOT NULL CHECK (application ~ '^[a-z][a-z0-9-]{0,31}$'),
  slug text NOT NULL CHECK (slug ~ '^[a-z][a-z0-9-]{0,62}$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id),
  UNIQUE (application, slug)
);
-- role: mc_owner
ALTER TABLE mission_control.tenant ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.tenant FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.tenant FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress
  USING (id = mission_control.current_tenant())
  WITH CHECK (id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.tenant FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.lock (
  tenant_id uuid NOT NULL,
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  entries jsonb NOT NULL CHECK (jsonb_typeof(entries) = 'object'),
  written_by text NOT NULL CHECK (written_by IN ('draft_check', 'unattended_start')),
  subject_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, hash),
  CONSTRAINT lock_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES mission_control.tenant (id)
);
-- role: mc_owner
ALTER TABLE mission_control.lock ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.lock FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY tenant_isolation ON mission_control.lock FOR ALL
  TO mc_owner, mc_api, mc_decider, mc_unit, mc_dispatcher, mc_views, mc_drainer, mc_ingress
  USING (tenant_id = mission_control.current_tenant())
  WITH CHECK (tenant_id = mission_control.current_tenant());
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.lock FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE TABLE mission_control.work_capacity (
  id uuid NOT NULL,
  PRIMARY KEY (id)
);
-- role: mc_owner
ALTER TABLE mission_control.work_capacity ENABLE ROW LEVEL SECURITY;
-- role: mc_owner
ALTER TABLE mission_control.work_capacity FORCE ROW LEVEL SECURITY;
-- role: mc_owner
CREATE POLICY installation_scope ON mission_control.work_capacity FOR ALL
  TO mc_installation
  USING (true) WITH CHECK (true);
-- role: mc_owner
CREATE POLICY extra_reader ON mission_control.work_capacity FOR SELECT
  TO mc_installation
  USING (true);
-- role: mc_installation
CREATE FUNCTION mission_control.contract_version() RETURNS text
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  RETURN '1.0.0';
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.contract_version FROM PUBLIC;
-- role: mc_installation
CREATE FUNCTION mission_control.create_tenant(p_id uuid, p_application text, p_slug text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_id uuid;
BEGIN
  IF p_id IS NULL OR p_application IS NULL OR p_slug IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'not_null_violation',
      MESSAGE = 'create_tenant: p_id, p_application and p_slug must not be null';
  END IF;
  IF p_application !~ '^[a-z][a-z0-9-]{0,31}$' OR p_slug !~ '^[a-z][a-z0-9-]{0,62}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'check_violation',
      MESSAGE = 'create_tenant: p_application or p_slug does not match its pattern';
  END IF;
  IF EXISTS (
    SELECT 1 FROM mission_control.tenant
    WHERE id = p_id AND (application <> p_application OR slug <> p_slug)
  ) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC002', MESSAGE = 'tenant_id_taken',
      DETAIL = json_build_object('id', p_id)::text;
  END IF;
  INSERT INTO mission_control.tenant (id, application, slug)
  VALUES (p_id, p_application, p_slug)
  ON CONFLICT (application, slug) DO NOTHING
  RETURNING id INTO v_id;
  IF v_id IS NULL THEN
    SELECT id INTO v_id FROM mission_control.tenant
    WHERE application = p_application AND slug = p_slug;
  END IF;
  RETURN v_id;
END
$$;
-- role: mc_installation
REVOKE EXECUTE ON FUNCTION mission_control.create_tenant FROM PUBLIC;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_api;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_api;
-- role: mc_owner
GRANT SELECT ON mission_control.lock TO mc_api;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_decider;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_decider;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_unit;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_unit;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_dispatcher;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_dispatcher;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_views;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_views;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_drainer;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_drainer;
-- role: mc_installation
GRANT EXECUTE ON FUNCTION mission_control.contract_version TO mc_ingress;
-- role: mc_owner
GRANT EXECUTE ON FUNCTION mission_control.current_tenant TO mc_ingress;
-- role: mc_owner
GRANT INSERT, SELECT ON mission_control.tenant TO mc_installation;
