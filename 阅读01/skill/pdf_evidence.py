#!/usr/bin/env python3
"""Propose PDF reading order and retain physical-page evidence.

Requires Python 3.9+ plus any one of Poppler pdftotext, PyMuPDF or pdfplumber.
Outputs coordinates in page points, with an origin at the top left.
"""

import argparse
import hashlib
import html
import json
import math
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from importlib import metadata
from itertools import combinations
from pathlib import Path
from statistics import median


@dataclass
class Item:
    text: str
    box: tuple
    line_id: str = ""
    row: int = 0

    @property
    def x0(self):
        return self.box[0]

    @property
    def y0(self):
        return self.box[1]

    @property
    def x1(self):
        return self.box[2]

    @property
    def y1(self):
        return self.box[3]

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2

    @property
    def width(self):
        return self.x1 - self.x0

    @property
    def height(self):
        return self.y1 - self.y0


@dataclass
class Page:
    number: int
    width: float
    height: float
    words: list
    issues: list = field(default_factory=list)
    lines: list = field(default_factory=list)


def enclosure(items):
    return (
        min(item.x0 for item in items),
        min(item.y0 for item in items),
        max(item.x1 for item in items),
        max(item.y1 for item in items),
    )


def label_box(box):
    return [round(value, 2) for value in box]


def word_item(text, coords):
    box = tuple(map(float, coords))
    if text.strip() and all(math.isfinite(value) for value in box):
        if box[2] > box[0] and box[3] > box[1]:
            return Item(text, box)
    return None


def parse_bbox(xml):
    pages = []
    root = ET.fromstring(xml)
    for number, element in enumerate(root.iterfind(".//{*}page"), 1):
        words = []
        for node in element.iterfind(".//{*}word"):
            coords = (node.attrib[key] for key in ("xMin", "yMin", "xMax", "yMax"))
            word = word_item("".join(node.itertext()), coords)
            if word:
                words.append(word)
        pages.append(Page(number, float(element.attrib["width"]),
                          float(element.attrib["height"]), words))
    return pages


def extract_poppler(pdf, timeout):
    executable = shutil.which("pdftotext")
    if not executable:
        raise RuntimeError("pdftotext executable unavailable")
    result = subprocess.run(
        [executable, "-cropbox", "-bbox-layout", "-enc", "UTF-8", str(pdf), "-"],
        capture_output=True, timeout=timeout, check=False,
    )
    message = result.stderr.decode("utf-8", errors="replace").strip()
    if result.returncode:
        raise RuntimeError(message or f"pdftotext exit {result.returncode}")
    # Some Poppler versions log nonfatal font or xref warnings to stderr.
    return parse_bbox(result.stdout), message


def extract_pymupdf(pdf):
    import fitz

    pages = []
    with fitz.open(pdf) as document:
        if document.needs_pass:
            raise RuntimeError("password-protected PDF")
        for number, raw_page in enumerate(document, 1):
            page = Page(number, raw_page.rect.width, raw_page.rect.height, [])
            try:
                for x0, y0, x1, y1, text, *_ in raw_page.get_text("words"):
                    box = fitz.Rect(x0, y0, x1, y1) * raw_page.rotation_matrix
                    word = word_item(text, tuple(box))
                    if word:
                        page.words.append(word)
                if raw_page.rotation:
                    page.issues.append("rotated_page_check_render")
            except (ValueError, RuntimeError) as error:
                page.issues.append(f"page_read_error: {error}")
            pages.append(page)
    return pages, ""


def extract_pdfplumber(pdf):
    import pdfplumber

    pages = []
    with pdfplumber.open(pdf) as document:
        for number, raw_page in enumerate(document.pages, 1):
            crop = raw_page.cropbox or raw_page.bbox
            x0, y0, x1, y1 = crop
            page = Page(number, x1 - x0, y1 - y0, [])
            try:
                response = raw_page.extract_words(
                    x_tolerance=2, y_tolerance=2, expand_ligatures=False,
                )
                for value in response:
                    coords = (value["x0"] - x0, value["top"] - y0,
                              value["x1"] - x0, value["bottom"] - y0)
                    # Keep visible intersections in the displayed crop box.
                    if coords[2] <= 0 or coords[3] <= 0:
                        continue
                    if coords[0] >= page.width or coords[1] >= page.height:
                        continue
                    word = word_item(value["text"], coords)
                    if word:
                        page.words.append(word)
                if raw_page.rotation or any(item.get("direction") in ("ttb", "btt")
                                            for item in response):
                    page.issues.append("rotated_page_check_render")
            except Exception as error:
                page.issues.append(f"page_read_error: {error}")
            finally:
                raw_page.close()
            pages.append(page)
    return pages, ""


