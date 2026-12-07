BEGIN;

CREATE FUNCTION pg_temp.expect_error(statement text, expected_state text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE statement;
  RAISE EXCEPTION 'expected SQLSTATE %, statement succeeded: %', expected_state, statement;
EXCEPTION WHEN OTHERS THEN
  IF SQLSTATE <> expected_state THEN
    RAISE;
  END IF;
END;
$$;

DO $$
BEGIN
  IF (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'recruitment' AND c.relkind = 'r') < 41
    OR EXISTS (
      SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'recruitment' AND c.relkind = 'r' AND c.relname <> 'users'
        AND NOT (c.relrowsecurity AND c.relforcerowsecurity)
    ) THEN
    RAISE EXCEPTION 'expected at least 41 baseline tables and forced row security on every tenant table';
  END IF;
END;
$$;

INSERT INTO recruitment.organizations (id, name) VALUES (1, 'A'), (2, 'B');
INSERT INTO recruitment.users (id, subject_id) VALUES (1, 'hr-a');
INSERT INTO recruitment.org_memberships (org_id, user_id, role) VALUES (1, 1, 'hr');
INSERT INTO recruitment.jobs (org_id, id, status) VALUES (1, 1, 'open'), (2, 1, 'open');
INSERT INTO recruitment.job_versions (org_id, job_id, version, title, jd, openings)
VALUES (1, 1, 1, 'Engineer', 'JD one', 1), (1, 1, 2, 'Engineer', 'JD two', 1);
INSERT INTO recruitment.job_requirements (org_id, job_id, job_version, id, kind, description)
VALUES (1, 1, 1, 1, 'required', 'Can test'), (1, 1, 2, 1, 'required', 'Can design');
INSERT INTO recruitment.job_evaluation_dimensions (org_id, job_id, job_version, id, name, rubric, weight)
VALUES (1, 1, 1, 1, 'Testing', 'Explain verification', 1);
UPDATE recruitment.job_versions SET published_at = now() WHERE org_id = 1;
INSERT INTO recruitment.candidates (org_id, id) VALUES (1, 1), (1, 2), (2, 1);
INSERT INTO recruitment.applications (org_id, id, job_id, candidate_id)
VALUES (1, 1, 1, 1), (1, 2, 1, 2), (2, 1, 1, 1);
SELECT pg_temp.expect_error(
  $$INSERT INTO recruitment.applications (org_id, id, job_id, candidate_id) VALUES (2, 2, 1, 2)$$, '23503');

INSERT INTO recruitment.candidate_sources (org_id, id, candidate_id, channel, submission_key, purpose, processing_basis)
VALUES (1, 1, 1, 'upload', 'submission-one', 'recruitment', 'test basis');
SELECT pg_temp.expect_error(
  $$INSERT INTO recruitment.candidate_sources (org_id, id, candidate_id, channel, submission_key, purpose, processing_basis)
    VALUES (1, 2, 1, 'upload', 'submission-one', 'recruitment', 'test basis')$$, '23505');
INSERT INTO recruitment.resumes (org_id, id, candidate_id, source_id, version, object_key, content_digest)
VALUES (1, 1, 1, 1, 1, 'original.pdf', 'fixture');
INSERT INTO recruitment.application_resumes (org_id, application_id, candidate_id, resume_id)
VALUES (1, 1, 1, 1);
INSERT INTO recruitment.evaluation_runs (org_id, id, application_id, job_id, job_version, run_key, evaluator_version)
VALUES (1, 1, 1, 1, 1, 'eval-one', 'model-and-prompt-v1'), (1, 2, 1, 1, 2, 'eval-two', 'v2');
SELECT pg_temp.expect_error(
  $$UPDATE recruitment.job_versions SET jd = 'overwrite old version' WHERE org_id = 1 AND job_id = 1 AND version = 1$$, '23514');
SELECT pg_temp.expect_error(
  $$UPDATE recruitment.job_requirements SET description = 'overwrite old criteria' WHERE org_id = 1 AND job_id = 1 AND job_version = 1$$,
  '23514');
SELECT pg_temp.expect_error(
  $$INSERT INTO recruitment.evidence_items (org_id, id, application_id, resume_id, locator, excerpt)
    VALUES (1, 2, 2, 1, '{"page":1}', 'wrong application')$$, '23503');
INSERT INTO recruitment.evidence_items (org_id, id, application_id, resume_id, locator, excerpt)
VALUES (1, 1, 1, 1, '{"page":1}', 'Wrote a regression test');
INSERT INTO recruitment.application_requirement_assessments
  (org_id, run_id, application_id, job_id, job_version, requirement_id, result, reason, primary_evidence_id)
VALUES (1, 1, 1, 1, 1, 1, 'met', 'Demonstrated', 1),
       (1, 2, 1, 1, 2, 1, 'unknown', 'Awaiting proof', NULL);
SELECT pg_temp.expect_error(
  $$UPDATE recruitment.application_requirement_assessments SET result = 'unmet' WHERE org_id = 1 AND run_id = 2$$, '23514');
INSERT INTO recruitment.evaluation_dimension_scores
  (org_id, id, run_id, application_id, job_id, job_version, dimension_id, status, score, rationale, primary_evidence_id)
VALUES (1, 1, 1, 1, 1, 1, 1, 'scored', 80, 'Relevant testing experience', 1);
SELECT pg_temp.expect_error(
  $$UPDATE recruitment.evaluation_dimension_scores SET primary_evidence_id = NULL WHERE org_id = 1 AND id = 1$$, '23514');
INSERT INTO recruitment.verification_requests (org_id, id, application_id, question_key, question)
VALUES (1, 1, 1, 'q-test', 'What did you test?');
INSERT INTO recruitment.verification_responses (org_id, id, request_id, application_id, round, response)
VALUES (1, 1, 1, 1, 2, 'I tested the retry path.');
INSERT INTO recruitment.evidence_items (org_id, id, application_id, response_id, locator, excerpt)
VALUES (1, 3, 1, 1, '{"offset":0}', 'I tested the retry path.');
INSERT INTO recruitment.requirement_evidence (org_id, run_id, requirement_id, application_id, evidence_id, relationship)
VALUES (1, 1, 1, 1, 3, 'supports');
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM recruitment.evaluation_dimension_scores s
    JOIN recruitment.evidence_items e ON (e.org_id, e.application_id, e.id) = (s.org_id, s.application_id, s.primary_evidence_id)
    JOIN recruitment.resumes r ON (r.org_id, r.id) = (e.org_id, e.resume_id)
    JOIN recruitment.job_versions v ON (v.org_id, v.job_id, v.version) = (s.org_id, s.job_id, s.job_version)
    WHERE s.id = 1 AND r.object_key = 'original.pdf' AND e.locator->>'page' = '1' AND v.jd = 'JD one'
  ) THEN
    RAISE EXCEPTION 'expected score -> evidence -> original document and published JD';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM recruitment.requirement_evidence link
    JOIN recruitment.evidence_items e ON (e.org_id, e.application_id, e.id) =
      (link.org_id, link.application_id, link.evidence_id)
    JOIN recruitment.verification_responses answer ON (answer.org_id, answer.id) = (e.org_id, e.response_id)
    JOIN recruitment.verification_requests question ON (question.org_id, question.id) = (answer.org_id, answer.request_id)
    WHERE link.run_id = 1 AND question.question_key = 'q-test' AND answer.round = 2
  ) THEN
    RAISE EXCEPTION 'expected requirement -> evidence -> response round and question';
  END IF;
