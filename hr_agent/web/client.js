const messages = {
  authentication_required: "凭证已失效，请重新连接。",
  operation_forbidden: "当前会话安全校验未通过，请刷新页面或重新登录后重试。",
  resource_not_found: "没有找到可访问的记录。",
  stale_version: "记录已更新。请刷新后重试。",
  invalid_transition: "当前状态不允许执行这项操作。",
  unsupported_format: "请选择 PDF 或 DOCX 简历。",
  file_too_large: "文件超过 10 MB。",
  upload_expired: "上传会话已过期，请重新选择文件上传。",
  upload_manifest_mismatch: "上传文件清单与实际内容不一致，请重新上传。",
  upload_size_mismatch: "上传文件大小与声明不一致，请重新上传。",
  evaluation_config_required: "至少配置一项评分维度后才能发布。",
  evaluation_config_limit: "岗位条件或评分维度数量超过 100 项上限，请精简后再试。",
  manual_review_required: "请先核实材料并按需重评，确认评估获认可且申请已进入「资料齐备·待决定」队列后再推进。",
  stale_privacy_notice: "资料处理说明已更新，请重新打开投递链接。",
  invalid_request: "请检查填写内容后重试。",
  idempotency_conflict: "此操作已使用不同的参数提交。请刷新后重试。",
  evidence_unavailable: "原始证据已不可用。",
  unprocessable_evidence: "所选评分项与原始证据不匹配，请刷新后重试。",
  no_missing_evidence: "当前没有需要补充的证据。",
  key_evidence_missing: "仍缺少关键证据，无法转入「资料齐备·待决定」队列。",
  recommendation_batch_limit: "单次推荐候选人数超过 500 人上限，请先处理部分候选人后再试。",
  approval_already_recorded: "此版本已有审批结果。请刷新后查看。",
  dispatch_not_authorized: "草稿尚未获得发送批准，请先审批后再执行。",
  invalid_candidate_alias: "候选人关联记录异常，请刷新后重试。",
  reply_needs_matching: "回信无法唯一匹配已发送记录，请手动核对邮件会话。",
  communication_account_exists: "该发件账号已存在，请勿重复创建。",
  retention_candidate_ineligible: "该候选人当前不符合数据清理条件。",
  invalid_signature: "请求签名校验失败，请检查签名配置后重试。",
  aigc_input_blocked: "输入内容触发合规或安全校验，请修改后重试。",
  aigc_output_blocked: "生成结果未通过内容安全审核，请调整参数后重试。",
  aigc_schema_invalid: "生成结果格式异常，请稍后重试。",
  rate_limited: "生成请求过于频繁，请稍后再试。",
  provider_unavailable: "AI 生成服务暂不可用，请稍后重试。",
};

export function messageForCode(code, requestId) {
  const trace = formatTraceId(requestId);
  const known = code !== undefined && Object.hasOwn(messages, code);
  if (known) return messages[code];
  return "操作未完成，请刷新或稍后重试。" + (trace ? "（追踪号 " + trace + "）" : "");
}

export function formatErrorWithTrace(error) {
  const base = error?.message || "操作未完成，请刷新或稍后重试。";
  const trace = formatTraceId(error?.requestId);
  if (!trace || base.includes("追踪号 " + trace)) return base;
  return base + "（追踪号 " + trace + "）";
}

export function buildApiError({ status, code, requestId, retryable, retryAfter } = {}) {
  const error = Error(messageForCode(code, requestId));
  error.status = status;
  error.code = code;
  error.requestId = requestId;
  error.retryable = retryable;
  if (retryAfter !== undefined) error.retryAfter = retryAfter;
  return error;
}

export function formatTraceId(requestId) {
  if (typeof requestId !== "string") return "";
  const trimmed = requestId.trim();
  return /^[A-Za-z0-9._-]+$/.test(trimmed) ? trimmed.slice(0, 8) : "";
}

export const byId = (id) => document.getElementById(id);
export const command = () => crypto.randomUUID();

export function notice(message, error = false, tone = "info") {
  const node = byId("status");
  const alert = byId("workflow-error");
  if (alert) {
    alert.hidden = !error;
    alert.textContent = error ? message : "";
    node.hidden = error;
    node.textContent = error ? "" : message;
    if (!error) node.dataset.tone = tone;
    else delete node.dataset.tone;
    return;
  }
  node.textContent = message;
  node.toggleAttribute("data-error", error);
  if (!error) node.dataset.tone = tone;
  else delete node.dataset.tone;
}

const SVG_NS = "http://www.w3.org/2000/svg";

