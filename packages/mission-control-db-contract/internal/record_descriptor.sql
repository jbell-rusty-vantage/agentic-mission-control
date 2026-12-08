-- Record-safe entry metadata at the instant of opening, closing or abandonment.
CREATE FUNCTION mission_control.record_descriptor(p_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT jsonb_strip_nulls(jsonb_build_object(
    'entry_id',p_entry.id,'address',p_entry.address || '/entry:' || p_entry.seq,
    'unit',p_entry.unit_address,'attempt',p_entry.attempt,'session',p_entry.session,
    'kind',p_entry.kind,'state',p_entry.state,'reopened',p_entry.reopened,
    'at',p_entry.time,'cause',p_entry.cause,'after_point',p_entry.after_point,
    'step',p_entry.facts->'step','call_id',p_entry.facts->'call_id',
    'tool',p_entry.facts->'tool','status',p_entry.facts->'status',
    'generation',p_entry.session,'class',p_entry.data_class,'terms',p_entry.terms,
    'abandoned_reason',p_entry.abandoned_reason)) FROM entry p_entry WHERE id=p_id AND tenant_id=current_tenant()
$$;
