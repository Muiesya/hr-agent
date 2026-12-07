import os
import re
import socket
import threading
from contextlib import contextmanager
from time import monotonic
from urllib.request import urlopen

import pytest

from test_agent_tasks import mail_app
from test_evaluation import evaluation_app
from test_hr_review import hr_app
from test_ingest import make_docx
from test_jobs_and_web import prepared_app
from test_routing import routing_app


@contextmanager
def serve(app):
    import uvicorn

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 10
            tick = threading.Event()
            while monotonic() < deadline:
                try:
                    with urlopen(url, timeout=0.25) as response:
                        if response.status == 200:
                            break
                except OSError:
                    tick.wait(0.05)
            else:
                raise RuntimeError("test application did not listen on loopback")
            yield url
        finally:
            server.should_exit = True
            worker.join(10)


class Workbench:
    def __init__(self, page, base):
        self.page = page
        self.base = base

    def connect(self, org, token):
        self.page.goto(self.base)
        self.page.get_by_label("组织 ID").fill(str(org))
        self.page.get_by_label("HR 访问凭证").fill(token)
        self.page.get_by_role("button", name="连接", exact=True).click()

    def create_invite(self, title):
        from playwright.sync_api import expect

        self.page.get_by_role("button", name="新建").click()
        self.page.get_by_label("岗位名称").fill(title)
        self.page.get_by_label("岗位描述").fill("为平台团队开发可审计的交付流程。")
        self.page.get_by_label("硬性技能").fill("Python")
        self.page.get_by_role("button", name="保存草稿").click()
        expect(self.page.get_by_role("heading", name=title)).to_be_visible()
        self.page.get_by_role("button", name="发布草稿").click()
        expect(self.page.get_by_role("status")).to_have_text("岗位已发布。")
        self.page.get_by_role("button", name="生成投递链接").click()
        link = self.page.get_by_label("候选人投递链接")
        expect(link).to_have_value(re.compile(r"^http://127\.0\.0\.1:[0-9]+/apply/.*#invite="))
        return link.input_value()


class ApplicationForm:
    def __init__(self, page):
        self.page = page

    def submit(self, invitation):
        from playwright.sync_api import expect

        self.page.goto(invitation)
        self.page.get_by_label("联系邮箱").fill("browser-casey@example.invalid")
        self.page.get_by_label("简历（PDF 或 DOCX", exact=False).set_input_files({
            "name": "resume.docx",
            "mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "buffer": make_docx(["Name: Browser Casey", "Email: browser-casey@example.invalid", "Skills", "Python"]),
        })
        self.page.get_by_role("checkbox").check()
        with self.page.expect_response(
            lambda response: response.request.method == "POST" and response.url.endswith("/applications")
        ) as accepted:
            self.page.get_by_role("button", name="提交申请").click()
        expect(self.page.get_by_role("heading", name="投递回执")).to_be_visible()
        assert self.page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        return accepted.value.json()["id"]


@pytest.mark.skipif(os.environ.get("HR_AGENT_RUN_BROWSER") != "1", reason="set HR_AGENT_RUN_BROWSER=1")
def test_browser_job_publication_and_mobile_application(prepared_app, tmp_path):
    from playwright.sync_api import expect, sync_playwright

    app, intake, org, token = prepared_app
    with serve(app) as url, sync_playwright() as playwright:
        executable = os.getenv("HR_AGENT_BROWSER_EXECUTABLE")
        browser = playwright.chromium.launch(executable_path=executable, headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 950})
        mobile_context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        try:
            desktop = context.new_page()
            workbench = Workbench(desktop, url)
            workbench.connect(org, token)
            invitation = workbench.create_invite("平台工程师验收")
            mobile = mobile_context.new_page()
            form = ApplicationForm(mobile)
            batch = form.submit(invitation)
            intake.process_batch(org, int(batch))
            mobile.get_by_role("button", name="查询状态").click()
            expect(mobile.get_by_text("申请已接收。")).to_be_visible()
            desktop.get_by_role("button", name="刷新").click()
            expect(desktop.get_by_role("button", name=re.compile("Browser Casey"))).to_be_visible()
            desktop.screenshot(path=tmp_path / "workbench.png")
            mobile.screenshot(path=tmp_path / "candidate-form.png")
        finally:
            browser.close()
