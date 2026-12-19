export const routeNames = {
  hr_review: "资料齐备·待决定",
  needs_info: "待补材料",
  manual_review: "硬条件/冲突待核实",
};

export const statuses = {
  draft: "草稿",
  open: "招聘中",
  closed: "已关闭",
  active: "处理中",
  withdrawn: "已撤回",
  decided: "已决策",
  pending: "待处理",
  complete: "已完成",
  failed: "失败",
  answered: "已回复",
  declined: "拒绝测试",
  expired: "联系超时",
  cancelled: "已取消",
  dispatching: "派发中",
  unknown: "待核对",
  sent: "已发送",
  queued: "排队中",
  running: "运行中",
  paused: "已暂停",
  succeeded: "已完成",
};

export const results = {
  met: "满足",
  unmet: "不满足",
  conflict: "争议",
  unknown: "待验证",
  scored: "已评分",
};

export const kinds = {
  required: "硬性条件",
  preferred: "软性条件",
  bonus: "加分条件",
};

export const advanceReason = "HR 评审后推进面试";

export const reasonNames = {
  no_published_deterministic_rule: "未配置自动匹配词，请结合简历人工判断。",
  no_explicit_rule_match: "现有材料未命中规则，需要继续核实。",
  published_rule_accepts_evidence: "证据命中岗位规则。",
  published_rule_rejects_evidence: "证据命中排除关键词。",
  both_explicit_outcomes_are_supported: "正反证据均命中规则。",
  insufficient_evidence: "现有证据不足。",
  erased: "个人内容已清理。",
  unresolved_evidence_conflict: "证据存在待复核的冲突。",
  required_condition_unmet: "有硬性条件明确不满足。",
  key_evidence_missing: "需要补充关键证据。",
  score_evidence_missing: "缺少评分依据。",
  key_evidence_sufficient: "关键证据充足。",
};

export const auditObjectTypes = {
  job: "岗位",
  application: "投递",
  candidate: "候选人",
  job_rule_template: "规则模板",
  data_erasure_request: "数据清理申请",
  communication_thread: "邮件会话",
  outbound_action: "外联邮件",
  agent_task: "后台任务",
  auth_session: "登录会话",
};

export const auditNames = {
  job_rule_template_created: "创建规则模板",
  job_rule_template_deactivated: "停用规则模板",
  session_created: "创建登录会话",
  session_revoked: "撤销登录会话",
  job_created: "新建岗位",
  job_draft_created: "新增岗位草稿",
  job_published: "发布岗位",
  job_invitation: "生成投递链接",
  job_closed: "关闭岗位",
  evaluation_review: "改分与复核",
  application_decision: "面试决定",
  application_withdrawal: "标记候选人已撤回",
  verification_request_resolved: "结束待验证问题",
  manual_evidence_recorded: "录入人工证据",
  outbound_approval: "外联审批",
  thread_takeover: "人工接管",
  agent_task_transition: "任务状态变更",
  erasure_requested: "提交删除申请",
  erasure_completed: "完成数据清理",
  admin_job_grant_assigned: "授予岗位权限",
  admin_job_grant_revoked: "撤销岗位权限",
};

export const auditReasons = {
  "HR created a draft": "创建岗位草稿",
  "HR created a new draft version": "更新岗位草稿",
  "HR confirmed the job requirements": "确认岗位条件及评分维度",
  "HR issued a scoped invitation": "签发该岗位的投递链接",
  "Review of a fixed message version": "已核对收件人及正文",
  "Authorized erasure request": "已授权的删除申请",
  "Organization governance": "组织治理操作",
  erased: "个人内容已清理",
};

export const draftNames = {
  draft: "草稿",
  dispatching: "派发中",
  unknown: "待核对",
  sent: "已发送",
  failed: "发送失败",
  cancelled: "已取消",
};

export const filters = {
  route: { "": "全部", ...routeNames },
  status: { "": "全部", active: "处理中", decided: "已决策", withdrawn: "已撤回" },
};

export const taskActions = {
  queued: ["pause", "cancel"],
  running: ["pause", "cancel"],
  paused: ["resume", "cancel"],
};