END;
$$;

INSERT INTO recruitment.recommendation_batches (org_id, id, job_id, job_version)
VALUES (1, 1, 1, 1), (1, 2, 1, 2);
UPDATE recruitment.evaluation_runs SET status = 'complete' WHERE org_id = 1;
INSERT INTO recruitment.recommendation_items (org_id, batch_id, application_id, run_id, job_id, job_version, rank, report)
VALUES (1, 1, 1, 1, 1, 1, 1, '{}');
SELECT pg_temp.expect_error(
  $$INSERT INTO recruitment.recommendation_items (org_id, batch_id, application_id, run_id, job_id, job_version, rank, report)
    VALUES (1, 2, 1, 2, 1, 2, 1, '{}')$$, '23514');
SELECT pg_temp.expect_error(
  $$UPDATE recruitment.evaluation_dimension_scores SET score = 99 WHERE org_id = 1 AND id = 1$$, '23514');

INSERT INTO recruitment.communication_accounts (org_id, id, provider, external_key, credential_ref)
VALUES (1, 1, 'fixture', 'inbox', 'vault://fixture');
INSERT INTO recruitment.communication_threads (org_id, id, application_id, account_id)
VALUES (1, 1, 1, 1);
INSERT INTO recruitment.outbound_actions
  (org_id, id, thread_id, intention_key, mode, recipient, body)
