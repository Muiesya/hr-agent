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
    r"|\bdocument\s*(?:\?\.|\.)\s*write(?:ln)?\b"
    r"|(?<![\w$])eval\s*(?:\?\.\s*\(|\(|\)\s*\()"
    r"|\bnew\s+Function\b"
    r"""|\bsetAttribute\s*(?:\?\.\s*)?\(\s*(?:"on[a-z]+"|'on[a-z]+')"""
)
EVENT_ATTRIBUTE = re.compile(r"on[a-z]+")
NONLOCAL_URL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.IGNORECASE)
QUOTED_STRING = r"'(?:\\[\s\S]|[^'\\])*'" r'|"(?:\\[\s\S]|[^"\\])*"'
BLOCK_COMMENT = r"/\*[\s\S]*?\*/"
JS_TOKENS = re.compile(
    rf"""(?P<string>{QUOTED_STRING}|`(?:\\[\s\S]|[^`\\])*`)"""
    rf"|(?P<comment>//[^\r\n]*|{BLOCK_COMMENT})"
)
CSS_TOKENS = re.compile(rf"(?P<string>{QUOTED_STRING})|(?P<comment>{BLOCK_COMMENT})")
HTML_COMMENTS = re.compile(r"(?P<comment><!--[\s\S]*?-->)")
CSS_IMPORT = re.compile(
    r"""@import\b\s*(?:url\(\s*)?(?:"([^"]*)"|'([^']*)'|([^\s;)]+))""",
    re.IGNORECASE,
)
SOURCE_TYPES = {".js": "JavaScript", ".html": "HTML", ".css": "CSS"}
SYNTAX_LINE = re.compile(r"^\[stdin\]:(\d+)", re.MULTILINE)


def nonlocal_url(value):
    normalized = re.sub(r"[\t\n\r]", "", value).strip().replace("\\", "/")
    return NONLOCAL_URL.match(normalized) is not None


def mask_comments(source, tokens):
    def replace(match):
        # Keep tokens separated and preserve the original diagnostic line numbers.
        return re.sub(r"[^\r\n]", " ", match[0]) if match["comment"] is not None else match[0]

    return tokens.sub(replace, source)


class FrontendHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.issues = []

    def handle_starttag(self, tag, attrs):
        line, _ = self.getpos()
        for name, value in attrs:
            if EVENT_ATTRIBUTE.fullmatch(name):
                self.issues.append((line, f"inline event attribute {name}"))
            if name in {"href", "src"} and value and nonlocal_url(value):
                self.issues.append((line, f"external {tag} {name}"))

        if tag == "script" and not any(name == "src" and value and value.strip() for name, value in attrs):
            self.issues.append((line, "inline script"))


def source_issues(path, source):
    if path.suffix == ".css":
        source = mask_comments(source, CSS_TOKENS)
        for match in CSS_IMPORT.finditer(source):
            url = next(value for value in match.groups() if value is not None)
            if "\\" in url or nonlocal_url(url):
                yield source.count("\n", 0, match.start()) + 1, "external CSS @import"
        return

    source = mask_comments(source, JS_TOKENS if path.suffix == ".js" else HTML_COMMENTS)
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
    paths = sorted(path for path in directory.rglob("*") if path.suffix in SOURCE_TYPES and path.is_file())
    if not paths:
        parser.error(f"no .js, .html or .css files found in {directory}")
    counts = {suffix: 0 for suffix in SOURCE_TYPES}
    for path in paths:
        counts[path.suffix] += 1
    node = shutil.which("node") if counts[".js"] else None
    if counts[".js"] and node is None:
        parser.error("Node.js is required for JavaScript syntax checks. Install Node.js and add it to PATH.")

    issue_count = 0
    for path in paths:
        source = path.read_text(encoding="utf-8")
        for line, message in source_issues(path, source):
            print(f"{path}:{line}: {message}", file=sys.stderr)
            issue_count += 1
        if path.suffix == ".js":
            result = subprocess.run(
                [node, "--input-type=module", "--check"], input=source, encoding="utf-8", capture_output=True,
            )
            if result.returncode:
                match = SYNTAX_LINE.search(result.stderr)
                line = match[1] if match else 1
                print(f"{path}:{line}: node --check failed\n{result.stderr.rstrip()}", file=sys.stderr)
                issue_count += 1

    summary = ", ".join(f"{counts[suffix]} {label}" for suffix, label in SOURCE_TYPES.items())
    print(f"Scanned {summary} files. Found {issue_count} issues.")
    return int(issue_count > 0)


if __name__ == "__main__":
    raise SystemExit(main())