def describe_error(error):
    message = f"{type(error).__name__}: {error}".rstrip(": ")
    inner = error.__cause__ or error.__context__
    if inner is None:
        inner = next((value for value in error.args if isinstance(value, BaseException)), None)
    if inner is not None:
        description = f"{type(inner).__name__}: {inner}".rstrip(": ")
        if description not in message:
            message += f" ({description})"
    return message


def extract(pdf, backend, timeout):
    readers = {
        "poppler": lambda: extract_poppler(pdf, timeout),
        "pymupdf": lambda: extract_pymupdf(pdf),
        "pdfplumber": lambda: extract_pdfplumber(pdf),
    }
    errors = {}
    partial = None
    selected = readers if backend == "auto" else [backend]
    for name in selected:
        try:
            pages, notes = readers[name]()
            if not pages:
                raise RuntimeError("no physical pages returned")
            if name == "pdfplumber" and all(
                any(message.startswith("page_read_error") for message in page.issues)
                for page in pages
            ):
                raise RuntimeError(pages[0].issues[0])
            if partial and len(pages) != len(partial[0]):
                raise RuntimeError("physical page count differs from earlier backend")
            if any(page.words for page in pages):
                return pages, name, notes, errors
            if partial is None:
                partial = pages, name, notes
            errors[name] = "physical pages returned without selectable text"
        except Exception as error:
            errors[name] = describe_error(error)
    if partial:
        return *partial, errors
    return [], None, "", errors


def line_fragments(page):
    if not page.words:
        return []
    typical = median(word.height for word in page.words)
    rows = []
    for word in sorted(page.words, key=lambda value: (value.cy, value.x0)):
        tolerance = min(4.6, max(1.6, min(typical, word.height) * 0.37))
        if not rows or word.cy - rows[-1][0] > tolerance:
            rows.append((word.cy, []))
        rows[-1][1].append(word)

    lines = []
    split_gap = max(10.5, min(20, typical * 1.45))
    for row, (_, words) in enumerate(rows, 1):
        parts = [[]]
        right = -math.inf
        for word in sorted(words, key=lambda value: (value.x0, value.y0)):
            if word.x0 - right > split_gap and parts[-1]:
                parts.append([])
            parts[-1].append(word)
            right = max(right, word.x1)
        for part in parts:
            # Whitespace is reconstructed from digital word boxes. A closer
            # visual transcription is necessary for formulae and cramped text.
            text = " ".join(value.text for value in part)
            line_id = f"p{page.number:04d}-l{len(lines) + 1:04d}"
            lines.append(Item(text, enclosure(part), line_id, row))
    return lines


def repeat_margins(pages):
    pool = defaultdict(list)
    result = {}
    for page in pages:
        row_sizes = Counter(line.row for line in page.lines)
        for line in page.lines:
            rel_y = line.cy / page.height
            if rel_y > .95 and row_sizes[line.row] == 1 and re.fullmatch(r"\s*\d{1,5}\s*", line.text):
                result[line.line_id] = "page_label_candidate"
                continue
            if .065 < rel_y < .935 or len(line.text) > 170:
                continue
            edge = "header" if rel_y <= .065 else "footer"
            key = re.sub(r"\s+", " ", line.text.casefold()).strip()
            key = re.sub(r"\b(p(?:age)?\.?\s*)\d+\b", r"\1#", key)
            pool[edge, key].append((page.number, rel_y, line))
    readable = sum(bool(page.lines) for page in pages)
    minimum = 2 if readable <= 3 else 3
    for (edge, _), occurrences in pool.items():
        for _, rel_y, line in occurrences:
            page_numbers = {number for number, y, _ in occurrences if abs(y - rel_y) <= .0125}
            if len(page_numbers) >= minimum:
                result[line.line_id] = f"running_{edge}"
    return result


def paired_rows(left, right, proximity):
    left_rows = sorted({line.cy for line in left})
    right_rows = sorted({line.cy for line in right})
    i = j = matched = 0
    while i < len(left_rows) and j < len(right_rows):
        delta = left_rows[i] - right_rows[j]
        if abs(delta) <= proximity:
            matched += 1
            i += 1
            j += 1
        elif delta < 0:
            i += 1
        else:
            j += 1
    return matched