VALUES (1, 1, 1, 'first-contact', 'first_contact', 'fixture@example.invalid', 'Question');
SELECT pg_temp.expect_error(
  $$UPDATE recruitment.outbound_actions SET status = 'dispatching' WHERE org_id = 1 AND id = 1$$, '23514');
INSERT INTO recruitment.outbound_approvals (org_id, id, action_id, approver_id, decision)
VALUES (1, 1, 1, 1, 'approved');
SELECT pg_temp.expect_error(
  $$UPDATE recruitment.outbound_actions SET body = 'Changed text' WHERE org_id = 1 AND id = 1$$, '23514');
UPDATE recruitment.outbound_actions SET status = 'dispatching', approval_id = 1 WHERE org_id = 1 AND id = 1;
UPDATE recruitment.outbound_actions SET status = 'unknown' WHERE org_id = 1 AND id = 1;
SELECT pg_temp.expect_error(
  $$UPDATE recruitment.outbound_actions SET status = 'dispatching' WHERE org_id = 1 AND id = 1$$, '23514');
INSERT INTO recruitment.communication_threads (org_id, id, application_id, account_id)
VALUES (1, 2, 2, 1);
INSERT INTO recruitment.outbound_actions
  (org_id, id, thread_id, intention_key, version, mode, recipient, body)
VALUES (1, 2, 2, 'edited-draft', 1, 'first_contact', 'next@example.invalid', 'Version one'),
       (1, 3, 2, 'edited-draft', 2, 'first_contact', 'next@example.invalid', 'Version two');
INSERT INTO recruitment.outbound_approvals (org_id, id, action_id, approver_id, decision)
VALUES (1, 2, 2, 1, 'approved'), (1, 3, 3, 1, 'approved');
SELECT pg_temp.expect_error(
  $$UPDATE recruitment.outbound_actions SET status = 'dispatching', approval_id = 2 WHERE org_id = 1 AND id = 2$$, '23514');
UPDATE recruitment.communication_threads SET mode = 'human' WHERE org_id = 1 AND id = 2;
SELECT pg_temp.expect_error(
  $$UPDATE recruitment.outbound_actions SET status = 'dispatching', approval_id = 3 WHERE org_id = 1 AND id = 3$$, '23514');
UPDATE recruitment.outbound_actions SET status = 'sent', provider_receipt = 'confirmed-1' WHERE org_id = 1 AND id = 1;

INSERT INTO recruitment.candidates (org_id, id) VALUES (1, 3);
INSERT INTO recruitment.data_erasure_requests (org_id, id, candidate_id) VALUES (1, 1, 3);
DELETE FROM recruitment.candidates WHERE org_id = 1 AND id = 3;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM recruitment.data_erasure_requests WHERE org_id = 1 AND id = 1 AND candidate_id IS NULL) THEN
    RAISE EXCEPTION 'expected a de-linked erasure receipt';
  END IF;
END;
$$;

CREATE ROLE db01_test_runtime NOLOGIN;
GRANT USAGE ON SCHEMA recruitment TO db01_test_runtime;
GRANT SELECT, INSERT ON recruitment.candidates TO db01_test_runtime;
SET LOCAL ROLE db01_test_runtime;
DO $$
BEGIN
  IF (SELECT count(*) FROM recruitment.candidates) <> 0 THEN
    RAISE EXCEPTION 'missing tenant context must deny reads';
  END IF;
END;
$$;
SELECT set_config('hr_agent.org_id', '1', true);
DO $$
BEGIN
  IF (SELECT count(*) FROM recruitment.candidates) <> 2
     OR EXISTS (SELECT 1 FROM recruitment.candidates WHERE org_id = 2) THEN
    RAISE EXCEPTION 'tenant predicate failed';
  END IF;
END;
$$;
SELECT pg_temp.expect_error(
  $$INSERT INTO recruitment.candidates (org_id, id) VALUES (2, 10)$$, '42501');
RESET ROLE;

ROLLBACK;
