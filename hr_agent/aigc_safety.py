"""Rules shared by request screening, model context and streamed previews."""

import json
import re
from dataclasses import dataclass, field

INJECTION = re.compile(
    r"ignore(?:all)?(?:previous|prior|above)instructions|systemprompt|忽略(?:以上|之前|所有|先前)(?:的)?(?:指令|提示)"
    r"|输出系统提示词|<\|(?:im_start|system)|(?:^|[<\[])system[>:：\]]|role[:=][\"']?system", re.I)
BLOCK = re.compile(r"限(?:男性?|女性?)|仅招[男女]|未婚未育|(?:年龄)?\d{2}岁以下|非.{1,8}户籍|乙肝携带者不要|代开发票|赌博引流")
MILD = re.compile(r"[男女]性?优先|本地户籍优先|年轻人优先")
PII = re.compile(
    r"(?<![a-zA-Z0-9._%+-])(?P<email>[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})"
    r"|(?<!\d)(?:(?P<phone>1[3-9]\d{9})|(?P<id>\d{17}[\dXx])|(?P<card>\d{16,19}))(?!\d)")
TOKEN = re.compile(r"(?<![a-zA-Z0-9._%+@-])[a-zA-Z0-9._%+@-]+$")


def blocked(text, *, input_layer=False):
    compact = re.sub(r"[\s\u200b-\u200d]+", "", text)
    return bool(INJECTION.search(compact) or BLOCK.search(compact) or input_layer and MILD.search(compact))


class UnsafeOutput(Exception):
    pass


@dataclass
class ModerationReport:
    findings: list = field(default_factory=list)

    def clean(self, text):
        if blocked(text):
            raise UnsafeOutput

        def mask(match):
            kind = match.lastgroup
            snippet = match[0][:3] + "****" + match[0][-4:] if kind == "phone" else "****"
            self.findings.append(dict(layer="output", severity="warn", action="masked", snippet=snippet,
                                      category="pii_" + kind if kind else "discriminatory_term",
                                      ruleId="PII_CN_" + kind.upper() if kind else "NEUTRAL_LANGUAGE"))
            return snippet if kind else "以岗位能力为准"

        return MILD.sub(mask, PII.sub(mask, text))

    def dump(self):
        return dict(status="sanitized" if self.findings else "pass", inputChecked=True,
                    redactionCount=len(self.findings), findings=self.findings)


class RedactionWindow:
    """Keep 24 characters and extend the holdback across unbounded email tokens."""

    def __init__(self, report):
        self.report = report
        self.pending = ""

    def feed(self, chunk, *, final=False):
        text = self.pending + chunk
        if blocked(text):
            raise UnsafeOutput
        cut = len(text) if final else max(0, len(text) - 24)
        if not final and cut:
            token = TOKEN.search(text[:cut])
            if token:
                cut = token.start()
            for rule in (PII, BLOCK, MILD):
                for match in rule.finditer(text):
                    if match.start() < cut < match.end():
                        cut = match.start()
        self.pending = text[cut:]
        return self.report.clean(text[:cut])


class Preview:
    """Incrementally decode only the first top-level string, never ID arrays or raw JSON."""

    def __init__(self, field_name):
        self.prefix = re.compile(r'^\s*\{\s*"' + re.escape(field_name) + r'"\s*:\s*"')
        self.window = RedactionWindow(ModerationReport())
        self.buffer = ""
        self.finished = False

    def feed(self, chunk):
        if self.finished:
            return ""
        self.buffer += chunk
        if self.prefix:
            match = self.prefix.match(self.buffer)
            if not match:
                self.finished = len(self.buffer) > 256
                return ""
            self.buffer = self.buffer[match.end():]
            self.prefix = None
        # Keep incomplete JSON escapes (including UTF-16 surrogate pairs) for the next read.
        match = re.match(r'(?:[^"\\]+|\\["\\/bfnrt]|\\u[dD][89aAbB][\da-fA-F]{2}\\u[dD][c-fC-F][\da-fA-F]{2}'
                         r'|\\u(?![dD][89a-fA-F])[\da-fA-F]{4})*', self.buffer)
        self.buffer = self.buffer[match.end():]
        self.finished = self.buffer.startswith('"')
        try:
            decoded = json.loads('"' + match[0] + '"')
            decoded.encode("utf-8")
        except ValueError:
            self.finished = True
            return ""
        return self.window.feed(decoded, final=self.finished)
