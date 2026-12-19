import { api, command } from "./client.js";

/**
 * @typedef {object} WorkbenchConnection
 * @property {string} root
 * @property {string} [token]
 * @property {string} [csrfToken]
 */

/**
 * @typedef {object} JobRequirement
 * @property {"required"|"preferred"|"bonus"} kind
 * @property {string} description
 * @property {boolean} [keyEvidence]
 * @property {string[]} [accept]
 * @property {string[]} [reject]
 * @property {string[]} [fields]
 * @property {"token"|"context"|"exact"} [matchMode]
 */

/**
 * @typedef {object} JobDimension
 * @property {string} [id]
 * @property {string} name
 * @property {number} weight
 * @property {string} rubric
 */

/**
 * @typedef {object} JobDetails
 * @property {number} version
 * @property {string} title
 * @property {string} jd
 * @property {number} openings
 * @property {{ min: number, max: number }|null} [salaryRange]
 * @property {JobRequirement[]} requirements
 * @property {JobDimension[]} dimensions
 */

/**
 * @typedef {object} JobSummary
 * @property {string} id
 * @property {"draft"|"open"|"closed"} status
 * @property {number|null} [currentVersion]
 * @property {number|null} [draftVersion]
 * @property {number|null} [latestVersion]
 * @property {JobDetails} [details]
 */

/**
 * @typedef {object} ApplicationSummary
 * @property {string} id
 * @property {string} candidateId
 * @property {string} [displayName]
 * @property {string} [contactEmail]
 * @property {string} [resumeEmail]
 * @property {"active"|"decided"|"withdrawn"} status
 * @property {string|null} [activeRoute]
 * @property {string|null} [decision]
 * @property {string|null} [currentRunId]
 * @property {number} [version]
 * @property {Array<{ id: string, runId: string, decision: string, scoreRevisions?: Array<{ scoreId: string, revisedScore: number }> }>} [reviews]
 */

/**
 * @typedef {object} EvaluationRun
 * @property {string} runId
 * @property {number} jobVersion
 * @property {"pending"|"complete"|"failed"} status
 * @property {string} [errorCode]
 * @property {string} [evaluatorVersion]
 * @property {Array<object>} [requirements]
 * @property {Array<object>} [dimensions]
 */

/**
 * @typedef {object} JobRuleTemplate
 * @property {string} id
 * @property {string} name
 * @property {string} description
 * @property {boolean} active
 * @property {number} version
 * @property {JobRequirement[]} requirements
 * @property {JobDimension[]} dimensions
 */

/**
 * @typedef {object} OutboundAction
 * @property {string} id
 * @property {number} version
 * @property {string} status
 * @property {string} recipient
 * @property {string} body
 * @property {string} [mode]
 * @property {string} [approvalId]
 * @property {string} [approvalDecision]
 * @property {string} [taskId]
 */

/**
 * @typedef {object} AgentTask
 * @property {string} id
 * @property {number} version
 * @property {string} status
 * @property {string} [lastTransitionAt]
 * @property {string} [errorCode]
 * @property {Array<{ key?: string, operation?: string, attempt: number, status: string, errorCode?: string }>} [steps]
 */

/**
 * @typedef {object} ImportPipelineStatus
 * @property {string} [batchStatus]
 * @property {string} [status]
 * @property {{ tasksQueued?: number, tasksRunning?: number }} [summary]
 * @property {Array<{ status?: string, errorCode?: string, taskStatus?: string }>} [items]
 * @property {Array<{ status?: string, errorCode?: string, taskStatus?: string }>} [files]
 */

export const AUTH_SESSION_PATH = "/api/v1/auth/session";
export const AUTH_LOGOUT_PATH = "/api/v1/auth/logout";

function encodeSegment(value) {
  return encodeURIComponent(String(value));
}

