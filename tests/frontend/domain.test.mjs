import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  applicationStatusBadge,
  applicationTone,
  balancedWeights,
  computeHighlightSegments,
  computeWeightedScore,
  distributeEqualWeights,
  draftStatusBadge,
  formatImportSummary,
  importFinished,
  lines,
  readableReason,
  summarizeRouteCounts,
  toneFor,
} from "../../hr_agent/web/domain.js";

describe("computeWeightedScore", () => {
  it("returns null on empty dimensions, missing inputs, or job version mismatch", () => {
    assert.equal(computeWeightedScore(), null);
    assert.equal(computeWeightedScore({}), null);
    assert.equal(computeWeightedScore({ work: null, evaluation: {} }), null);
    assert.equal(computeWeightedScore({ work: { details: null }, evaluation: { jobVersion: undefined } }), null);

    const work = { details: { version: 2, dimensions: [] } };
    assert.equal(
      computeWeightedScore({ work, evaluation: { runId: "r1", jobVersion: 2, dimensions: [] }, item: { reviews: [] } }),
      null,
    );
    assert.equal(
      computeWeightedScore({
        work: { details: { version: 2, dimensions: [{ id: "d1", weight: 1 }] } },
        evaluation: { runId: "r1", jobVersion: 1, dimensions: [{ id: "d1", scoreId: "s1", score: 80 }] },
        item: { reviews: [] },
      }),
      null,
    );
  });

  it("computes single-dimension and multi-dimension weighted averages", () => {
    const work = {
      details: {
        version: 3,
        dimensions: [
          { id: "d1", weight: 0.6 },
          { id: "d2", weight: 0.4 },
        ],
      },
    };
    assert.equal(
      computeWeightedScore({
        work: { details: { version: 3, dimensions: [{ id: "d1", weight: 1 }] } },
        evaluation: { runId: "r1", jobVersion: 3, dimensions: [{ id: "d1", scoreId: "s1", score: 87.5 }] },
        item: { reviews: [] },
      }),
      87.5,
    );
    assert.equal(
      computeWeightedScore({
        work,
        evaluation: {
          runId: "r1",
          jobVersion: 3,
          dimensions: [
            { id: "d1", scoreId: "s1", score: 80 },
            { id: "d2", scoreId: "s2", score: 90 },
          ],
        },
        item: { reviews: [] },
      }),
      84,
    );
  });

  it("ignores zero-weight and unscored dimensions", () => {
    const work = {
      details: {
        version: 1,
        dimensions: [
          { id: "d1", weight: 0 },
          { id: "d2", weight: 0.3 },
          { id: "d3", weight: 0.7 },
        ],
      },
    };
    assert.equal(
      computeWeightedScore({
        work,
        evaluation: {
          runId: "r1",
          jobVersion: 1,
          dimensions: [
            { id: "d1", scoreId: "s1", score: 100 },
            { id: "d2", scoreId: "s2", score: 75 },
            { id: "d3", scoreId: "s3", score: null },
          ],
        },
        item: { reviews: [] },
      }),
      75,
    );
    assert.equal(
      computeWeightedScore({
        work: { details: { version: 1, dimensions: [{ id: "d1", weight: 0 }] } },
        evaluation: { runId: "r1", jobVersion: 1, dimensions: [{ id: "d1", scoreId: "s1", score: 100 }] },
        item: { reviews: [] },
      }),
      null,
    );
  });

  it("includes valid score 0 in weighted average", () => {
    const work = {
      details: {
        version: 1,
        dimensions: [
          { id: "d1", weight: 0.5 },
          { id: "d2", weight: 0.5 },
        ],
      },
    };
    assert.equal(
      computeWeightedScore({
        work,
        evaluation: {
          runId: "r1",
          jobVersion: 1,
          dimensions: [
            { id: "d1", scoreId: "s1", score: 0 },
            { id: "d2", scoreId: "s2", score: 80 },
          ],
        },
        item: { reviews: [] },
      }),
      40,
    );
    assert.equal(
      computeWeightedScore({
        work: { details: { version: 1, dimensions: [{ id: "d1", weight: 1 }] } },
        evaluation: { runId: "r1", jobVersion: 1, dimensions: [{ id: "d1", scoreId: "s1", score: 0 }] },
        item: { reviews: [] },
      }),
      0,
    );
  });

  it("applies score revisions only from the latest non-rejected review matching runId", () => {
    const work = {
      details: {
        version: 1,
        dimensions: [
          { id: "d1", weight: 0.5 },
          { id: "d2", weight: 0.5 },
        ],
      },
    };
    const evaluation = {
      runId: "r2",
      jobVersion: 1,
      dimensions: [
        { id: "d1", scoreId: "s1", score: 60 },
        { id: "d2", scoreId: "s2", score: 80 },
      ],
    };
    assert.equal(
      computeWeightedScore({
        work,
        evaluation,
        item: {
          reviews: [
            { runId: "r3", decision: "revise", scoreRevisions: [{ scoreId: "s1", revisedScore: 100 }] },
            { runId: "r2", decision: "revise", scoreRevisions: [{ scoreId: "s1", revisedScore: 90 }] },
            { runId: "r1", decision: "revise", scoreRevisions: [{ scoreId: "s2", revisedScore: 10 }] },
          ],
        },
      }),
      85,
    );
    assert.equal(
      computeWeightedScore({
        work,
        evaluation,
        item: {
          reviews: [
            { runId: "r2", decision: "reject", scoreRevisions: [{ scoreId: "s1", revisedScore: 90 }] },
          ],
        },
      }),
      70,
    );
  });
});

