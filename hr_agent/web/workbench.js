import { api, byId, command, formatTraceId, node, notice, onSubmit, skeletonStack, statusPill, svgIcon, uploadFiles } from "./client.js";

const routeNames = { hr_review: "资料齐备·待决定", needs_info: "待补材料", manual_review: "硬条件/冲突待核实" };
const statuses = {
  draft: "草稿", open: "招聘中", closed: "已关闭", active: "处理中", withdrawn: "已撤回", decided: "已决策",
  pending: "待处理", complete: "已完成", failed: "失败", answered: "已回复", declined: "拒绝测试",
  expired: "联系超时", cancelled: "已取消", dispatching: "派发中", unknown: "待核对", sent: "已发送",
  queued: "排队中", running: "运行中", paused: "已暂停", succeeded: "已完成",
};
const results = { met: "满足", unmet: "不满足", conflict: "争议", unknown: "待验证", scored: "已评分" };
const kinds = { required: "硬性条件", preferred: "软性条件", bonus: "加分条件" };
const advanceReason = "HR 评审后推进面试";
const reasonNames = {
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
const auditObjectTypes = {
  job: "岗位", application: "投递", candidate: "候选人", job_rule_template: "规则模板",
  data_erasure_request: "数据清理申请", communication_thread: "邮件会话", outbound_action: "外联邮件",
  agent_task: "后台任务", auth_session: "登录会话",
};
const auditNames = {
  job_rule_template_created: "创建规则模板", job_rule_template_deactivated: "停用规则模板",
  session_created: "创建登录会话", session_revoked: "撤销登录会话",
  job_created: "新建岗位", job_draft_created: "新增岗位草稿", job_published: "发布岗位",
  job_invitation: "生成投递链接", job_closed: "关闭岗位", evaluation_review: "改分与复核",
  application_decision: "面试决定", application_withdrawal: "标记候选人已撤回", verification_request_resolved: "结束待验证问题",
  manual_evidence_recorded: "录入人工证据", outbound_approval: "外联审批", thread_takeover: "人工接管",
  agent_task_transition: "任务状态变更", erasure_requested: "提交删除申请", erasure_completed: "完成数据清理",
  admin_job_grant_assigned: "授予岗位权限", admin_job_grant_revoked: "撤销岗位权限",
};
const auditReasons = {
  "HR created a draft": "创建岗位草稿",
  "HR created a new draft version": "更新岗位草稿",
  "HR confirmed the job requirements": "确认岗位条件及评分维度",
  "HR issued a scoped invitation": "签发该岗位的投递链接",
  "Review of a fixed message version": "已核对收件人及正文",
  "Authorized erasure request": "已授权的删除申请",
  "Organization governance": "组织治理操作",
  erased: "个人内容已清理",
};
const draftNames = { draft: "草稿", dispatching: "派发中", unknown: "待核对", sent: "已发送", failed: "发送失败", cancelled: "已取消" };
const filters = { route: { "": "全部", ...routeNames }, status: { "": "全部", active: "处理中", decided: "已决策", withdrawn: "已撤回" } };
const initialQuery = new URLSearchParams(location.search);
const selection = Object.fromEntries(Object.entries(filters).map(([key, options]) => {
  const value = initialQuery.get(key);
  return [key, Object.hasOwn(options, value) ? value : ""];
}));
const taskActions = { queued: ["pause", "cancel"], running: ["pause", "cancel"], paused: ["resume", "cancel"] };
const taskActionNames = { pause: "暂停", resume: "恢复", cancel: "取消" };
const defaultRubric = "根据原始证据中的项目贡献、解决问题过程和验证结果评估。";
const defaultFields = ["skills", "response"];

let session;
let job;
let candidate;
let jobLoad = 0;
let candidateLoad = 0;
let queueLoad = 0;
let queueCursor;
let auditCursor;
let reasonHandler;
let editor;
let evidenceTrigger;
let evidenceRequest = 0;
let fieldUid = 0;

const jobPath = (work) => work.session.root + "/jobs/" + work.id;
const applicationPath = (state) => state.work.session.root + "/applications/" + state.item.id;
const post = (connection, path, data) => request(connection, path, { method: "POST", data, key: command() });
const lines = (value) => value.split("\n").map((part) => part.trim()).filter(Boolean);
const readableReason = (reason) => Object.hasOwn(reasonNames, reason) ? reasonNames[reason] : reason;
const timeFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
const dateLabel = (value) => value ? timeFormat.format(new Date(value)) : "—";
const pill = (text, tone = "info") => statusPill(text, tone);

function emptyCard(headline, subcopy = "", cta = null) {
  const box = node("div", undefined, "queue-empty");
  const iconWrap = node("span", undefined, "empty-icon-wrap");
  iconWrap.setAttribute("aria-hidden", "true");
  iconWrap.append(svgIcon("empty", "empty-icon"));
  box.append(iconWrap, node("p", headline, "empty-headline"));
  if (subcopy) box.append(node("p", subcopy, "empty-subcopy"));
  if (cta) box.append(cta);
  return box;
}

function sameOrigin(path) {
  const url = new URL(path, location.origin);
  if (url.origin !== location.origin) throw Error("无法访问此地址。");
  return url.href;
}

async function authenticated(connection, operation) {
  if (connection !== session) throw Error("请重新连接工作台。");
  try {
    return await operation();
  } catch (error) {
    if (connection !== session) error.handled = true;
    if (error.status === 401 && connection.csrfToken && connection === session) {
      error.handled = true;
      resetWorkbench();
      byId("connection").open = true;
      notice("会话已失效，请重新连接。", true);
    }
    throw error;
  }
}

function request(connection, path, options) {
  return authenticated(connection, () => api(sameOrigin(path), connection.token,
    { ...options, csrfToken: connection.csrfToken }));
}

const polls = new Map();

function stopPoll(kind) {
  const poll = polls.get(kind);
  if (!poll) return;
  polls.delete(kind);
  clearTimeout(poll.timer);
  poll.controller?.abort();
}

function stopPolling() {
  for (const kind of polls.keys()) stopPoll(kind);
}

window.addEventListener("pagehide", stopPolling);
document.addEventListener("visibilitychange", () => {
  for (const poll of polls.values()) {
    clearTimeout(poll.timer);
    if (document.hidden) poll.controller?.abort();
    else poll.schedule?.();
  }
});

function beginPoll(kind, work, onProgress) {
  stopPoll(kind);
  const poll = { attempts: 0 };
  polls.set(kind, poll);
  const current = () => polls.get(kind) === poll && job === work;
  return (path, terminal, finish, fallback) => {
    if (!current()) return;
    notice(kind + "已提交，正在等待处理。");
    poll.schedule = () => {
      if (!current() || document.hidden || poll.controller) return;
      if (poll.attempts >= 30) {
        stopPoll(kind);
        notice(kind + "等待超时，请稍后刷新查看。", true);
        return;
      }
      poll.timer = setTimeout(check, Math.min(500 * 2 ** poll.attempts, 5000));
    };
    async function check() {
      if (!current() || document.hidden) return;
      poll.attempts++;
      poll.controller = new AbortController();
      let result;
      try {
        const signal = AbortSignal.any([poll.controller.signal, AbortSignal.timeout(15000)]);
        result = await request(work.session, path, { signal });
      } catch (error) {
        if (!current()) return;
        if (error.status === 404 && fallback) {
          notice("自动筛选状态暂不可用，请稍后手动刷新。");
          poll.usedFallback = true;
          path = fallback;
          fallback = null;
        } else if (error.status === 401 || error.status === 404) {
          stopPoll(kind);
          notice(kind + (error.status === 401 ? "查询授权失效，请重新连接。" : "记录不存在或无权查看。"), true);
          return;
        }
      } finally {
        poll.controller = null;
      }
      if (!current()) return;
      if (!result || !terminal(result, poll)) {
        if (result) onProgress?.(result, poll);
        return poll.schedule();
      }
      poll.schedule = null;
      try {
        await finish(result, current, poll.usedFallback);
      } catch (error) {
        if (current() && !error?.handled) notice(error.message, true);
      } finally {
        if (current()) stopPoll(kind);
      }
    }
    poll.schedule();
  };
}

function option(label, value) {
  const element = node("option", label);
  element.value = value;
  return element;
}

function action(label, handler, className = "outline") {
  const button = node("button", label, className);
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await handler();
    } catch (error) {
      if (!error?.handled) notice(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

async function runAction(handler) {
  try { await handler(); } catch (error) { if (!error?.handled) notice(error.message, true); }
}

function bindButton(id, handler) {
  const button = byId(id);
  button.addEventListener("click", async () => {
    button.disabled = true;
    try { await runAction(handler); } finally {
      button.disabled = id === "recommend" && (!job?.currentVersion || job.status === "closed");
    }
  });
}

function openReason(title, handler, impact = "", destructive = false) {
  reasonHandler = handler;
  byId("reason-title").textContent = title;
  byId("reason-impact").textContent = impact;
  byId("reason-impact").hidden = !impact;
  byId("confirm-reason").classList.toggle("danger", destructive);
  byId("reason-form").reset();
  byId("reason-error").hidden = true;
  byId("reason-dialog").showModal();
}

byId("cancel-reason").addEventListener("click", () => byId("reason-dialog").close());
onSubmit(byId("reason-form"), async (data) => {
  const handler = reasonHandler;
  const errorNotice = byId("reason-error");
  errorNotice.hidden = true;
  try {
    const reason = data.get("reason").trim();
    if (!reason) throw Error("请输入操作理由。");
    await handler(reason);
    if (handler === reasonHandler) byId("reason-dialog").close();
  } catch (error) {
    if (!error?.handled && handler === reasonHandler) {
      errorNotice.textContent = error.message;
      errorNotice.hidden = false;
    }
  }
});

function updateIntro(connected, hasJobs) {
  const empty = connected && !hasJobs;
  byId("intro-title").textContent = empty ? "创建你的第一个招聘岗位" : "招聘工作台";
  byId("intro-copy").textContent = !connected ? "请先连接工作台。" : empty
    ? "填写岗位描述和筛选规则，保存草稿后即可发布。" : "选择岗位，查看候选人、评估证据和人工决定。";
  byId("intro-new-job").hidden = !empty;
}
byId("intro-new-job").addEventListener("click", () => openJobDialog());

function renderJobNavButton(button, { id, title, status }) {
  button.replaceChildren(node("span", title || "岗位 " + id, "job-nav-title"));
  if (["draft", "closed"].includes(status)) {
    const tag = node("span", statuses[status], "job-nav-status");
    tag.dataset.status = status;
    button.append(tag);
  }
}

async function loadJobs(connection, initial) {
  const list = byId("jobs");
  list.setAttribute("aria-busy", "true");
  if (!list.children.length) list.replaceChildren(skeletonStack(2));
  try {
    const result = initial ?? await request(connection, connection.root + "/jobs");
    if (connection !== session) return;
    list.replaceChildren(...result.items.map((item) => {
      const button = action("", () => selectJob(connection, item.id));
      button.dataset.jobId = item.id;
      renderJobNavButton(button, item);
      if (job?.id === item.id) button.setAttribute("aria-current", "true");
      return button;
    }));
    updateIntro(true, result.items.length > 0);
    if (!result.items.length) {
      list.append(emptyCard("还没有岗位。", "点击上方「新建」创建首个招聘岗位。"));
    }
  } finally {
    if (connection === session) list.setAttribute("aria-busy", "false");
  }
}

function syncJobSelection(work) {
  const targetId = String(work.id);
  let found = false;
  for (const button of byId("jobs").querySelectorAll("[data-job-id]")) {
    if (button.dataset.jobId === targetId) {
      button.setAttribute("aria-current", "true");
      renderJobNavButton(button, { id: targetId, title: work.details?.title, status: work.status });
      found = true;
    } else {
      button.removeAttribute("aria-current");
    }
  }
  return found;
}

async function selectJob(connection, id, { refreshJobs = false } = {}) {
  stopPolling();
  const stamp = ++jobLoad;
  const details = await request(connection, connection.root + "/jobs/" + id);
  if (connection !== session || stamp !== jobLoad) return;
  const changingJob = job?.id !== id;
  const work = {
    ...details,
    session: connection,
    auditLoad: 0,
    candidateMetrics: new Map(),
    routeCountsCache: null,
    communicationAccounts: null,
  };
  job = work;
  candidate = null;
  ++candidateLoad;
  closeEvidence(false);
  byId("intro").hidden = true;
  byId("job-workspace").hidden = false;
  byId("candidate-panel").hidden = true;
  byId("invite-row").hidden = true;
  byId("recommendations").replaceChildren();
  byId("candidate-list").replaceChildren();
  byId("audit-list").replaceChildren();
  byId("more-audit").hidden = true;
  if (changingJob) {
    byId("audit-panel").open = false;
  }
  byId("merge-panel").open = false;
  refreshMergeOptions();
  byId("merge-form").reset();
  byId("job-title").textContent = work.details?.title || "岗位 " + work.id;
  byId("job-status").replaceChildren(pill(statuses[work.status] || "状态待确认",
    work.status === "open" ? "success" : work.status === "closed" ? "danger" : "info"),
  " · 版本 " + (work.latestVersion || "—"));
  byId("publish-job").hidden = !work.draftVersion || work.status === "closed";
  byId("invite-action").hidden = work.status !== "open";
  byId("invite").hidden = work.status !== "open";
  byId("invite-help").hidden = work.status !== "open";
  const closed = work.status === "closed";
  byId("close-job-action").hidden = closed;
  byId("upload-form").hidden = closed;
  byId("upload-draft-hint").hidden = closed || Boolean(work.currentVersion);
  byId("recommend").disabled = closed || !work.currentVersion;
  byId("recommend").title = closed ? "岗位已关闭" : work.currentVersion ? "" : "请先发布岗位";
  byId("edit-job").disabled = work.status === "closed";
  const synced = !refreshJobs && syncJobSelection(work);
  const tasks = [loadCandidates(work), loadOpenAudit(work)];
  if (!synced) tasks.unshift(loadJobs(connection));
  await Promise.all(tasks);
}

function updateFilters(values) {
  Object.assign(selection, values);
  const url = new URL(location.href);
  for (const [key, value] of Object.entries(selection)) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
    for (const chip of byId(key + "-filter").children) chip.setAttribute("aria-pressed", String(chip.value === value));
  }
  history.replaceState(null, "", url);
}

function updateCandidateRow(button, item, work) {
  const active = item.status === "active";
  const detail = active ? routeNames[item.activeRoute] || "资料待评估" : statuses[item.status];
  const tone = item.status === "withdrawn" ? "danger" : item.status === "decided" ? "success" :
    item.activeRoute === "hr_review" ? "info" : "warning";
  button.replaceChildren(item.displayName || "候选人 " + item.candidateId, " ", pill(detail, tone));
  if (active && item.decision === "hold") button.append(pill("暂缓", "warning"));
  const meta = node("span", undefined, "candidate-row-meta");
  button.append(meta);
  renderMetrics(meta, work.candidateMetrics.get(item.id));
}

function renderMetrics(meta, metrics) {
  meta.replaceChildren();
  if (metrics?.score != null) meta.append(node("span", metrics.score.toFixed(1) + " 分", "badge"));
  if (metrics?.flags) meta.append(pill("硬条件待核实 " + metrics.flags, "warning"));
  meta.hidden = !meta.childElementCount;
}

function syncCandidateSelection(id, item = null) {
  for (const button of byId("candidate-list").querySelectorAll("[data-application-id]")) {
    if (button.dataset.applicationId === id) {
      button.setAttribute("aria-current", "true");
      if (item) updateCandidateRow(button, item, job);
    } else button.removeAttribute("aria-current");
  }
}

async function loadCandidates(work, cursor = null, { reuseRouteCounts = false } = {}) {
  if (!cursor && !reuseRouteCounts) work.routeCountsCache = null;
  const stamp = ++queueLoad;
  const list = byId("candidate-list");
  list.setAttribute("aria-busy", "true");
  if (!cursor && !list.querySelector("[data-application-id]")) list.replaceChildren(skeletonStack(3));
  else list.classList.add("is-refreshing");
  try {
    const params = new URLSearchParams();
    if (selection.route) params.set("route", selection.route);
    if (selection.status) params.set("status", selection.status);
    if (cursor) params.set("cursor", cursor);
    const result = await request(work.session, jobPath(work) + "/applications?" + params);
    if (work !== job || stamp !== queueLoad) return;
    if (!cursor) list.replaceChildren();
    for (const item of result.items) {
      const button = action("", () => selectCandidate(work, item.id, null, { scrollToDetail: true }));
      button.dataset.applicationId = item.id;
      updateCandidateRow(button, item, work);
      if (candidate?.item.id === item.id) button.setAttribute("aria-current", "true");
      list.append(button);
    }
    if (!list.children.length) {
      const filtered = Boolean(selection.route || selection.status);
      list.append(emptyCard(
        filtered ? "没有符合筛选条件的候选人。" : "还没有候选人。",
        filtered ? "当前筛选条件下暂无记录，可清除筛选查看全部候选人。" : "可通过批量上传简历或分享投递链接接收候选人。",
        filtered ? action("清除筛选", () => {
          const prevStatus = selection.status;
          updateFilters({ route: "", status: "" });
          return loadCandidates(work, null, { reuseRouteCounts: prevStatus === "" });
        }, "outline btn-sm") : null,
      ));
    }
    queueCursor = result.nextCursor;
    byId("more-candidates").hidden = !queueCursor;
    if (!cursor) await loadRouteCounts(work, stamp, result, { reuse: reuseRouteCounts });
  } finally {
    if (work === job && stamp === queueLoad) {
      list.classList.remove("is-refreshing");
      list.setAttribute("aria-busy", "false");
    }
  }
}

function applyRouteCounts(counts) {
  for (const chip of byId("route-filter").children) {
    chip.querySelector(".filter-count").textContent = counts.get(chip.value) ?? "";
  }
}

function summarizeRouteCounts(items) {
  const counts = new Map([["", String(items.length)]]);
  for (const route of Object.keys(routeNames)) {
    counts.set(route, String(items.filter((item) => item.activeRoute === route).length));
  }
  return counts;
}

async function loadRouteCounts(work, stamp, initialResult = null, { reuse = false } = {}) {
  const status = selection.status;
  const route = selection.route;
  if (!route && initialResult && !initialResult.nextCursor) {
    const counts = summarizeRouteCounts(initialResult.items);
    work.routeCountsCache = { status, counts };
    applyRouteCounts(counts);
    return;
  }
  if (reuse && work.routeCountsCache?.status === status) {
    applyRouteCounts(work.routeCountsCache.counts);
    return;
  }
  const allQuery = new URLSearchParams({ limit: "100" });
  if (status) allQuery.set("status", status);
  const allResult = await request(work.session, jobPath(work) + "/applications?" + allQuery);
  if (work !== job || stamp !== queueLoad) return;
  let counts;
  if (!allResult.nextCursor) {
    counts = summarizeRouteCounts(allResult.items);
  } else {
    counts = new Map([["", allResult.items.length + "+"]]);
    const pending = [];
    for (const key of Object.keys(routeNames)) {
      if (key === route && initialResult && !initialResult.nextCursor) {
        counts.set(key, String(initialResult.items.length));
      } else {
        const query = new URLSearchParams({ limit: "100", route: key });
        if (status) query.set("status", status);
        pending.push(request(work.session, jobPath(work) + "/applications?" + query)
          .then((result) => [key, result.items.length + (result.nextCursor ? "+" : "")]));
      }
    }
    const resolved = await Promise.all(pending);
    if (work !== job || stamp !== queueLoad) return;
    for (const [key, label] of resolved) counts.set(key, label);
  }
  work.routeCountsCache = { status, counts };
  applyRouteCounts(counts);
}

async function selectCandidate(work, id, preferredRun = null, { refreshList = false, scrollToDetail = false } = {}) {
  syncCandidateSelection(id);
  clearDecisionError();
  if (candidate?.item.id !== id) stopPoll("评估");
  const stamp = ++candidateLoad;
  const previous = candidate?.item.id === id ? candidate : null;
  const base = work.session.root + "/applications/" + id;
  const panel = byId("candidate-panel");
  panel.setAttribute("aria-busy", "true");
  if (!previous) {
    candidate = null;
    byId("threads").replaceChildren();
    byId("new-thread-panel").hidden = true;
    byId("new-thread-panel").open = false;
    byId("threads").before(byId("thread-form"));
    panel.hidden = true;
    closeEvidence(false);
    byId("candidate-actions").open = false;
    byId("routing-panel").open = false;
    byId("verification-panel").open = false;
    for (const form of ["review-form", "decision-form", "manual-evidence-form", "routing-form", "thread-form"]) byId(form).reset();
    byId("revision-inputs").hidden = true;
  }
  try {
    const [item, history, verification, routing] = await Promise.all([
      request(work.session, jobPath(work) + "/applications/" + id),
      request(work.session, base + "/evaluations"),
      request(work.session, base + "/verification-requests"),
      request(work.session, base + "/routing-decisions"),
    ]);
    const runId = preferredRun || item.currentRunId || history.items[0]?.runId;
    const evaluation = runId ? await request(work.session, base + "/evaluations/" + runId) : null;
    if (work !== job || stamp !== candidateLoad) return;
    const state = { work, item, evaluation, history: history.items, routing, verification, mailLoad: 0, evalLoad: 0 };
    candidate = state;
    panel.hidden = false;
    const active = item.status === "active";
    byId("candidate-name").textContent = item.displayName || "候选人 " + item.candidateId;
    byId("candidate-contact").textContent = item.contactEmail || item.resumeEmail || "";
    byId("candidate-id").textContent = "编号 #" + item.candidateId;
    byId("candidate-route").replaceChildren(pill(active ? routeNames[item.activeRoute] || "资料待评估" : statuses[item.status],
      item.status === "withdrawn" ? "danger" : item.status === "decided" ? "success" : active && item.activeRoute !== "hr_review" ? "warning" : "info"));
    byId("evaluate").hidden = item.status === "withdrawn" || !work.currentVersion;
    byId("evaluate-action").hidden = byId("evaluate").hidden;
    byId("withdraw-zone").hidden = item.status === "withdrawn";
    byId("manual-evidence-form").hidden = item.status === "withdrawn";
    const evalOptions = byId("evaluation-select");
    evalOptions.replaceChildren(...history.items.map((run) =>
      option("评估 " + run.runId + " · 岗位版本 " + run.jobVersion + " · " + (statuses[run.status] || "状态待确认"), run.runId)));
    if (runId && !history.items.some((run) => run.runId === runId)) evalOptions.append(option("评估 " + runId, runId));
    evalOptions.value = runId || "";
    byId("evaluation-history").hidden = !runId;
    syncCandidateSelection(item.id, item);
    renderEvaluation(state);
    renderRouting(state);
    renderVerification(state);
    if (scrollToDetail && matchMedia("(max-width: 1024px)").matches) {
      panel.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
      byId("candidate-name").focus({ preventScroll: true });
    }
    if (refreshList) await Promise.all([loadCandidates(work), loadMail(state, { refreshAccounts: true })]);
    else await loadMail(state);
  } finally {
    if (work === job && stamp === candidateLoad) panel.setAttribute("aria-busy", "false");
  }
}

async function refreshCandidate(state, runId = state.evaluation?.runId) {
  if (state === candidate) await selectCandidate(state.work, state.item.id, runId, { refreshList: true });
  if (state.work === job) await loadOpenAudit(state.work);
}

function computeWeightedScore({ work, evaluation, item }) {
  if (evaluation.jobVersion !== work.details?.version) return null;
  const latest = item.reviews.find((entry) => entry.runId === evaluation.runId);
  const changes = latest && latest.decision !== "reject" ? latest.scoreRevisions : [];
  const revisions = new Map(changes.map((entry) => [entry.scoreId, entry.revisedScore]));
  const weights = new Map(work.details.dimensions.map((dimension) => [dimension.id, dimension.weight]));
  let covered = 0;
  let total = 0;
  for (const dimension of evaluation.dimensions) {
    const weight = weights.get(dimension.id);
    const score = revisions.get(dimension.scoreId) ?? dimension.score;
    if (weight > 0 && score != null) {
      covered += weight;
      total += score * weight;
    }
  }
  return covered ? Number((total / covered).toFixed(4)) : null;
}

function updateCandidateRowMetrics(work, id, metrics) {
  work.candidateMetrics.set(id, metrics);
  for (const button of byId("candidate-list").querySelectorAll("[data-application-id]")) {
    if (button.dataset.applicationId === id) renderMetrics(button.querySelector(".candidate-row-meta"), metrics);
  }
}

function renderEvaluation(state) {
  const panel = byId("evaluation");
  panel.replaceChildren();
  const scoreOptions = byId("review-form").elements.scoreId;
  scoreOptions.replaceChildren();
  const evaluation = state.evaluation;
  const latestCompleted = state.history.find((run) => run.status === "complete");
  const canReview = evaluation?.status === "complete" && state.item.status === "active" &&
    evaluation.runId === state.item.currentRunId && evaluation.runId === latestCompleted?.runId;
  // Application reviews arrive newest first, including rejected reviews.
  state.latestReview = state.item.reviews.find((item) => item.runId === evaluation?.runId);
  const rejected = state.latestReview?.decision === "reject";
  byId("review-panel").hidden = !canReview;
  byId("review-panel").open = false;
  byId("review-warning").hidden = !canReview || !rejected;
  byId("decision-form").hidden = !canReview || rejected;
  if (evaluation?.errorCode) {
    const err = node("p", "评估错误 · " + evaluation.errorCode, "notice");
    err.setAttribute("data-error", "");
    panel.append(err);
  }
  if (!evaluation || evaluation.status !== "complete") {

    panel.append(emptyCard(
      evaluation ? "评估" + (statuses[evaluation.status] || "状态待确认") + "。" : "此申请尚无评估记录。",
      evaluation ? "等待后台处理或查看上方错误信息后重新发起评估。" : "可通过「更多候选人操作」发起岗位规则评估。",
    ));
    if (evaluation?.evaluatorVersion) panel.append(node("p", "评估器版本 · " + evaluation.evaluatorVersion, "eval-footnote"));
    return;
  }
  const summary = node("div", undefined, "assessment-summary");
  const scored = evaluation.dimensions.filter((dimension) => dimension.score !== null && dimension.evidenceIds.length);
  summary.append(node("p", scored.length + "/" + evaluation.dimensions.length + " 维度有据", "coverage-metric"));

  const hardFlags = evaluation.requirements.filter((item) => item.kind === "required" && ["unmet", "conflict"].includes(item.result));
  const score = computeWeightedScore(state);
  if (score != null) summary.prepend(node("span", "综合得分 " + score.toFixed(1), "total-score-metric"));
  if (evaluation.runId === state.item.currentRunId) {
    updateCandidateRowMetrics(state.work, state.item.id, { score, flags: hardFlags.length });
  }
  if (hardFlags.length) summary.append(pill("硬性条件需复核 · " + hardFlags.map((item) => item.description).join("、"), "danger"));
  const columns = node("div", undefined, "assessment-columns");
  const requirements = node("section", undefined, "assessment-column");
  const dimensions = node("section", undefined, "assessment-column");
  requirements.append(node("h3", "岗位条件"));
  dimensions.append(node("h3", "评分维度"));
  columns.append(requirements, dimensions);
  panel.append(summary, columns);
  if (evaluation.evaluatorVersion) panel.append(node("p", "评估器版本 · " + evaluation.evaluatorVersion, "eval-footnote"));
  for (const requirement of evaluation.requirements) {
    const article = node("article", undefined, "assessment");
    article.dataset.result = requirement.result || "unknown";
    const heading = node("div", undefined, "evidence-heading");
    heading.append(node("span", kinds[requirement.kind] || "岗位条件", "badge"),
      pill(results[requirement.result] || "待确认", { met: "success", unmet: "danger", conflict: "danger", unknown: "warning" }[requirement.result]));
    article.append(heading,
      node("h3", requirement.description || "岗位条件 " + requirement.id),
      node("p", readableReason(requirement.reason)));
    appendEvidence(state, article, requirement.evidenceIds, requirement.description ? [requirement.description] : []);
    requirements.append(article);
  }
  for (const dimension of evaluation.dimensions) {
    const article = node("article", undefined, "assessment dimension");
    const heading = node("div", undefined, "evidence-heading");
    heading.append(node("h3", dimension.name || "评估维度"),
      dimension.score === null
        ? pill(results[dimension.status] || "待验证", "warning")
        : node("span", dimension.score + " 分", "score"));
    article.append(heading);
    if (dimension.score !== null) {
      const meter = node("meter");
      meter.max = 100;
      meter.value = dimension.score;
      meter.setAttribute("aria-label", (dimension.name || "评估维度") + "得分");
      article.append(meter);
    }
    article.append(node("p", "评分依据 · " + dimension.rubric, "secondary"), node("p", readableReason(dimension.rationale)));
    const notes = node("div", undefined, "dimension-notes");
    if (dimension.strengths) notes.append(node("p", "优势 · " + dimension.strengths, "note-box note-box-strength"));
    if (dimension.limitations) notes.append(node("p", "不足 · " + dimension.limitations, "note-box note-box-limit"));
    if (notes.childElementCount) article.append(notes);
    appendEvidence(state, article, dimension.evidenceIds, dimension.name ? [dimension.name] : []);
    dimensions.append(article);
    if (dimension.evidenceIds.length) scoreOptions.append(option(dimension.name || dimension.rubric, dimension.scoreId));
  }
  updateRevisionOptions();
}

function appendEvidence(state, article, ids, highlightTerms = []) {
  const controls = node("div", undefined, "evidence-links");
  for (const id of ids) {
    const button = action("查看证据 " + id, () => revealEvidence(state, id, button, highlightTerms), "outline btn-sm");
    button.setAttribute("aria-controls", "evidence-drawer");
    button.setAttribute("aria-expanded", "false");
    controls.append(button);
  }
  article.append(controls);
}

function buildHighlightedBlockquote(excerpt, terms, locator) {
  const quote = node("blockquote");
  const text = String(excerpt ?? "");
  if (!text) return quote;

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

  let cursor = 0;
  for (const [start, end] of ranges) {
    if (start > cursor) quote.append(document.createTextNode(text.slice(cursor, start)));
    quote.append(node("mark", text.slice(start, end), "evidence-hit"));
    cursor = end;
  }
  if (cursor < text.length) quote.append(document.createTextNode(text.slice(cursor)));
  return quote;
}

function closeEvidence(restore = true) {
  ++evidenceRequest;
  byId("evidence-drawer").hidden = true;
  byId("drawer-backdrop").hidden = true;
  byId("evidence-content").replaceChildren();
  evidenceTrigger?.setAttribute("aria-expanded", "false");
  if (restore && evidenceTrigger?.isConnected) evidenceTrigger.focus();
  evidenceTrigger = undefined;
}

byId("close-evidence").addEventListener("click", () => closeEvidence());
byId("drawer-backdrop").addEventListener("click", () => closeEvidence());
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || document.querySelector("dialog[open]")) return;
  if (!byId("evidence-drawer").hidden) return closeEvidence();
  for (const menu of document.querySelectorAll(".action-menu[open]")) {
    menu.open = false;
    menu.querySelector("summary").focus();
  }
});

