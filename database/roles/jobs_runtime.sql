-- Add to the runtime role after applying 0007_job_entry_points.sql.
SET search_path TO recruitment, pg_catalog;
GRANT EXECUTE ON FUNCTION job_creator(text,bigint) TO :"intake_role";
GRANT SELECT, INSERT ON job_hr_grants TO :"intake_role";
GRANT INSERT ON jobs,job_versions,job_requirements,job_evaluation_dimensions TO :"intake_role";
GRANT UPDATE (status) ON jobs TO :"intake_role";
GRANT UPDATE (published_at) ON job_versions TO :"intake_role";
GRANT SELECT, INSERT, UPDATE (name,description,requirements,dimensions,version,active,
  deactivation_key,deactivation_fingerprint,updated_at) ON job_rule_templates TO :"intake_role";
