import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  aigcJdDraftsPath,
  applicationAigcAssessmentReportsPath,
  consumeSseStream,
  createWorkbenchClient,
  jobAigcInterviewKitsPath,
  organizationRoot,
  parseSseFrames,
} from "../../hr_agent/web/api.js";
import { buildApiError, formatErrorWithTrace, messageForCode } from "../../hr_agent/web/client.js";
import {
  formatAssessmentReportMarkdown,
  formatInterviewKitMarkdown,
  formatJdMarkdown,
  moderationBadgeMeta,
  parseKeywords,
  recommendationMeta,
} from "../../hr_agent/web/aigc.js";

function streamFromChunks(chunks) {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

describe("AIGC API paths and SSE parser", () => {
  it("builds and encodes AIGC endpoint paths", () => {
    const root = organizationRoot("42");
    assert.equal(aigcJdDraftsPath(root), "/api/v1/organizations/42/aigc/jd-drafts");
    assert.equal(
      jobAigcInterviewKitsPath(root, "job/9"),
      "/api/v1/organizations/42/jobs/job%2F9/aigc/interview-kits",
    );
    assert.equal(
      applicationAigcAssessmentReportsPath(root, "app#7"),
      "/api/v1/organizations/42/applications/app%237/aigc/assessment-reports",
    );
  });

  it("parses split SSE frames across chunks including CRLF and comments", async () => {
    const events = [];
    const body = streamFromChunks([
      ": keepalive\r\n\r\nevent: meta\r\ndata: {\"requestId\":\"abc",
      "def1234567890\"}\r\n\r\nevent: delta\ndata: {\"seq\":1,\"text\":\"你好\"}\n",
      "\nevent: done\ndata: {\"status\":\"completed\",\"fallbackUsed\":true}",
    ]);
    await consumeSseStream(body, (frame) => events.push(frame));
    assert.deepEqual(events, [
      { event: "meta", data: { requestId: "abcdef1234567890" } },
      { event: "delta", data: { seq: 1, text: "你好" } },
      { event: "done", data: { status: "completed", fallbackUsed: true } },
    ]);

    const partial = parseSseFrames("event: delta\ndata: {\"seq\":1}\n\nevent: done\ndata: {\"ok\":");
    assert.equal(partial.frames.length, 1);
    assert.equal(partial.remainder, "event: done\ndata: {\"ok\":");
  });

  it("streams POST requests with auth, CSRF, Idempotency-Key and handles preflight and in-stream errors", async () => {
    const originalFetch = globalThis.fetch;
    const calls = [];
    const responses = [];
    globalThis.fetch = async (url, init) => {
      calls.push({ url, init });
      return responses.shift()();
    };
    try {
      const csrfSession = { root: "/api/v1/organizations/1", csrfToken: "csrf-aigc" };
      let current = csrfSession;
      let unauthorized = 0;
      const client = createWorkbenchClient({
        getSession: () => current,
        onUnauthorized: () => { unauthorized += 1; },
        origin: "https://hr.example",
      });

      assert.throws(
        () => client.streamPost(csrfSession, "https://evil.example/api/v1/aigc", {}),
        /无法访问此地址/,
      );

      responses.push(() => ({
        ok: true,
        status: 200,
        headers: new Headers({ "X-Request-Id": "11223344aabbccdd" }),
        body: streamFromChunks([
          "event: meta\ndata: {\"requestId\":\"11223344aabbccdd\",\"fallbackUsed\":false}\n\n",
          "event: delta\ndata: {\"seq\":1,\"text\":\"概要\"}\n\n",
          "event: structured\ndata: {\"schemaVersion\":\"aigc-v1\",\"data\":{\"title\":\"AI 实习生\"}}\n\n",
          "event: moderation\ndata: {\"status\":\"sanitized\",\"redactionCount\":1,\"findings\":[]}\n\n",
          "event: done\ndata: {\"requestId\":\"11223344aabbccdd\",\"fallbackUsed\":true,\"ttftMs\":12,\"latencyMs\":45}\n\n",
        ]),
      }));
      const seen = [];
      const outcome = await client.streamPost(
        csrfSession,
        aigcJdDraftsPath(csrfSession.root),
        { title: "AI 实习生", keywords: ["Python"], stream: true },
        { onEvent: (frame) => seen.push(frame.event) },
      );
      assert.deepEqual(seen, ["meta", "delta", "structured", "moderation", "done"]);
      assert.equal(outcome.requestId, "11223344aabbccdd");
      assert.equal(outcome.done.fallbackUsed, true);
      assert.equal(calls[0].init.headers.get("X-CSRF-Token"), "csrf-aigc");
      assert.equal(calls[0].init.headers.get("Accept"), "text/event-stream");
      assert.match(calls[0].init.headers.get("Idempotency-Key"), /^[0-9a-f-]{36}$/i);

      // Preflight JSON 400 error preserves code and requestId.
      responses.push(() => ({
        ok: false,
        status: 400,
        headers: new Headers({ "X-Request-Id": "deadbeef12345678" }),
        json: async () => ({
          error: { code: "aigc_input_blocked", message: "blocked", requestId: "deadbeef12345678", retryable: false },
        }),
      }));
      await assert.rejects(
        () => client.streamPost(csrfSession, aigcJdDraftsPath(csrfSession.root), { title: "x" }),
        (error) => error.status === 400 && error.code === "aigc_input_blocked" && error.requestId === "deadbeef12345678",
      );

      // Mid-stream terminal error event throws structured error.
      responses.push(() => ({
        ok: true,
        status: 200,
        headers: new Headers({ "X-Request-Id": "cafebabe00001111" }),
        body: streamFromChunks([
          "event: meta\ndata: {\"requestId\":\"cafebabe00001111\"}\n\n",
          "event: error\ndata: {\"code\":\"aigc_output_blocked\",\"requestId\":\"cafebabe00001111\",\"retryable\":true}\n\n",
        ]),
      }));
      await assert.rejects(
        () => client.streamPost(csrfSession, aigcJdDraftsPath(csrfSession.root), { title: "x" }),
        (error) => error.code === "aigc_output_blocked" && error.retryable === true && error.requestId === "cafebabe00001111",
      );

      // 401 on active CSRF session triggers onUnauthorized.
      responses.push(() => ({
        ok: false,
        status: 401,
        headers: new Headers(),
        json: async () => ({ error: { code: "authentication_required", requestId: "aaaa1111bbbb2222" } }),
      }));
      await assert.rejects(
        () => client.streamPost(csrfSession, aigcJdDraftsPath(csrfSession.root), { title: "x" }),
        (error) => error.status === 401 && error.handled === true,
      );
      assert.equal(unauthorized, 1);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("AIGC domain helpers, badges, error formatting and Markdown export", () => {
  it("parses deduplicated keywords with Chinese and English separators", () => {
    assert.deepEqual(
      parseKeywords("Python, FastAPI，SSE 流式输出\nPython；RAG、评测"),
      ["Python", "FastAPI", "SSE 流式输出", "RAG", "评测"],
    );
    assert.equal(parseKeywords("a,b,c,d,e", 3).length, 3);
  });

  it("formats AIGC error codes and appends 8-char trace ID without duplication", () => {
    const known = buildApiError({
      status: 400,
      code: "aigc_input_blocked",
      requestId: "feedface99887766",
      retryable: false,
    });
    assert.equal(known.message, "输入内容触发合规或安全校验，请修改后重试。");
    assert.equal(formatErrorWithTrace(known), "输入内容触发合规或安全校验，请修改后重试。（追踪号 feedface）");

    const unknown = buildApiError({
      status: 500,
      code: "brand_new_code",
      requestId: "0123456789abcdef",
      retryable: true,
    });
    assert.equal(messageForCode("brand_new_code", "0123456789abcdef"), "操作未完成，请刷新或稍后重试。（追踪号 01234567）");
    assert.equal(formatErrorWithTrace(unknown), "操作未完成，请刷新或稍后重试。（追踪号 01234567）");
  });

  it("maps recommendations and moderation/fallback pills using done as final authority", () => {
    assert.deepEqual(recommendationMeta("advance"), { label: "建议推进", tone: "success" });
    assert.deepEqual(recommendationMeta("review"), { label: "建议人工复核", tone: "warning" });
    assert.deepEqual(recommendationMeta("reject"), { label: "暂不推荐", tone: "danger" });

    const pills = moderationBadgeMeta(
      { status: "sanitized", redactionCount: 2 },
      { fallbackUsed: true },
      { fallbackUsed: false },
    );
    assert.deepEqual(pills, [
      { label: "已脱敏 2 处", tone: "warning" },
      { label: "本地兜底模式", tone: "info" },
    ]);
  });

  it("renders clean Markdown exports for JD, interview kit and assessment report", () => {
    const jdMd = formatJdMarkdown({
      title: "AI 工程实习生",
      summary: "参与流式应用开发",
      responsibilities: ["负责接口实现"],
      jd: "详细描述",
      dimensions: [{ name: "工程能力", weight: 1, rubric: "测试完整" }],
      highlights: ["导师指导"],
    });
    assert.match(jdMd, /# AI 工程实习生/);
    assert.match(jdMd, /工程能力（100%）/);

    const kitMd = formatInterviewKitMarkdown({
      jobTitle: "AI 工程实习生",
      jobVersion: 1,
      durationMinutes: 30,
      interviewGoal: "核实项目经验",
      questions: [{
        id: "Q1",
        category: "project_verification",
        question: "请介绍你的 SSE 项目？",
        intent: "验证流式处理",
        followUps: ["如何取消请求？"],
        scoringRubric: { strong: "完整", acceptable: "基本", weak: "模糊" },
        evidenceIds: ["12"],
      }],
    });
    assert.match(kitMd, /## Q1 \[项目实践核实\] 请介绍你的 SSE 项目？/);
    assert.match(kitMd, /#12/);

    const reportMd = formatAssessmentReportMarkdown({
      headline: "候选人材料复核",
      recommendation: "review",
      runId: "8",
      overallSummary: "具备可核实项目经历",
      strengths: [{ point: "熟悉 FastAPI", evidenceIds: ["12"], quotes: ["Python/FastAPI 项目"] }],
      risks: [{ point: "缺少压测数据", severity: "medium", evidenceIds: ["12"], quotes: [] }],
      followUpQuestions: ["请说明压测方案？"],
      evidenceCoverage: { citedEvidenceIds: ["12"], availableEvidenceCount: 3, ungroundedFilteredCount: 0 },
    });
    assert.match(reportMd, /建议人工复核/);
    assert.match(reportMd, /> Python\/FastAPI 项目/);
    assert.match(reportMd, /证据 #12/);
  });
});