async function revealEvidence(state, id, trigger, highlightTerms = []) {
  const stamp = ++evidenceRequest;
  const connection = state.work.session;
  const drawer = byId("evidence-drawer");
  const content = byId("evidence-content");
  drawer.setAttribute("aria-busy", "true");
  try {
    const result = await request(connection, applicationPath(state) + "/evidence/" + id);
    if (state !== candidate || !trigger.isConnected || stamp !== evidenceRequest) return;
    const quote = node("div", undefined, "evidence-quote");
    quote.append(buildHighlightedBlockquote(result.excerpt, highlightTerms, result.locator));
    const meta = node("div", undefined, "evidence-meta-list");
    const sources = { resume: "简历原文", response: "候选人回复", review: "HR 核实" };
    const bases = { source_text: "简历摘录", candidate_statement: "候选人自述", hr_verified: "HR 已核实" };
    if (result.sourceType) meta.append(node("p", "来源 · " + (sources[result.sourceType] || "其他材料")));
    if (result.confidence) meta.append(node("p", "依据类型 · " + (bases[result.confidence] || "其他依据")));
    if (result.locator) {
      const { paragraph, page } = result.locator;
      const position = paragraph ? "第 " + paragraph + " 段" : page ? "第 " + page + " 页" :
        result.responseRound ? "第 " + result.responseRound + " 轮回复" : "见原文";
      const details = node("details", undefined, "workbench-detail");
      details.append(node("summary", "原始位置详情"), node("code", JSON.stringify(result.locator), "evidence-locator"));
      meta.append(node("p", "位置 · " + position), details);
    }
    if (result.responseRound) meta.append(node("p", "问题 " + result.questionId + " · 回答第 " + result.responseRound + " 轮"));
    if (meta.childElementCount) quote.append(meta);
    if (result.sourceUrl) {
      quote.append(action("下载原始简历", async () => {
        const grant = await request(connection, result.sourceUrl);
        const response = await fetch(sameOrigin(grant.url), {
          credentials: "same-origin",
          headers: connection.token ? { Authorization: "Bearer " + connection.token } : {}, cache: "no-store", redirect: "error",
        });
        if (!response.ok) throw Error("原始证据暂不可用。");
        const link = node("a");
        link.href = URL.createObjectURL(await response.blob());
        link.download = "原始简历" + (response.headers.get("Content-Type") === "application/pdf" ? ".pdf" : ".docx");
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 5000);
      }));
    }
    evidenceTrigger?.setAttribute("aria-expanded", "false");
    evidenceTrigger = trigger;
    trigger.setAttribute("aria-expanded", "true");
    content.replaceChildren(quote);
    byId("drawer-backdrop").hidden = false;
    drawer.hidden = false;
    byId("close-evidence").focus();
  } finally {
    if (stamp === evidenceRequest) drawer.setAttribute("aria-busy", "false");
  }
}

