"""Check syntax and enforce frontend source rules without installing packages."""

import argparse
import re
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path


WEB = Path(__file__).resolve().parents[1] / "hr_agent" / "web"
FORBIDDEN_CODE = re.compile(
    r"\b(?:innerHTML|insertAdjacentHTML|outerHTML)\b"
    r"|\bdocument\s*\.\s*write\b|\beval\s*\("
)
EVENT_ATTRIBUTE = re.compile(r"on[a-z]+")
EXTERNAL_URL = re.compile(r"^(?:https?:)?//", re.IGNORECASE)
SYNTAX_LINE = re.compile(r"^\[stdin\]:(\d+)", re.MULTILINE)


class FrontendHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.issues = []

    def handle_starttag(self, tag, attrs):
        line, _ = self.getpos()
        for name, value in attrs:
            if EVENT_ATTRIBUTE.fullmatch(name):
                self.issues.append((line, f"inline event attribute {name}"))
            if (tag, name) in (("script", "src"), ("link", "href")) and value:
                url = re.sub(r"[\t\n\r]", "", value).strip().replace("\\", "/")
                if EXTERNAL_URL.match(url):
                    self.issues.append((line, f"external {tag} {name}"))

        if tag == "script" and not any(name == "src" and value and value.strip() for name, value in attrs):
            self.issues.append((line, "inline script"))


def source_issues(path, source):
    for match in FORBIDDEN_CODE.finditer(source):
        line = source.count("\n", 0, match.start()) + 1
        yield line, f"forbidden construct {' '.join(match[0].split())}"
    if path.suffix == ".html":
        parser = FrontendHTMLParser()
        parser.feed(source)
        parser.close()
        yield from parser.issues


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("web_directory", type=Path, nargs="?", default=WEB)
    directory = parser.parse_args(argv).web_directory
    paths = sorted(path for path in directory.rglob("*") if path.suffix in {".js", ".html"} and path.is_file())
    if not paths:
        parser.error(f"no .js or .html files found in {directory}")
    node = shutil.which("node")
    if node is None:
        parser.error("Node.js is required for JavaScript syntax checks. Install Node.js and add it to PATH.")

    issue_count = js_count = 0
    for path in paths:
        source = path.read_text(encoding="utf-8")
        for line, message in source_issues(path, source):
            print(f"{path}:{line}: {message}", file=sys.stderr)
            issue_count += 1
        if path.suffix == ".js":
            js_count += 1
            result = subprocess.run(
                [node, "--input-type=module", "--check"], input=source, encoding="utf-8", capture_output=True,
            )
            if result.returncode:
                match = SYNTAX_LINE.search(result.stderr)
                line = match[1] if match else 1
                print(f"{path}:{line}: node --check failed\n{result.stderr.rstrip()}", file=sys.stderr)
                issue_count += 1

    print(f"Scanned {js_count} JavaScript and {len(paths) - js_count} HTML files. Found {issue_count} issues.")
    return int(issue_count > 0)


if __name__ == "__main__":
    raise SystemExit(main())
