import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  AUTH_LOGOUT_PATH,
  AUTH_SESSION_PATH,
  applicationDecisionsPath,
  applicationEvaluationPath,
  applicationEvidencePath,
  applicationRoutingDecisionsPath,
  applicationVerificationRequestsPath,
  applicationVerificationStatusPath,
  createWorkbenchClient,
  jobApplicationWithdrawalsPath,
  jobApplicationsPath,
  jobAuditEventsPath,
  jobDuplicateCandidatesPath,
  jobImportPipelineStatusPath,
  jobRuleTemplateDeactivationsPath,
  jobRuleTemplatesPath,
  jobVersionPublishPath,
  organizationRoot,
  outboundActionApprovalsPath,
  publicJobApplicationsPath,
  publicJobPath,
  sameOrigin,
  taskTransitionsPath,
  threadOutboundActionsPath,
} from "../../hr_agent/web/api.js";

describe("API path builders", () => {
  it("encodes path segments containing special characters", () => {
    assert.equal(AUTH_SESSION_PATH, "/api/v1/auth/session");
    assert.equal(AUTH_LOGOUT_PATH, "/api/v1/auth/logout");
    assert.equal(organizationRoot("org/1?a#b 2"), "/api/v1/organizations/org%2F1%3Fa%23b%202");
    assert.equal(publicJobPath("key/with space?x=1"), "/api/v1/public/jobs/key%2Fwith%20space%3Fx%3D1");
    assert.equal(
      publicJobApplicationsPath("pub#1"),
      "/api/v1/public/jobs/pub%231/applications",
    );

    const root = organizationRoot("42");
    assert.equal(
      jobVersionPublishPath(root, "job/1", "v 2"),
      "/api/v1/organizations/42/jobs/job%2F1/versions/v%202/publish",
    );
    assert.equal(
      jobApplicationWithdrawalsPath(root, "j1", "app/9?x"),
      "/api/v1/organizations/42/jobs/j1/applications/app%2F9%3Fx/withdrawals",
    );
    assert.equal(
      jobImportPipelineStatusPath(root, "j1", "b#1"),
      "/api/v1/organizations/42/jobs/j1/imports/b%231/pipeline-status",
    );
    assert.equal(
      jobRuleTemplateDeactivationsPath(root, "tpl/a b"),
      "/api/v1/organizations/42/job-rule-templates/tpl%2Fa%20b/deactivations",
    );
    assert.equal(
      applicationEvaluationPath(root, "a1", "run/2"),
      "/api/v1/organizations/42/applications/a1/evaluations/run%2F2",
    );
    assert.equal(
      applicationEvidencePath(root, "a1", "ev?3"),
      "/api/v1/organizations/42/applications/a1/evidence/ev%3F3",
    );
    assert.equal(
      applicationVerificationStatusPath(root, "a1", "vr#4"),
      "/api/v1/organizations/42/applications/a1/verification-requests/vr%234/status",
    );
    assert.equal(
      applicationDecisionsPath(root, "a1"),
      "/api/v1/organizations/42/applications/a1/decisions",
    );
    assert.equal(
      threadOutboundActionsPath(root, "th/5"),
      "/api/v1/organizations/42/threads/th%2F5/outbound-actions",
    );
    assert.equal(
      outboundActionApprovalsPath(root, "oa 6"),
      "/api/v1/organizations/42/outbound-actions/oa%206/approvals",
    );
    assert.equal(
      taskTransitionsPath(root, "tk+7"),
      "/api/v1/organizations/42/tasks/tk%2B7/transitions",
    );
  });

  it("constructs query strings cleanly while preserving contract conventions", () => {
    const root = organizationRoot(1);
    assert.equal(jobApplicationsPath(root, 7), "/api/v1/organizations/1/jobs/7/applications?");
    assert.equal(
      jobApplicationsPath(root, 7, { route: "hr_review", status: "active", cursor: "c+1/2=", limit: 100 }),
      "/api/v1/organizations/1/jobs/7/applications?limit=100&route=hr_review&status=active&cursor=c%2B1%2F2%3D",
    );
    assert.equal(
      jobAuditEventsPath(root, 7),
      "/api/v1/organizations/1/jobs/7/audit-events?limit=20",
    );
    assert.equal(
      jobAuditEventsPath(root, 7, { limit: 20, cursor: "cur 2" }),
      "/api/v1/organizations/1/jobs/7/audit-events?limit=20&cursor=cur+2",
    );
    assert.equal(
      jobDuplicateCandidatesPath(root, 7, { cursor: "dup/1" }),
      "/api/v1/organizations/1/jobs/7/duplicate-candidates?limit=100&cursor=dup%2F1",
    );
    assert.equal(jobRuleTemplatesPath(root), "/api/v1/organizations/1/job-rule-templates");
    assert.equal(
      jobRuleTemplatesPath(root, { limit: 100, cursor: "t1" }),
      "/api/v1/organizations/1/job-rule-templates?limit=100&cursor=t1",
    );
    assert.equal(
      applicationRoutingDecisionsPath(root, 9),
      "/api/v1/organizations/1/applications/9/routing-decisions",
    );
    assert.equal(
      applicationRoutingDecisionsPath(root, 9, { cursor: "r+1" }),
      "/api/v1/organizations/1/applications/9/routing-decisions?cursor=r%2B1",
    );
    assert.equal(
      applicationVerificationRequestsPath(root, 9, { cursor: "v&1" }),
      "/api/v1/organizations/1/applications/9/verification-requests?cursor=v%261",
    );
  });
});

