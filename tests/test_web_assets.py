from hashlib import sha256
from types import SimpleNamespace

import pytest
from fastapi.responses import FileResponse
from fastapi.testclient import TestClient

from hr_agent import web_views
from hr_agent.api import create_app


@pytest.fixture
def client():
    with TestClient(create_app(None, None, jobs=object())) as test_client:
        yield test_client


def versioned_url(name, content):
    return f"/assets/{name}?v={sha256(content).hexdigest()[:12]}"


@pytest.mark.parametrize("name", ["workbench.js", "styles.css"])
def test_large_assets_are_gzipped(client, name):
    content = (web_views.WEB / name).read_bytes()
    response = client.get(f"/assets/{name}", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["Content-Encoding"] == "gzip"
    assert response.headers["Vary"] == "Accept-Encoding"
    assert response.content == content  # TestClient decompresses gzip.

    identity = client.get(f"/assets/{name}", headers={"Accept-Encoding": "identity"})
    assert "Content-Encoding" not in identity.headers
    assert identity.content == content


def test_small_response_is_not_gzipped(client):
    response = client.get("/api/v1/organizations/1/jobs", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"
    assert len(response.content) < 1024
    assert "Content-Encoding" not in response.headers


@pytest.mark.parametrize(("media_type", "disposition"), [
    ("application/pdf", None),
    ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", None),
    ("application/zip", None),
    ("image/png", None),
    ("text/plain", 'Attachment; filename="notes.txt"'),
])
def test_downloads_skip_gzip_for_compressed_types_and_attachments(tmp_path, media_type, disposition):
    content = b"download contents\n" * 8192
    path = tmp_path / "download"
    path.write_bytes(content)
    app = create_app(None, None)

    @app.get("/download")
    def download():
        headers = {"Content-Disposition": disposition} if disposition else None
        return FileResponse(path, media_type=media_type, headers=headers)

    with TestClient(app) as client:
        response = client.get("/download", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert "Content-Encoding" not in response.headers
    assert response.headers["Content-Length"] == str(len(content))
    assert response.content == content


def test_byte_ranges_preserve_the_identity_representation(client):
    content = (web_views.WEB / "styles.css").read_bytes()
    response = client.get("/assets/styles.css", headers={"Accept-Encoding": "gzip", "Range": "bytes=0-2047"})
    assert response.status_code == 206
    assert response.headers["Content-Range"] == f"bytes 0-2047/{len(content)}"
    assert "Content-Encoding" not in response.headers
    assert response.headers["Vary"] == "Accept-Encoding"
    assert response.content == content[:2048]

    head = client.head("/assets/styles.css")
    assert head.status_code == 200
    assert head.headers["Vary"] == "Accept-Encoding"


@pytest.mark.parametrize(("page", "entry"), [("/", "workbench.js"), ("/apply/example", "apply.js")])
def test_html_links_to_current_assets(client, page, entry):
    response = client.get(page)
    assert response.status_code == 200
    for header, value in web_views.HEADERS.items():
        assert response.headers[header] == value
    for name in ("styles.css", entry):
        url = versioned_url(name, (web_views.WEB / name).read_bytes())
        assert f'"{url}"' in response.text


def test_asset_cache_policy_and_etag_revalidation(client):
    asset = "/assets/styles.css"
    url = versioned_url("styles.css", (web_views.WEB / "styles.css").read_bytes())
    immutable = "public, max-age=31536000, immutable"
    for request_url, policy in [
        (url, immutable),
        (asset, "no-cache"),
        (asset + "?v=wrong", "no-cache"),
        (url + "&v=wrong", "no-cache"),
    ]:
        response = client.get(request_url, headers={"Accept-Encoding": "gzip"})
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == policy
        revalidated = client.get(request_url, headers={
            "Accept-Encoding": "gzip", "If-None-Match": response.headers["ETag"],
        })
        assert revalidated.status_code == 304
        assert revalidated.headers["Cache-Control"] == policy
        assert revalidated.headers["Vary"] == "Accept-Encoding"
        assert revalidated.content == b""

    assert client.get("/assets/workbench.html").headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("name", ["client.js", "domain.js", "api.js", "polling.js", "rule-editor.js", "aigc.js"])
def test_esm_submodules_serve_with_no_cache_and_etag_304(client, name):
    content = (web_views.WEB / name).read_bytes()
    response = client.get(f"/assets/{name}", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-cache"
    assert response.content == content
    revalidated = client.get(
        f"/assets/{name}",
        headers={"Accept-Encoding": "gzip", "If-None-Match": response.headers["ETag"]},
    )
    assert revalidated.status_code == 304
    assert revalidated.headers["Cache-Control"] == "no-cache"
    assert revalidated.headers["Vary"] == "Accept-Encoding"
    assert revalidated.content == b""


def test_asset_edit_changes_the_version_and_invalidates_the_old_url(tmp_path, monkeypatch):
    asset = tmp_path / "styles.css"
    initial = b"body { color: black; }"
    updated = b"body { color: rebeccapurple; }"
    asset.write_bytes(initial)
    (tmp_path / "workbench.html").write_text('<link rel="stylesheet" href="/assets/styles.css">', encoding="utf-8")
    monkeypatch.setattr(web_views, "WEB", tmp_path)

    old_url = versioned_url(asset.name, initial)
    new_url = versioned_url(asset.name, updated)
    with TestClient(create_app(None, None, jobs=object())) as client:
        assert old_url in client.get("/").text
        asset.write_bytes(updated)
        response = client.get("/")
        assert new_url in response.text
        assert old_url not in response.text
        stale = client.get(old_url)
        assert stale.content == updated
        assert stale.headers["Cache-Control"] == "no-cache"
        assert client.get(new_url).headers["Cache-Control"] == "public, max-age=31536000, immutable"


def test_replacement_inode_invalidates_cached_asset_version(tmp_path):
    asset = tmp_path / "styles.css"
    asset.write_bytes(b"old")
    original = asset.stat()
    version = web_views.asset_version(asset, original)

    asset.write_bytes(b"new")
    replaced = SimpleNamespace(st_mtime_ns=original.st_mtime_ns, st_ctime_ns=original.st_ctime_ns,
                               st_size=original.st_size, st_ino=original.st_ino + 1)
    assert web_views.asset_version(asset, replaced) == sha256(b"new").hexdigest()[:12]
    assert web_views.asset_version(asset, replaced) != version


@pytest.mark.parametrize("template", ["../outside.html", "index.html"])
def test_render_page_rejects_paths_outside_web_directory(tmp_path, template):
    web = tmp_path / "web"
    web.mkdir()
    (tmp_path / "outside.html").write_text("outside", encoding="utf-8")
    (web / "index.html").write_text('<script src="/assets/../outside.html"></script>', encoding="utf-8")

    with pytest.raises(ValueError, match="Path outside web directory"):
        web_views.render_page(template, web)