def find_gutter(lines, x0, x1):
    width = x1 - x0
    candidates = [
        line for line in lines
        if line.width >= max(32, width * .11) and sum(ch.isalnum() for ch in line.text) >= 10
    ]
    if len(candidates) < 8:
        return None
    height = median(line.height for line in candidates)
    minimum = max(4, math.ceil(len(candidates) * .12))
    x_mid = (x0 + x1) / 2
    best = None
    for step in range(24, 77):
        x = x0 + width * (step / 100)
        guard = max(2.0, width * .005)
        left = [line for line in candidates if line.x1 <= x - guard]
        right = [line for line in candidates if line.x0 >= x + guard]
        if min(len(left), len(right)) < minimum:
            continue
        crossed = len(candidates) - len(left) - len(right)
        if crossed > .52 * len(candidates):
            continue
        paired = paired_rows(left, right, max(13, 1.8 * height))
        if paired < max(3, math.ceil(min(len(left), len(right)) * .27)):
            continue
        gap_lo = max(line.x1 for line in left)
        gap_hi = min(line.x0 for line in right)
        gap = gap_hi - gap_lo
        if gap < max(8, width * .012):
            continue
        middle = (gap_lo + gap_hi) / 2
        score = paired * 2 + .30 * min(len(left), len(right)) - .37 * crossed
        # Prefer robust white space, then use the distance from page centre
        # as a weak tie-breaker. A failure to find a gap is not one-column proof.
        key = (round(score, 6), round(gap, 4), -abs(middle - x_mid))
        if best is None or key > best[0]:
            best = key, middle
    return best[1] if best else None


def row_map(lines):
    rows = defaultdict(list)
    for line in lines:
        rows[line.row].append(line)
    return list(rows.values())


def tabular_rows(lines, width, gutter):
    """Flag contiguous aligned fragments where row/cell meaning needs a render."""
    candidates = []
    result = set()
    height = median(line.height for line in lines)
    last_y = -math.inf
    for row in row_map(lines):
        x_span = max(line.x1 for line in row) - min(line.x0 for line in row)
        short = sum(line.width < width * .20 for line in row)
        numeric = any(re.fullmatch(r"\s*[<>~±(]?[−+\d][\d.,% ±+−()]*\s*", line.text) for line in row)
        across = (
            gutter is None
            or min(line.x0 for line in row) < gutter < max(line.x1 for line in row)
        )
        is_candidate = (
            across and x_span > width * .18
            and ((len(row) >= 3 and short >= 2) or (len(row) >= 2 and short == len(row) and numeric))
        )
        if not is_candidate or row[0].cy - last_y > height * 2.6:
            candidates = []
        if is_candidate:
            candidates.append(row[0].row)
            if len(candidates) >= 3:
                result.update(candidates)
            last_y = row[0].cy
    return result


def structure_hint(line, height, text_height):
    text = line.text.strip()
    if re.match(r"^(?:fig(?:ure)?\.?\s*\d+|图\s*\d+)\b", text, re.I):
        return "figure_caption_candidate"
    if re.match(r"^(?:table\s+[\w.]+|表\s*\d+)\b", text, re.I):
        return "table_caption_candidate"
    if re.fullmatch(r"\(?\d{1,3}[a-z]?\)?", text) and text.startswith("("):
        return "equation_number_candidate"
    if (
        re.fullmatch(r"abstract|introduction|methods|materials and methods|results|discussion|"
                     r"conclusions?|references|bibliography|摘要|引言|方法|结果|讨论|结论|参考文献", text, re.I)
        or re.match(r"^(?:\d+(?:\.\d+){1,4}|\d+[.、])\s*[^\W\d_]", text)
        or (len(text) < 100 and line.height > text_height * 1.25)
    ):
        return "heading_candidate"
    if looks_like_footnote(line, height):
        return "footnote_candidate"
    return None


def looks_like_footnote(line, height):
    return line.cy > height * .86 and bool(re.match(r"^[*†‡§¶]\s*\w", line.text))


