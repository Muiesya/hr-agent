SET search_path TO recruitment, pg_catalog;
GRANT EXECUTE ON FUNCTION active_org_member(text,bigint,text) TO :"intake_role";
GRANT SELECT, INSERT, UPDATE (revoked_at) ON auth_sessions TO :"intake_role";
