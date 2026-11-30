-- 01-architecture, section 8, Function `create_tenant(p_id uuid, p_application text, p_slug text) -> uuid`:
-- writes one tenant. Idempotent on (application, slug): a second call returns the id of the row that
-- exists, whatever p_id it was given. Guards 1 and 2 raise PostgreSQL's own errors, since 01 names no
-- code for them (01's BUILD-QUESTIONS.md, entry 1); guard 3 raises tenant_id_taken.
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
