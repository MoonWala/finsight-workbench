import re
from io import BytesIO
from typing import Literal

from finsight_core.contracts import Contract


class Region(Contract):
    page: int
    bbox: tuple[float, float, float, float]
    kind: Literal["paragraph", "heading", "contents", "caption", "source_note", "risk", "table"]
    section: str | None = None
    text: str
    cells: tuple[tuple[str | None, ...], ...] | None = None
    evidence_type: Literal["forecast_candidate", "unverified"]


class DocumentPage(Contract):
    page: int
    width: float
    height: float
    status: Literal["parsed", "no_text_detected"]
    regions: tuple[Region, ...]


FORECAST = re.compile(r"盈利预测|财务预测|预计|预测值|情景测算|(?<!\d)20\d{2}\s*[Ee](?![A-Za-z])")


def _kind(text: str) -> str:
    if re.match(r"^\s*(?:数据来源|资料来源|来源)\s*[:：]", text):
        return "source_note"
    if re.match(r"^\s*(?:图表\s*[:：]|(?:图表|表|图)\s*\d+(?:[.-]\d+)?(?:\s*[:：.、]|\s+))", text):
        return "caption"
    if re.match(r"^\s*(?:内容|图表)?目\s*录\s*$", text) or re.search(r"[.…]{5,}\s*\d+\s*$", text):
        return "contents"
    if re.match(r"^\s*风险(?:提示|因素)", text):
        return "risk"
    if len(text) <= 85 and re.match(r"^\s*(?:[一二三四五六七八九十]+[、.]|\d+(?:\.\d+)*\s*[、.\s])\s*\D", text):
        return "heading"
    return "paragraph"


def _bbox(box, width, height):
    x0, top, x1, bottom = box
    return (round(max(0, x0), 3), round(max(0, top), 3),
            round(min(width, x1), 3), round(min(height, bottom), 3))


def _tables(page, aligned: bool):
    def collect(settings=None):
        for table in page.find_tables(settings):
            rows = tuple(tuple(cell for cell in row) for row in table.extract())
            filled = [sum(bool(cell and cell.strip()) for cell in row) for row in rows]
            if sum(count >= 2 for count in filled) >= 2:
                yield table.bbox, rows
    tables = list(collect())
    if aligned:
        for box, rows in collect({
            "vertical_strategy": "text", "horizontal_strategy": "lines",
            "min_words_vertical": 3,
        }):
            if not any(box[0] < known[2] and box[2] > known[0] and
                       box[1] < known[3] and box[3] > known[1] for known, _ in tables):
                tables.append((box, rows))
    return tables


def _regions(page, section, aligned):
    tables = _tables(page, aligned)
    entries = []
    for line in page.extract_text_lines(return_chars=False):
        text = line["text"].strip()
        box = (line["x0"], line["top"], line["x1"], line["bottom"])
        center = (box[1] + box[3]) / 2
        if not text or any(top <= center <= bottom and min(x1, box[2]) - max(x0, box[0])
                           >= (box[2] - box[0]) * 0.8 for (x0, top, x1, bottom), _ in tables):
            continue
        entries.append((box, _kind(text), text, None))
    for box, rows in tables:
        text = "\n".join(" | ".join(cell or "" for cell in row) for row in rows)
        entries.append((box, "table", text, rows))
    entries.sort(key=lambda entry: (entry[0][1], entry[0][0]))

    blocks = []
    for box, kind, text, cells in entries:
        if kind == "paragraph" and blocks:
            previous, previous_kind, previous_text, _ = blocks[-1]
            gap = box[1] - previous[3]
            if previous_kind == kind and -2 <= gap <= 6 and abs(box[0] - previous[0]) <= 16:
                blocks[-1] = ((min(box[0], previous[0]), previous[1], max(box[2], previous[2]),
                               max(box[3], previous[3])), kind, previous_text + "\n" + text, None)
                continue
        blocks.append((box, kind, text, cells))

    regions = []
    for box, kind, text, cells in blocks:
        if kind in ("heading", "risk"):
            section = text
        regions.append(Region(
            page=page.page_number, bbox=_bbox(box, page.width, page.height), kind=kind,
            section=section, text=text, cells=cells,
            evidence_type="forecast_candidate" if FORECAST.search(text) else "unverified",
        ))
    return tuple(regions), section


def parse_pdf(content: bytes, *, aligned: bool = False) -> tuple[DocumentPage, ...]:
    try:
        import pdfplumber
        from pdfminer.pdfexceptions import PDFException
        from pdfminer.psparser import PSException
    except ImportError as error:
        raise ValueError("install FinSight with the knowledge extra to parse PDFs") from error
    if b"%PDF-" not in content[:1024]:
        raise ValueError("input is not a PDF")
    pages = []
    section = None
    try:
        with pdfplumber.open(BytesIO(content)) as pdf:
            for page in pdf.pages:
                regions, section = _regions(page, section, aligned)
                pages.append(DocumentPage(
                    page=page.page_number, width=page.width, height=page.height,
                    status="parsed" if any(region.text.strip() for region in regions) else "no_text_detected",
                    regions=regions,
                ))
                page.close()
    except (PDFException, PSException, pdfplumber.utils.exceptions.PdfminerException) as error:
        raise ValueError(f"unable to parse PDF: {type(error).__name__}") from error
    if not pages:
        raise ValueError("PDF contains no pages")
    return tuple(pages)


def metadata_hints(first_page: DocumentPage) -> dict:
    text = "\n".join(region.text for region in first_page.regions)
    dates = re.findall(r"20\d{2}\s*(?:年|[./-])\s*\d{1,2}\s*(?:月|[./-])\s*\d{1,2}\s*日?", text)
    analysts = re.findall(r"(?:证券分析师|分析师)\s*[:：]\s*([\u4e00-\u9fff]{2,5})(?![\u4e00-\u9fff])", text)
    cover_lines = [line.strip() for region in first_page.regions if region.bbox[1] < first_page.height / 3
                   for line in region.text.splitlines()]
    titles = [line for line in cover_lines if 8 <= len(line) <= 100 and not re.search(
        r"证券研究报告|分析师|许可证|执业证书|联系电话|联系邮箱|投资评级|^行业研究|^20\d{2}年\d{1,2}月", line,
    )]
    return {
        "page": first_page.page,
        "title_candidates": titles[:5],
        "date_candidates": list(dict.fromkeys(item.strip() for item in dates)),
        "analyst_candidates": list(dict.fromkeys(analysts)),
        "heading_candidates": [region.text for region in first_page.regions if region.kind == "heading"][:6],
    }
