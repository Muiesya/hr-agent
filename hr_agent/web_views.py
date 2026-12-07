"""Same-origin browser entry points."""

from pathlib import Path

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

WEB = Path(__file__).resolve().parent / "web"
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def install_web(app):
    app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.get("/", include_in_schema=False)
    def workbench():
        return FileResponse(WEB / "workbench.html", headers=HEADERS)

    @app.get("/apply/{public_job_key}", include_in_schema=False)
    def application_form(public_job_key: str):
        return FileResponse(WEB / "apply.html", headers=HEADERS)
