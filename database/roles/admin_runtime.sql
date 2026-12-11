-- Apply after 0010. The target must be a restricted login without ownership or BYPASSRLS.
SET search_path TO recruitment, pg_catalog;
GRANT USAGE ON SCHEMA recruitment TO :"admin_role";
GRANT EXECUTE ON FUNCTION org_admin(text,bigint),admin_member_user(text,bigint,text) TO :"admin_role";
GRANT SELECT (org_id,id) ON jobs TO :"admin_role";
GRANT SELECT (org_id,user_id,role,active), INSERT (org_id,user_id,role,active), UPDATE (role,active)
  ON org_memberships TO :"admin_role";
GRANT SELECT, INSERT (org_id,job_id,user_id), UPDATE (revoked_at) ON job_hr_grants TO :"admin_role";
GRANT SELECT (org_id,id,provider,external_key,active), INSERT (org_id,provider,external_key,credential_ref), UPDATE (active)
  ON communication_accounts TO :"admin_role";
GRANT SELECT, INSERT ON admin_command_receipts TO :"admin_role";
GRANT SELECT (org_id,id,candidate_id,job_id,status,requested_at,requested_by,completed_at,result_summary)
  ON data_erasure_requests TO :"admin_role";
GRANT EXECUTE ON FUNCTION admin_retention_candidates(text,bigint,integer,bigint,integer),
  admin_retention_candidates_with_source(text,bigint,integer,bigint,integer),
  admin_retention_request(text,bigint,bigint,integer,text,text) TO :"admin_role";
GRANT INSERT (org_id,job_id,actor_kind,actor_user_id,object_type,object_ref,action,reason,before_values,after_values)
  ON audit_logs TO :"admin_role";