export const taskActionNames = { pause: "暂停", resume: "恢复", cancel: "取消" };

export const defaultRubric = "根据原始证据中的项目贡献、解决问题过程和验证结果评估。";
export const defaultFields = ["skills", "response"];

export const receiptStates = {
  processing: { label: "简历处理中。", tone: "info" },
  received: { label: "申请已接收。", tone: "success" },
  unable_to_process: { label: "暂无法解析简历，请联系招聘方。", tone: "danger" },
};

export const TONE_MAPS = Object.freeze({
  job: Object.freeze({ open: "success", closed: "danger", draft: "info" }),
  route: Object.freeze({ hr_review: "info", needs_info: "warning", manual_review: "warning" }),
  application: Object.freeze({ decided: "success", withdrawn: "danger" }),
  requirement: Object.freeze({ met: "success", unmet: "danger", conflict: "danger", unknown: "warning" }),
  verification: Object.freeze({ answered: "success", declined: "danger", expired: "danger", pending: "warning" }),
  task: Object.freeze({
    succeeded: "success",
    failed: "danger",
    cancelled: "danger",
    paused: "warning",
    queued: "info",
    running: "info",
  }),
  draft: Object.freeze({
    approved: "success",
    sent: "success",
    denied: "danger",
    failed: "danger",
    cancelled: "danger",
    unknown: "warning",
    draft: "info",
    dispatching: "info",
  }),
});

const DEFAULT_TONES = Object.freeze({
  route: "warning",
  verification: "warning",
});

export function toneFor(category, value) {
  const map = TONE_MAPS[category];
  if (map && Object.hasOwn(map, value)) return map[value];
  return Object.hasOwn(DEFAULT_TONES, category) ? DEFAULT_TONES[category] : "info";
}

export function applicationTone(item) {
  if (item?.status === "active") return toneFor("route", item.activeRoute);
  return toneFor("application", item?.status);
}

export function applicationStatusBadge(item) {
  const active = item?.status === "active";
  const label = active ? routeNames[item.activeRoute] || "资料待评估" : statuses[item?.status] || "状态待确认";
  return { label, tone: applicationTone(item) };
}

export function draftStatusBadge(draft) {
  const denied = draft.approvalDecision === "denied" && draft.status === "draft";
  const approved = draft.status === "draft" && !denied && Boolean(draft.approvalId || draft.approvalDecision === "approved");
  if (approved) return { label: "已审批·待派发", tone: toneFor("draft", "approved") };
  if (denied) return { label: "草稿 · 已驳回", tone: toneFor("draft", "denied") };
  return { label: draftNames[draft.status] || "状态待确认", tone: toneFor("draft", draft.status) };
}

export function lines(value) {
  return String(value ?? "").split("\n").map((part) => part.trim()).filter(Boolean);
}

export function readableReason(reason) {
  return Object.hasOwn(reasonNames, reason) ? reasonNames[reason] : reason;
}

export function summarizeRouteCounts(items) {
  const counts = new Map([["", String(items.length)]]);
  for (const route of Object.keys(routeNames)) {
    counts.set(route, String(items.filter((item) => item.activeRoute === route).length));
  }
  return counts;
}

export function computeWeightedScore({ work, evaluation, item } = {}) {
  if (!evaluation || !work?.details || evaluation.jobVersion !== work.details.version) return null;
  const latest = (item?.reviews || []).find((entry) => entry.runId === evaluation.runId);
  const changes = latest && latest.decision !== "reject" ? latest.scoreRevisions || [] : [];
  const revisions = new Map(changes.map((entry) => [entry.scoreId, entry.revisedScore]));
  const weights = new Map((work.details.dimensions || []).map((dimension) => [dimension.id, dimension.weight]));
  let covered = 0;
  let total = 0;
  for (const dimension of evaluation.dimensions || []) {
    const weight = weights.get(dimension.id);
    const score = revisions.get(dimension.scoreId) ?? dimension.score;
    if (weight > 0 && score != null) {
      covered += weight;
      total += score * weight;
    }
  }
  return covered ? Number((total / covered).toFixed(4)) : null;
}

export function balancedWeights(total) {
  return Number.isFinite(total) && Math.abs(total - 100) <= 0.01 + 1e-10;
}

