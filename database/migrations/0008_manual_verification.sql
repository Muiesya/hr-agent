BEGIN;
SET LOCAL search_path TO recruitment, pg_catalog;

ALTER TABLE verification_requests
  ADD COLUMN resolution_note text,
  ADD COLUMN resolved_at timestamptz,
  ADD COLUMN resolved_by bigint,
  ADD CONSTRAINT verification_resolution_member_fk
    FOREIGN KEY (org_id, resolved_by) REFERENCES org_memberships(org_id, user_id),
  ADD CONSTRAINT verification_resolution_metadata_check CHECK (
    num_nonnulls(resolution_note, resolved_at, resolved_by) = 0 OR
    (num_nonnulls(resolution_note, resolved_at, resolved_by) = 3
      AND status IN ('declined', 'expired')
      AND length(resolution_note) <= 2000 AND resolution_note ~ '[^[:space:]]')
  );

COMMIT;
