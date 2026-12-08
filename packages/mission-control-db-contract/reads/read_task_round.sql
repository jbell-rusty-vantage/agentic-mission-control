-- 14 §8. Resolve the immutable packet under the presenting reviewer's current rights.
-- parameters: run_id uuid, address text, round integer, actor uuid
SELECT display->'packet' AS packet,display->>'packet_hash' AS packet_hash
FROM (SELECT mission_control.review_packet_for($1::uuid,$2::text,$3::integer,$4::uuid) display) d
WHERE display IS NOT NULL
