-- 07-record, section 8, Read `unit_entries.sql`: at most $4 rows of the run whose `address` is $2 or starts with $2 || '/', with `position` above $3, in position order.
-- parameters: run_id uuid, address_prefix text, after_position bigint, limit integer
SELECT e.run_id, e.unit_address, e.attempt, e.session, e.sub, e.address, e.seq, e.key, e.position, e.kind,
       e.kind_version, e.state, e.time, e.actor, e.facts, e.body_hash, e.body_size, e.body_media_type,
       e.body_inline, e.excerpt, e.not_kept, e.uses, e.after_point, e.cause, e.trust, e.data_class, e.level,
       e.level_note, e.terms, e.filled_in, e.reopened, e.abandoned_reason, e.recorded_at,
       (CASE WHEN e.body_hash IS NULL THEN NULL
             WHEN e.not_kept THEN 'not_kept'
             WHEN e.body_inline IS NOT NULL THEN 'present'
             ELSE coalesce(b.state, 'lost') END)::text AS body_state
FROM mission_control.entry AS e
LEFT JOIN mission_control.blob AS b ON b.tenant_id = e.tenant_id AND b.hash = e.body_hash
WHERE e.run_id = $1::uuid AND e.kind <> 'reasoning' AND e.data_class IS NULL AND e.terms IS NULL
  AND ($2::text = '' OR e.address = $2::text OR starts_with(e.address, $2::text || '/'))
  AND ($3::bigint IS NULL OR e.position > $3::bigint)
ORDER BY e.position
LIMIT $4::integer
