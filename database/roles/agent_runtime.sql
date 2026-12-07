-- Add to the runtime role after applying 0006_agent_tasks.sql.
SET search_path TO recruitment, pg_catalog;
GRANT SELECT ON communication_accounts, communication_threads, communication_messages,
  outbound_actions, outbound_approvals, agent_tasks, agent_task_steps, hr_command_receipts TO :"intake_role";
GRANT SELECT(org_id,user_id,role,active) ON org_memberships TO :"intake_role";
GRANT INSERT ON communication_threads, communication_messages, outbound_actions, outbound_approvals,
  agent_tasks, agent_task_steps, hr_command_receipts, verification_responses TO :"intake_role";
GRANT UPDATE(mode,revision) ON communication_threads TO :"intake_role";
GRANT UPDATE(status,approval_id,provider_receipt) ON outbound_actions TO :"intake_role";
GRANT UPDATE(status,generation,lease_id,leased_until,retry_after,error_code) ON agent_tasks TO :"intake_role";
GRANT UPDATE(status,output_ref,error_code,next_retry_at,finished_at) ON agent_task_steps TO :"intake_role";
