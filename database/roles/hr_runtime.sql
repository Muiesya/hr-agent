-- Add to the runtime role after applying 0005_hr_workbench.sql.
SET search_path TO recruitment, pg_catalog;
GRANT SELECT, INSERT ON evaluation_reviews, evaluation_review_scores, recommendation_batches,
  recommendation_items, application_decisions, audit_logs TO :"intake_role";
GRANT INSERT ON hr_feedback_events TO :"intake_role";
GRANT SELECT ON hr_preference_profiles, hr_preference_weights TO :"intake_role";
GRANT UPDATE (withdrawn_at, withdrawal_key, withdrawal_fingerprint, revision)
  ON applications TO :"intake_role";
