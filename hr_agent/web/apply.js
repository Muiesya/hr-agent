import { api, byId, command, notice, onSubmit, uploadFiles } from "./client.js";

const token = new URLSearchParams(location.hash.slice(1)).get("invite");
if (location.hash) history.replaceState(null, "", location.pathname);
const key = location.pathname.split("/").pop();
const scope = "/api/v1/public/jobs/" + encodeURIComponent(key);
let job;
let receipt;
let staged;

async function initialize() {
  if (!token) throw Error("请通过 HR 发送的有效投递链接进入。");
  job = await api(scope, token);
  byId("job-title").textContent = job.title;
  byId("job-description").textContent = job.jd;
  byId("privacy-notice").textContent = job.privacyNotice ||
    "投递资料将用于该岗位的招聘评估及必要沟通。请只提交与岗位有关的信息。";
  byId("job-info").hidden = false;
  byId("apply-form").hidden = false;
  notice("请确认岗位信息并上传简历。");
}

async function check() {
  try {
    const result = await api(receipt.statusUrl, receipt.statusToken);
    byId("receipt-status").textContent = ({
      processing: "简历处理中。",
      received: "申请已接收。",
      unable_to_process: "暂无法解析简历，请联系招聘方。",
    })[result.status] || "申请已接收。";
  } catch (error) {
    notice(error.message, true);
  }
}

onSubmit(byId("apply-form"), async (data) => {
  const email = data.get("email").trim();
  const file = data.get("resume");
  const fileVersion = [file.name, file.size, file.lastModified].join(":");
  if (!staged || staged.fileVersion !== fileVersion || staged.email !== email) {
    notice("正在上传简历。");
    staged = { fileVersion, email, manifest: await uploadFiles(scope, token, [file]), requestKey: command() };
  }
  receipt = await api(scope + "/applications", token, {
    method: "POST", key: staged.requestKey, data: {
      ...staged.manifest, contact: { email }, privacyNoticeVersion: job.privacyNoticeVersion,
    },
  });
  byId("apply-form").hidden = true;
  byId("receipt").hidden = false;
  notice("投递已提交。");
  await check();
});
byId("check").addEventListener("click", check);
byId("apply-form").elements.resume.addEventListener("change", () => { staged = null; });
initialize().catch((error) => notice(error.message, true));
