import { api, buildApiError, command } from "./client.js";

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

export function aigcJdDraftsPath(orgRoot) {
  return orgRoot + "/aigc/jd-drafts";
}

export function jobAigcInterviewKitsPath(orgRoot, jobId) {
  return jobPath(orgRoot, jobId) + "/aigc/interview-kits";
}

export function applicationAigcAssessmentReportsPath(orgRoot, applicationId) {
  return applicationPath(orgRoot, applicationId) + "/aigc/assessment-reports";
}

export function parseSseFrames(buffer) {
  const normalized = buffer.replace(/\r\n/g, "\n");
  const frames = [];
  let start = 0;
  while (true) {
    const boundary = normalized.indexOf("\n\n", start);
    if (boundary === -1) break;
    const block = normalized.slice(start, boundary);
    start = boundary + 2;
    if (!block.trim()) continue;
    let event = "message";
    const dataLines = [];
    for (const line of block.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
    }
    if (!dataLines.length) continue;
    const raw = dataLines.join("\n");
    let data;
    try {
      data = JSON.parse(raw);
    } catch {
      data = raw;
    }
    frames.push({ event, data });
  }
  return { frames, remainder: normalized.slice(start) };
}

export async function consumeSseStream(body, onEvent) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parsed = parseSseFrames(buffer);
      buffer = parsed.remainder;
      for (const frame of parsed.frames) onEvent(frame);
    }
    buffer += decoder.decode();
    if (buffer.trim()) {
      const parsed = parseSseFrames(buffer + "\n\n");
      for (const frame of parsed.frames) onEvent(frame);
    }
  } finally {
    reader.releaseLock();
  }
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

  function streamPost(connection, path, data, { signal, onEvent, key } = {}) {
    const resolved = sameOrigin(path, origin ?? location.origin);
    return authenticated(connection, async () => {
      const headers = new Headers();
      if (connection.token) headers.set("Authorization", "Bearer " + connection.token);
      else if (connection.csrfToken) headers.set("X-CSRF-Token", connection.csrfToken);
      headers.set("Idempotency-Key", key || command());
      headers.set("Content-Type", "application/json");
      headers.set("Accept", "text/event-stream");
      const response = await fetch(resolved, {
        method: "POST",
        headers,
        signal,
        body: JSON.stringify(data),
        credentials: "same-origin",
        cache: "no-store",
      });
      const headerRequestId = response.headers?.get?.("X-Request-Id") || undefined;
      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        const detail = result && typeof result.error === "object" && result.error !== null ? result.error : null;
        throw buildApiError({
          status: response.status,
          code: typeof detail?.code === "string" ? detail.code : undefined,
          requestId: typeof detail?.requestId === "string" ? detail.requestId : headerRequestId,
          retryable: typeof detail?.retryable === "boolean" ? detail.retryable : undefined,
          retryAfter: response.headers?.get?.("Retry-After") || undefined,
        });
      }
      const outcome = {
        requestId: headerRequestId,
        meta: null,
        deltas: [],
        structured: null,
        moderation: null,
        done: null,
      };
      let streamError = null;
      const handleFrame = (frame) => {
        if (frame.event === "meta") {
          outcome.meta = frame.data;
          if (frame.data?.requestId) outcome.requestId = frame.data.requestId;
        } else if (frame.event === "delta") {
          outcome.deltas.push(frame.data);
        } else if (frame.event === "structured") {
          outcome.structured = frame.data;
        } else if (frame.event === "moderation") {
          outcome.moderation = frame.data;
        } else if (frame.event === "done") {
          outcome.done = frame.data;
          if (frame.data?.requestId) outcome.requestId = frame.data.requestId;
        } else if (frame.event === "error") {
          streamError = buildApiError({
            status: 200,
            code: typeof frame.data?.code === "string" ? frame.data.code : undefined,
            requestId: typeof frame.data?.requestId === "string" ? frame.data.requestId : outcome.requestId,
            retryable: typeof frame.data?.retryable === "boolean" ? frame.data.retryable : undefined,
          });
        }
        onEvent?.(frame, outcome);
      };
      if (response.body) {
        await consumeSseStream(response.body, handleFrame);
      } else {
        const text = await response.text();
        for (const frame of parseSseFrames(text + "\n\n").frames) handleFrame(frame);
      }
      if (streamError) throw streamError;
      return outcome;
    });
  }

  return { authenticated, request, post, streamPost };
}
