-- 01-architecture, section 8, Function `create_tenant(p_id uuid, p_application text, p_slug text) -> uuid`:
-- writes one tenant. Idempotent on (application, slug): a second call returns the id of the row that
-- exists, whatever p_id it was given.
-- reading: guards 1 and 2 name no code; 01 8 says "Every guard of a contract function raises a SQLSTATE of the
-- class MC", so both raise MC003 tenant_invalid (MC001 is tenant_unbound, MC002 tenant_id_taken); 01's
-- BUILD-QUESTIONS.md, entry 1.
CREATE FUNCTION mission_control.create_tenant(p_id uuid, p_application text, p_slug text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_id uuid;
BEGIN
  -- guard 1: not null
  IF p_id IS NULL OR p_application IS NULL OR p_slug IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC003', MESSAGE = 'tenant_invalid',
      DETAIL = json_build_object('guard', 1, 'id', p_id, 'application', p_application, 'slug', p_slug)::text;
  END IF;
  -- guard 2: the patterns
  IF p_application !~ '^[a-z][a-z0-9-]{0,31}$' OR p_slug !~ '^[a-z][a-z0-9-]{0,62}$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC003', MESSAGE = 'tenant_invalid',
      DETAIL = json_build_object('guard', 2, 'application', p_application, 'slug', p_slug)::text;
  END IF;
  -- guard 3: an id taken by another (application, slug)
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
