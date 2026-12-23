import {
  aigcJdDraftsPath,
  applicationAigcAssessmentReportsPath,
  jobAigcInterviewKitsPath,
} from "./api.js";
import {
  byId,
  formatErrorWithTrace,
  formatTraceId,
  node,
  statusPill,
} from "./client.js";

const QUESTION_CATEGORIES = {
  hard_requirement: "硬性条件核实",
  technical_depth: "技术深度",
  project_verification: "项目实践核实",
  risk_probe: "风险追问",
  collaboration: "协作与复盘",
};

const RISK_SEVERITY = {
  high: { label: "高风险", tone: "danger" },
  medium: { label: "中风险", tone: "warning" },
  low: { label: "低风险", tone: "info" },
};

const RECOMMENDATIONS = {
  advance: { label: "建议推进", tone: "success" },
  review: { label: "建议人工复核", tone: "warning" },
  hold: { label: "暂缓考虑", tone: "info" },
  reject: { label: "暂不推荐", tone: "danger" },
  close: { label: "不合适", tone: "danger" },
  needs_verification: { label: "待进一步核实", tone: "warning" },
};

export function parseKeywords(raw, maxItems = 15) {
  if (typeof raw !== "string") return [];
  const seen = new Set();
  const result = [];
  for (const part of raw.split(/[\n,，、;；]+/)) {
    const item = part.trim();
    if (!item || seen.has(item)) continue;
    seen.add(item);
    result.push(item.slice(0, 60));
    if (result.length >= maxItems) break;
  }
  return result;
}

export function recommendationMeta(value) {
  return RECOMMENDATIONS[value] || { label: "待人工研判", tone: "info" };
}

export function moderationBadgeMeta(moderation, done, meta) {
  const pills = [];
  if (moderation) {
    if (moderation.status === "sanitized") {
      const count = Number(moderation.redactionCount) || 0;
      pills.push({ label: "已脱敏 " + count + " 处", tone: "warning" });
    } else if (moderation.status === "blocked") {
      pills.push({ label: "审核拦截", tone: "danger" });
    } else {
      pills.push({ label: "审核通过", tone: "success" });
    }
  }
  const fallbackUsed = done ? Boolean(done.fallbackUsed) : Boolean(meta?.fallbackUsed);
  if (done || meta) {
    pills.push(fallbackUsed
      ? { label: "本地兜底模式", tone: "info" }
      : { label: "实时模型", tone: "success" });
  }
  return pills;
}

export function formatJdMarkdown(data) {
  if (!data) return "";
  const lines = ["# " + data.title, "", data.summary, "", "## 岗位职责"];
  for (const item of data.responsibilities || []) lines.push("- " + item);
  lines.push("", "## 岗位描述", data.jd || "");
  if (data.dimensions?.length) {
    lines.push("", "## 评分维度");
    for (const dim of data.dimensions) {
      lines.push("- " + dim.name + "（" + Math.round(dim.weight * 100) + "%）：" + dim.rubric);
    }
  }
  if (data.highlights?.length) {
    lines.push("", "## 岗位亮点");
    for (const item of data.highlights) lines.push("- " + item);
  }
  return lines.join("\n");
}

export function formatInterviewKitMarkdown(data) {
  if (!data) return "";
  const lines = [
    "# 面试题包 · " + data.jobTitle + "（版本 " + data.jobVersion + "）",
    "",
    "- 建议时长：" + data.durationMinutes + " 分钟",
    "- 考察目标：" + data.interviewGoal,
    "",
  ];
  for (const q of data.questions || []) {
    const category = QUESTION_CATEGORIES[q.category] || "综合考察";
    lines.push("## " + q.id + " [" + category + "] " + q.question);
    lines.push("- 考察意图：" + q.intent);
    if (q.followUps?.length) lines.push("- 追问方向：" + q.followUps.join("；"));
    if (q.scoringRubric) {
      lines.push("- 优秀：" + q.scoringRubric.strong);
      lines.push("- 合格：" + q.scoringRubric.acceptable);
      lines.push("- 偏弱：" + q.scoringRubric.weak);
    }
    if (q.evidenceIds?.length) lines.push("- 关联证据：" + q.evidenceIds.map((id) => "#" + id).join("、"));
    lines.push("");
  }
  return lines.join("\n").trim();
}