function updateRevisionOptions() {
  const form = byId("review-form");
  const selected = candidate?.evaluation?.dimensions.find((item) => item.scoreId === form.elements.scoreId.value);
  form.elements.evidenceId.replaceChildren(...(selected?.evidenceIds || []).map((id) => option("证据 " + id, id)));
}

function renderRoutingItem(item) {
  const entry = node("li");
  entry.append(pill(routeNames[item.route] || "队列待确认", item.route === "hr_review" ? "info" : "warning"),
    node("p", readableReason(item.reason)),
    node("small", (item.reviewerId ? "HR " + item.reviewerId : "规则队列") + " · " + dateLabel(item.createdAt)));
  return entry;
}

function renderRouting(state, appended = null) {
  const history = byId("routing-history");
  if (appended) {
    if (appended.length) {
      if (history.querySelector("[data-empty-placeholder]")) history.replaceChildren();
      history.append(...appended.map(renderRoutingItem));
    }
  } else {
    history.replaceChildren(...state.routing.items.map(renderRoutingItem));
    if (!history.children.length) {
      const empty = node("li", "暂无队列记录。");
      empty.dataset.emptyPlaceholder = "true";
      history.append(empty);
    }
  }
  byId("more-routes").hidden = !state.routing.nextCursor;
  byId("routing-form").hidden = !state.routing.current || state.item.status === "withdrawn";
  if (state.routing.current) byId("routing-form").elements.route.value = state.routing.current.route;
}

