-- 04-launch, section 8, Function `find_principal(p_issuer text, p_subject text) -> TABLE (id uuid, kind text,
-- tenant_id uuid, application text, revoked boolean)`: installation-scoped; the principal of an issuer and an
-- issuer subject, with its tenant's application, an expired row returned as revoked. No guard: an unknown pair
-- or a null argument returns no row.
CREATE FUNCTION mission_control.find_principal(p_issuer text, p_subject text)
RETURNS TABLE (id uuid, kind text, tenant_id uuid, application text, revoked boolean, operations text[])
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
#variable_conflict use_column
BEGIN
  RETURN QUERY
  SELECT p.id, p.kind, p.tenant_id, t.application,
         (p.revoked_at IS NOT NULL OR (p.expires_at IS NOT NULL AND p.expires_at <= now())), p.operations
  FROM mission_control.principal p
  JOIN mission_control.tenant t ON t.id = p.tenant_id
  WHERE p.issuer = p_issuer AND p.issuer_subject = p_subject;
END
$$;