export function formatAssessmentReportMarkdown(data) {
  if (!data) return "";
  const rec = recommendationMeta(data.recommendation);
  const lines = [
    "# 候选人评估报告 · " + data.headline,
    "",
    "- 综合建议：" + rec.label,
    "- 评估批次：#" + data.runId,
    "- 证据覆盖：" + (data.evidenceCoverage?.citedEvidenceIds?.length || 0) + " / " +
      (data.evidenceCoverage?.availableEvidenceCount || 0) + " 条",
    "",
    "## 综合摘要",
    data.overallSummary || "",
    "",
    "## 核心优势",
  ];
  for (const item of data.strengths || []) {
    const refs = item.evidenceIds?.length ? "（证据 " + item.evidenceIds.map((id) => "#" + id).join("、") + "）" : "";
    lines.push("- " + item.point + refs);
    for (const quote of item.quotes || []) lines.push("  > " + quote);
  }
  lines.push("", "## 风险与待核实项");
  for (const item of data.risks || []) {
    const sev = RISK_SEVERITY[item.severity]?.label || "风险";
    const refs = item.evidenceIds?.length ? "（证据 " + item.evidenceIds.map((id) => "#" + id).join("、") + "）" : "";
    lines.push("- [" + sev + "] " + item.point + refs);
    for (const quote of item.quotes || []) lines.push("  > " + quote);
  }
  if (data.followUpQuestions?.length) {
    lines.push("", "## 建议面试追问");
    for (const q of data.followUpQuestions) lines.push("- " + q);
  }
  return lines.join("\n").trim();
}

function renderEvidenceLinks(ids, onOpenEvidence, highlightTerms = []) {
  if (!ids?.length || !onOpenEvidence) return null;
  const wrap = node("div", undefined, "evidence-links");
  for (const id of ids) {
    const button = node("button", "查看证据 " + id, "outline btn-sm");
    button.type = "button";
    button.setAttribute("aria-controls", "evidence-drawer");
    button.setAttribute("aria-expanded", "false");
    button.addEventListener("click", () => onOpenEvidence(id, button, highlightTerms));
    wrap.append(button);
  }
  return wrap;
}

function renderBadges(container, { stateLabel, stateTone, moderation, done, meta, requestId }) {
  container.replaceChildren();
  if (stateLabel) container.append(statusPill(stateLabel, stateTone || "info"));
  for (const pillSpec of moderationBadgeMeta(moderation, done, meta)) {
    container.append(statusPill(pillSpec.label, pillSpec.tone));
  }
  const trace = formatTraceId(requestId || done?.requestId || meta?.requestId);
  if (trace) container.append(node("span", "追踪号 " + trace, "badge aigc-trace"));
  if (done) {
    const parts = [];
    if (typeof done.ttftMs === "number") parts.push("首字 " + done.ttftMs + "ms");
    if (typeof done.latencyMs === "number") parts.push("耗时 " + done.latencyMs + "ms");
    if (done.usage?.totalTokens) parts.push("约 " + done.usage.totalTokens + " tokens");
    if (parts.length) container.append(node("span", parts.join(" · "), "aigc-meta-text"));
  }
  container.hidden = !container.childElementCount;
}

async function copyText(text, button, defaultLabel, notice) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = node("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.className = "aigc-sr-copy";
    document.body.append(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    if (!ok) throw Error("复制失败，请手动选中结果文本复制。");
  }
  button.textContent = "已复制";
  notice("已复制到剪贴板。", false, "success");
  setTimeout(() => {
    if (button.isConnected) button.textContent = defaultLabel;
  }, 2000);
}

