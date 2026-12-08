-- 13 §5.1: resolve the confirmed review invitation without revealing an unauthorized prior act.
CREATE FUNCTION mission_control.inspect_output_edit(p_request uuid,p_actor uuid,p_parent uuid,p_hash text)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT CASE WHEN ed.request_ref IS NOT NULL THEN
      CASE WHEN ed.actor=p_actor AND ed.parent=p_parent AND ed.argument_hash=p_hash THEN ed.reply || jsonb_build_object('wake_scope',u.scope)
           ELSE jsonb_build_object('state','operation_conflict') END
    WHEN q.choice IS DISTINCT FROM ('edit:'||p_parent::text||':'||p_hash) OR r.revision_id IS NULL
      THEN jsonb_build_object('state','not_approved')
    ELSE jsonb_build_object('state','approved','run_id',q.run_id,'address',r.address,'attempt',r.attempt,
           'output',r.output,'configuration_hash',a.configuration_hash,'contract_hash',r.contract_hash,
           'media_type',r.media_type,'scope',u.scope,'stated',r.stated-'assessment')
    END
  FROM stage_request q JOIN principal p ON p.id=q.reviewer AND p.kind='person' AND p.revoked_at IS NULL
    AND (p.expires_at IS NULL OR p.expires_at>now())
  LEFT JOIN output_edit ed ON ed.request_ref=q.request_ref
  LEFT JOIN output_revision r ON r.revision_id=p_parent AND r.run_id=q.run_id
  LEFT JOIN unit_attempt a ON (a.run_id,a.address,a.attempt)=(r.run_id,r.address,r.attempt)
  LEFT JOIN unit u ON (u.run_id,u.address)=(r.run_id,r.address)
  WHERE q.tenant_id=current_tenant() AND q.request_ref=p_request AND q.reviewer=p_actor
    AND q.answered_by=p_actor AND q.answer_ref IS NOT NULL
$$;