function renderVerificationItem(state, item) {
  const entry = node("li");
  const tone = item.status === "answered" ? "success" : ["declined", "expired"].includes(item.status) ? "danger" : "warning";
  const statusLine = node("p");
  statusLine.append(pill(statuses[item.status] || "状态待确认", tone),
    item.responses.length
      ? " · 回复轮次 " + item.responses.map((response) => response.round).join("、")
      : " · 暂无回复");
  entry.append(node("strong", item.question), statusLine);
  if (item.resolution) entry.append(node("small", item.resolution.reason + " · " + dateLabel(item.resolution.resolvedAt)));
  if (item.status === "pending" && state.item.status !== "withdrawn") {
    const actions = node("div", undefined, "evidence-links");
    for (const [status, label] of [["declined", "标记拒绝测试"], ["expired", "标记超时"]]) {
      actions.append(action(label, () => openReason(label, async (reason) => {
        await post(state.work.session, applicationPath(state) + "/verification-requests/" + item.id + "/status", { status, reason });
        await refreshCandidate(state);
        notice("验证状态已记录。", false, "success");
      }, "将结束该待验证问题并写入审计记录。", true), "outline btn-sm"));
    }
    entry.append(actions);
  }
  return entry;
}

function renderVerification(state, appended = null) {
  const list = byId("verification-list");
  if (appended) {
    if (appended.length) {
      if (list.querySelector("[data-empty-placeholder]")) list.replaceChildren();
      list.append(...appended.map((item) => renderVerificationItem(state, item)));
    }
  } else {
    list.replaceChildren(...state.verification.items.map((item) => renderVerificationItem(state, item)));
    if (!list.children.length) {
      const empty = node("li", "暂无验证问题。");
      empty.dataset.emptyPlaceholder = "true";
      list.append(empty);
    }
  }
  byId("more-questions").hidden = !state.verification.nextCursor;
}

async function loadAudit(work, cursor) {
  const stamp = ++work.auditLoad;
  const auditPanel = byId("audit-panel");
  const list = byId("audit-list");
  auditPanel.setAttribute("aria-busy", "true");
  if (!cursor) {
    list.replaceChildren(...Array.from({ length: 4 }, () => {
      const row = node("tr", undefined, "skeleton-row");
      row.setAttribute("aria-hidden", "true");
      for (let i = 0; i < 4; i += 1) {
        const cell = node("td");
        cell.append(node("div", undefined, "skeleton-line"));
        row.append(cell);
      }
      return row;
    }));
  }
  try {
    const path = jobPath(work) + "/audit-events";
    const params = new URLSearchParams({ limit: "20" });
    if (cursor) params.set("cursor", cursor);
    const result = await request(work.session, path + "?" + params);
    if (work !== job || stamp !== work.auditLoad) return;
    if (!cursor) list.replaceChildren();
    for (const entry of result.items) {
      const row = node("tr");
      const time = node("time", dateLabel(entry.occurredAt));
      time.dateTime = entry.occurredAt;
      for (const [label, value] of [
        ["时间", time], ["操作者", entry.actorId ? "HR #" + entry.actorId : "系统"],
        ["动作", (auditNames[entry.action] || "其他操作") +
          (entry.objectType ? " · " + (Object.hasOwn(auditObjectTypes, entry.objectType) ? auditObjectTypes[entry.objectType] : entry.objectType) + (entry.objectId ? " #" + entry.objectId : "") : "")],
        ["理由", Object.hasOwn(auditReasons, entry.reason) ? auditReasons[entry.reason] : entry.reason || "无备注"],
      ]) {
        const cell = node("td");
        cell.dataset.label = label;
        cell.append(value);
        row.append(cell);
      }
      list.append(row);
    }
    if (!list.children.length) {
      const row = node("tr");
      const cell = node("td", "暂无操作记录。", "audit-empty-cell");
      cell.colSpan = 4;
      row.append(cell);
      list.append(row);
    }
    auditCursor = result.nextCursor;
    byId("more-audit").hidden = !auditCursor;
  } finally {
    if (work === job && stamp === work.auditLoad) auditPanel.setAttribute("aria-busy", "false");
  }
}

function loadOpenAudit(work) {
  if (byId("audit-panel").open) return loadAudit(work);
}

function loadCommunicationAccounts(work, { force = false } = {}) {
  if (force) work.communicationAccounts = null;
  if (!work.communicationAccounts) {
    const pending = request(work.session, jobPath(work) + "/communication-accounts");
    work.communicationAccounts = pending;
    pending.catch(() => {
      if (work.communicationAccounts === pending) work.communicationAccounts = null;
    });
  }
  return work.communicationAccounts;
}

async function loadMail(state, { refreshAccounts = false } = {}) {
  const stamp = ++state.mailLoad;
  const connection = state.work.session;
  const [accounts, threads] = await Promise.all([
    loadCommunicationAccounts(state.work, { force: refreshAccounts }),
    request(connection, applicationPath(state) + "/threads"),
  ]);
  const cards = await Promise.all(threads.items.map((thread) => renderThread(state, thread)));
  if (state !== candidate || stamp !== state.mailLoad) return;
  const form = byId("thread-form");
  const select = form.elements.account;
  const previous = select.value;
  select.replaceChildren(...accounts.items.map((account) => option(account.name, account.id)));
  if (accounts.items.some((account) => account.id === previous)) select.value = previous;
  select.parentElement.hidden = accounts.items.length <= 1;
  form.querySelector("button").hidden = !cards.length;
  if (!accounts.items.length) select.append(option("暂无授权账号", ""));
  form.hidden = state.item.status === "withdrawn" || !accounts.items.length;
  byId("threads").replaceChildren(...cards);
  const panel = byId("new-thread-panel");
  panel.hidden = !cards.length || form.hidden;
  panel.open = false;
  if (cards.length) panel.append(form);
  else byId("threads").before(form);
  if (!cards.length && !form.hidden) {
    byId("threads").append(node("p", "填写补问邮件，保存后需人工批准才会发送。", "secondary"), draftForm(state));
  } else if (!cards.length) {
    const message = accounts.items.length ? "暂无邮件沟通。" : "暂无授权发件账号。";
    byId("threads").append(node("p", message, "secondary"));
  }
}

function draftForm(state, path, previous) {
  const uid = ++fieldUid;
  const form = node("form", undefined, "panel-form");
  const recipient = node("input");
  const body = node("textarea");
  recipient.id = "draft-recipient-" + uid;
  recipient.type = "email";
  recipient.name = "recipient";
  recipient.maxLength = 254;
  recipient.required = true;
  recipient.value = previous?.recipient ?? state.item.contactEmail ?? state.item.resumeEmail ?? "";
  body.id = "draft-body-" + uid;
  body.name = "body";
  body.required = true;
  body.maxLength = 16000;
  body.rows = 3;
  body.value = previous?.body || "";
  for (const [text, input] of [["收件邮箱", recipient], ["首次联系正文", body]]) {
    const group = node("div", undefined, "field-group");
    const label = node("label", text);
    label.htmlFor = input.id;
    group.append(label, input);
    if (input === recipient && !previous && !state.item.contactEmail && state.item.resumeEmail) {
      group.append(node("p", "已从简历解析结果预填，发信前请核对。", "field-hint"));
    }
    form.append(group);
  }
  const submit = node("button", previous ? "保存修订草稿" : "保存首次联系草稿", "outline");
  submit.type = "submit";
  form.append(submit);
  onSubmit(form, async (values) => {
    const payload = { recipient: values.get("recipient"), body: values.get("body"), mode: previous?.mode || "first_contact" };
    if (previous) payload.previousActionId = previous.id;
    if (candidate !== state) throw Error("候选人已切换，请重新检查邮件。");
    if (!path) {
      const settings = byId("thread-form");
      const thread = await createThread(state, new FormData(settings));
      path = state.work.session.root + "/threads/" + thread.id;
      if (candidate !== state) return;
      settings.hidden = true;
    }
    await post(state.work.session, path + "/outbound-actions", payload);
    await loadMail(state);
    notice("邮件草稿已保存。", false, "success");
  });
  return form;
}

