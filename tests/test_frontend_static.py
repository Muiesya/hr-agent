import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_frontend_static.py"


def run_checker(*args, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        cwd=ROOT, capture_output=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8", **(env or {})},
    )


def test_frontend_static_passes_for_repository_sources():
    result = run_checker()
    assert result.returncode == 0, result.stderr
    assert "Found 0 issues" in result.stdout


def test_frontend_static_reports_policy_violations(tmp_path):
    (tmp_path / "bad.js").write_text(
        "element.innerHTML = '';\n"
        "element.insertAdjacentHTML('beforeend', '');\n"
        "element.outerHTML = '';\n"
        "document . write('');\n"
        "eval ('');\n",
        encoding="utf-8",
    )
    (tmp_path / "bad.html").write_text(
        '<button ONCLICK="run()">Run</button>\n'
        '<script>run()</script>\n'
        '<script SRC="https://example.invalid/example.js"></script>\n'
        "<link href='http://example.invalid/example.css'>\n"
        "<link href='//example.invalid/example.css'>\n"
        "<script src=''>run()</script>\n"
        '<script type="module" src="/assets/okay.js"></script>\n',
        encoding="utf-8",
    )

    result = run_checker(tmp_path)
    assert result.returncode == 1
    for filename, messages in {
        "bad.js": ["innerHTML", "insertAdjacentHTML", "outerHTML", "document . write", "eval ("],
        "bad.html": ["onclick", "inline script", "external script src", "external link href",
                     "external link href", "inline script"],
    }.items():
        for line, message in enumerate(messages, 1):
            assert any(f"{filename}:{line}:" in item and message in item for item in result.stderr.splitlines())
    assert "bad.html:7:" not in result.stderr


def test_frontend_static_reports_javascript_syntax_errors(tmp_path):
    (tmp_path / "bad.js").write_text("export const okay = 1;\nconst 中文 = ;\n", encoding="utf-8")
    result = run_checker(tmp_path)
    assert result.returncode == 1
    assert "bad.js:2: node --check failed" in result.stderr


def test_frontend_static_requires_node_on_path(tmp_path):
    result = run_checker(env={"PATH": str(tmp_path)})
    assert result.returncode != 0
    assert "Node.js is required" in result.stderr


def test_frontend_static_scans_nested_javascript_and_ignores_comments(tmp_path):
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "policy.js").write_text(
        '// avoid innerHTML and new Function\n'
        '/* Avoid eval("code") and document.writeln(). */\n'
        'const url = "https://example.invalid"; document.writeln("text");\n'
        'new Function("return 1");\n'
        'element.setAttribute(/* name */ "onclick", "run()");\n'
        'eval?.("code");\n'
        '(0, eval)("code");\n',
        encoding="utf-8",
    )
    result = run_checker(tmp_path)
    assert result.returncode == 1
    for line, match in enumerate(("document.writeln", "new Function", "setAttribute", "eval?.(", "eval)("), 3):
        assert any(f"policy.js:{line}:" in item and match in item for item in result.stderr.splitlines())
    assert "policy.js:1:" not in result.stderr
    assert "policy.js:2:" not in result.stderr


def test_frontend_static_allows_only_local_html_urls_and_css_imports(tmp_path):
    (tmp_path / "index.html").write_text(
        '<!-- The old example used innerHTML and <script src="https://example.invalid"></script> -->\n'
        '<script src="data:text/javascript,void(0)"></script>\n'
        '<a href="java&#x09;script:void(0)">Link</a>\n'
        '<script src="./nested/local.js"></script>\n'
        '<a href="#section">Go to section</a>\n',
        encoding="utf-8",
    )
    (tmp_path / "styles.css").write_text(
        '/* @import url(https://example.invalid/comment.css); */\n'
        '@import url(https://example.invalid/styles.css);\n'
        '@IMPORT "//example.invalid/other.css";\n'
        '@import url("/assets/base.css");\n'
        '@import "./theme.css" screen;\n',
        encoding="utf-8",
    )
    result = run_checker(tmp_path)
    assert result.returncode == 1
    assert [line.split(": ", 1)[1] for line in result.stderr.splitlines()] == [
        "external script src", "external a href", "external CSS @import", "external CSS @import",
    ]
