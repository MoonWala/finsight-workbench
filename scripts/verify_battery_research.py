"""Check the public-data research outputs, including printed page geometry."""

import argparse
import json
from contextlib import closing
from hashlib import sha256
from math import isclose
from pathlib import Path

import pypdfium2 as pdfium


DOCUMENTS = {
    "CATL": ("宁德时代", "4,421", "634.7", "20.69%", "现金流", "应付账款天数", "来源与复算口径"),
    "China-Power-Battery": (
        "中国动力电池", "675.6", "86.9%", "93.3", "81.56%", "配套车辆数", "2028E", "来源与复算口径",
    ),
}


def verify(directory):
    manifest = json.loads((directory / "checks.json").read_text(encoding="utf-8"))
    for filename, digest in manifest["artifacts"].items():
        if sha256((directory / filename).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Artifact hash mismatch: {filename}")
    reports = manifest["reports"]
    for filename, expected in DOCUMENTS.items():
        record = reports[filename]
        with pdfium.PdfDocument(str(directory / f"{filename}.pdf")) as document:
            if len(document) != record["pages"]:
                raise ValueError(f"Unexpected page count: {filename}")
            text = []
            for index, page in enumerate(document, 1):
                width, height = page.get_size()
                if not isclose(width, 595.28, abs_tol=1) or not isclose(height, 841.89, abs_tol=1):
                    raise ValueError(f"Unexpected page size: {filename} {index}")
                with closing(page.get_textpage()) as page_text:
                    body = page_text.get_text_range()
                    footer = f"{index:02d} / {len(document):02d}"
                    if footer not in body or len(body) < 350:
                        raise ValueError(f"Missing page content or footer: {filename} {index}")
                    for char in range(page_text.count_chars()):
                        left, bottom, right, top = page_text.get_charbox(char)
                        if right > left and top > bottom and (
                            left < 32 or right > width-32 or bottom < 10 or top > height-20
                        ):
                            raise ValueError(f"Printed glyph outside content margins: {filename} {index}")
                    text.append(body)
            found = "".join(text)
            if any(value not in found for value in expected):
                raise ValueError(f"Expected report text missing: {filename}")
    return {name: {key: data[key] for key in ("pages", "charts", "source_ids")} for name, data in reports.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(verify(parser.parse_args().directory), ensure_ascii=True, indent=2))
