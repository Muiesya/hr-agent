import { api, byId, command, node, notice, onSubmit, uploadFiles } from "./client.js";

let token;
let organization;
let job;
let candidate;
let evaluation;
const routeNames = { hr_review: "HR 审核", needs_info: "待补充信息", manual_review: "人工复核" };
const statusNames = { draft: "草稿", open: "招聘中", closed: "已关闭", active: "处理中", withdrawn: "已撤回", decided: "已决策" };
const resultNames = { met: "满足", unmet: "不满足", conflict: "争议", unknown: "待验证" };
const root = () => "/api/v1/organizations/" + encodeURIComponent(organization);
const jobPath = () => root() + "/jobs/" + job.id;
const applicationPath = () => root() + "/applications/" + candidate.id;
const request = (path, options) => api(path, token, options);
const post = (path, data) => request(path, { method: "POST", data, key: command() });

function action(label, handler, className = "outline") {
  const button = node("button", label, className);
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await handler();
    } catch (error) {
      notice(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

async function loadJobs() {
  const result = await request(root() + "/jobs");
  byId("jobs").replaceChildren(...result.items.map((item) => {
    const button = action(item.title || "岗位 " + item.id, () => selectJob(item.id));
    if (job?.id === item.id) button.setAttribute("aria-current", "true");
    return button;
  }));
  if (!result.items.length) byId("jobs").append(node("p", "还没有岗位。"));
}

async function selectJob(id) {
  job = await request(root() + "/jobs/" + id);
  candidate = null;
  byId("intro").hidden = true;
  byId("job-workspace").hidden = false;
  byId("candidate-panel").hidden = true;
  byId("invite-row").hidden = true;
  byId("recommendations").replaceChildren();
  byId("job-title").textContent = job.details?.title || "岗位 " + job.id;
  byId("job-status").textContent = (statusNames[job.status] || job.status) + " · 版本 " + (job.latestVersion || "—");
  byId("publish-job").hidden = !job.draftVersion || job.status === "closed";
  byId("invite").hidden = job.status !== "open";
  byId("edit-job").disabled = job.status === "closed";
  await Promise.all([loadJobs(), loadCandidates()]);
}

async function loadCandidates() {
  const result = await request(jobPath() + "/applications");
  const list = byId("candidate-list");
  list.replaceChildren();
  for (const item of result.items) {
    const detail = item.status === "active" ? routeNames[item.activeRoute] || "资料待评估" : statusNames[item.status];
    const itemButton = action((item.displayName || "候选人 " + item.candidateId) + " · " + detail,
      () => selectCandidate(item.id));
    if (candidate?.id === item.id) itemButton.setAttribute("aria-current", "true");
    list.append(itemButton);
  }
  if (!result.items.length) list.append(node("p", "还没有候选人。"));
}

async function selectCandidate(id) {
  candidate = await request(jobPath() + "/applications/" + id);
  byId("candidate-panel").hidden = false;
  byId("candidate-name").textContent = candidate.displayName || "候选人 " + candidate.candidateId;
  byId("candidate-route").textContent = routeNames[candidate.activeRoute] || "资料待评估";
  evaluation = candidate.currentRunId ? await request(applicationPath() + "/evaluations/" + candidate.currentRunId) : null;
  renderEvaluation();
  const reviewOptions = byId("decision-form").elements.reviewId;
  reviewOptions.replaceChildren(...candidate.reviews.map((item) => {
    const option = node("option", item.reason);
    option.value = item.id;
    return option;
  }));
  byId("review-form").querySelector("button").disabled = !evaluation || candidate.status !== "active";
  byId("decision-form").querySelector("button").disabled = !candidate.reviews.length || candidate.status !== "active";
  await Promise.all([loadCandidates(), loadMail()]);
}

function renderEvaluation() {
  const panel = byId("evaluation");
  panel.replaceChildren();
  const scoreOptions = byId("review-form").elements.scoreId;
  scoreOptions.replaceChildren();
  if (!evaluation) {
    panel.append(node("p", "等待评估任务执行。"));
    return;
  }
  for (const requirement of evaluation.requirements) {
    const article = node("article");
    article.append(node("h3", "条件 " + requirement.id + " · " + resultNames[requirement.result]));
    for (const id of requirement.evidenceIds) article.append(action("查看证据 " + id, () => revealEvidence(id, article)));
    panel.append(article);
  }
  for (const dimension of evaluation.dimensions) {
    const article = node("article");
    article.append(node("h3", dimension.score === null ? "评分待验证" : "评分 " + dimension.score));
    article.append(node("p", dimension.rubric));
    article.append(node("p", dimension.rationale));
    for (const id of dimension.evidenceIds) article.append(action("查看证据 " + id, () => revealEvidence(id, article)));
    panel.append(article);
    if (dimension.evidenceIds.length) {
      const option = node("option", dimension.rubric);
      option.value = dimension.scoreId;
      scoreOptions.append(option);
    }
  }
  updateRevisionOptions();
}

async function revealEvidence(id, article) {
  const result = await request(applicationPath() + "/evidence/" + id);
  article.querySelector(".evidence-quote")?.remove();
  const quote = node("div", undefined, "evidence-quote");
  quote.append(node("blockquote", result.excerpt));
  if (result.responseRound) quote.append(node("p", "问题 " + result.questionId + " · 回答第 " + result.responseRound + " 轮"));
  if (result.sourceUrl) {
    quote.append(action("下载原始简历", async () => {
      const grant = await request(result.sourceUrl);
      const response = await fetch(grant.url, { headers: { Authorization: "Bearer " + token }, cache: "no-store" });
      if (!response.ok) throw Error("原始证据暂不可用。");
      const link = node("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = "原始简历" + (response.headers.get("Content-Type") === "application/pdf" ? ".pdf" : ".docx");
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    }));
  }
  article.append(quote);
}

function updateRevisionOptions() {
  const form = byId("review-form");
  const selected = evaluation?.dimensions.find((item) => item.scoreId === form.elements.scoreId.value);
  form.elements.evidenceId.replaceChildren(...(selected?.evidenceIds || []).map((id) => {
    const option = node("option", "证据 " + id);
    option.value = id;
    return option;
  }));
}

async function loadMail() {
  const [accounts, threads] = await Promise.all([
    request(jobPath() + "/communication-accounts"), request(applicationPath() + "/threads"),
  ]);
  const select = byId("thread-form").elements.account;
  select.replaceChildren(...accounts.items.map((item) => {
    const option = node("option", item.name);
    option.value = item.id;
    return option;
  }));
  if (!accounts.items.length) select.append(node("option", "暂无授权账号"));
  byId("thread-form").querySelector("button").disabled = !accounts.items.length;
  byId("threads").replaceChildren();
  for (const thread of threads.items) await renderThread(thread);
}

async function renderThread(thread) {
  const path = root() + "/threads/" + thread.id;
  const [drafts, messages] = await Promise.all([request(path + "/outbound-actions"), request(path + "/messages")]);
  const card = node("div", undefined, "mail-card");
  card.append(node("h3", thread.mode === "agent" ? "Agent 会话" : "人工会话"));
  if (thread.mode === "agent") {
    card.append(action("人工接管", async () => {
      await post(path + "/takeovers", { expectedVersion: thread.version, reason: "HR 在工作台接管会话" });
      await loadMail();
    }));
    if (!drafts.items.length) {
      const form = node("form");
      const recipient = node("input");
      const body = node("textarea");
      recipient.type = "email";
      recipient.name = "recipient";
      recipient.required = true;
      body.name = "body";
      body.required = true;
      body.rows = 3;
      for (const [text, input] of [["收件邮箱", recipient], ["首次联系正文", body]]) {
        const label = node("label", text);
        label.append(input);
        form.append(label);
      }
      const submit = node("button", "保存首次联系草稿");
      submit.type = "submit";
      form.append(submit);
      onSubmit(form, async (values) => {
        await post(path + "/outbound-actions", { recipient: values.get("recipient"), body: values.get("body"), mode: "first_contact" });
        await loadMail();
      });
      card.append(form);
    }
  }
  for (const draft of drafts.items) {
    card.append(node("p", draft.status + " · " + draft.recipient + " · " + draft.body));
    if (draft.status === "draft" && !draft.approvalId && thread.mode === "agent") {
      card.append(action("批准此版本", async () => {
        await post(root() + "/outbound-actions/" + draft.id + "/approvals", {
          version: draft.version, decision: "approved", reason: "HR 审核了收件人及正文",
        });
        notice("邮件已审批，等待派发。");
        await loadMail();
      }));
    }
  }
  for (const message of messages.items) {
    card.append(node("p", (message.direction === "inbound" ? "候选人回复 · " : "已发送 · ") + (message.bodyPreview || "正文不可用")));
  }
  byId("threads").append(card);
}

onSubmit(byId("connect-form"), async (values) => {
  job = null;
  candidate = null;
  evaluation = null;
  byId("intro").hidden = false;
  byId("job-workspace").hidden = true;
  byId("new-job").disabled = true;
  byId("jobs").replaceChildren();
  organization = values.get("organization");
  token = values.get("token");
  await loadJobs();
  byId("connect-form").reset();
  byId("connection").open = false;
  byId("new-job").disabled = false;
  notice("工作台已连接。");
});

function openJobDialog(editing) {
  const form = byId("job-form");
  form.reset();
  form.dataset.editing = editing ? "yes" : "no";
  byId("dialog-title").textContent = editing ? "新增岗位草稿" : "新建岗位";
  if (editing && job.details) {
    form.elements.title.value = job.details.title;
    form.elements.jd.value = job.details.jd;
    form.elements.openings.value = job.details.openings;
    form.elements.skills.value = job.details.requirements.filter((item) => item.kind === "required")
      .map((item) => item.description).join("\n");
    form.elements.rubric.value = job.details.dimensions[0]?.rubric || form.elements.rubric.value;
  }
  byId("job-dialog").showModal();
}

byId("new-job").addEventListener("click", () => openJobDialog(false));
byId("edit-job").addEventListener("click", () => openJobDialog(true));
byId("close-dialog").addEventListener("click", () => byId("job-dialog").close());
onSubmit(byId("job-form"), async (values) => {
  const editing = byId("job-form").dataset.editing === "yes";
  const prior = editing ? job.details : null;
  const priorHard = prior?.requirements.filter((item) => item.kind === "required") || [];
  const cleanRequirement = ({ id, ...rest }) => rest;
  const requirements = values.get("skills").split("\n").map((value) => value.trim()).filter(Boolean).map((description) => {
    const found = priorHard.find((item) => item.description === description);
    return found ? cleanRequirement(found) : { kind: "required", description, accept: [description], reject: [], fields: ["skills", "response"] };
  });
  const dimensions = prior?.dimensions.length
    ? prior.dimensions.map(({ id, ...item }, index) => index === 0 ? { ...item, rubric: values.get("rubric") } : item)
    : [{ name: "项目能力", rubric: values.get("rubric"), weight: 1 }];
  const body = { title: values.get("title"), jd: values.get("jd"), openings: Number(values.get("openings")),
    requirements: [...requirements, ...(prior?.requirements.filter((item) => item.kind !== "required").map(cleanRequirement) || [])],
    dimensions, salaryRange: prior?.salaryRange || null };
  if (editing) {
    await post(jobPath() + "/versions", { ...body, expectedVersion: job.latestVersion });
    await selectJob(job.id);
  } else {
    const created = await post(root() + "/jobs", body);
    await selectJob(created.id);
  }
  byId("job-dialog").close();
  notice("岗位草稿已保存，请检查后发布。");
});

byId("publish-job").addEventListener("click", () => runAction(async () => {
  await post(jobPath() + "/versions/" + job.draftVersion + "/publish", { expectedVersion: job.latestVersion });
  await selectJob(job.id);
  notice("岗位已发布。");
}));
byId("invite").addEventListener("click", () => runAction(async () => {
  const invite = await post(jobPath() + "/invitations", {});
  byId("invite-row").hidden = false;
  byId("invite-url").value = new URL(invite.url, location.href).href;
  byId("invite-url").select();
  notice("投递链接已生成。");
}));
byId("reload").addEventListener("click", () => runAction(() => candidate ? selectCandidate(candidate.id) : loadCandidates()));
byId("recommend").addEventListener("click", () => runAction(async () => {
  if (!job.currentVersion) throw Error("请先发布岗位。");
  const batch = await post(jobPath() + "/recommendations", { jobVersion: job.currentVersion });
  const report = await request(batch.statusUrl);
  const list = node("ol");
  for (const item of report.items) list.append(node("li", (item.report.displayName || item.report.candidateId) +
    " · " + (item.report.ranking.score ?? "待验证") + " · " + (item.eligibleNow ? "当前可推进" : "历史推荐")));
  byId("recommendations").replaceChildren(report.items.length ? list : node("p", "当前没有符合条件的推荐。"));
}));
onSubmit(byId("upload-form"), async (data) => {
  const files = data.getAll("resumes").filter((item) => item.size > 0);
  if (!files.length) throw Error("请选择至少一份简历。");
  const manifest = await uploadFiles(jobPath(), token, files);
  await post(jobPath() + "/imports", manifest);
  byId("upload-form").reset();
  notice("简历已提交，处理完毕后可刷新查看。");
});
const reviewForm = byId("review-form");
reviewForm.elements.outcome.addEventListener("change", () => {
  byId("revision-inputs").hidden = reviewForm.elements.outcome.value !== "revise";
});
reviewForm.elements.scoreId.addEventListener("change", updateRevisionOptions);
onSubmit(reviewForm, async (data) => {
  const decision = data.get("outcome");
  const reason = data.get("reason");
  const payload = { runId: evaluation.runId, decision, reason };
  if (decision === "revise") {
    if (!data.get("score") || !data.get("evidenceId")) throw Error("请输入分数并选择依据。");
    payload.scoreRevisions = [{ scoreId: data.get("scoreId"), evidenceId: data.get("evidenceId"),
      revisedScore: Number(data.get("score")), reason }];
  }
  await post(applicationPath() + "/reviews", payload);
  await selectCandidate(candidate.id);
  notice("复核已记录。");
});
onSubmit(byId("decision-form"), async (data) => {
  await post(applicationPath() + "/decisions", {
    runId: evaluation.runId, reviewId: data.get("reviewId"), expectedVersion: candidate.version,
    decision: data.get("decision"), reason: data.get("reason"),
  });
  await selectCandidate(candidate.id);
  notice("决定已记录。");
});
onSubmit(byId("thread-form"), async (data) => {
  await post(applicationPath() + "/threads", { accountId: data.get("account") });
  await loadMail();
});

async function runAction(handler) {
  try { await handler(); } catch (error) { notice(error.message, true); }
}
