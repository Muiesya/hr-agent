"""Same-origin browser entry points."""

import re
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import QueryParams

WEB = Path(__file__).resolve().parent / "web"
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
ASSET_REFERENCE = re.compile(r"""\b(?:href|src)\s*=\s*["']/assets/([\w./-]+)(?=["'])""")
IMMUTABLE = "public, max-age=31536000, immutable"


@lru_cache(maxsize=128)
def _content_version(path, mtime_ns, ctime_ns, size, inode):
    # File metadata invalidates the cached digest when an asset changes.
    return sha256(path.read_bytes()).hexdigest()[:12]


def asset_version(path, stat_result):
    return _content_version(path, stat_result.st_mtime_ns, stat_result.st_ctime_ns,
                            stat_result.st_size, stat_result.st_ino)


def render_page(template, directory):
    directory = directory.resolve()

    def resolve_web_path(name):
        path = (directory / name).resolve()
        if not path.is_relative_to(directory):
            raise ValueError(f"Path outside web directory: {name}")
        return path

    def version_reference(match):
        path = resolve_web_path(match[1])
        return f"{match[0]}?v={asset_version(path, path.stat())}"

    markup = resolve_web_path(template).read_text(encoding="utf-8")
    return HTMLResponse(ASSET_REFERENCE.sub(version_reference, markup), headers=HEADERS)


class VersionedAssets(StaticFiles):
    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        path = Path(full_path)
        if path.suffix.lower() == ".html":
            response.headers.update(HEADERS)
        else:
            versions = QueryParams(scope.get("query_string", b"")).getlist("v")
            response.headers["Cache-Control"] = (
                IMMUTABLE if len(versions) == 1 and versions[0] == asset_version(path, stat_result) else "no-cache"
            )
            response.headers.add_vary_header("Accept-Encoding")
        return response


def install_web(app):
    app.mount("/assets", VersionedAssets(directory=WEB), name="assets")

    @app.get("/", include_in_schema=False)
    def workbench():
        return render_page("workbench.html", WEB)

    @app.get("/apply/{public_job_key}", include_in_schema=False)
    def application_form(public_job_key: str):
        return render_page("apply.html", WEB)
