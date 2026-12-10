"""把各种格式的文件转成一段文字，切分在这段文字上按分隔符进行（设计文档 22.4 节）。

- txt、md：原文。
- docx：段落之间用一个换行连接；表格每行写成「列名：值；列名：值」一行。
- xlsx、csv：每行写成「列名：值；…」一行，行之间一个换行，工作表之间空一行。

PDF 暂不支持，等以后接入 OCR 和版面识别再做。
"""

import csv
import io

from charset_normalizer import from_bytes

SUPPORTED_TYPES = ("txt", "md", "docx", "xlsx", "csv")


class ParseError(Exception):
    """文件无法解析。message 会原样显示给操作者。"""


def parse_file(file_type: str, data: bytes) -> str:
    parser = {
        "txt": _parse_text,
        "md": _parse_text,
        "docx": _parse_docx,
        "xlsx": _parse_xlsx,
        "csv": _parse_csv,
    }.get(file_type)
    if parser is None:
        raise ParseError(f"不支持的文件类型：{file_type}")
    if not data:
        raise ParseError("文件是空的")
    text = parser(data)
    if not text.strip():
        raise ParseError("没有从文件中提取到文字")
    return text


# ---------- 纯文本 ----------


def decode_text(data: bytes) -> str:
    """识别编码后解码。优先 UTF-8，其次自动识别，最后按 GB18030 兜底。"""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    best = from_bytes(data).best()
    if best is not None:
        return str(best)
    return data.decode("gb18030", errors="replace")


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _parse_text(data: bytes) -> str:
    return _normalize_newlines(decode_text(data))


# ---------- 表格转文字 ----------


def _cells(cells: list[str]) -> list[str]:
    return [c.strip().replace("\n", " ") for c in cells]


def table_to_lines(rows: list[list[str]]) -> list[str]:
    """把表格的每一行转成一行能独立看懂的文字。

    - 两列的表按「名称：内容」处理。
    - 三列及以上的表以第一行为表头，每行写成「列名：值；列名：值」。
    - 整行只有一个非空格的行视为分组标题（如「光学特性」），加在其后各行的前面。
    """
    rows = [_cells(r) for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    width = max(len(r) for r in rows)
    lines: list[str] = []

    if width <= 2:
        for row in rows:
            cells = [c for c in row if c]
            if len(cells) == 2:
                lines.append(f"{cells[0].rstrip('：:')}：{cells[1]}")
            elif cells:
                lines.append(cells[0])
        return lines

    header, group = rows[0], ""
    for row in rows[1:]:
        filled = [c for c in row if c]
        # 分组标题行：整行只有一个内容。可能是合并单元格（去重后只剩一格，或每格重复同一内容），
        # 也可能只填了第一格
        only_first = bool(row[0]) and not any(row[1:])
        merged = len(set(filled)) == 1 and (len(row) == 1 or len(filled) == len(row) > 1)
        if filled and (merged or only_first):
            group = filled[0]
            continue
        parts = []
        for index, value in enumerate(row):
            if not value:
                continue
            name = header[index] if index < len(header) else ""
            parts.append(f"{name}：{value}" if name else value)
        if parts:
            text = "；".join(parts)
            lines.append(f"{group}｜{text}" if group else text)
    if not lines:
        # 只有表头一行
        lines.append("；".join(c for c in header if c))
    return lines


def sheet_to_lines(rows: list[list[str]]) -> list[str]:
    """表格文件的一个工作表：第一行是表头，其后每行写成「列名：值；…」。"""
    rows = [[c.strip() for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    header = rows[0]
    lines = []
    for row in rows[1:]:
        parts = [
            f"{header[i]}：{value}" if i < len(header) and header[i] else value
            for i, value in enumerate(row)
            if value
        ]
        if parts:
            lines.append("；".join(parts))
    return lines or ["；".join(c for c in header if c)]


# ---------- docx ----------


def _parse_docx(data: bytes) -> str:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:
        raise ParseError("无法打开文件，请确认是 docx 格式（不支持旧的 doc 格式）") from exc

    lines: list[str] = []
    for element in document.element.body.iterchildren():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = _normalize_newlines(Paragraph(element, document).text).strip()
            if text:
                lines.append(text)
        elif tag == "tbl":
            rows = []
            for row in Table(element, document).rows:
                cells, previous = [], None
                for cell in row.cells:
                    # 合并单元格会重复返回同一个格子，只取一次
                    if cell._tc is previous:
                        continue
                    previous = cell._tc
                    cells.append(cell.text)
                rows.append(cells)
            lines.extend(table_to_lines(rows))
    return "\n".join(lines)


# ---------- 表格文件 ----------


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _parse_xlsx(data: bytes) -> str:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ParseError("无法打开文件，请确认是 xlsx 格式（不支持旧的 xls 格式）") from exc
    sheets = workbook.worksheets
    parts: list[str] = []
    for sheet in sheets:
        lines = sheet_to_lines([[_cell_text(v) for v in row] for row in sheet.iter_rows(values_only=True)])
        if lines:
            # 多个工作表时，表名放在第一行，说明下面的内容来自哪张表
            parts.append("\n".join(([sheet.title] if len(sheets) > 1 else []) + lines))
    return "\n\n".join(parts)


def _parse_csv(data: bytes) -> str:
    text = _normalize_newlines(decode_text(data))
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return "\n".join(sheet_to_lines(list(csv.reader(io.StringIO(text), dialect))))
