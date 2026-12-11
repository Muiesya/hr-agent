const messages = {
  authentication_required: "凭证已失效，请重新连接。",
  resource_not_found: "没有找到可访问的记录。",
  stale_version: "记录已更新。请刷新后重试。",
  invalid_transition: "当前状态不允许执行这项操作。",
  unsupported_format: "请选择 PDF 或 DOCX 简历。",
  file_too_large: "文件超过 10 MB。",
  evaluation_config_required: "至少配置一项评分维度后才能发布。",
  manual_review_required: "需要先完成人工复核。",
  stale_privacy_notice: "资料处理说明已更新，请重新打开投递链接。",
  invalid_request: "请检查填写内容后重试。",
  idempotency_conflict: "此操作已使用不同的参数提交。请刷新后重试。",
  evidence_unavailable: "原始证据已不可用。",
  no_missing_evidence: "当前没有需要补充的证据。",
  key_evidence_missing: "仍缺少关键证据，无法转入 HR 审核。",
  approval_already_recorded: "此版本已有审批结果。请刷新后查看。",
};

export const byId = (id) => document.getElementById(id);
export const command = () => crypto.randomUUID();

export function notice(message, error = false) {
  const node = byId("status");
  const alert = byId("workflow-error");
  if (alert) {
    alert.hidden = !error;
    alert.textContent = error ? message : "";
    node.hidden = error;
    node.textContent = error ? "" : message;
    return;
  }
  node.textContent = message;
  node.toggleAttribute("data-error", error);
}

export function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

export async function api(path, token, { method = "GET", data, key, contentType } = {}) {
  const headers = new Headers();
  if (token) headers.set("Authorization", "Bearer " + token);
  if (key) headers.set("Idempotency-Key", key);
  if (data !== undefined) headers.set("Content-Type", contentType || "application/json");
  const response = await fetch(path, {
    method, headers, body: data === undefined ? undefined : contentType ? data : JSON.stringify(data),
    cache: "no-store",
  });
  if (!response.ok) {
    const result = await response.json().catch(() => ({}));
    const code = result.error?.code;
    throw Error(Object.hasOwn(messages, code) ? messages[code] : "操作未完成，请刷新或稍后重试。");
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

export async function uploadFiles(scope, token, files) {
  const declarations = files.map((file) => {
    if (file.size < 1 || file.size > 10485760) throw Error("请选择非空、大小在 10 MB 内的简历。");
    return { filename: file.name, mediaType: fileType(file), sizeBytes: file.size };
  });
  const session = await api(scope + "/upload-sessions", token, {
    method: "POST", data: { files: declarations }, key: command(),
  });
  const manifest = [];
  for (const [index, upload] of session.uploads.entries()) {
    const file = files[index];
    await api(upload.uploadUrl, token, {
      method: "PUT", data: file, contentType: declarations[index].mediaType,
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
      notice(error.message, true);
    } finally {
      if (button) button.disabled = false;
    }
  });
}