def propose_regions(lines, gutter, table_rows, issues):
    rows = row_map(lines)
    if gutter is None:
        multi = sum(len(row) >= 2 for row in rows)
        if multi >= 4 and multi / max(1, len(rows)) > .25:
            issues.append("no_stable_gutter_check_fragment_order")

    gutter_rows = []
    for row in rows:
        number = row[0].row
        if number in table_rows:
            gutter_rows.append(("table_or_labels", row))
            continue
        if gutter is None:
            gutter_rows.append(("visual", row))
            continue
        crossing = any(line.x0 < gutter < line.x1 for line in row)
        if crossing and len(row) == 1:
            gutter_rows.append(("span", row))
        elif crossing:
            issues.append("gutter_crossing_with_adjacent_fragments_check_render")
            gutter_rows.append(("ambiguous_row", row))
        else:
            gutter_rows.append(("columns", row))

    regions = []
    band = []
    prior_kind = None
    gutter_rows.append((None, []))
    for kind, row in gutter_rows:
        if kind != prior_kind and band:
            if prior_kind == "columns":
                left = [line for line in band if line.x1 <= gutter]
                right = [line for line in band if line.x1 > gutter]
                if left:
                    regions.append(("left", left))
                if right:
                    regions.append(("right", right))
            else:
                regions.append((prior_kind, band))
            band = []
        band.extend(row)
        prior_kind = kind
    return regions


def page_result(page, margins):
    body = [line for line in page.lines if line.line_id not in margins]
    footnotes = [line for line in body if looks_like_footnote(line, page.height)]
    footnote_rows = {line.row for line in footnotes}
    main = [line for line in body if not looks_like_footnote(line, page.height)]
    issues = list(page.issues)
    if not page.words:
        issues.append("no_text_layer_or_empty_page_check_render")
    elif sum(len(line.text) for line in body) < 35:
        issues.append("sparse_text_check_render_for_image_content")
    if any(re.search(r"\ufffd|\(cid:\d+\)|[\ue000-\uf8ff]", word.text) for word in page.words):
        issues.append("replacement_or_private_use_glyph_check_render")
    if any(line.row in footnote_rows for line in main):
        issues.append("footnote_and_body_on_same_row_check_render")
    gutter = find_gutter(main, 0, page.width)
    if gutter is not None:
        left = [line for line in main if line.x1 <= gutter]
        right = [line for line in main if line.x0 >= gutter]
        if find_gutter(left, 0, gutter) or find_gutter(right, gutter, page.width):
            issues.append("additional_columns_or_table_check_render")
    suspected_table_rows = tabular_rows(main, page.width, gutter) if main else set()
    if suspected_table_rows:
        issues.append("aligned_short_fragments_check_table_or_figure")
    regions = propose_regions(main, gutter, suspected_table_rows, issues) if main else []
    if footnotes:
        regions.append(("footnote_candidates", footnotes))
    lookup = {line.line_id: line for line in page.lines}
    ordering = [line.line_id for _, region in regions for line in region]
    marginal_ids = [line.line_id for line in page.lines if line.line_id in margins]
    if Counter(ordering + marginal_ids) != Counter(lookup.keys()):
        raise AssertionError(f"line conservation failed for physical page {page.number}")
    text_height = median(line.height for line in body) if body else 0
    return {
        "physical_page": page.number,
        "page_size_pt": [round(side, 2) if math.isfinite(side) else None
                         for side in (page.width, page.height)],
        "layout": "double_or_mixed" if gutter is not None else "single_or_unresolved",
        "gutter_x_pt": round(gutter, 2) if gutter is not None else None,
        "status": "review_required" if issues else "extracted",
        "issues": list(dict.fromkeys(issues)),
        "regions": [
            {
                "region_id": f"p{page.number:04d}-r{index:03d}",
                "placement": placement,
                "bbox": label_box(enclosure(region)),
                "line_ids": [line.line_id for line in region],
            }
            for index, (placement, region) in enumerate(regions, 1)
        ],
        "lines": [
            {
                "line_id": line.line_id, "bbox": label_box(line.box),
                "page_row": line.row, "text": line.text,
                "hint": margins.get(line.line_id) or structure_hint(line, page.height, text_height),
            }
            for line in page.lines
        ],
        "body_order": ordering,
        "margin_candidates": marginal_ids,
        "stats": {
            "backend_words": len(page.words), "raw_line_fragments": len(page.lines),
            "body_line_fragments": len(ordering), "margin_line_fragments": len(marginal_ids),
        },
    }