function taskPanel(state, taskId) {
  const section = node("section", undefined, "task-panel");
  const details = node("div");
  const connection = state.work.session;
  const path = connection.root + "/tasks/" + taskId;
  const load = async () => {
    const task = await request(connection, path);
    if (state !== candidate || !section.isConnected) return;
    const summary = node("p");
    summary.append("任务 " + task.id + " · ", pill(statuses[task.status] || "状态待确认",
      task.status === "succeeded" ? "success" : ["failed", "cancelled"].includes(task.status) ? "danger" :
      task.status === "paused" ? "warning" : "info"));
    const timestamp = node("p", "最近状态变更 · " + dateLabel(task.lastTransitionAt), "secondary");
    const controls = node("div", undefined, "evidence-links");
    for (const [name, label] of Object.entries(taskActionNames)) {
      const destructive = name === "cancel";
      const button = action(label, () => openReason(label + "任务", async (reason) => {
        await post(connection, path + "/transitions", { expectedVersion: task.version, command: name, reason });
        await Promise.all([load(), loadOpenAudit(state.work)]);
        notice("任务状态已更新。", false, "success");
      }, destructive ? "取消后该外联任务将不再派发。" : "", destructive), destructive ? "outline danger btn-sm" : "outline btn-sm");
      button.disabled = !taskActions[task.status]?.includes(name);
      button.setAttribute("aria-disabled", String(button.disabled));
      controls.append(button);
    }
    details.replaceChildren(summary, timestamp);
    if (task.errorCode) {
      const err = node("p", "任务错误 · " + task.errorCode, "notice");
      err.setAttribute("data-error", "");
      details.append(err);
    }
    if (task.steps?.length) {
      const steps = node("ul", undefined, "task-steps");
      for (const step of task.steps) {
        steps.append(node("li", (step.operation || step.key) + " · 第 " + step.attempt + " 次 · " +
          (statuses[step.status] || step.status) + (step.errorCode ? " · " + step.errorCode : "")));
      }
      details.append(steps);
    }
    details.append(controls);
  };
  const refresh = action("查询任务状态", load, "outline btn-sm");
  section.append(refresh, details);
  return { element: section, load: () => refresh.click() };
}

async function renderThread(state, thread) {
  const connection = state.work.session;
  const path = connection.root + "/threads/" + thread.id;
  const [drafts, messages] = await Promise.all([request(connection, path + "/outbound-actions"), request(connection, path + "/messages")]);
  const card = node("article", undefined, "mail-card");
  const modes = { agent: "自动邮件沟通", human: "人工邮件沟通", closed: "邮件沟通已结束" };
  const header = node("div", undefined, "mail-card-header");
  header.append(node("h3", modes[thread.mode] || "邮件沟通"));
  const editable = thread.mode === "agent" && state.item.status !== "withdrawn";
  if (editable) {
    header.append(action("人工接管", () => openReason("人工接管邮件沟通", async (reason) => {
      await post(connection, path + "/takeovers", { expectedVersion: thread.version, reason });
      await Promise.all([loadMail(state), loadOpenAudit(state.work)]);
      notice("已切换为人工邮件沟通。", false, "success");
    }, "接管后系统不再自动起草或跟进本次邮件沟通。"), "outline btn-sm"));
  }
  card.append(header);
  if (editable && !drafts.items.length) card.append(draftForm(state, path));
  for (const draft of drafts.items) {
    const row = node("div", undefined, "mail-entry");
    const denied = draft.approvalDecision === "denied" && draft.status === "draft";
    const heading = node("div", undefined, "assessment-summary");
    const approved = draft.status === "draft" && !denied && (draft.approvalId || draft.approvalDecision === "approved");
    heading.append(approved ? pill("已审批·待派发", "success") : pill(denied ? "草稿 · 已驳回" : draftNames[draft.status] || "状态待确认",
      denied ? "danger" : { sent: "success", failed: "danger", cancelled: "danger", unknown: "warning" }[draft.status]),
    node("code", "v" + draft.version));
    const preview = node("details", undefined, "workbench-detail");
    preview.append(node("summary", "收件人与正文"), node("p", draft.recipient, "secondary"), node("p", draft.body, "literal"));
    row.append(heading, preview);
    if (editable && draft.status === "draft" && !draft.approvalId && !draft.approvalDecision) {
      const approvalPath = connection.root + "/outbound-actions/" + draft.id + "/approvals";
      const approve = async (decision, reason) => {
        await post(connection, approvalPath, { version: draft.version, decision, reason });
        await Promise.all([loadMail(state), loadOpenAudit(state.work)]);
        notice(decision === "approved" ? "邮件已审批，等待派发。" : "邮件草稿已驳回。", false, "success");
      };
      const controls = node("div", undefined, "evidence-links");
      controls.append(action("批准此版本", () => approve("approved", "HR 已核对收件人及正文"), "outline btn-sm"),
        action("驳回此版本", () => openReason("驳回邮件草稿", (reason) => approve("denied", reason),
          "此版本会留下驳回记录，不进入派发。", true), "outline danger btn-sm"));
      row.append(controls);
    }
    if (editable && draft.status === "draft" && draft.approvalDecision === "denied") {
      row.append(action("修订草稿", () => {
        if (!row.querySelector("form")) row.append(draftForm(state, path, draft));
      }, "outline btn-sm"));
    }
    if (draft.taskId) {
      const progress = node("details", undefined, "workbench-detail");
      const task = taskPanel(state, draft.taskId);
      progress.append(node("summary", "派发进度"), task.element);
      progress.addEventListener("toggle", () => {
        if (progress.open && progress.isConnected) task.load();
      }, { once: true });
      row.append(progress);
    }
    card.append(row);
  }
  for (const message of messages.items) {
    const entry = node("div", undefined, "mail-entry");
    entry.append(node("strong", message.direction === "inbound" ? "候选人回复" : "已发送"),
      node("p", message.bodyPreview || "正文不可用", "literal"));
    card.append(entry);
  }
  return card;
}

const sessionPath = "/api/v1/auth/session";
const connectForm = byId("connect-form");

onSubmit(connectForm, async (values) => {
  const data = { orgId: values.get("organization"), token: values.get("token") };
  let auth;
  try {
    auth = await api(sessionPath, null, { method: "POST", data });
  } catch (error) {
    if (error.status === 401) throw Error("凭证无效、已过期或与组织不匹配，请检查后重试。");
    if (![404, 405, 501].includes(error.status)) throw error;
    auth = data;
  }
  await enterWorkbench(auth);
});

async function restoreSession() {
  const submit = connectForm.querySelector("button");
  submit.disabled = true;
  try {
    await enterWorkbench(await api(sessionPath));
  } catch (error) {
    if (!error?.handled && (session || ![401, 404].includes(error.status))) notice("恢复会话失败，请重新连接。", true);
  } finally {
    submit.disabled = false;
  }
}
restoreSession();

byId("logout").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    if (session?.csrfToken) {
      await api("/api/v1/auth/logout", null, { method: "POST", csrfToken: session.csrfToken });
    }
  } catch (error) {
    if (error.status !== 401) {
      button.disabled = false;
      return notice("退出登录失败，请稍后重试。", true);
    }
  }
  location.reload();
});

function resetWorkbench() {
  stopPolling();
  closeEvidence(false);
  if (byId("confirm-dialog").open) finishConfirm(false);
  if (templateDialog.open) closeTemplate();
  for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
  if (session) session.csrfToken = undefined;
  session = null;
  byId("logout").hidden = true;
  byId("org-indicator").hidden = true;
  byId("org-indicator").textContent = "";
  byId("connection-summary").textContent = "连接工作台";
  job = candidate = null;
  ++jobLoad;
  ++candidateLoad;
  updateIntro(false, false);
  byId("intro").hidden = false;
  byId("job-workspace").hidden = true;
  byId("new-job").disabled = true;
  byId("jobs").replaceChildren();
  byId("jobs").setAttribute("aria-busy", "false");
}

async function enterWorkbench({ orgId, token, csrfToken }) {
  const connection = { root: "/api/v1/organizations/" + encodeURIComponent(orgId), token, csrfToken };
  const initial = token ? await api(connection.root + "/jobs", token) : null;
  resetWorkbench();
  session = connection;
  byId("logout").hidden = false;
  byId("org-indicator").textContent = "组织 #" + orgId;
  byId("org-indicator").hidden = false;
  byId("connection-summary").textContent = "当前组织 #" + orgId + "（切换）";
  connectForm.reset();
  await loadJobs(connection, initial);
  if (connection !== session) return;
  byId("connection").open = false;
  byId("new-job").disabled = false;
  notice("工作台已连接。", false, "success");
}

function addEditorRow(kind, existing = null, prefix = "") {
  const uid = ++fieldUid;
  const template = byId(kind === "hard" ? "hard-rule-template" : "dimension-template");
  const row = template.content.firstElementChild.cloneNode(true);
  const control = (name) => row.querySelector('[data-field="' + name + '"]');
  for (const field of row.querySelectorAll("[data-field]")) {
    const fieldName = field.dataset.field;
    field.id = kind + "-" + fieldName + "-" + uid;
    const label = row.querySelector('[data-label-for="' + fieldName + '"]');
    if (label) label.htmlFor = field.id;
  }
  if (kind === "hard") {
    control("description").value = existing?.description || "";
    control("accept").value = existing?.accept?.join("\n") || "";
    control("reject").value = existing?.reject?.join("\n") || "";
    control("matchMode").value = existing ? (existing.matchMode || "exact") : "token";
    if (existing) {
      row.dataset.existing = "yes";
      row.dataset.fields = JSON.stringify(existing.fields || []);
      row.dataset.keyEvidence = existing.keyEvidence ? "yes" : "no";
    }
  } else {
    control("name").value = existing ? existing.name ?? "" : "项目能力";
    control("rubric").value = existing ? existing.rubric ?? "" : defaultRubric;
    const weight = existing ? existing.weight : 1;
    control("weight").value = weight == null ? "" : Number((weight * 100).toFixed(2));
  }
  row.querySelector("[data-remove]").addEventListener("click", () => {
    row.remove();
    if (!prefix) editor.rulesDirty = editor.dirty = true;
    updateWeight(prefix);
  });
  byId(prefix + (kind === "hard" ? "hard-rules" : "job-dimensions")).append(row);
  return row;
}

function weightTotal(prefix) {
  return Array.from(byId(prefix + "job-dimensions").querySelectorAll('[data-field="weight"]'))
    .reduce((sum, field) => sum + Number(field.value), 0);
}

function balancedWeights(total) {
  return Math.abs(total - 100) <= 0.01 + 1e-10;
}

function equalizeWeights(prefix) {
  const fields = byId(prefix + "job-dimensions").querySelectorAll('[data-field="weight"]');
  if (!fields.length) return;
  const share = Math.round(10000 / fields.length);
  fields.forEach((field, index) => {
    field.value = (index === fields.length - 1 ? 10000 - share * index : share) / 100;
  });
  if (!prefix) editor.rulesDirty = editor.dirty = true;
  updateWeight(prefix);
}

function updateWeight(prefix = "") {
  const total = weightTotal(prefix);
  const balanced = balancedWeights(total);
  byId(prefix + "weight-total").textContent = "权重合计 " + Number(total.toFixed(2)) + "%（须达到 100%）";
  if (!prefix) byId("save-job").disabled = !balanced;
  byId(prefix + "weight-error").hidden = balanced;
}

const templateSelect = byId("job-template");
const templateStatus = byId("template-status");

