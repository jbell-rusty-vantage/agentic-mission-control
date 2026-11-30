-- 01-architecture, section 8, Function `current_tenant() -> uuid`: the tenant the transaction is bound
-- to, and the only reader of the setting mc.tenant_id.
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