export function svgIcon(kind, className = "icon") {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.setAttribute("class", className);
  const paths = {
    success: [
      { tag: "circle", cx: "8", cy: "8", r: "6.5", fill: "none", stroke: "currentColor", "stroke-width": "1.5" },
      { tag: "path", d: "M5.2 8.2l1.9 1.9 3.7-4", fill: "none", stroke: "currentColor", "stroke-width": "1.6", "stroke-linecap": "round", "stroke-linejoin": "round" },
    ],
    warning: [
      { tag: "path", d: "M8 2.1L14.3 13a.8.8 0 0 1-.7 1.2H2.4a.8.8 0 0 1-.7-1.2L8 2.1z", fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-linejoin": "round" },
      { tag: "path", d: "M8 6.1v3.4", fill: "none", stroke: "currentColor", "stroke-width": "1.6", "stroke-linecap": "round" },
      { tag: "circle", cx: "8", cy: "11.8", r: "0.9", fill: "currentColor" },
    ],
    danger: [
      { tag: "circle", cx: "8", cy: "8", r: "6.5", fill: "none", stroke: "currentColor", "stroke-width": "1.5" },
      { tag: "path", d: "M5.6 5.6l4.8 4.8M10.4 5.6l-4.8 4.8", fill: "none", stroke: "currentColor", "stroke-width": "1.6", "stroke-linecap": "round" },
    ],
    info: [
      { tag: "circle", cx: "8", cy: "8", r: "6.5", fill: "none", stroke: "currentColor", "stroke-width": "1.5" },
      { tag: "path", d: "M8 7.2v3.6", fill: "none", stroke: "currentColor", "stroke-width": "1.6", "stroke-linecap": "round" },
      { tag: "circle", cx: "8", cy: "4.9", r: "0.9", fill: "currentColor" },
    ],
    empty: [
      { tag: "rect", x: "2.5", y: "3.5", width: "11", height: "9", rx: "1.5", fill: "none", stroke: "currentColor", "stroke-width": "1.4" },
      { tag: "path", d: "M2.5 9.2h3.1l1.1 1.4h2.6l1.1-1.4h3.1", fill: "none", stroke: "currentColor", "stroke-width": "1.4", "stroke-linejoin": "round" },
    ],
  };
  for (const spec of paths[kind] || paths.info) {
    const el = document.createElementNS(SVG_NS, spec.tag);
    for (const [attr, value] of Object.entries(spec)) {
      if (attr !== "tag") el.setAttribute(attr, value);
    }
    svg.append(el);
  }
  return svg;
}

export function statusPill(text, tone = "info") {
  const element = node("span", undefined, "status-pill");
  element.dataset.tone = tone;
  element.append(svgIcon(tone, "pill-icon"), node("span", text));
  return element;
}

export function skeletonStack(count = 3, large = false) {
  const stack = node("div", undefined, "skeleton-stack");
  stack.setAttribute("aria-hidden", "true");
  for (let i = 0; i < count; i += 1) {
    stack.append(node("div", undefined, large ? "skeleton-card skeleton-card-lg" : "skeleton-card"));
  }
  return stack;
}

export function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

export async function api(path, token, { method = "GET", data, key, contentType, signal, csrfToken } = {}) {
  const headers = new Headers();
  if (token) headers.set("Authorization", "Bearer " + token);
  else if (csrfToken && ["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    headers.set("X-CSRF-Token", csrfToken);
  }
  if (key) headers.set("Idempotency-Key", key);
  if (data !== undefined) headers.set("Content-Type", contentType || "application/json");
  const response = await fetch(path, {
    method, headers, signal, body: data === undefined ? undefined : contentType ? data : JSON.stringify(data),
    credentials: "same-origin", cache: "no-store",
  });
  if (!response.ok) {
    const result = await response.json().catch(() => ({}));
    const detail = result && typeof result.error === "object" && result.error !== null ? result.error : null;
    const code = typeof detail?.code === "string" ? detail.code : undefined;
    const requestId = typeof detail?.requestId === "string"
      ? detail.requestId
      : (response.headers?.get?.("X-Request-Id") || undefined);
    const retryable = typeof detail?.retryable === "boolean" ? detail.retryable : undefined;
    const retryAfter = response.headers?.get?.("Retry-After") || undefined;
    throw buildApiError({ status: response.status, code, requestId, retryable, retryAfter });
  }
  if (response.status === 204) return null;
  return response.json();
}

function fileType(file) {
  if (file.name.toLowerCase().endsWith(".pdf")) return "application/pdf";
  if (file.name.toLowerCase().endsWith(".docx")) {
    return "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  }
  throw Error(messages.unsupported_format);
}

export async function uploadFiles(scope, token, files, csrfToken) {
  const declarations = files.map((file) => {
    if (file.size < 1 || file.size > 10485760) throw Error("请选择非空、大小在 10 MB 内的简历。");
    return { filename: file.name, mediaType: fileType(file), sizeBytes: file.size };
  });
  const session = await api(scope + "/upload-sessions", token, {
    csrfToken, method: "POST", data: { files: declarations }, key: command(),
  });
  const manifest = [];
  for (const [index, upload] of session.uploads.entries()) {
    const file = files[index];
    await api(upload.uploadUrl, token, {
      csrfToken, method: "PUT", data: file, contentType: declarations[index].mediaType,
    });
    const hashed = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
    const contentDigest = Array.from(new Uint8Array(hashed), (value) => value.toString(16).padStart(2, "0")).join("");
    manifest.push({ fileId: upload.fileId, contentDigest });
  }
  return { uploadSessionId: session.id, files: manifest };
}

export function onSubmit(form, handler) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.submitter || form.querySelector('button[type="submit"]');
    if (button) button.disabled = true;
    try {
      await handler(new FormData(form));
    } catch (error) {
      if (!error?.handled) notice(error.message, true);
    } finally {
      if (button) button.disabled = false;
    }
  });
}