function withQuery(base, entries, { alwaysAppend = false } = {}) {
  const params = new URLSearchParams();
  for (const [key, value] of entries) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const query = params.toString();
  if (!query && !alwaysAppend) return base;
  return base + "?" + query;
}

export function sameOrigin(path, origin = location.origin) {
  const url = new URL(path, origin);
  if (url.origin !== origin) throw Error("无法访问此地址。");
  return url.href;
}

export function organizationRoot(orgId) {
  return "/api/v1/organizations/" + encodeSegment(orgId);
}

export function publicJobPath(publicJobKey) {
  return "/api/v1/public/jobs/" + encodeSegment(publicJobKey);
}

export function publicJobApplicationsPath(publicJobKey) {
  return publicJobPath(publicJobKey) + "/applications";
}

export function jobsPath(orgRoot) {
  return orgRoot + "/jobs";
}

export function jobPath(orgRoot, jobId) {
  return jobsPath(orgRoot) + "/" + encodeSegment(jobId);
}

export function jobVersionsPath(orgRoot, jobId) {
  return jobPath(orgRoot, jobId) + "/versions";
}

export function jobVersionPublishPath(orgRoot, jobId, version) {
  return jobVersionsPath(orgRoot, jobId) + "/" + encodeSegment(version) + "/publish";
}

export function jobClosuresPath(orgRoot, jobId) {
  return jobPath(orgRoot, jobId) + "/closures";
}

export function jobInvitationsPath(orgRoot, jobId) {
  return jobPath(orgRoot, jobId) + "/invitations";
}

export function jobApplicationsPath(orgRoot, jobId, { route, status, cursor, limit } = {}) {
  return withQuery(jobPath(orgRoot, jobId) + "/applications", [
    ["limit", limit],
    ["route", route],
    ["status", status],
    ["cursor", cursor],
  ], { alwaysAppend: true });
}

export function jobApplicationPath(orgRoot, jobId, applicationId) {
  return jobPath(orgRoot, jobId) + "/applications/" + encodeSegment(applicationId);
}

export function jobApplicationWithdrawalsPath(orgRoot, jobId, applicationId) {
  return jobApplicationPath(orgRoot, jobId, applicationId) + "/withdrawals";
}

export function jobAuditEventsPath(orgRoot, jobId, { limit = 20, cursor } = {}) {
  return withQuery(jobPath(orgRoot, jobId) + "/audit-events", [
    ["limit", limit],
    ["cursor", cursor],
  ]);
}

export function jobCommunicationAccountsPath(orgRoot, jobId) {
  return jobPath(orgRoot, jobId) + "/communication-accounts";
}

export function jobRecommendationsPath(orgRoot, jobId) {
  return jobPath(orgRoot, jobId) + "/recommendations";
}

export function jobImportsPath(orgRoot, jobId) {
  return jobPath(orgRoot, jobId) + "/imports";
}

export function jobImportBatchPath(orgRoot, jobId, batchId) {
  return jobImportsPath(orgRoot, jobId) + "/" + encodeSegment(batchId);
}

export function jobImportPipelineStatusPath(orgRoot, jobId, batchId) {
  return jobImportBatchPath(orgRoot, jobId, batchId) + "/pipeline-status";
}

export function jobDuplicateCandidatesPath(orgRoot, jobId, { limit = 100, cursor } = {}) {
  return withQuery(jobPath(orgRoot, jobId) + "/duplicate-candidates", [
    ["limit", limit],
    ["cursor", cursor],
  ]);
}

export function jobCandidateMergeReviewsPath(orgRoot, jobId) {
  return jobPath(orgRoot, jobId) + "/candidate-merge-reviews";
}

export function jobRuleTemplatesPath(orgRoot, { limit, cursor } = {}) {
  return withQuery(orgRoot + "/job-rule-templates", [
    ["limit", limit],
    ["cursor", cursor],
  ]);
}

export function jobRuleTemplateDeactivationsPath(orgRoot, templateId) {
  return orgRoot + "/job-rule-templates/" + encodeSegment(templateId) + "/deactivations";
}

