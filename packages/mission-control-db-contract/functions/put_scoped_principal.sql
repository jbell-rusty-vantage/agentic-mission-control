-- Installer-owned operation and catalog grants are immutable for each scoped agent identity. A scoped person
-- holds only catalog operations and names its items; an agent installed with a tool profile may hold no
-- catalog-item limit (NULL items), and then sees its tenant's catalog.
CREATE FUNCTION mission_control.put_scoped_principal(p_id uuid, p_tenant uuid, p_kind text, p_issuer text, p_subject text, p_operations text[], p_items text[]) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  existing mission_control.principal%ROWTYPE;
BEGIN
  IF p_kind NOT IN ('agent', 'person') OR p_kind IS NULL
     OR (p_kind = 'person' AND NOT p_operations <@ ARRAY['catalog_put','catalog_show','catalog_list'])
     OR p_operations IS NULL OR (p_items IS NULL AND p_kind <> 'agent') OR cardinality(p_operations) = 0
     OR EXISTS (SELECT FROM unnest(p_operations) op WHERE op IS NULL OR op !~ '^[a-z][a-z0-9_]*$')
     OR EXISTS (SELECT FROM unnest(p_items) it WHERE it IS NULL OR it !~ '^[a-z_]+:[a-z0-9][a-z0-9_-]{0,127}$') THEN
    RAISE EXCEPTION 'Invalid scoped agent grant';
  END IF;
  -- Serialize installation with other principal inserts even before the row exists.
  LOCK TABLE mission_control.principal IN SHARE ROW EXCLUSIVE MODE;
  SELECT * INTO existing FROM mission_control.principal WHERE id = p_id;
  IF FOUND AND (existing.operations IS DISTINCT FROM p_operations OR existing.catalog_items IS DISTINCT FROM p_items) THEN
    RAISE EXCEPTION 'Agent exists with different grants';
  END IF;
  PERFORM mission_control.put_principal(p_id, p_tenant, p_kind, p_issuer, p_subject, NULL);
  UPDATE mission_control.principal SET operations = p_operations, catalog_items = p_items WHERE id = p_id;
  RETURN p_id;
END
$$;