function fillRules(details) {
  editor.rulesDirty = false;
  const form = byId("job-form");
  byId("hard-rules").replaceChildren();
  byId("job-dimensions").replaceChildren();
  const requirements = details?.requirements || [];
  const hard = requirements.filter((item) => item.kind === "required");
  for (const item of hard.length ? hard : [null]) addEditorRow("hard", item);
  for (const item of details?.dimensions?.length ? details.dimensions : [null]) addEditorRow("dimension", item);
  for (const kind of ["preferred", "bonus"]) {
    form.elements[kind].value = requirements.filter((item) => item.kind === kind).map((item) => item.description).join("\n");
  }
  updateWeight();
}

const templateList = byId("template-list");
const templateResult = byId("template-result");
const templateDialog = byId("template-dialog");
const templateForm = byId("template-form");

function renderTemplate(state, item) {
  const card = node("article", undefined, "assessment");
  card.append(node("strong", item.name), node("p", item.description),
    node("p", (item.active ? "可用" : "已停用") + " · 第 " + item.version + " 版 · " +
      item.requirements.length + " 项条件 · " + item.dimensions.length + " 个维度"));
  if (item.active) {
    const button = node("button", "停用", "outline btn-sm");
    button.type = "button";
    button.addEventListener("click", () => {
      templateResult.textContent = "";
      openReason("停用模板「" + item.name + "」", async (reason) => {
        if (editor !== state || session !== state.connection || button.disabled) return;
        button.disabled = true;
        try {
          await post(state.connection, state.connection.root + "/job-rule-templates/" + item.id +
            "/deactivations", { expectedVersion: item.version, reason });
        } catch (error) {
          button.disabled = false;
          if ([409, 403, 404].includes(error.status) && editor === state && session === state.connection) {
            const message = error.status === 409 ? "模板已更新或停用。" : "模板不存在或无权停用。";
            await loadTemplates(state);
            throw Error(message + "已尝试自动刷新模板，请核对后重试。");
          }
          throw error;
        }
        if (editor !== state || session !== state.connection) return;
        templateResult.textContent = "模板已停用。";
        await loadTemplates(state);
      }, "停用后无法再套用此模板，已建岗位不受影响。", true);
    });
    card.append(button);
  }
  templateList.append(card);
}

// Clone the empty job controls once, before any job or template data is loaded.
const templateRules = byId("template-rules");
for (const id of ["hard-rules", "job-dimensions"]) {
  const group = byId(id).closest("fieldset").cloneNode(true);
  for (const field of group.querySelectorAll("[id]")) field.id = "template-" + field.id;
  for (const label of group.querySelectorAll("label[for]")) label.htmlFor = "template-" + label.htmlFor;
  templateRules.append(group);
}

function closeTemplate() {
  templateDialog.close();
  templateForm.reset();
  templateRules.remove();
}

function openTemplate(copy) {
  const preview = byId("template-preview");
  preview.hidden = !copy;
  preview.replaceChildren();
  byId("template-name").removeAttribute("aria-invalid");
  if (copy) {
    const error = byId("job-error");
    error.hidden = true;
    try {
      const { requirements, dimensions } = readRules(new FormData(byId("job-form")),
        editor.templates.get(templateSelect.value) || editor.work?.details);
      const names = (kind) => requirements.filter((item) => item.kind === kind).map((item) => item.description);
      const hard = names("required");
      preview.append(node("p", "硬性条件 " + hard.length + " 项 " + hard.join("、")),
        node("p", "软性条件 " + names("preferred").length + " 项 · 加分条件 " + names("bonus").length + " 项"),
        node("p", dimensions.map((item) => item.name + " " + Number((item.weight * 100).toFixed(2)) + "%").join("、")));
    } catch (problem) {
      error.textContent = problem.message;
      error.hidden = false;
      error.scrollIntoView({ block: "nearest" });
      return;
    }
  }
  preview.before(templateRules);
  templateForm.reset();
  templateResult.textContent = "";
  byId("template-error").hidden = true;
  byId("template-title").textContent = copy ? "另存为规则模板" : "新建规则模板";
  templateRules.hidden = copy;
  byId("template-hard-rules").replaceChildren();
  byId("template-job-dimensions").replaceChildren();
  if (!copy) {
    addEditorRow("hard", null, "template-");
    addEditorRow("dimension", null, "template-");
    updateWeight("template-");
  }
  templateDialog.showModal();
}

byId("new-template").addEventListener("click", () => openTemplate(false));
byId("save-as-template").addEventListener("click", () => openTemplate(true));
byId("cancel-template").addEventListener("click", closeTemplate);
templateDialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  if (!byId("create-template").disabled) closeTemplate();
});
templateForm.addEventListener("input", (event) => {
  if (event.target?.matches?.('[data-field="weight"]')) updateWeight("template-");
});
onSubmit(templateForm, async (values) => {
  const state = editor;
  const errorNotice = byId("template-error");
  errorNotice.hidden = true;
  byId("cancel-template").disabled = true;
  try {
    const name = byId("template-name").value.trim();
    if (!name) {
      byId("template-name").setAttribute("aria-invalid", "true");
      byId("template-name").focus();
      throw Error("请填写模板名称。");
    }
    const description = byId("template-description").value.trim();
    const rules = templateRules.hidden
      ? readRules(new FormData(byId("job-form")), state.templates.get(templateSelect.value) || state.work?.details)
      : readRules(values, null, "template-");
    await post(state.connection, state.connection.root + "/job-rule-templates", { name, description, ...rules });
    if (editor !== state || session !== state.connection) return;
    if (templateRules.hidden) state.rulesDirty = false;
    closeTemplate();
    templateResult.textContent = "模板已保存。";
    await loadTemplates(state);
  } catch (error) {
    if (editor !== state || session !== state.connection) return;
    errorNotice.textContent = [400, 422].includes(error.status) ? "请检查模板名称、条件和评分维度后重试。" : error.message;
    errorNotice.hidden = false;
  } finally {
    byId("cancel-template").disabled = false;
  }
});

async function loadTemplates(state) {
  const templates = new Map();
  const selected = templateSelect.value;
  state.templates = templates;
  templateList.replaceChildren();
  templateSelect.replaceChildren(new Option("手动填写", ""));
  templateSelect.disabled = true;
  templateStatus.textContent = "正在加载模板…";
  const current = () => editor === state && state.connection === session && state.templates === templates;
  try {
    const query = new URLSearchParams({ limit: "100" });
    while (current()) {
      const page = await request(state.connection, state.connection.root + "/job-rule-templates?" + query);
      if (!current()) return;
      for (const item of page.items) templates.set(item.id, item);
      if (!page.nextCursor) break;
      query.set("cursor", page.nextCursor);
    }
    for (const item of templates.values()) {
      if (item.active) templateSelect.add(new Option(item.name, item.id));
      renderTemplate(state, item);
    }
    if (!templates.size) templateList.append(node("p", "还没有规则模板。"));
    if (templates.get(selected)?.active) templateSelect.value = selected;
    state.previousTemplateId = templateSelect.value;
    templateSelect.disabled = templateSelect.options.length === 1;
    templateStatus.textContent = !templateSelect.disabled ? "" : "暂无可用模板，可继续手动填写。";
  } catch (error) {
    if (!current()) return;
    console.warn("模板加载失败", { status: error?.status, code: error?.code, requestId: error?.requestId });
    const trace = formatTraceId(error?.requestId);
    templateStatus.textContent = "模板加载失败，请刷新模板重试，或继续手动填写。" + (trace ? "（追踪号 " + trace + "）" : "");
  }
}

byId("refresh-templates").addEventListener("click", () => loadTemplates(editor));
// A queued close event can arrive after this shared dialog has reopened.
// Settle each request synchronously at the action that closes it.
let resolveConfirm;
function finishConfirm(confirmed) {
  const resolve = resolveConfirm;
  resolveConfirm = null;
  byId("confirm-dialog").close();
  resolve?.(confirmed);
}

byId("confirm-dialog").addEventListener("submit", (event) => {
  event.preventDefault();
  finishConfirm(event.submitter === byId("confirm-ok"));
});
byId("confirm-dialog").addEventListener("cancel", (event) => {
  event.preventDefault();
  finishConfirm(false);
});

function openConfirm(title, message, confirmLabel) {
  const dialog = byId("confirm-dialog");
  if (dialog.open) return Promise.resolve(false);
  byId("confirm-title").textContent = title;
  byId("confirm-message").textContent = message;
  byId("confirm-ok").textContent = confirmLabel;
  return new Promise((resolve) => {
    resolveConfirm = resolve;
    dialog.showModal();
  });
}

templateSelect.addEventListener("change", async () => {
  const state = editor;
  const template = state.templates.get(templateSelect.value);
  if (template && state.rulesDirty) {
    const confirmed = await openConfirm("覆盖当前规则？", "套用模板会替换尚未保存的手工规则。", "确认套用");
    if (editor !== state || !byId("job-dialog").open) return;
    if (!confirmed) {
      templateSelect.value = state.previousTemplateId;
      return;
    }
  }
  state.previousTemplateId = templateSelect.value;
  if (template) fillRules(template);
  editor.dirty = true;
});
byId("job-dialog").addEventListener("close", () => {
  if (byId("job-dialog").open) return;
  editor = null;
  templateList.replaceChildren();
  byId("template-manager").open = false;
  templateResult.textContent = "";
  templateSelect.replaceChildren();
  templateStatus.textContent = "";
});

function openJobDialog(work = null) {
  const form = byId("job-form");
  form.reset();
  editor = { connection: session, work, dirty: false, rulesDirty: false, previousTemplateId: "", saving: false };
  const details = work?.details;
  byId("dialog-title").textContent = work ? "新增岗位草稿" : "新建岗位";
  fillRules(details);
  loadTemplates(editor);
  if (details) {
    form.elements.title.value = details.title;
    form.elements.jd.value = details.jd;
    form.elements.openings.value = details.openings;
    form.elements.salaryMin.value = details.salaryRange?.min ?? "";
    form.elements.salaryMax.value = details.salaryRange?.max ?? "";
  }
  byId("job-error").hidden = true;
  updateWeight();
  byId("job-dialog").showModal();
}

function jobPayload(values, prior) {
  const min = values.get("salaryMin");
  const max = values.get("salaryMax");
  if ((min === "") !== (max === "") || (min !== "" && +min > +max)) throw Error("请填写完整、顺序正确的薪资范围。");
  const rules = readRules(values, prior);
  return { title: values.get("title"), jd: values.get("jd"), openings: Number(values.get("openings")),
    salaryRange: min === "" ? null : { min: Number(min), max: Number(max) }, ...rules };
}

function invalidRule(field, message) {
  const details = field.closest("details");
  if (details) details.open = true;
  field.focus();
  throw Error(message);
}

