import { api, byId, command, node, notice, onSubmit, statusPill, uploadFiles } from "./client.js";

let token;
let initStamp = 0;
let timer;
let attempt = 0;
let inactive = false;
let receiptProcessing = false;
const delays = [1000, 2000, 3000, 5000, 5000];

function stopReceiptPoll() {
  clearTimeout(timer);
}

function scheduleReceiptPoll() {
  stopReceiptPoll();
  if (inactive || document.hidden || attempt >= delays.length) return;
  timer = setTimeout(() => check(true), delays[attempt]);
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) stopReceiptPoll();
  else if (receipt && receiptProcessing) scheduleReceiptPoll();
});
window.addEventListener("pagehide", () => {
  inactive = true;
  stopReceiptPoll();
});
window.addEventListener("pageshow", () => { inactive = false; });
const key = location.pathname.split("/").pop();
const scope = "/api/v1/public/jobs/" + encodeURIComponent(key);
const emailPattern = /^[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+$/;
const timeFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
const receiptStates = {
  processing: { label: "简历处理中。", tone: "info" },
  received: { label: "申请已接收。", tone: "success" },
  unable_to_process: { label: "暂无法解析简历，请联系招聘方。", tone: "danger" },
};

let job;
let receipt;
let staged;
let submittedMeta;

function setFieldError(inputId, errorId, message) {
  const input = byId(inputId);
  const error = byId(errorId);
  const hasError = Boolean(message);
  input.setAttribute("aria-invalid", String(hasError));
  error.textContent = message || "";
  error.hidden = !hasError;
}

function validateForm() {
  const form = byId("apply-form");
  const email = form.elements.email.value.trim();
  const file = form.elements.resume.files?.[0];
  const confirmed = form.elements.confirm.checked;
  let firstInvalid = null;

  if (!email) {
    setFieldError("apply-email", "email-error", "请填写联系邮箱。");
    firstInvalid ||= byId("apply-email");
  } else if (!emailPattern.test(email)) {
    setFieldError("apply-email", "email-error", "请输入有效的电子邮箱地址。");
    firstInvalid ||= byId("apply-email");
  } else {
    setFieldError("apply-email", "email-error", "");
  }

  if (!file) {
    setFieldError("apply-resume", "resume-error", "请选择 PDF 或 DOCX 格式的简历文件。");
    firstInvalid ||= byId("apply-resume");
  } else if (!/\.(pdf|docx)$/i.test(file.name)) {
    setFieldError("apply-resume", "resume-error", "仅支持 PDF 或 DOCX 简历文件。");
    firstInvalid ||= byId("apply-resume");
  } else if (file.size < 1 || file.size > 10485760) {
    setFieldError("apply-resume", "resume-error", "简历文件须为非空且不超过 10 MB。");
    firstInvalid ||= byId("apply-resume");
  } else {
    setFieldError("apply-resume", "resume-error", "");
  }

  if (!confirmed) {
    setFieldError("apply-confirm", "confirm-error", "请先勾选同意资料处理说明后再提交。");
    firstInvalid ||= byId("apply-confirm");
  } else {
    setFieldError("apply-confirm", "confirm-error", "");
  }

  if (firstInvalid) {
    firstInvalid.focus();
    return false;
  }
  return true;
}

function renderReceiptMeta(checkedAt) {
  const meta = byId("receipt-meta");
  const rows = [
    ["投递编号", receipt?.id ? "#" + receipt.id : "—"],
    ["联系邮箱", submittedMeta?.email || "—"],
    ["简历文件", submittedMeta?.filename || "—"],
    ["最近查询", timeFormat.format(checkedAt)],
  ];
  meta.replaceChildren(...rows.flatMap(([label, value]) => [node("dt", label), node("dd", value)]));
}

async function initialize() {
  const stamp = ++initStamp;
  const loading = byId("job-loading");
  try {
    if (!token) throw Error("请通过 HR 发送的有效投递链接进入。");
    loading.hidden = false;
    loading.setAttribute("aria-busy", "true");
    form.hidden = byId("job-info").hidden = true;
    staged = null;
    const result = await api(scope, token);
    if (stamp !== initStamp) return;
    job = result;
    byId("job-title").textContent = job.title;
    byId("job-description").textContent = job.jd;
    byId("privacy-notice").textContent = job.privacyNotice ||
      "投递资料将用于该岗位的招聘评估及必要沟通。请只提交与岗位有关的信息。";
    byId("job-info").hidden = false;
    byId("apply-form").hidden = false;
    notice("请确认岗位信息并上传简历。", false, "info");
  } catch (error) {
    if (stamp === initStamp) notice(error.message, true);
  } finally {
    if (stamp === initStamp) {
      loading.setAttribute("aria-busy", "false");
      loading.hidden = true;
    }
  }
}

async function check(automatic = false) {
  stopReceiptPoll();
  if (!automatic) attempt = 0;
  if (byId("check").disabled || (automatic && (inactive || document.hidden))) return;
  if (automatic) attempt++;
  receiptProcessing = false;
  const button = byId("check");
  button.disabled = true;
  try {
    const result = await api(receipt.statusUrl, receipt.statusToken);
    const state = receiptStates[result.status] || receiptStates.received;
    byId("receipt-status").replaceChildren(statusPill(state.label, state.tone));
    renderReceiptMeta(new Date());
    receiptProcessing = result.status === "processing";
    if (receiptProcessing) scheduleReceiptPoll();
  } catch (error) {
    notice(error.message, true);
  } finally {
    button.disabled = false;
  }
}

const form = byId("apply-form");
form.elements.email.addEventListener("input", () => setFieldError("apply-email", "email-error", ""));
form.elements.resume.addEventListener("change", () => {
  staged = null;
  setFieldError("apply-resume", "resume-error", "");
});
form.elements.confirm.addEventListener("change", () => setFieldError("apply-confirm", "confirm-error", ""));

onSubmit(form, async (data) => {
  if (!validateForm()) return;
  const email = data.get("email").trim();
  const file = data.get("resume");
  const fileVersion = [file.name, file.size, file.lastModified].join(":");
  if (!staged || staged.fileVersion !== fileVersion || staged.email !== email) {
    notice("正在上传简历。", false, "info");
    staged = { fileVersion, email, manifest: await uploadFiles(scope, token, [file]), requestKey: command() };
  }
  receipt = await api(scope + "/applications", token, {
    method: "POST", key: staged.requestKey, data: {
      ...staged.manifest, contact: { email }, privacyNoticeVersion: job.privacyNoticeVersion,
    },
  });
  submittedMeta = { email, filename: file.name };
  form.hidden = true;
  byId("receipt").hidden = false;
  notice("投递已提交。", false, "success");
  await check();
});
byId("check").addEventListener("click", () => check());

function readInviteFromHash() {
  const invite = new URLSearchParams(location.hash.slice(1)).get("invite");
  if (location.hash) history.replaceState(null, "", location.pathname);
  if (receipt || (initStamp && !invite) || form.querySelector("button[type=submit]").disabled) return;
  token = invite;
  initialize();
}
window.addEventListener("hashchange", readInviteFromHash);
readInviteFromHash();