export function distributeEqualWeights(count) {
  if (!Number.isInteger(count) || count <= 0) return [];
  const share = Math.round(10000 / count);
  return Array.from({ length: count }, (_, index) =>
    (index === count - 1 ? 10000 - share * index : share) / 100);
}

export function formatImportSummary(result, usedFallback = false) {
  const entries = result.items || result.files || [];
  const parsing = [];
  const screening = [];
  const duplicates = entries.filter((file) => ["possible_duplicate", "identity_conflict"].includes(file.errorCode)).length;
  const failures = entries.filter((file) => file.status === "failed").length;
  if (duplicates) parsing.push("疑重 " + duplicates + " 份");
  if (failures) parsing.push("解析失败 " + failures + " 份");
  for (const [status, label] of [["failed", "失败"], ["paused", "暂停"], ["cancelled", "取消"]]) {
    const count = entries.filter((file) => file.taskStatus === status).length;
    if (count) screening.push(label + " " + count + " 份");
  }
  let message = "简历处理完成（共 " + entries.length + " 份，" + (parsing.join("、") || "全部解析成功") + "）。";
  if (screening.length) message += "自动筛选：" + screening.join("、") + "，请点进对应候选人重新发起评估。";
  if (usedFallback) message += "自动筛选状态暂不可用，请稍后手动刷新。";
  return { message, tone: parsing.length || screening.length || usedFallback ? "warning" : "success" };
}

export function importFinished(result, emptyChecks = 0) {
  if (!result) return { finished: false, emptyChecks: 0 };
  if (!result.batchStatus) {
    return { finished: ["processed", "failed"].includes(result.status), emptyChecks: 0 };
  }
  const { batchStatus, summary, items } = result;
  const busy = Boolean(summary?.tasksQueued || summary?.tasksRunning);
  if (busy || batchStatus !== "processed") {
    return { finished: !busy && batchStatus === "failed", emptyChecks: 0 };
  }
  // Sparse resumes can still be screened. Unresolved identity conflicts cannot.
  const entries = Array.isArray(items) ? items : [];
  const screenable = entries.filter((file) =>
    file.status === "parsed" || file.errorCode === "insufficient_extractable_data");
  if (screenable.length && screenable.every((file) => !file.taskStatus)) {
    // Allow scheduling to catch up. Three empty checks also bound the wait for draft jobs or disabled automation.
    const nextEmptyChecks = emptyChecks + 1;
    return { finished: nextEmptyChecks >= 3, emptyChecks: nextEmptyChecks };
  }
  return {
    finished: screenable.every((file) => ["succeeded", "failed", "paused", "cancelled"].includes(file.taskStatus)),
    emptyChecks: 0,
  };
}

export function computeHighlightSegments(excerpt, terms, locator) {
  const text = String(excerpt ?? "");
  if (!text) return [];

  const ranges = [];
  const lower = text.toLowerCase();
  const candidates = (terms || []).map((t) => String(t).trim()).filter(Boolean)
    .sort((a, b) => b.length - a.length);
  for (const term of candidates) {
    const needle = term.toLowerCase();
    let offset = 0;
    while (offset < lower.length) {
      const idx = lower.indexOf(needle, offset);
      if (idx === -1) break;
      const end = idx + term.length;
      if (!ranges.some(([s, e]) => idx < e && end > s)) ranges.push([idx, end]);
      offset = end;
    }
  }
  if (!ranges.length && locator && typeof locator.start === "number" && typeof locator.end === "number") {
    const start = Math.max(0, Math.min(text.length, locator.start));
    const end = Math.max(start, Math.min(text.length, locator.end));
    if (end > start) ranges.push([start, end]);
  }
  ranges.sort((a, b) => a[0] - b[0]);

  const segments = [];
  let cursor = 0;
  for (const [start, end] of ranges) {
    if (start > cursor) segments.push({ text: text.slice(cursor, start), highlighted: false });
    segments.push({ text: text.slice(start, end), highlighted: true });
    cursor = end;
  }
  if (cursor < text.length) segments.push({ text: text.slice(cursor), highlighted: false });
  return segments;
}