describe("sameOrigin and createWorkbenchClient", () => {
  it("allows same-origin paths and rejects cross-origin URLs", () => {
    assert.equal(sameOrigin("/api/v1/jobs", "https://hr.example"), "https://hr.example/api/v1/jobs");
    assert.equal(
      sameOrigin("https://hr.example/apply/k1", "https://hr.example"),
      "https://hr.example/apply/k1",
    );
    assert.throws(() => sameOrigin("https://evil.example/steal", "https://hr.example"), /无法访问此地址/);
  });

  it("invalidates active CSRF session on 401 and ignores stale sessions", async () => {
    const active = { root: "/api/v1/organizations/1", csrfToken: "csrf-1" };
    let current = active;
    let unauthorizedCalls = 0;
    const client = createWorkbenchClient({
      getSession: () => current,
      onUnauthorized: () => { unauthorizedCalls += 1; },
      origin: "https://hr.example",
    });

    await assert.rejects(
      () => client.authenticated({ root: "/api/v1/organizations/2" }, async () => "ok"),
      /请重新连接工作台/,
    );

    const err401 = Object.assign(new Error("expired"), { status: 401 });
    await assert.rejects(() => client.authenticated(active, async () => { throw err401; }));
    assert.equal(err401.handled, true);
    assert.equal(unauthorizedCalls, 1);

    const staleErr = Object.assign(new Error("stale"), { status: 401 });
    await assert.rejects(() => client.authenticated(active, async () => {
      current = { root: "/api/v1/organizations/3", csrfToken: "csrf-2" };
      throw staleErr;
    }));
    assert.equal(staleErr.handled, true);
    assert.equal(unauthorizedCalls, 1);

    const bearer = { root: "/api/v1/organizations/4", token: "bearer-tok" };
    current = bearer;
    const bearerErr = Object.assign(new Error("unauthorized"), { status: 401 });
    await assert.rejects(() => client.authenticated(bearer, async () => { throw bearerErr; }));
    assert.equal(bearerErr.handled, undefined);
    assert.equal(unauthorizedCalls, 1);
  });

  it("enforces sameOrigin and forwards auth, CSRF, and Idempotency-Key in request() and post()", async () => {
    const originalFetch = globalThis.fetch;
    const calls = [];
    globalThis.fetch = async (url, init) => {
      calls.push({ url, init });
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true }),
      };
    };
    try {
      const csrfSession = { root: "/api/v1/organizations/1", csrfToken: "csrf-xyz" };
      let current = csrfSession;
      const client = createWorkbenchClient({
        getSession: () => current,
        onUnauthorized: () => {},
        origin: "https://hr.example",
      });

      assert.throws(() => client.request(csrfSession, "https://evil.example/api/v1/jobs"), /无法访问此地址/);
      assert.equal(calls.length, 0);

      await client.post(csrfSession, "/api/v1/organizations/1/jobs", { title: "后端工程师" });
      assert.equal(calls.length, 1);
      assert.equal(calls[0].url, "https://hr.example/api/v1/organizations/1/jobs");
      assert.equal(calls[0].init.method, "POST");
      assert.equal(calls[0].init.headers.get("X-CSRF-Token"), "csrf-xyz");
      assert.match(calls[0].init.headers.get("Idempotency-Key"), /^[0-9a-f-]{36}$/i);
      assert.equal(calls[0].init.headers.get("Content-Type"), "application/json");
      assert.equal(calls[0].init.body, JSON.stringify({ title: "后端工程师" }));

      const bearerSession = { root: "/api/v1/organizations/1", token: "tok-123" };
      current = bearerSession;
      await client.request(bearerSession, "/api/v1/organizations/1/jobs");
      assert.equal(calls.length, 2);
      assert.equal(calls[1].init.headers.get("Authorization"), "Bearer tok-123");
      assert.equal(calls[1].init.headers.get("X-CSRF-Token"), null);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
