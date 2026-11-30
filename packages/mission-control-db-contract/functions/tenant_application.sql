-- 07-record, section 8, Function `tenant_application(p_tenant_id uuid) -> text`: installation-scoped, owned
-- by mc_installation: the tenant's `application`, which Blob custody needs for the key of an object (R-07-38)
-- and for 01's `Scope`, given only the tenant. A read.
CREATE FUNCTION mission_control.tenant_application(p_tenant_id uuid) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_application text;
BEGIN
  SELECT application INTO v_application FROM tenant WHERE id = p_tenant_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC712', MESSAGE = 'TENANT_UNKNOWN',
      DETAIL = json_build_object('tenant_id', p_tenant_id)::text;
  END IF;
  RETURN v_application;
END
$$;
