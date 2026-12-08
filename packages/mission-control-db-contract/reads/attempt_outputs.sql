-- 07-record, section 8, Read `attempt_outputs.sql`: for each output name of the attempt's `closed` `output_submitted` entries in every session of the attempt, the row with the largest position.
-- parameters: run_id uuid, unit_address text, attempt integer
SELECT DISTINCT ON (e.facts ->> 'name')
       (e.facts ->> 'name')::text AS name,
       e.body_hash AS hash,
       e.body_size AS size,
       e.body_media_type AS media_type,
       (e.facts -> 'facts')::jsonb AS facts,
       rev.revision_id::text AS revision_id,
       rev.revision AS revision
FROM mission_control.entry AS e
LEFT JOIN mission_control.output_revision rev ON rev.revision_id = e.id
WHERE e.run_id = $1::uuid
  AND e.unit_address = $2::text
  AND e.attempt = $3::integer
  AND e.kind = 'output_submitted'
  AND e.state = 'closed'
ORDER BY e.facts ->> 'name', e.position DESC NULLS LAST
