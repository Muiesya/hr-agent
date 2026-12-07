-- Add to the runtime role after applying 0004_routing.sql.
SET search_path TO recruitment, pg_catalog;
GRANT SELECT, INSERT ON routing_decisions,routing_evidence TO :"intake_role";
GRANT INSERT ON verification_requests TO :"intake_role";
GRANT UPDATE (status) ON verification_requests TO :"intake_role";
GRANT UPDATE (active_routing_id,revision) ON applications TO :"intake_role";