export function createAigcWorkbench({
  streamPost,
  getSession,
  getJob,
  getCandidate,
  getJobEditor,
  applyJdDraft,
  openEvidence,
  notice,
}) {
  const controllers = { jd: null, kit: null, report: null };
  const generations = { jd: 0, kit: 0, report: 0 };
  const latest = { jd: null, kit: null, report: null };

  function abortSlot(slot) {
    generations[slot] += 1;
    if (controllers[slot]) {
      controllers[slot].abort();
      controllers[slot] = null;
    }
  }

  function showError(errorNode, message) {
    errorNode.textContent = message || "";
    errorNode.hidden = !message;
  }

  function renderJdStructured(container, data) {
    container.replaceChildren();
    const card = node("article", undefined, "assessment aigc-card");
    card.append(node("h4", data.title), node("p", data.summary));
    if (data.responsibilities?.length) {
      const list = node("ul", undefined, "aigc-list");
      for (const item of data.responsibilities) list.append(node("li", item));
      card.append(node("p", "岗位职责", "aigc-subheading"), list);
    }
    if (data.requirements?.length) {
      const list = node("ul", undefined, "aigc-list");
      for (const req of data.requirements) {
        const prefix = req.kind === "required" ? "硬性" : req.kind === "preferred" ? "软性" : "加分";
        list.append(node("li", "[" + prefix + "] " + req.description));
      }
      card.append(node("p", "结构化条件（共 " + data.requirements.length + " 项）", "aigc-subheading"), list);
    }
    if (data.dimensions?.length) {
      const list = node("ul", undefined, "aigc-list");
      for (const dim of data.dimensions) {
        list.append(node("li", dim.name + "（" + Math.round(dim.weight * 100) + "%）· " + dim.rubric));
      }
      card.append(node("p", "评分维度（权重合计 100%）", "aigc-subheading"), list);
    }
    if (data.highlights?.length) {
      const list = node("ul", undefined, "aigc-list");
      for (const item of data.highlights) list.append(node("li", item));
      card.append(node("p", "岗位亮点", "aigc-subheading"), list);
    }
    container.append(card);
  }

  function renderKitStructured(container, data, candidateState) {
    container.replaceChildren();
    const header = node("div", undefined, "aigc-summary-box");
    header.append(
      node("p", data.jobTitle + " · 版本 " + data.jobVersion + " · 约 " + data.durationMinutes + " 分钟", "aigc-subheading"),
      node("p", data.interviewGoal),
    );
    container.append(header);
    for (const q of data.questions || []) {
      const card = node("article", undefined, "assessment aigc-card");
      const heading = node("div", undefined, "evidence-heading");
      heading.append(
        node("span", q.id, "badge"),
        node("span", QUESTION_CATEGORIES[q.category] || "综合考察", "badge"),
      );
      card.append(heading, node("h4", q.question), node("p", "考察意图 · " + q.intent, "secondary"));
      if (q.followUps?.length) {
        const followList = node("ul", undefined, "aigc-list");
        for (const f of q.followUps) followList.append(node("li", f));
        card.append(node("p", "追问建议", "aigc-subheading"), followList);
      }
      if (q.scoringRubric) {
        const notes = node("div", undefined, "dimension-notes");
        notes.append(
          node("p", "优秀 · " + q.scoringRubric.strong, "note-box note-box-strength"),
          node("p", "合格 · " + q.scoringRubric.acceptable, "note-box"),
          node("p", "偏弱 · " + q.scoringRubric.weak, "note-box note-box-limit"),
        );
        card.append(notes);
      }
      if (q.evidenceIds?.length && candidateState && data.applicationId === candidateState.item.id) {
        const links = renderEvidenceLinks(
          q.evidenceIds,
          (id, btn, terms) => openEvidence(candidateState, id, btn, terms),
          [q.question],
        );
        if (links) card.append(links);
      }
      container.append(card);
    }
  }

  function renderReportStructured(container, data, candidateState) {
    container.replaceChildren();
    const rec = recommendationMeta(data.recommendation);
    const summary = node("div", undefined, "aigc-summary-box");
    const topRow = node("div", undefined, "evidence-heading");
    topRow.append(node("h4", data.headline), statusPill(rec.label, rec.tone));
    const cited = data.evidenceCoverage?.citedEvidenceIds?.length || 0;
    const available = data.evidenceCoverage?.availableEvidenceCount || 0;
    const filtered = data.evidenceCoverage?.ungroundedFilteredCount || 0;
    const covText = "证据引用 " + cited + " / " + available + " 条" +
      (filtered ? "（已自动过滤 " + filtered + " 条无效引用）" : "");
    summary.append(topRow, node("p", data.overallSummary), node("p", covText, "secondary"));
    container.append(summary);

    const renderGroup = (title, items, isRisk) => {
      if (!items?.length) return;
      const section = node("section", undefined, "aigc-group");
      section.append(node("h4", title, "aigc-subheading"));
      for (const item of items) {
        const card = node("article", undefined, "assessment aigc-card");
        if (isRisk) {
          const sev = RISK_SEVERITY[item.severity] || RISK_SEVERITY.medium;
          const head = node("div", undefined, "evidence-heading");
          head.append(node("p", item.point), statusPill(sev.label, sev.tone));
          card.append(head);
        } else {
          card.append(node("p", item.point));
        }
        for (const quote of item.quotes || []) {
          card.append(node("blockquote", quote, "aigc-quote"));
        }
        const links = renderEvidenceLinks(
          item.evidenceIds,
          (id, btn, terms) => openEvidence(candidateState, id, btn, terms),
          item.quotes?.length ? item.quotes : [item.point],
        );
        if (links) card.append(links);
        section.append(card);
      }
      container.append(section);
    };

    renderGroup("核心优势", data.strengths, false);
    renderGroup("风险与待核实", data.risks, true);

    if (data.followUpQuestions?.length) {
      const section = node("section", undefined, "aigc-group");
      section.append(node("h4", "建议面试追问", "aigc-subheading"));
      const list = node("ul", undefined, "aigc-list");
      for (const q of data.followUpQuestions) list.append(node("li", q));
      section.append(list);
      container.append(section);
    }
  }

  function renderStreamingText(container, text) {
    const box = node("div", undefined, "aigc-stream-box");
    box.append(node("p", text || "正在连接流式生成服务…"));
    container.replaceChildren(box);
  }

  async function runStream(slot, {
    connection,
    path,
    payload,
    generateBtn,
    stopBtn,
    extraButtons = [],
    badgesNode,
    errorNode,
    outputNode,
    onDone,
  }) {
    abortSlot(slot);
    const stamp = generations[slot];
    const controller = new AbortController();
    controllers[slot] = controller;
    latest[slot] = null;

    showError(errorNode, "");
    generateBtn.disabled = true;
    stopBtn.hidden = false;
    stopBtn.disabled = false;
    for (const btn of extraButtons) btn.disabled = true;

    let streamText = "";
    renderBadges(badgesNode, { stateLabel: "流式生成中", stateTone: "info" });
    renderStreamingText(outputNode, "");

    try {
      const outcome = await streamPost(connection, path, payload, {
        signal: controller.signal,
        onEvent: (frame, state) => {
          if (generations[slot] !== stamp) return;
          if (frame.event === "meta") {
            renderBadges(badgesNode, {
              stateLabel: "流式生成中",
              stateTone: "info",
              meta: state.meta,
              requestId: state.requestId,
            });
          } else if (frame.event === "delta" && typeof frame.data?.text === "string") {
            streamText += frame.data.text;
            renderStreamingText(outputNode, streamText);
          } else if (frame.event === "moderation") {
            renderBadges(badgesNode, {
              stateLabel: "校验完成",
              stateTone: "info",
              moderation: state.moderation,
              meta: state.meta,
              requestId: state.requestId,
            });
          }
        },
      });
      if (generations[slot] !== stamp) return;
      if (!outcome.structured?.data) {
        throw Error("未收到完整的结构化生成结果，请重试。");
      }
      latest[slot] = outcome;
      renderBadges(badgesNode, {
        stateLabel: "生成完成",
        stateTone: "success",
        moderation: outcome.moderation,
        done: outcome.done,
        meta: outcome.meta,
        requestId: outcome.requestId,
      });
      onDone(outcome);
      for (const btn of extraButtons) btn.disabled = false;
    } catch (error) {
      if (generations[slot] !== stamp) return;
      if (error?.name === "AbortError") {
        renderBadges(badgesNode, { stateLabel: "已停止生成", stateTone: "warning" });
        return;
      }
      renderBadges(badgesNode, {
        stateLabel: "生成未完成",
        stateTone: "danger",
        requestId: error?.requestId,
      });
      outputNode.replaceChildren();
      if (!error?.handled) showError(errorNode, formatErrorWithTrace(error));
    } finally {
      if (generations[slot] === stamp) {
        controllers[slot] = null;
        generateBtn.disabled = false;
        stopBtn.hidden = true;
      }
    }
  }

  // ── Panel 1: JD Assistant (#aigc-jd-panel) ──
  const jdGenerate = byId("aigc-jd-generate");
  const jdStop = byId("aigc-jd-stop");
  const jdApply = byId("aigc-jd-apply");
  const jdBadges = byId("aigc-jd-badges");
  const jdError = byId("aigc-jd-error");
  const jdOutput = byId("aigc-jd-output");

  jdStop.addEventListener("click", () => abortSlot("jd"));
  jdGenerate.addEventListener("click", () => {
    const connection = getSession();
    const editorState = getJobEditor();
    if (!connection) return showError(jdError, "请先连接工作台。");
    const title = byId("job-form-title").value.trim() || byId("aigc-jd-title-hint").value.trim();
    const keywords = parseKeywords(byId("aigc-jd-keywords").value);
    if (!title) {
      byId("job-form-title").focus();
      return showError(jdError, "请先填写岗位名称（或在下方补充目标岗位方向）。");
    }
    if (!keywords.length) {
      byId("aigc-jd-keywords").focus();
      return showError(jdError, "请至少填写 1 个核心技能或关键词（逗号或换行分隔）。");
    }
    const payload = {
      title,
      level: byId("aigc-jd-level").value,
      tone: byId("aigc-jd-tone").value,
      keywords,
      stream: true,
    };
    const notes = byId("aigc-jd-notes").value.trim();
    if (notes) payload.extraNotes = notes;
    if (editorState?.work?.id) payload.jobId = String(editorState.work.id);

    runStream("jd", {
      connection,
      path: aigcJdDraftsPath(connection.root),
      payload,
      generateBtn: jdGenerate,
      stopBtn: jdStop,
      extraButtons: [jdApply],
      badgesNode: jdBadges,
      errorNode: jdError,
      outputNode: jdOutput,
      onDone: (outcome) => renderJdStructured(jdOutput, outcome.structured.data),
    });
  });

  jdApply.addEventListener("click", () => {
    const data = latest.jd?.structured?.data;
    if (!data) return;
    applyJdDraft(data);
    notice("已将 AI 生成的 JD 与规则填入草稿表单，请核对后保存。", false, "success");
  });

  // ── Panel 2: Interview Kit (#aigc-kit-panel) ──
  const kitGenerate = byId("aigc-kit-generate");
  const kitStop = byId("aigc-kit-stop");
  const kitCopy = byId("aigc-kit-copy");
  const kitBadges = byId("aigc-kit-badges");
  const kitError = byId("aigc-kit-error");
  const kitOutput = byId("aigc-kit-output");
  const kitBind = byId("aigc-kit-bind-candidate");
  const kitBindHint = byId("aigc-kit-bind-hint");

  kitStop.addEventListener("click", () => abortSlot("kit"));
  kitGenerate.addEventListener("click", () => {
    const work = getJob();
    if (!work) return showError(kitError, "请先选择一个岗位。");
    const questionCount = Number(byId("aigc-kit-count").value);
    if (!Number.isInteger(questionCount) || questionCount < 3 || questionCount > 10) {
      return showError(kitError, "题量需在 3 到 10 题之间。");
    }
    const payload = {
      questionCount,
      difficulty: byId("aigc-kit-difficulty").value,
      focusAreas: parseKeywords(byId("aigc-kit-focus").value, 6),
      stream: true,
    };
    const version = work.currentVersion || work.latestVersion;
    if (version) payload.jobVersion = version;
    const candidateState = getCandidate();
    if (kitBind.checked && candidateState && candidateState.work.id === work.id) {
      payload.applicationId = String(candidateState.item.id);
      if (candidateState.evaluation?.status === "complete" && candidateState.evaluation.runId) {
        payload.runId = String(candidateState.evaluation.runId);
      }
    }

    runStream("kit", {
      connection: work.session,
      path: jobAigcInterviewKitsPath(work.session.root, work.id),
      payload,
      generateBtn: kitGenerate,
      stopBtn: kitStop,
      extraButtons: [kitCopy],
      badgesNode: kitBadges,
      errorNode: kitError,
      outputNode: kitOutput,
      onDone: (outcome) => renderKitStructured(kitOutput, outcome.structured.data, getCandidate()),
    });
  });

  kitCopy.addEventListener("click", () => {
    const data = latest.kit?.structured?.data;
    if (!data) return;
    copyText(formatInterviewKitMarkdown(data), kitCopy, "复制 Markdown", notice).catch((error) => {
      showError(kitError, error.message);
    });
  });

  // ── Panel 3: Candidate Assessment Report (#aigc-report-panel) ──
  const reportGenerate = byId("aigc-report-generate");
  const reportStop = byId("aigc-report-stop");
  const reportCopy = byId("aigc-report-copy");
  const reportBadges = byId("aigc-report-badges");
  const reportError = byId("aigc-report-error");
  const reportOutput = byId("aigc-report-output");
  const reportHint = byId("aigc-report-hint");

  reportStop.addEventListener("click", () => abortSlot("report"));
  reportGenerate.addEventListener("click", () => {
    const candidateState = getCandidate();
    if (!candidateState) return showError(reportError, "请先选择一位候选人。");
    const completedRun = candidateState.evaluation?.status === "complete"
      ? candidateState.evaluation.runId
      : candidateState.history?.find((run) => run.status === "complete")?.runId;
    if (!completedRun) {
      return showError(reportError, "当前候选人尚无已完成的评估记录，请先完成评估后再生成报告。");
    }
    const payload = {
      runId: String(completedRun),
      audience: byId("aigc-report-audience").value,
      includeFollowUps: byId("aigc-report-followups").checked,
      stream: true,
    };

    runStream("report", {
      connection: candidateState.work.session,
      path: applicationAigcAssessmentReportsPath(candidateState.work.session.root, candidateState.item.id),
      payload,
      generateBtn: reportGenerate,
      stopBtn: reportStop,
      extraButtons: [reportCopy],
      badgesNode: reportBadges,
      errorNode: reportError,
      outputNode: reportOutput,
      onDone: (outcome) => renderReportStructured(reportOutput, outcome.structured.data, candidateState),
    });
  });

  reportCopy.addEventListener("click", () => {
    const data = latest.report?.structured?.data;
    if (!data) return;
    copyText(formatAssessmentReportMarkdown(data), reportCopy, "复制 Markdown", notice).catch((error) => {
      showError(reportError, error.message);
    });
  });

  function clearSlotUi(badgesNode, errorNode, outputNode, extraButtons) {
    badgesNode.replaceChildren();
    badgesNode.hidden = true;
    showError(errorNode, "");
    outputNode.replaceChildren();
    for (const btn of extraButtons) btn.disabled = true;
  }

  function resetJdDialog(work = null) {
    abortSlot("jd");
    latest.jd = null;
    byId("aigc-jd-panel").open = false;
    byId("aigc-jd-title-hint").value = work?.details?.title || "";
    byId("aigc-jd-keywords").value = "";
    byId("aigc-jd-notes").value = "";
    byId("aigc-jd-level").value = "mid";
    byId("aigc-jd-tone").value = "professional";
    jdStop.hidden = true;
    jdGenerate.disabled = false;
    clearSlotUi(jdBadges, jdError, jdOutput, [jdApply]);
  }

  function syncJob(work) {
    abortSlot("kit");
    abortSlot("report");
    latest.kit = null;
    latest.report = null;
    byId("aigc-kit-panel").open = false;
    kitBind.checked = false;
    kitBind.disabled = true;
    kitBindHint.textContent = "选择右侧候选人后可勾选，基于其评估证据生成针对性追问。";
    kitStop.hidden = true;
    kitGenerate.disabled = !work;
    clearSlotUi(kitBadges, kitError, kitOutput, [kitCopy]);
    clearSlotUi(reportBadges, reportError, reportOutput, [reportCopy]);
  }

  function syncCandidate(state) {
    abortSlot("report");
    latest.report = null;
    byId("aigc-report-panel").open = false;
    reportStop.hidden = true;
    clearSlotUi(reportBadges, reportError, reportOutput, [reportCopy]);

    if (!state) {
      kitBind.checked = false;
      kitBind.disabled = true;
      kitBindHint.textContent = "选择右侧候选人后可勾选，基于其评估证据生成针对性追问。";
      reportGenerate.disabled = true;
      reportHint.textContent = "请先选择候选人。";
      reportHint.hidden = false;
      return;
    }

    kitBind.disabled = false;
    const displayName = state.item.displayName || "候选人 " + state.item.candidateId;
    kitBindHint.textContent = "勾选后将结合「" + displayName + "」的评估证据生成追问。";

    const hasComplete = state.evaluation?.status === "complete" ||
      Boolean(state.history?.some((run) => run.status === "complete"));
    reportGenerate.disabled = !hasComplete;
    reportHint.hidden = hasComplete;
    if (!hasComplete) {
      reportHint.textContent = "该候选人暂无已完成的评估记录，请先发起并完成评估。";
    }
  }

  function abortAll() {
    abortSlot("jd");
    abortSlot("kit");
    abortSlot("report");
    latest.jd = latest.kit = latest.report = null;
    clearSlotUi(jdBadges, jdError, jdOutput, [jdApply]);
    clearSlotUi(kitBadges, kitError, kitOutput, [kitCopy]);
    clearSlotUi(reportBadges, reportError, reportOutput, [reportCopy]);
  }

  return { resetJdDialog, syncJob, syncCandidate, abortAll };
}
