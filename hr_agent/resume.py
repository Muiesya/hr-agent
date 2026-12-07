"""Conservative extraction of literal, source-located PDF and DOCX text."""

import io
import re
from dataclasses import dataclass
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml.etree import XMLSyntaxError
from pypdf import PdfReader
from pypdf.errors import PdfReadError

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_BYTES = 10 * 1024 * 1024
MAX_TEXT = 150_000
PARSER_VERSION = "literal-sections-v1"
HEADINGS = {
    "教育经历": "education", "教育背景": "education", "education": "education",
    "工作经历": "work", "工作经验": "work", "experience": "work", "work experience": "work",
    "项目经历": "projects", "项目经验": "projects", "projects": "projects",
    "技能": "skills", "专业技能": "skills", "skills": "skills", "technical skills": "skills",
}
LABEL = re.compile(r"^(?P<label>姓名|name|邮箱|电子邮件|email|e-mail|电话|手机|phone|mobile)\s*[:：]\s*(?P<value>.+)$", re.I)
EMAIL = re.compile(r"[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+")
PHONE = re.compile(r"\+?[0-9][0-9 ()-]{5,22}[0-9]")


class ResumeError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class LocatedField:
    value: str
    location: dict


@dataclass(frozen=True)
class ParsedResume:
    fields: dict[str, list[LocatedField]]
    missing_fields: tuple[str, ...]
    warnings: tuple[str, ...]


def pdf_blocks(data):
    if not data.startswith(b"%PDF-"):
        raise ResumeError("invalid_document")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ResumeError("encrypted_document")
        if len(reader.pages) > 40:
            raise ResumeError("document_limit")
        for number, page in enumerate(reader.pages, 1):
            yield {"page": number}, page.extract_text() or ""
    except (PdfReadError, ValueError, KeyError, TypeError, OSError, RecursionError) as error:
        if isinstance(error, ResumeError):
            raise
        raise ResumeError("invalid_document") from error


def docx_blocks(data):
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 256 or sum(item.file_size for item in entries) > 24 * 1024 * 1024:
                raise ResumeError("document_limit")
            if any(item.flag_bits & 1 for item in entries):
                raise ResumeError("encrypted_document")
        doc = Document(io.BytesIO(data))
        for index, paragraph in enumerate(doc.paragraphs, 1):
            yield {"paragraph": index}, paragraph.text
        for table_index, table in enumerate(doc.tables, 1):
            for row_index, row in enumerate(table.rows, 1):
                for column_index, cell in enumerate(row.cells, 1):
                    yield {"table": table_index, "row": row_index, "column": column_index}, cell.text
    except (BadZipFile, PackageNotFoundError, XMLSyntaxError, KeyError, ValueError, OSError) as error:
        if isinstance(error, ResumeError):
            raise
        raise ResumeError("invalid_document") from error


def parse_resume(data, media_type):
    if not data or len(data) > MAX_BYTES:
        raise ResumeError("document_limit")
    if media_type not in (PDF, DOCX):
        raise ResumeError("unsupported_format")
    blocks = pdf_blocks(data) if media_type == PDF else docx_blocks(data)
    fields = {key: [] for key in ("name", "email", "phone", "education", "work", "projects", "skills")}
    section = None
    size = 0
    for location, block in blocks:
        size += len(block)
        if size > MAX_TEXT:
            raise ResumeError("document_limit")
        offset = 0
        for line in block.splitlines(keepends=True):
            value = line.strip()
            start = offset + len(line) - len(line.lstrip())
            offset += len(line)
            if not value:
                continue
            heading = value.rstrip(":：").lower()
            if heading in HEADINGS:
                section = HEADINGS[heading]
                continue
            match = LABEL.fullmatch(value)
            if match:
                label = match["label"].lower()
                literal = match["value"]
                field = "name" if label in ("name", "姓名") else (
                    "email" if label in ("email", "e-mail", "邮箱", "电子邮件") else "phone"
                )
                allowed = field == "name" or (EMAIL if field == "email" else PHONE).fullmatch(literal)
                if allowed:
                    fields[field].append(LocatedField(
                        literal, {**location, "start": start + match.start("value"), "end": start + len(value)}
                    ))
                continue
            if section:
                fields[section].append(LocatedField(value, {**location, "start": start, "end": start + len(value)}))
    missing = tuple(key for key, values in fields.items() if not values)
    warnings = ("no_extractable_text",) if not size else (("no_recognized_fields",) if len(missing) == len(fields) else ())
    return ParsedResume(fields, missing, warnings)
