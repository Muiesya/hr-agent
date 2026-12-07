-- Apply with a database owner after creating a dedicated login role.
-- psql -v intake_role=hr_agent_intake -f database/roles/intake_runtime.sql
SET search_path TO recruitment, pg_catalog;
GRANT USAGE ON SCHEMA recruitment TO :"intake_role";
GRANT EXECUTE ON FUNCTION intake_job_hr(text,bigint,bigint) TO :"intake_role";
GRANT SELECT ON jobs, intake_batches, intake_files, candidate_sources, candidates,
  candidate_identity_keys, resumes, applications, application_resumes, candidate_merge_events TO :"intake_role";
GRANT INSERT ON intake_batches, intake_files, candidates, candidate_identity_keys,
  candidate_sources, resumes, applications, application_resumes, candidate_processing_records,
  candidate_merge_events TO :"intake_role";
GRANT UPDATE ON intake_batches, intake_files TO :"intake_role";
GRANT UPDATE (canonical_candidate_id) ON candidates TO :"intake_role";