describe("weight validation and distribution", () => {
  it("validates 100% weight totals within 0.01 tolerance", () => {
    assert.equal(balancedWeights(100), true);
    assert.equal(balancedWeights(99.99), true);
    assert.equal(balancedWeights(100.01), true);
    assert.equal(balancedWeights(99.98), false);
    assert.equal(balancedWeights(100.02), false);
    assert.equal(balancedWeights(0), false);
    assert.equal(balancedWeights(Number.NaN), false);
  });

  it("distributes equal weights summing to 100%", () => {
    assert.deepEqual(distributeEqualWeights(0), []);
    assert.deepEqual(distributeEqualWeights(-2), []);
    assert.deepEqual(distributeEqualWeights(1), [100]);
    assert.deepEqual(distributeEqualWeights(2), [50, 50]);
    assert.deepEqual(distributeEqualWeights(3), [33.33, 33.33, 33.34]);
    for (const count of [1, 2, 3, 4, 6, 7, 9]) {
      const shares = distributeEqualWeights(count);
      const sum = shares.reduce((acc, value) => acc + value, 0);
      assert.equal(shares.length, count);
      assert.equal(balancedWeights(sum), true);
    }
  });
});

describe("status and result tone mapping", () => {
  it("maps every workbench category consistently", () => {
    assert.equal(toneFor("job", "open"), "success");
    assert.equal(toneFor("job", "closed"), "danger");
    assert.equal(toneFor("job", "draft"), "info");
    assert.equal(toneFor("job", "other"), "info");

    assert.equal(toneFor("route", "hr_review"), "info");
    assert.equal(toneFor("route", "needs_info"), "warning");
    assert.equal(toneFor("route", "manual_review"), "warning");
    assert.equal(toneFor("route", null), "warning");

    assert.equal(applicationTone({ status: "withdrawn", activeRoute: "hr_review" }), "danger");
    assert.equal(applicationTone({ status: "decided", activeRoute: "needs_info" }), "success");
    assert.equal(applicationTone({ status: "active", activeRoute: "hr_review" }), "info");
    assert.equal(applicationTone({ status: "active", activeRoute: "manual_review" }), "warning");

    assert.equal(toneFor("requirement", "met"), "success");
    assert.equal(toneFor("requirement", "unmet"), "danger");
    assert.equal(toneFor("requirement", "conflict"), "danger");
    assert.equal(toneFor("requirement", "unknown"), "warning");
    assert.equal(toneFor("requirement", undefined), "info");

    assert.equal(toneFor("verification", "answered"), "success");
    assert.equal(toneFor("verification", "declined"), "danger");
    assert.equal(toneFor("verification", "expired"), "danger");
    assert.equal(toneFor("verification", "pending"), "warning");

    assert.equal(toneFor("task", "succeeded"), "success");
    assert.equal(toneFor("task", "failed"), "danger");
    assert.equal(toneFor("task", "cancelled"), "danger");
    assert.equal(toneFor("task", "paused"), "warning");
    assert.equal(toneFor("task", "running"), "info");
  });

  it("formats application status badge and tone", () => {
    assert.deepEqual(applicationStatusBadge({ status: "active", activeRoute: "hr_review" }), {
      label: "资料齐备·待决定",
      tone: "info",
    });
    assert.deepEqual(applicationStatusBadge({ status: "active", activeRoute: "needs_info" }), {
      label: "待补材料",
      tone: "warning",
    });
    assert.deepEqual(applicationStatusBadge({ status: "active", activeRoute: null }), {
      label: "资料待评估",
      tone: "warning",
    });
    assert.deepEqual(applicationStatusBadge({ status: "decided", activeRoute: "needs_info" }), {
      label: "已决策",
      tone: "success",
    });
    assert.deepEqual(applicationStatusBadge({ status: "withdrawn", activeRoute: "hr_review" }), {
      label: "已撤回",
      tone: "danger",
    });
    assert.deepEqual(applicationStatusBadge({ status: "mystery" }), {
      label: "状态待确认",
      tone: "info",
    });
  });

  it("formats outbound draft status badge and tone", () => {
    assert.deepEqual(draftStatusBadge({ status: "draft", approvalId: "a1" }), {
      label: "已审批·待派发",
      tone: "success",
    });
    assert.deepEqual(draftStatusBadge({ status: "draft", approvalDecision: "approved" }), {
      label: "已审批·待派发",
      tone: "success",
    });
    assert.deepEqual(draftStatusBadge({ status: "draft", approvalDecision: "denied" }), {
      label: "草稿 · 已驳回",
      tone: "danger",
    });
    assert.deepEqual(draftStatusBadge({ status: "sent" }), { label: "已发送", tone: "success" });
    assert.deepEqual(draftStatusBadge({ status: "unknown" }), { label: "待核对", tone: "warning" });
    assert.deepEqual(draftStatusBadge({ status: "failed" }), { label: "发送失败", tone: "danger" });
    assert.deepEqual(draftStatusBadge({ status: "draft" }), { label: "草稿", tone: "info" });
    assert.deepEqual(draftStatusBadge({ status: "unexpected_status" }), { label: "状态待确认", tone: "info" });
  });
});

