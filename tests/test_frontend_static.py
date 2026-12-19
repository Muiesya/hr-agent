import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_frontend_static.py"


def run_checker(*args, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        cwd=ROOT, capture_output=True, text=True, env=env,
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
    (tmp_path / "bad.js").write_text("export const okay = 1;\nconst broken = ;\n", encoding="utf-8")
    result = run_checker(tmp_path)
    assert result.returncode == 1
    assert "bad.js:2: node --check failed" in result.stderr


def test_frontend_static_requires_node_on_path():
    result = run_checker(env={"PATH": ""})
    assert result.returncode != 0
    assert "Node.js is required" in result.stderr
