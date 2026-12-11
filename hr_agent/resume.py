"""Conservative extraction of literal, source-located PDF and DOCX text."""

import io
import re
from dataclasses import dataclass
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.text.paragraph import Paragraph
from lxml.etree import XMLSyntaxError
from pypdf import PdfReader
from pypdf.errors import PdfReadError

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_BYTES = 10 * 1024 * 1024
MAX_TEXT = 150_000
PARSER_VERSION = "literal-sections-v2"
HEADINGS = {
    "教育经历": "education", "教育背景": "education", "学习经历": "education",
    "education": "education", "education background": "education", "educational background": "education",
    "工作经历": "work", "工作经验": "work", "实习经历": "work", "实习经验": "work",
    "experience": "work", "work experience": "work", "professional experience": "work",
    "employment history": "work", "internship experience": "work", "internships": "work",
    "项目经历": "projects", "项目经验": "projects", "projects": "projects", "project experience": "projects",
    "技能": "skills", "专业技能": "skills", "个人技能": "skills", "技术栈": "skills", "核心技能": "skills",
    "skills": "skills", "technical skills": "skills", "core skills": "skills", "tech stack": "skills",
}
HEADING_PREFIX = re.compile(r"^(?:[-*•●▪◆►–—#]+\s*|(?:\d+|[一二三四五六七八九十]+)[.．、)）]\s*|"
                            r"[(（](?:\d+|[一二三四五六七八九十]+)[)）]\s*)+")
HEADING_SEPARATOR = re.compile(r"[:：]+")
CONTACT_FIELDS = {
    "姓名": "name", "name": "name", "邮箱": "email", "电子邮件": "email", "email": "email", "e-mail": "email",
    "电话": "phone", "手机": "phone", "phone": "phone", "mobile": "phone",
}
LABEL = re.compile(rf"(?<!\w)(?P<label>{'|'.join(CONTACT_FIELDS)})\s*[:：]\s*", re.I)
CONTACT_SEGMENT = re.compile(r"[^|｜;；]+")
EMAIL = re.compile(r"[\w.!#$%&'*+=?^`{}~-]{1,64}@(?:[\w-]{1,63}\.)+[\w-]{1,63}")
PHONE = re.compile(r"(?:\+?[0-9][0-9 ()-]{5,22}|\([0-9]{2,4}\)[0-9 ()-]{4,21})[0-9]")
BARE_CONTACT = re.compile(rf"(?<![\w@.+-])(?:(?P<email>{EMAIL.pattern})|(?P<phone>{PHONE.pattern}))"
                          r"(?![\w@-]|\.\w)")
DATE_RANGE = re.compile(r"(?:19|20)[0-9]{2}-(?:0?[1-9]|1[0-2])(?:-[0-9]{1,2})?\s*-\s*"
                        r"(?:19|20)[0-9]{2}-(?:0?[1-9]|1[0-2])(?:-[0-9]{1,2})?")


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
        paragraph_index = table_index = 0
        for block in doc.iter_inner_content():
            if isinstance(block, Paragraph):
                paragraph_index += 1
                yield {"paragraph": paragraph_index}, block.text
                continue
            table_index += 1
            for row_index, row in enumerate(block.rows, 1):
                for column_index, cell in enumerate(row.cells, 1):
                    yield {"table": table_index, "row": row_index, "column": column_index}, cell.text
    except (BadZipFile, PackageNotFoundError, XMLSyntaxError, KeyError, ValueError, OSError) as error:
        if isinstance(error, ResumeError):
            raise
        raise ResumeError("invalid_document") from error


def append_field(fields, field, value, location, start):
    fields[field].append(LocatedField(value, {**location, "start": start, "end": start + len(value)}))


def extract_contacts(fields, value, location, start):
    found = False
    for segment in CONTACT_SEGMENT.finditer(value):
        text = segment[0]
        base = start + segment.start()
        labels = list(LABEL.finditer(text))
        if labels:
            leading_label = not text[:labels[0].start()].strip()
            found |= leading_label
            for index, label in enumerate(labels):
                end = labels[index + 1].start() if index + 1 < len(labels) else len(text)
                field = CONTACT_FIELDS[label["label"].casefold()]
                if field == "name" and not leading_label:
                    continue
                literal = text[label.end():end].rstrip()
                if field != "name":
                    literal = literal.rstrip(" ,，、")
                if literal and (field == "name" or (EMAIL if field == "email" else PHONE).fullmatch(literal)):
                    append_field(fields, field, literal, location, base + label.end())
                    found = True
        unlabelled_end = labels[0].start() if labels else len(text)
        for contact in BARE_CONTACT.finditer(text, 0, unlabelled_end):
            field = contact.lastgroup
            literal = contact[0]
            if field == "phone" and (not 10 <= sum(char.isdecimal() for char in literal) <= 15
                                     or DATE_RANGE.fullmatch(literal)):
                continue
            append_field(fields, field, literal, location, base + contact.start())
            found = True
    return found


def parse_resume(data, media_type):
    if not data or len(data) > MAX_BYTES:
        raise ResumeError("document_limit")
    if media_type not in (PDF, DOCX):
        raise ResumeError("unsupported_format")
    blocks = pdf_blocks(data) if media_type == PDF else docx_blocks(data)
    fields = {key: [] for key in ("name", "email", "phone", "education", "work", "projects", "skills")}
    section = None
    size = 0
    has_text = False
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
            has_text = True
            prefix = HEADING_PREFIX.match(value)
            title_start = prefix.end() if prefix else 0
            separator = HEADING_SEPARATOR.search(value, title_start)
            title_end = separator.start() if separator else len(value)
            target = HEADINGS.get(value[title_start:title_end].strip().casefold())
            if target:
                section = target
                if not separator:
                    continue
                body = value[separator.end():].lstrip()
                if not body:
                    continue
                start += len(value) - len(body)
                value = body
            if (section is None or LABEL.match(value)) and extract_contacts(fields, value, location, start):
                continue
            if section:
                append_field(fields, section, value, location, start)
    missing = tuple(key for key, values in fields.items() if not values)
    warnings = ("no_extractable_text",) if not has_text else (("no_recognized_fields",) if len(missing) == len(fields) else ())
    return ParsedResume(fields, missing, warnings)