def markdown(report):
    rows = [f"# {report['input']['file']}", ""]
    rows.append(f"PDF backend: {report['backend']}  |  run status: {report['status']}")
    rows.append("")
    for page in report["pages"]:
        rows.extend([f"## PDF physical page {page['physical_page']}", ""])
        if page["issues"]:
            rows.extend(["Review: " + ", ".join(page["issues"]), ""])
        by_id = {line["line_id"]: line for line in page["lines"]}
        for region in page["regions"]:
            rows.extend([f"### {region['region_id']} ({region['placement']})", ""])
            for line_id in region["line_ids"]:
                rows.append(f"- `{line_id}` {html.escape(by_id[line_id]['text'])}")
            rows.append("")
        if page["margin_candidates"]:
            rows.extend(["### Margin candidates", ""])
            for line_id in page["margin_candidates"]:
                rows.append(f"- `{line_id}` {html.escape(by_id[line_id]['text'])}")
            rows.append("")
    return "\n".join(rows)


def selected_numbers(spec, length):
    if not spec:
        return set(range(1, length + 1))
    selected = set()
    for token in spec.split(","):
        parts = token.strip().split("-")
        if len(parts) not in (1, 2) or not all(part.isdecimal() for part in parts):
            raise ValueError(f"invalid physical page list: {spec}")
        lo, hi = int(parts[0]), int(parts[-1])
        if not 1 <= lo <= hi <= length:
            raise ValueError(f"physical pages outside 1..{length}: {token}")
        selected.update(range(lo, hi + 1))
    return selected


def identify(path):
    fingerprint = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(2**20), b""):
            fingerprint.update(block)
    return {"file": path.name, "sha256": fingerprint.hexdigest()}


def backend_version(backend):
    if backend == "poppler":
        try:
            result = subprocess.run(["pdftotext", "-v"], capture_output=True,
                                    check=False, timeout=3)
            return (result.stderr + result.stdout).decode("utf-8", "replace").splitlines()[0]
        except (OSError, subprocess.TimeoutExpired, IndexError):
            return None
    if backend:
        return metadata.version(backend)
    return None


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pdf", type=Path)
    cli.add_argument("--json", type=Path, required=True, help="path for the evidence index")
    cli.add_argument("--markdown", type=Path, help="optional compact reading view")
    cli.add_argument("--pages", help="1-based physical pages, e.g. 1,3-6")
    cli.add_argument("--backend", choices=("auto", "poppler", "pymupdf", "pdfplumber"), default="auto")
    cli.add_argument("--timeout", type=int, default=90, help="Poppler deadline in seconds")
    args = cli.parse_args()
    paths = [path.resolve() for path in (args.pdf, args.json, args.markdown) if path is not None]
    if len(paths) != len(set(paths)) or any(
        first.exists() and second.exists() and first.samefile(second)
        for first, second in combinations(paths, 2)
    ):
        cli.error("PDF and output paths must be distinct")
    if args.timeout <= 0:
        cli.error("--timeout must be positive")
    report = {"schema_version": "1.0", "input": {"file": args.pdf.name},
              "coordinate_system": "top-left origin; x0,y0,x1,y1; PDF page points",
              "backend": None, "physical_page_count": None, "pages": []}
    try:
        report["input"] = identify(args.pdf)
        pages, backend, warnings, errors = extract(args.pdf.resolve(), args.backend, args.timeout)
        report.update(backend=backend, backend_warnings=warnings, backend_attempts=errors)
        if pages:
            report["backend_version"] = backend_version(backend)
            report["physical_page_count"] = len(pages)
            selected = selected_numbers(args.pages, len(pages))
            for page in pages:
                if not all(math.isfinite(side) and side > 0 for side in (page.width, page.height)):
                    page.issues.append("invalid_page_geometry")
                else:
                    page.lines = line_fragments(page)
            margins = repeat_margins(pages)
            report["pages"] = [page_result(page, margins) for page in pages if page.number in selected]
            review = [page["physical_page"] for page in report["pages"] if page["issues"]]
            report["review_pages"] = review
            report["status"] = "partial" if review or warnings else "extracted"
        else:
            report["status"] = "error"
    except (OSError, ValueError, AssertionError, metadata.PackageNotFoundError) as error:
        report.update(status="error", error=f"{type(error).__name__}: {error}")

    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                         encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(markdown(report), encoding="utf-8")
    summary = {"status": report["status"], "backend": report["backend"],
               "physical_page_count": report["physical_page_count"],
               "review_pages": report.get("review_pages", []), "index_file": args.json.name}
    print(json.dumps(summary, ensure_ascii=True))
    return 2 if report["status"] == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