describe("import summary and completion checks", () => {
  it("formats clean and warning import summaries", () => {
    assert.deepEqual(
      formatImportSummary({ items: [{ status: "parsed", taskStatus: "succeeded" }] }, false),
      { message: "简历处理完成（共 1 份，全部解析成功）。", tone: "success" },
    );
    const warned = formatImportSummary({
      items: [
        { status: "parsed", errorCode: "possible_duplicate", taskStatus: "failed" },
        { status: "failed", taskStatus: "paused" },
      ],
    }, true);
    assert.equal(warned.tone, "warning");
    assert.match(warned.message, /疑重 1 份/);
    assert.match(warned.message, /解析失败 1 份/);
    assert.match(warned.message, /失败 1 份/);
    assert.match(warned.message, /暂停 1 份/);
    assert.match(warned.message, /自动筛选状态暂不可用/);
  });

  it("evaluates pipeline completion purely without mutating inputs and guards missing fields", () => {
    assert.deepEqual(importFinished(null, 2), { finished: false, emptyChecks: 0 });
    assert.deepEqual(importFinished(Object.freeze({ status: "pending" }), 0), { finished: false, emptyChecks: 0 });
    assert.deepEqual(importFinished(Object.freeze({ status: "processed" }), 0), { finished: true, emptyChecks: 0 });
    assert.deepEqual(importFinished(Object.freeze({ batchStatus: "processed" }), 0), { finished: true, emptyChecks: 0 });
    assert.deepEqual(importFinished(Object.freeze({ batchStatus: "failed" }), 0), { finished: true, emptyChecks: 0 });

    const idlePipeline = Object.freeze({
      batchStatus: "processed",
      summary: Object.freeze({ tasksQueued: 0, tasksRunning: 0 }),
      items: Object.freeze([Object.freeze({ status: "parsed" })]),
    });
    const first = importFinished(idlePipeline, 0);
    assert.deepEqual(first, { finished: false, emptyChecks: 1 });
    const second = importFinished(idlePipeline, first.emptyChecks);
    assert.deepEqual(second, { finished: false, emptyChecks: 2 });
    const third = importFinished(idlePipeline, second.emptyChecks);
    assert.deepEqual(third, { finished: true, emptyChecks: 3 });

    const busyPipeline = Object.freeze({
      batchStatus: "processed",
      summary: Object.freeze({ tasksQueued: 1, tasksRunning: 0 }),
      items: Object.freeze([Object.freeze({ status: "parsed", taskStatus: "queued" })]),
    });
    assert.deepEqual(importFinished(busyPipeline, 2), { finished: false, emptyChecks: 0 });

    const donePipeline = Object.freeze({
      batchStatus: "processed",
      summary: Object.freeze({ tasksQueued: 0, tasksRunning: 0 }),
      items: Object.freeze([
        Object.freeze({ status: "parsed", taskStatus: "succeeded" }),
        Object.freeze({ status: "failed", errorCode: "identity_conflict" }),
      ]),
    });
    assert.deepEqual(importFinished(donePipeline, 1), { finished: true, emptyChecks: 0 });
  });
});