function readRules(values, prior, prefix = "") {
  const read = (row, key) => row.querySelector('[data-field="' + key + '"]').value.trim();
  const requirements = [];
  for (const row of byId(prefix + "hard-rules").children) {
    const description = read(row, "description");
    const accept = lines(read(row, "accept"));
    const reject = lines(read(row, "reject"));
    if (!description && !accept.length && !reject.length) continue;
    if (!description) invalidRule(row.querySelector('[data-field="description"]'), "请填写硬性技能描述。");
    if (!accept.length && (row.dataset.existing !== "yes" || reject.length || read(row, "matchMode") !== "exact")) {
      accept.push(description);
    }
    if (accept.length > 20 || reject.length > 20 || [...accept, ...reject].some((item) => item.length > 500)) {
      invalidRule(row.querySelector('[data-field="accept"]'), "命中关键词和排除关键词各限 20 项，每项最多 500 字。");
    }
    const fields = row.dataset.fields ? JSON.parse(row.dataset.fields) : defaultFields;
    requirements.push({ kind: "required", description, keyEvidence: row.dataset.keyEvidence === "yes",
      accept, reject, fields: accept.length ? fields.length ? fields : defaultFields : [], matchMode: read(row, "matchMode") });
  }
  for (const kind of ["preferred", "bonus"]) {
    for (const description of lines(values.get(kind))) {
      const existing = prior?.requirements.find((item) => item.kind === kind && item.description === description);
      requirements.push({ kind, description, keyEvidence: existing?.keyEvidence || false });
    }
  }
  const names = new Set();
  const rows = byId(prefix + "job-dimensions").children;
  if (!rows.length) invalidRule(byId(prefix + "add-dimension"), "请至少添加一项评分维度。");
  const dimensions = Array.from(rows, (row) => {
    const name = read(row, "name");
    const rubric = read(row, "rubric");
    const pct = Number(read(row, "weight"));
    if (!name || !rubric) invalidRule(row.querySelector(name ? '[data-field="rubric"]' : '[data-field="name"]'),
      "请填写维度名称和评分依据。");
    if (names.has(name.toLowerCase())) invalidRule(row.querySelector('[data-field="name"]'), "评分维度名称不能重复。");
    names.add(name.toLowerCase());
    const weight = Number((pct / 100).toFixed(6));
    if (!weight || pct <= 0 || pct > 100) invalidRule(row.querySelector('[data-field="weight"]'), "维度权重须大于 0 且不超过 100%。");
    return { name, weight, rubric };
  });
  if (!balancedWeights(weightTotal(prefix))) invalidRule(rows[0].querySelector('[data-field="weight"]'), "评分维度权重合计须为 100%。");
  return { requirements, dimensions };
}

byId("new-job").addEventListener("click", () => openJobDialog());
byId("edit-job").addEventListener("click", () => openJobDialog(job));
async function closeEditor() {
  const state = editor;
  if (!state || state.saving || byId("confirm-dialog").open) return;
  if (state.dirty && !await openConfirm("放弃未保存的岗位修改？", "关闭后当前未保存的岗位信息与规则将丢失。", "放弃修改")) return;
  if (state === editor) byId("job-dialog").close();
}
byId("close-dialog").addEventListener("click", closeEditor);
byId("job-dialog").addEventListener("cancel", (event) => {
  event.preventDefault();
  closeEditor();
});
byId("template-name").addEventListener("invalid", (event) => {
  event.target.setAttribute("aria-invalid", "true");
  byId("template-error").textContent = "请填写模板名称。";
  byId("template-error").hidden = false;
});
byId("template-name").addEventListener("input", (event) => event.target.removeAttribute("aria-invalid"));
for (const prefix of ["", "template-"]) {
  byId(prefix + "equalize-weights").addEventListener("click", () => equalizeWeights(prefix));
}
byId("job-form").addEventListener("input", (event) => {
  if (event.target?.matches?.("[data-field], [name=preferred], [name=bonus]")) editor.rulesDirty = true;
  editor.dirty = true;
  if (event.target?.matches?.('[data-field="weight"]')) updateWeight();
});
for (const [id, kind] of [["add-hard-rule", "hard"], ["add-dimension", "dimension"]]) {
  for (const prefix of ["", "template-"]) {
    byId(prefix + id).addEventListener("click", () => {
      if (!prefix) editor.rulesDirty = editor.dirty = true;
      addEditorRow(kind, kind === "dimension" ? {} : null, prefix).querySelector("input").focus();
      updateWeight(prefix);
    });
  }
}
templateRules.remove();
onSubmit(byId("job-form"), async (values) => {
  const { connection, work } = editor;
  const errorNotice = byId("job-error");
  errorNotice.hidden = true;
  editor.saving = true;
  try {
    const template = editor.templates.get(templateSelect.value);
    const body = jobPayload(values, template || work?.details);
    if (template) body.templateId = template.id;
    if (work) {
      await post(connection, jobPath(work) + "/versions", { ...body, expectedVersion: work.latestVersion });
      await selectJob(connection, work.id, { refreshJobs: true });
    } else {
      const created = await post(connection, connection.root + "/jobs", body);
      await selectJob(connection, created.id, { refreshJobs: true });
    }
    byId("job-dialog").close();
    notice("岗位草稿已保存，请检查后发布。", false, "success");
  } catch (error) {
    if (error?.handled) return;
    errorNotice.textContent = templateSelect.value && error.status === 404
      ? "模板可能已停用，请刷新模板后重新选择。" : error.message;
    errorNotice.hidden = false;
  } finally {
    if (editor) editor.saving = false;
  }
});

bindButton("publish-job", async () => {
  const work = job;
  await post(work.session, jobPath(work) + "/versions/" + work.draftVersion + "/publish", { expectedVersion: work.latestVersion });
  if (work === job) await selectJob(work.session, work.id, { refreshJobs: true });
  notice("岗位已发布。", false, "success");
});
byId("close-job").addEventListener("click", () => {
  const work = job;
  openReason("关闭岗位", async (reason) => {
    await post(work.session, jobPath(work) + "/closures", { expectedVersion: work.latestVersion, reason });
    if (work === job) await selectJob(work.session, work.id, { refreshJobs: true });
    notice("岗位已关闭。", false, "success");
  }, "当前状态为" + (statuses[work.status] || "待确认") + "。关闭后停止接收新投递。", true);
});
bindButton("invite", async () => {
  const work = job;
  const invite = await post(work.session, jobPath(work) + "/invitations", {});
  if (work !== job) return;
  byId("invite-row").hidden = false;
  byId("invite-url").value = sameOrigin(invite.url);
  byId("invite-url").select();
  notice("投递链接已生成。", false, "success");
});
document.addEventListener("click", (event) => {
  for (const menu of document.querySelectorAll(".action-menu[open]")) {
    if (menu.contains(event.target) && !event.target.closest("button, a")) continue;
    menu.open = false;
    if (menu.contains(document.activeElement) || document.activeElement === document.body) {
      menu.querySelector("summary").focus({ preventScroll: true });
    }
  }
});

let copyTimer;
bindButton("copy-invite", async () => {
  const input = byId("invite-url");
  const button = byId("copy-invite");
  const work = job;
  try {
    await navigator.clipboard.writeText(input.value);
  } catch {
    if (job !== work) return;
    input.select();
    if (!document.execCommand("copy")) throw Error("复制失败，请手动复制投递链接。");
  }
  if (job !== work) return;
  button.textContent = "已复制";
  notice("投递链接已复制。", false, "success");
  clearTimeout(copyTimer);
  copyTimer = setTimeout(() => { button.textContent = "复制链接"; }, 2000);
});

bindButton("reload", () => {
  if (candidate) return refreshCandidate(candidate);
  if (job) job.communicationAccounts = null;
  return loadCandidates(job);
});
for (const [key, options] of Object.entries(filters)) {
  for (const [value, label] of Object.entries(options)) {
    const chip = node("button", label, "outline");
    chip.type = "button";
    chip.value = value;
    chip.setAttribute("aria-pressed", String(selection[key] === value));
    if (key === "route") {
      const count = node("span", undefined, "filter-count");
      count.setAttribute("aria-hidden", "true");
      chip.append(count);
    }
    chip.addEventListener("click", () => {
      const prevStatus = selection.status;
      updateFilters({ [key]: value });
      runAction(() => loadCandidates(job, null, { reuseRouteCounts: selection.status === prevStatus }));
    });
    byId(key + "-filter").append(chip);
  }
}
for (const link of document.querySelectorAll("[data-open-panel]")) {
  link.addEventListener("click", (event) => {
    event.preventDefault();
    const menu = link.closest(".action-menu");
    if (menu) menu.open = false;
    const panel = document.querySelector(link.hash);
    panel.open = true;
    panel.querySelector("summary").focus();
    panel.scrollIntoView({ block: "nearest" });
  });
}
bindButton("more-candidates", () => loadCandidates(job, queueCursor));
byId("audit-panel").addEventListener("toggle", () => {
  if (job && byId("audit-panel").open) runAction(() => loadAudit(job));
});
bindButton("more-audit", () => loadAudit(job, auditCursor));