export function applicationPath(orgRoot, applicationId) {
  return orgRoot + "/applications/" + encodeSegment(applicationId);
}

export function applicationEvaluationsPath(orgRoot, applicationId) {
  return applicationPath(orgRoot, applicationId) + "/evaluations";
}

export function applicationEvaluationPath(orgRoot, applicationId, runId) {
  return applicationEvaluationsPath(orgRoot, applicationId) + "/" + encodeSegment(runId);
}

export function applicationEvidenceListPath(orgRoot, applicationId) {
  return applicationPath(orgRoot, applicationId) + "/evidence";
}

export function applicationEvidencePath(orgRoot, applicationId, evidenceId) {
  return applicationEvidenceListPath(orgRoot, applicationId) + "/" + encodeSegment(evidenceId);
}

export function applicationRoutingDecisionsPath(orgRoot, applicationId, { cursor } = {}) {
  return withQuery(applicationPath(orgRoot, applicationId) + "/routing-decisions", [["cursor", cursor]]);
}

export function applicationVerificationRequestsPath(orgRoot, applicationId, { cursor } = {}) {
  return withQuery(applicationPath(orgRoot, applicationId) + "/verification-requests", [["cursor", cursor]]);
}

export function applicationVerificationStatusPath(orgRoot, applicationId, requestId) {
  return applicationPath(orgRoot, applicationId) + "/verification-requests/" + encodeSegment(requestId) + "/status";
}

export function applicationReviewsPath(orgRoot, applicationId) {
  return applicationPath(orgRoot, applicationId) + "/reviews";
}

export function applicationDecisionsPath(orgRoot, applicationId) {
  return applicationPath(orgRoot, applicationId) + "/decisions";
}

export function applicationThreadsPath(orgRoot, applicationId) {
  return applicationPath(orgRoot, applicationId) + "/threads";
}

export function threadPath(orgRoot, threadId) {
  return orgRoot + "/threads/" + encodeSegment(threadId);
}

export function threadOutboundActionsPath(orgRoot, threadId) {
  return threadPath(orgRoot, threadId) + "/outbound-actions";
}

export function threadMessagesPath(orgRoot, threadId) {
  return threadPath(orgRoot, threadId) + "/messages";
}

export function threadTakeoversPath(orgRoot, threadId) {
  return threadPath(orgRoot, threadId) + "/takeovers";
}

export function outboundActionApprovalsPath(orgRoot, actionId) {
  return orgRoot + "/outbound-actions/" + encodeSegment(actionId) + "/approvals";
}

export function taskPath(orgRoot, taskId) {
  return orgRoot + "/tasks/" + encodeSegment(taskId);
}

export function taskTransitionsPath(orgRoot, taskId) {
  return taskPath(orgRoot, taskId) + "/transitions";
}

/**
 * Create an authenticated workbench request client backed by client.js `api()`.
 * @param {{ getSession: () => WorkbenchConnection|null|undefined, onUnauthorized: () => void, origin?: string }} config
 */
export function createWorkbenchClient({ getSession, onUnauthorized, origin } = {}) {
  async function authenticated(connection, operation) {
    if (connection !== getSession()) throw Error("请重新连接工作台。");
    try {
      return await operation();
    } catch (error) {
      if (connection !== getSession()) error.handled = true;
      if (error.status === 401 && connection.csrfToken && connection === getSession()) {
        error.handled = true;
        onUnauthorized();
      }
      throw error;
    }
  }

  function request(connection, path, options) {
    const resolved = sameOrigin(path, origin ?? location.origin);
    return authenticated(connection, () => api(resolved, connection.token, {
      ...options,
      csrfToken: connection.csrfToken,
    }));
  }

  function post(connection, path, data) {
    return request(connection, path, { method: "POST", data, key: command() });
  }

  return { authenticated, request, post };
}