describe("text and route helpers", () => {
  it("splits trimmed non-empty lines and resolves readable reasons", () => {
    assert.deepEqual(lines("  Python \n\n SQL\n  "), ["Python", "SQL"]);
    assert.deepEqual(lines(null), []);
    assert.equal(readableReason("published_rule_accepts_evidence"), "证据命中岗位规则。");
    assert.equal(readableReason("custom reason"), "custom reason");
  });

  it("summarizes route counts", () => {
    const counts = summarizeRouteCounts([
      { activeRoute: "hr_review" },
      { activeRoute: "needs_info" },
      { activeRoute: "hr_review" },
    ]);
    assert.equal(counts.get(""), "3");
    assert.equal(counts.get("hr_review"), "2");
    assert.equal(counts.get("needs_info"), "1");
    assert.equal(counts.get("manual_review"), "0");
  });

  it("computes highlight segments with term priority and locator fallback", () => {
    assert.deepEqual(computeHighlightSegments("", ["Python"], null), []);
    assert.deepEqual(
      computeHighlightSegments("精通 Python 和 Python3 开发", ["Python", "Python3"], null),
      [
        { text: "精通 ", highlighted: false },
        { text: "Python", highlighted: true },
        { text: " 和 ", highlighted: false },
        { text: "Python3", highlighted: true },
        { text: " 开发", highlighted: false },
      ],
    );
    assert.deepEqual(
      computeHighlightSegments("abcdef", ["missing"], { start: 1, end: 4 }),
      [
        { text: "a", highlighted: false },
        { text: "bcd", highlighted: true },
        { text: "ef", highlighted: false },
      ],
    );
  });
});