bindButton("recommend", async () => {
  const work = job;
  if (!work.currentVersion) throw Error("请先发布岗位。");
  const batch = await post(work.session, jobPath(work) + "/recommendations", { jobVersion: work.currentVersion });
  const report = await request(work.session, batch.statusUrl);
  if (work !== job) return;
  const list = node("ol", undefined, "recommendations-list");
  for (const item of report.items) {
    const row = node("li");
    const score = item.report.ranking?.score;
    const label = (item.report.displayName || "候选人 " + item.report.candidateId) +
      " · " + (score ?? "待验证") + " · " + (item.eligibleNow ? "当前可推进" : "历史推荐");
    row.append(action(label, () => selectCandidate(work, item.applicationId, null, { scrollToDetail: true }),
      "outline recommendation-item"));
    list.append(row);
    if (item.eligibleNow) updateCandidateRowMetrics(work, item.applicationId,
      { ...work.candidateMetrics.get(item.applicationId), score });
  }
  byId("recommendations").replaceChildren(report.items.length ? list : node("p", "没有符合条件的推荐。", "secondary"));
});
function formatImportSummary(result, usedFallback) {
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

function importFinished(result, poll) {
  if (!result.batchStatus) return ["processed", "failed"].includes(result.status);
  const { batchStatus, summary, items } = result;
  const busy = summary.tasksQueued || summary.tasksRunning;
  if (busy || batchStatus !== "processed") {
    poll.emptyChecks = 0;
    return !busy && batchStatus === "failed";
  }
  // Sparse resumes can still be screened. Unresolved identity conflicts cannot.
  const screenable = items.filter((file) =>
    file.status === "parsed" || file.errorCode === "insufficient_extractable_data");
  if (screenable.length && screenable.every((file) => !file.taskStatus)) {
    // Allow scheduling to catch up. Three empty checks also bound the wait for draft jobs or disabled automation.
    poll.emptyChecks = (poll.emptyChecks || 0) + 1;
    return poll.emptyChecks >= 3;
  }
  poll.emptyChecks = 0;
  return screenable.every((file) => ["succeeded", "failed", "paused", "cancelled"].includes(file.taskStatus));
}

onSubmit(byId("upload-form"), async (data) => {
  const work = job;
  const files = data.getAll("resumes").filter((item) => item.size > 0);
  if (!files.length) throw Error("请选择至少一份简历。");
  stopPoll("简历");
  const submit = byId("upload-form").querySelector("button");
  submit.textContent = "上传中…";
  notice("正在上传 " + files.length + " 份简历…");
  let batch;
  const path = jobPath(work) + "/imports";
  try {
    const manifest = await authenticated(work.session, () =>
      uploadFiles(jobPath(work), work.session.token, files, work.session.csrfToken));
    if (work !== job) return;
    batch = await post(work.session, path, manifest);
  } finally {
    submit.textContent = "上传";
  }
  if (work !== job) return;
  const watch = beginPoll("简历", work, ({ items = [], summary, batchStatus }, poll) => {
    if (poll.usedFallback) return notice("正在解析简历，自动筛选状态暂不可用，请稍后手动刷新。");
    if (batchStatus !== "processed") {
      const parsed = items.filter((file) => file.status === "parsed").length;
      notice("正在解析简历（已解析 " + parsed + "/" + files.length + " 份）…");
    } else if (summary.tasksQueued || summary.tasksRunning) {
      notice("解析完成，自动筛选中（排队 " + summary.tasksQueued + " / 运行 " + summary.tasksRunning + "）…");
    } else notice("简历已解析，正在检查自动筛选任务…");
  });
  byId("upload-form").reset();
  const batchPath = path + "/" + batch.id;
  watch(batchPath + "/pipeline-status", importFinished, async (result, current, usedFallback) => {
    const { message, tone } = formatImportSummary(result, usedFallback);
    notice(message, (result.batchStatus || result.status) === "failed", tone);
    if (work === job && byId("merge-panel").open) refreshMergeOptions();
    await loadCandidates(work);
  }, batchPath);
});
let mergeLoad = 0;
const mergeSource = byId("merge-source");
const mergeTarget = byId("merge-target");
const mergeMessage = byId("merge-message");
const mergeRetry = byId("merge-retry");
byId("merge-panel").addEventListener("toggle", refreshMergeOptions);
mergeRetry.addEventListener("click", refreshMergeOptions);
async function refreshMergeOptions() {
  const stamp = ++mergeLoad;
  const work = job;
  mergeSource.replaceChildren(option("请选择疑重档案", ""));
  mergeTarget.replaceChildren(option("请选择主档案", ""));
  mergeSource.onchange = null;
  mergeRetry.hidden = byId("merge-form").hidden = true;
  mergeMessage.textContent = "";
  if (!work || !byId("merge-panel").open) return;
  mergeMessage.textContent = "正在加载疑重档案…";
  const duplicates = new Map();
  try {
    let cursor;
    do {
      const query = new URLSearchParams({ limit: 100 });
      if (cursor) query.set("cursor", cursor);
      const result = await request(work.session, jobPath(work) + "/duplicate-candidates?" + query);
      if (work !== job || stamp !== mergeLoad) return;
      for (const item of result.items) duplicates.set(item.sourceCandidateId, item);
      cursor = result.nextCursor;
    } while (cursor);
    for (const [id, item] of duplicates) {
      const reason = item.reasonCode === "identity_conflict" ? "身份冲突" : "疑似重复";
      mergeSource.append(option((item.sourceName || "候选人") + " · 编号 " + id + " · " + reason, id));
    }
    mergeSource.onchange = () => {
      const source = duplicates.get(mergeSource.value);
      const targets = source?.suggestedTargets ?? [];
      mergeTarget.replaceChildren(option("请选择主档案", ""));
      for (const item of targets) {
        mergeTarget.append(option((item.displayName || "候选人") + " · 编号 " + item.candidateId, item.candidateId));
      }
      mergeMessage.textContent = source && !targets.length ? "暂无建议主档案，请先核实候选人信息。" : "";
    };
    byId("merge-form").hidden = !duplicates.size;
    mergeMessage.textContent = duplicates.size ? "" : "本岗位暂无待归并的疑重档案。";
  } catch (error) {
    if (work !== job || stamp !== mergeLoad) return;
    mergeMessage.textContent = error.status === 401 ? error.message : "疑重档案加载失败，请重试。";
    mergeRetry.hidden = false;
  }
}
onSubmit(byId("merge-form"), async (data) => {
  const work = job;
  const sourceCandidateId = data.get("sourceId");
  const targetCandidateId = data.get("targetId");
  if (!sourceCandidateId || !targetCandidateId) throw Error("请选择两份候选人档案。");
  if (sourceCandidateId === targetCandidateId) throw Error("重复档案与保留主档案必须不同。");
  await post(work.session, jobPath(work) + "/candidate-merge-reviews", {
    sourceCandidateId, targetCandidateId, decision: data.get("decision"), reason: data.get("reason"),
  });
  if (work === job) {
    byId("merge-form").reset();
    refreshMergeOptions();
    await Promise.all([loadCandidates(work), loadOpenAudit(work)]);
  }
  notice("合并复核已记录。", false, "success");
});

byId("evaluation-select").addEventListener("change", () => runAction(async () => {
  const state = candidate;
  const stamp = ++state.evalLoad;
  const runId = byId("evaluation-select").value;
  const evaluation = await request(state.work.session, applicationPath(state) + "/evaluations/" + runId);
  if (state !== candidate || stamp !== state.evalLoad) return;
  state.evaluation = evaluation;
  renderEvaluation(state);
}));
bindButton("evaluate", async () => {
  const state = candidate;
  const path = applicationPath(state) + "/evaluations";
  const accepted = await post(state.work.session, path, {
    jobVersion: state.work.currentVersion, expectedVersion: state.item.version,
  });
  if (state !== candidate) return;
  const watch = beginPoll("评估", state.work);
  watch(path + "/" + accepted.runId, (run) => ["complete", "failed"].includes(run.status), async (result, current) => {
    await refreshCandidate(candidate, accepted.runId);
    if (!current()) return;
    if (result.status === "failed") notice("评估失败，请查看评估详情。", true);
    else notice("评估已完成。", false, "success");
  });
});
byId("withdraw").addEventListener("click", () => {
  const state = candidate;
  openReason("标记候选人已撤回", async (reason) => {
    await post(state.work.session, jobPath(state.work) + "/applications/" + state.item.id + "/withdrawals",
      { expectedVersion: state.item.version, reason });
    await refreshCandidate(state);
    notice("撤回已记录。", false, "success");
  }, "当前状态为" + (statuses[state.item.status] || "待确认") + "。撤回后将停止未派发邮件和待处理评估。", true);
});
onSubmit(byId("routing-form"), async (data) => {
  const state = candidate;
  const current = state.routing.current;
  await post(state.work.session, applicationPath(state) + "/routing-decisions", {
    runId: current.runId, previousDecisionId: current.id, expectedVersion: state.routing.version,
    route: data.get("route"), reason: data.get("reason"),
  });
  if (state === candidate) byId("routing-form").reset();
  await refreshCandidate(state, current.runId);
  notice("队列已更新。", false, "success");
});
bindButton("more-routes", async () => {
  const state = candidate;
  const cursor = state.routing.nextCursor;
  const data = await request(state.work.session, applicationPath(state) + "/routing-decisions?cursor=" + encodeURIComponent(cursor));
  if (state !== candidate || cursor !== state.routing.nextCursor) return;
  state.routing.items.push(...data.items);
  state.routing.nextCursor = data.nextCursor;
  renderRouting(state, data.items);
});
bindButton("more-questions", async () => {
  const state = candidate;
  const cursor = state.verification.nextCursor;
  const data = await request(state.work.session, applicationPath(state) + "/verification-requests?cursor=" + encodeURIComponent(cursor));
  if (state !== candidate || cursor !== state.verification.nextCursor) return;
  state.verification.items.push(...data.items);
  state.verification.nextCursor = data.nextCursor;
  renderVerification(state, data.items);
});
onSubmit(byId("manual-evidence-form"), async (data) => {
  const state = candidate;
  await post(state.work.session, applicationPath(state) + "/evidence", Object.fromEntries(data));
  if (state === candidate) byId("manual-evidence-form").reset();
  await refreshCandidate(state);
  notice("人工证据已录入，可发起新评估。", false, "success");
});

const reviewForm = byId("review-form");
reviewForm.elements.outcome.addEventListener("change", () => {
  byId("revision-inputs").hidden = reviewForm.elements.outcome.value !== "revise";
});
reviewForm.elements.scoreId.addEventListener("change", updateRevisionOptions);
onSubmit(reviewForm, async (data) => {
  const state = candidate;
  const decision = data.get("outcome");
  const reason = data.get("reason");
  const payload = { runId: state.evaluation.runId, decision, reason };
  if (decision === "revise") {
    if (!data.get("score") || !data.get("evidenceId")) throw Error("请输入分数并选择依据。");
    payload.scoreRevisions = [{ scoreId: data.get("scoreId"), evidenceId: data.get("evidenceId"),
      revisedScore: Number(data.get("score")), reason }];
  }
  await post(state.work.session, applicationPath(state) + "/reviews", payload);
  if (state === candidate) {
    reviewForm.reset();
    byId("revision-inputs").hidden = true;
  }
  await refreshCandidate(state);
  notice("复核已记录。", false, "success");
});
const decisionForm = byId("decision-form");
function clearDecisionError() {
  byId("decision-reason-error").hidden = true;
  byId("decision-reason").setAttribute("aria-invalid", "false");
}
byId("decision-reason").addEventListener("input", clearDecisionError);
decisionForm.addEventListener("reset", clearDecisionError);
decisionForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (decisionForm.hidden || decisionForm.inert || !event.submitter) return;
  const state = candidate;
  const decision = event.submitter.value;
  const reason = decisionForm.elements.reason.value.trim() || (decision === "advance" ? advanceReason : "");
  if (!reason) {
    const error = byId("decision-reason-error");
    error.hidden = false;
    error.textContent = "暂缓考虑或不合适必须填写理由。";
    decisionForm.elements.reason.setAttribute("aria-invalid", "true");
    notice(error.textContent, true);
    decisionForm.elements.reason.focus();
    return;
  }
  const { runId } = state.evaluation;
  const { session } = state.work;
  const path = applicationPath(state);
  const review = state.latestReview;
  if (review?.decision === "reject") return;
  const payload = { runId, expectedVersion: state.item.version, decision, reason };
  if (review) payload.reviewId = review.id;
  else payload.confirmReviewReason = reason;
  decisionForm.inert = reviewForm.inert = true;
  try {
    try {
      await post(session, path + "/decisions", payload);
      if (state === candidate) decisionForm.reset();
    } finally {
      await refreshCandidate(state);
    }
    notice("决定已记录。", false, "success");
  } catch (error) {
    if (!error?.handled) notice(error.message, true);
  } finally {
    decisionForm.inert = reviewForm.inert = false;
  }
});
function createThread(state, data) {
  return post(state.work.session, applicationPath(state) + "/threads", { accountId: data.get("account"),
    standardTopics: data.getAll("topics") });
}

onSubmit(byId("thread-form"), async (data) => {
  const state = candidate;
  await createThread(state, data);
  await Promise.all([loadMail(state), loadOpenAudit(state.work)]);
  notice("已开始邮件沟通。", false, "success");
});
