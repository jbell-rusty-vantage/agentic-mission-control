-- 04-launch, section 8, Function `put_principal(p_id uuid, p_tenant uuid, p_kind text, p_issuer text,
-- p_subject text, p_expires_at timestamptz) -> uuid`: installation-scoped; the installer writes one principal
-- (`written_by` `installer`). Idempotent on p_id: a second call with the same values writes nothing.
CREATE FUNCTION mission_control.put_principal(p_id uuid, p_tenant uuid, p_kind text, p_issuer text, p_subject text, p_expires_at timestamptz) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.principal%ROWTYPE;
  v_other uuid;
BEGIN
  -- Guard 1.
  IF p_id IS NULL OR p_tenant IS NULL OR p_kind IS NULL OR p_issuer IS NULL OR p_subject IS NULL
     OR p_issuer = '' OR p_subject = '' OR char_length(p_subject) > 255 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_invalid',
      DETAIL = json_build_object('id', p_id, 'tenant', p_tenant)::text;
  END IF;
  -- Guard 2: a `run` row is written only by decide_launch.
  IF p_kind NOT IN ('person', 'agent', 'service') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_kind_refused',
      DETAIL = json_build_object('id', p_id, 'kind', p_kind)::text;
  END IF;
  -- Guard 3.
  IF NOT EXISTS (SELECT 1 FROM mission_control.tenant WHERE id = p_tenant) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'tenant_unknown',
      DETAIL = json_build_object('tenant', p_tenant)::text;
  END IF;
  -- Guard 4.
  SELECT * INTO v_row FROM mission_control.principal WHERE id = p_id;
  IF FOUND AND (v_row.tenant_id <> p_tenant OR v_row.kind <> p_kind OR v_row.issuer <> p_issuer
                OR v_row.issuer_subject <> p_subject OR v_row.expires_at IS DISTINCT FROM p_expires_at) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_id_taken',
      DETAIL = json_build_object('id', p_id)::text;
  END IF;
  -- Guard 5.
  SELECT id INTO v_other FROM mission_control.principal
  WHERE issuer = p_issuer AND issuer_subject = p_subject AND id <> p_id;
  IF v_other IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_subject_taken',
      DETAIL = json_build_object('id', p_id, 'issuer', p_issuer, 'subject', p_subject)::text;
  END IF;
  -- Writes: one row; when a row with p_id and the same values exists, nothing.
  -- reading: a concurrent first call can insert between guard 4 and here; its unique violation is judged again
  -- against the committed row: the same values write nothing and return p_id (04's idempotency); another
  -- row with p_id is principal_id_taken, another id with (p_issuer, p_subject) principal_subject_taken
  IF v_row.id IS NULL THEN
    BEGIN
      INSERT INTO mission_control.principal (id, tenant_id, kind, issuer, issuer_subject, expires_at, written_by, created_at)
      VALUES (p_id, p_tenant, p_kind, p_issuer, p_subject, p_expires_at, 'installer', now());
    EXCEPTION WHEN unique_violation THEN
      SELECT * INTO v_row FROM mission_control.principal WHERE id = p_id;
      IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_subject_taken',
          DETAIL = json_build_object('id', p_id, 'issuer', p_issuer, 'subject', p_subject)::text;
      END IF;
      IF v_row.tenant_id <> p_tenant OR v_row.kind <> p_kind OR v_row.issuer <> p_issuer
         OR v_row.issuer_subject <> p_subject OR v_row.expires_at IS DISTINCT FROM p_expires_at THEN
        RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'principal_id_taken',
          DETAIL = json_build_object('id', p_id)::text;
      END IF;
    END;
  END IF;
  RETURN p_id;
END
$$;
