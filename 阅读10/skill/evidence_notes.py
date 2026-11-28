#!/usr/bin/env python3
"""Local evidence index and audit for structured literature notes. Python 3.9+."""

import argparse
from collections import Counter
import hashlib
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile


CATEGORIES = ("research_question", "data", "method", "result", "conclusion", "limitation", "other")
STATUSES = ("supported", "not_reported", "uncertain", "conflict")
SECTIONS = r"abstract|introduction|background|related work|(?:(?:materials|data) and )?methods?|experimental(?: section| setup)?|materials|results?(?: and discussion)?|findings|discussion|limitations?|conclusions?|references|acknowledg(?:e)?ments?|appendix|摘要|引言|绪论|背景|相关工作|材料与方法|方法|实验(?:方法|部分)?|结果(?:与讨论)?|讨论|局限性?|结论|参考文献|附录"
HEADING_RE = re.compile(r"^(?:(?:[IVX]+\.|\d+(?:\.\d+)*\.?)[ \t]+)?(?:" + SECTIONS + r")(?:\s*[:：])?$", re.I)
NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_.])[+−-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[Ee][+-]?\d+)?(?:\s*[%‰])?(?!\d|\.\d)")
UNIT_ATOM = r"(?:°\s*[CF]|[µμu](?:g|L|M|m|s|mol)|kWh|Wh|kW|mW|W|kJ|mJ|J|mL|mg|kg|km|cm|mm|nm|mmol|mol|mM|kPa|MPa|Pa|mV|kV|kHz|MHz|Hz|min|hours?|days?|seconds?|ms|g|m|s|h|V|A|K|L)"
UNIT_POWER = r"(?:\^[-+]?\d+|[23]|[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+)?"
UNIT_RE = re.compile(r"^\s*" + UNIT_ATOM + UNIT_POWER + r"(?:\s*[·⋅/]\s*" + UNIT_ATOM + UNIT_POWER + r")*(?![A-Za-z0-9])")
WORD_RE = re.compile(r"[A-Za-z\d]+|[\u3400-\u9fff]+")
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def load_json(path):
    with Path(path).open(encoding="utf-8-sig") as source:
        return json.load(source)


def write_json(path, obj):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def folded(text):
    text = unicodedata.normalize("NFC", text).replace("\u00ad", "")
    return " ".join(text.split())


def numeric_text(text):
    return unicodedata.normalize("NFKC", text).replace("−", "-").replace("μ", "µ")


def quantities(text):
    text = numeric_text(text)
    for match in NUMBER_RE.finditer(text):
        amount = re.sub(r"[ ,]", "", match.group()).lower()
        unit = UNIT_RE.match(text[match.end():])
        yield amount, re.sub(r"\s", "", unit.group()) if unit else ""


def pdf_pages(path):
    failures = []
    if shutil.which("pdftotext"):
        try:
            data = subprocess.run(
                ["pdftotext", "-enc", "UTF-8", str(path.resolve()), "-"],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90,
            ).stdout.decode("utf-8")
            pages = data.split("\f")
            if len(pages) > 1 and pages[-1] == "":
                pages.pop()
            if any(page.strip() for page in pages):
                return pages, "pdftotext"
            failures.append("pdftotext: empty text layer")
        except (OSError, UnicodeError, subprocess.SubprocessError) as error:
            failures.append("pdftotext: " + type(error).__name__)
    try:
        import fitz
        with fitz.open(path) as document:
            if document.needs_pass:
                raise ValueError("encrypted PDF")
            return [page.get_text(sort=True) for page in document], "PyMuPDF"
    except (ImportError, ValueError, RuntimeError, OSError) as error:
        failures.append("PyMuPDF: " + str(error))
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as error:
        failures.append("pypdf: " + str(error))
    else:
        try:
            reader = PdfReader(path)
            if reader.is_encrypted:
                raise ValueError("encrypted PDF")
            return [page.extract_text() or "" for page in reader.pages], "pypdf"
        except (PdfReadError, ValueError, RuntimeError, OSError) as error:
            failures.append("pypdf: " + str(error))
    raise ValueError("PDF text unavailable (" + "; ".join(failures) + ")")


def docx_text(path):
    with zipfile.ZipFile(path) as package:
        root = ET.fromstring(package.read("word/document.xml"))
    body = root.find(WORD_NS + "body")
    paragraphs = []
    for block in body:
        if block.tag == WORD_NS + "p":
            text = "".join(node.text or "" for node in block.iter(WORD_NS + "t"))
            style = block.find(f"{WORD_NS}pPr/{WORD_NS}pStyle")
            if style is not None and re.match(r"Heading[1-9]", style.get(WORD_NS + "val", "")):
                text = "# " + text
            if text.strip():
                paragraphs.append(text)
        if block.tag == WORD_NS + "tbl":
            for row in block.findall(WORD_NS + "tr"):
                cells = [" ".join("".join(node.text or "" for node in part.iter(WORD_NS + "t"))
                                  for part in cell.findall(WORD_NS + "p")) for cell in row.findall(WORD_NS + "tc")]
                paragraphs.append(" | ".join(cells))
    return "\n\n".join(paragraphs)


def get_text(path):
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        pages, method = pdf_pages(path)
        return pages, method, True
    if suffix == ".docx":
        return [docx_text(path)], "DOCX XML (no page map)", False
    if suffix in {".txt", ".md", ".rst", ".csv", ".tsv"}:
        chunks = path.read_text(encoding="utf-8-sig").split("\f")
        if len(chunks) > 1 and chunks[-1] == "":
            chunks.pop()
        return chunks, "UTF-8 text", False
    raise ValueError(f"unsupported source type {suffix!r}")


def heading(line):
    line = line.strip()
    marked = re.fullmatch(r"#{1,6}\s+(.+?)(?:\s+#+)?", line)
    if marked:
        return marked.group(1).strip()
    if HEADING_RE.fullmatch(line):
        return line.rstrip(":：")
    if len(line) <= 72 and re.fullmatch(r"\d{1,2}(?:\.\d{1,2}){0,3}\.?\s+[^\W\d_][^.!?。！？]+", line):
        return line
    return None


def page_blocks(page):
    """Keep extraction order; separate headings, paragraphs, and table rows."""
    lines = []
    for line in page.splitlines():
        line = line.strip()
        found = heading(line)
        if found or not line or " | " in line or sum(len(group) for group in re.findall(r"\s{3,}", line)) >= 8:
            if lines:
                yield False, folded(" ".join(lines))
                lines.clear()
            if line:
                if found:
                    yield True, found
                else:
                    yield False, folded(line)
        else:
            lines.append(line)
            if sum(map(len, lines)) + len(lines) > 1100:
                yield False, folded(" ".join(lines))
                lines.clear()
    if lines:
        yield False, folded(" ".join(lines))


def make_index(paths, transcripts=None, heading_map=None):
    transcripts = transcripts or {}
    if heading_map is None:
        heading_map = {}
    if not isinstance(heading_map, dict) or any(
        not isinstance(anchor, str) or not anchor.strip()
        or not isinstance(title, str) or not title.strip()
        for anchor, title in heading_map.items()
    ):
        raise ValueError("heading map must be a JSON object of non-empty anchor-to-title strings")
    sources, sections, blocks, warnings = [], [], [], []
    used_heading_anchors = set()
    for number, input_path in enumerate(paths, 1):
        path = Path(input_path)
        source_id = f"S{number:02}"
        try:
            transcript = transcripts.get(path.resolve())
            if transcript is None:
                pages, backend, has_pages = get_text(path)
            else:
                if path.suffix.lower() != ".pdf":
                    raise ValueError("a physical page transcript requires a PDF source")
                pages = transcript.read_text(encoding="utf-8-sig").split("\f")
                backend, has_pages = "User-supplied or OCR PDF page transcript", True
                warnings.append({"source_id": source_id, "file": path.name,
                                 "problem": "Check physical page mapping and quoted text on original visual PDF."})
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except (OSError, ValueError, KeyError, zipfile.BadZipFile, ET.ParseError) as error:
            warnings.append({"source_id": source_id, "file": path.name, "problem": str(error)})
            continue
        sources.append({"source_id": source_id, "file": path.name, "sha256": digest,
                        "extractor": backend, "segments": len(pages), "physical_pages": has_pages})
        section_id, label, section_number = None, "", 0
        for segment, page in enumerate(pages, 1):
            if has_pages and len(folded(page)) < 50:
                warnings.append({"source_id": source_id, "page": segment, "problem": "Sparse text layer; inspect visual page or declared OCR resource."})
            for block_number, (is_heading, value) in enumerate(page_blocks(page), 1):
                coordinate = "P" if has_pages else "T"
                anchor = f"{source_id}:{coordinate}{segment:04}:B{block_number:04}"
                mapped_title = heading_map.get(anchor)
                if mapped_title is not None:
                    used_heading_anchors.add(anchor)
                starts_section = is_heading or mapped_title is not None
                if section_id is None or starts_section:
                    section_number += 1
                    section_id = f"{source_id}:H{section_number:04}"
                    if mapped_title is not None:
                        label = mapped_title.strip()
                    else:
                        label = value if is_heading else "Preamble before first recognised heading"
                    sections.append({"section_id": section_id, "title": label, "heading_anchor": anchor,
                                     "source_id": source_id, "page": segment if has_pages else None})
                blocks.append({"anchor": anchor, "source_id": source_id, "section_id": section_id,
                               "section": label, "page": segment if has_pages else None, "segment": segment,
                               "heading": starts_section, "text": value})
    for anchor in sorted(set(heading_map) - used_heading_anchors):
        warnings.append({"anchor": anchor, "problem": "Heading map anchor was not found; mapping was not applied."})
    return {"schema": "evidence-index/1", "sources": sources, "sections": sections,
            "blocks": blocks, "warnings": warnings}


def tokens(text):
    for match in WORD_RE.findall(text.casefold()):
        if "\u3400" <= match[0] <= "\u9fff":
            if len(match) == 1:
                yield match
            for position in range(len(match) - 1):
                yield match[position:position + 2]
        else:
            yield match


def find_blocks(index, query, limit, section):
    keywords = set(tokens(query))
    ranked = []
    for position, block in enumerate(index["blocks"]):
        if section and section not in (block["section_id"], block["section"]):
            continue
        counts = Counter(tokens(block["text"]))
        score = sum(1 + min(counts[word], 3) / 10 for word in keywords if word in counts)
        if score or not keywords:
            ranked.append((-score, position, block))
    return [block for _, _, block in sorted(ranked)[:limit]]


def audit(index, notes):
    blocks = {block["anchor"]: block for block in index["blocks"]}
    sections = {section["section_id"]: section for section in index["sections"]}
    errors, warnings, counts, statuses = [], [], Counter(), Counter()
    seen_ids = set()

    def verify_evidence(items, label):
        if not isinstance(items, list):
            errors.append(f"{label}: evidence must be an array")
            return []
        valid = []
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("anchor"), str) or item["anchor"] not in blocks:
                errors.append(f"{label}: unknown evidence anchor")
                continue
            span = item.get("quote")
            if not isinstance(span, str) or len(folded(span)) < 3:
                errors.append(f"{label}: evidence requires a literal quote of at least three characters")
                continue
            span = folded(span)
            source = blocks[item["anchor"]]["text"]
            if span not in source:
                errors.append(f"{label}: excerpt does not match {item['anchor']}")
                continue
            valid.append((item["anchor"], span))
        return valid

    def verify_quantity(text, valid, label):
        evidence_quantities = set()
        for _, quote in valid:
            evidence_quantities.update(quantities(quote))
        evidence_numbers = {number for number, _ in evidence_quantities}
        for number, unit in set(quantities(text)):
            if number not in evidence_numbers:
                errors.append(f"{label}: literal value {number!r} missing from verified excerpts")
            elif unit and (number, unit) not in evidence_quantities:
                warnings.append(f"{label}: verify unit {unit!r} on value {number!r} against the original source")

    claims = notes.get("claims") if isinstance(notes, dict) else None
    if not isinstance(claims, list) or not claims:
        return {"ok": False, "errors": ["claims must be a non-empty array"], "warnings": [],
                "category_counts": {}, "status_counts": {}, "verified_evidence_items": 0}
    verified = 0
    for position, claim in enumerate(claims, 1):
        label = f"claim {position}"
        if not isinstance(claim, dict):
            errors.append(f"{label}: expected an object")
            continue
        identifier = claim.get("id")
        if not isinstance(identifier, str) or not identifier.strip() or identifier in seen_ids:
            errors.append(f"{label}: missing or duplicate id")
        else:
            seen_ids.add(identifier)
            label = identifier
        category, status = claim.get("category"), claim.get("status")
        if category not in CATEGORIES or status not in STATUSES:
            errors.append(f"{label}: invalid category or status")
            continue
        counts[category] += 1
        statuses[status] += 1
        claim_text = claim.get("text")
        if not isinstance(claim_text, str) or not claim_text.strip():
            errors.append(f"{label}: missing note text")
            continue
        section = claim.get("section_id")
        if section is not None and (not isinstance(section, str) or section not in sections):
            errors.append(f"{label}: unrecognised paper section")
        elif status == "supported" and section is None:
            errors.append(f"{label}: a supported claim needs an original section")
        valid = verify_evidence(claim.get("evidence", []), label)
        verified += len(valid)
        if status == "supported":
            if not valid:
                errors.append(f"{label}: supported status needs verified evidence")
            else:
                if section and not any(blocks[anchor]["section_id"] == section for anchor, _ in valid):
                    errors.append(f"{label}: no verified evidence under the selected section")
                verify_quantity(claim_text, valid, label)
        if status == "conflict" and len({anchor for anchor, _ in valid}) < 2:
            errors.append(f"{label}: give both source locations for a conflict")
        reason = claim.get("reason")
        if (status != "supported" or reason is not None) and (not isinstance(reason, str) or not reason.strip()):
            errors.append(f"{label}: report what was absent, uncertain or in conflict")
        conditions = claim.get("conditions", [])
        if not isinstance(conditions, list):
            errors.append(f"{label}: conditions must be an array")
            continue
        for index_number, condition in enumerate(conditions, 1):
            name = f"{label} condition {index_number}"
            if not isinstance(condition, dict) or not isinstance(condition.get("text"), str) or not condition["text"].strip():
                errors.append(f"{name}: missing condition text")
                continue
            proof = verify_evidence(condition.get("evidence", []), name)
            verified += len(proof)
            if not proof:
                errors.append(f"{name}: condition needs its own verified evidence")
            else:
                verify_quantity(condition["text"], proof, name)
    missing = [category for category in CATEGORIES[:-1] if not counts[category]]
    if missing:
        warnings.append("Review coverage against the case: " + ", ".join(missing))
    return {"ok": not errors, "errors": errors, "warnings": warnings, "category_counts": dict(counts),
            "status_counts": dict(statuses), "verified_evidence_items": verified}


def render_notes(index, notes):
    source_names = {source["source_id"]: source["file"] for source in index["sources"]}
    locations = {block["anchor"]: block for block in index["blocks"]}
    section_map = {section["section_id"]: section["title"] for section in index["sections"]}
    grouped = {section_id: [] for section_id in section_map}
    grouped[None] = []
    for claim in notes["claims"]:
        grouped[claim.get("section_id")].append(claim)

    def citation(item):
        block = locations[item["anchor"]]
        label = f"PDF p. {block['page']}" if block["page"] is not None else f"text segment {block['segment']}"
        return f"{source_names[block['source_id']]}, {label}, `{item['anchor']}` — “{folded(item['quote'])}”"

    lines = ["# Structured literature notes", ""]
    for section_id, claims in grouped.items():
        if not claims:
            continue
        lines.extend((f"## {section_map.get(section_id, 'Coverage and open questions')}", ""))
        for claim in claims:
            lines.append(f"- **{claim['id']} · {claim['category']} · {claim['status']}**  {folded(claim['text'])}")
            if claim.get("reason"):
                lines.append(f"  - Review: {folded(claim['reason'])}")
            for evidence in claim.get("evidence", []):
                lines.append(f"  - Evidence: {citation(evidence)}")
            for condition in claim.get("conditions", []):
                lines.append(f"  - Condition: {folded(condition['text'])}")
                for evidence in condition["evidence"]:
                    lines.append(f"    - Evidence: {citation(evidence)}")
        lines.append("")
    return "\n".join(lines) + "\n"


def check_result(case, result):
    errors, warnings = [], []
    if not isinstance(result, dict):
        return {"ok": False, "errors": ["result must be a JSON object"], "warnings": []}
    if not isinstance(case, dict):
        return {"ok": False, "errors": ["original case must be a JSON object"], "warnings": []}
    case_id = case.get("case_id")
    if not result.get("case_id"):
        errors.append("result is missing case_id")
    elif case_id is not None and result["case_id"] != case_id:
        errors.append("result case_id differs from the official input")
    elif case_id is None:
        warnings.append("Check the authoritative case_id in the supplied task instructions")
    contract = case.get("output_contract")
    required = None
    if isinstance(contract, dict):
        if isinstance(contract.get("required"), list):
            required = [name for name in contract["required"] if isinstance(name, str)]
        elif isinstance(contract.get("fields"), dict):
            required = [name for name, spec in contract["fields"].items()
                        if not (isinstance(spec, dict) and spec.get("required") is False)]
    if required is None:
        warnings.append("No recognised explicit required-key list; check the complete original output_contract and task.md manually")
    else:
        errors.extend(f"result is missing required field {name!r}" for name in required if name not in result)
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="command", required=True)
    build = command.add_parser("index", help="index actual source documents")
    build.add_argument("--input", action="append", required=True, help="repeat for each source")
    build.add_argument("--paged-transcript", action="append", nargs=2, metavar=("PDF", "TRANSCRIPT"), default=[],
                       help="use visual/OCR text split by form feed in physical page order; include PDF in --input")
    build.add_argument("--heading-map", help="JSON object mapping verified source anchors to section titles")
    build.add_argument("--out", required=True)
    catalog = command.add_parser("catalog", help="show section anchors and extraction limits")
    catalog.add_argument("--index", required=True)
    find = command.add_parser("find", help="retrieve quoted-evidence candidates")
    find.add_argument("--index", required=True)
    find.add_argument("--query", default="")
    find.add_argument("--section")
    find.add_argument("--limit", type=int, default=8)
    verify = command.add_parser("audit", help="validate notes and optionally render Markdown")
    verify.add_argument("--index", required=True)
    verify.add_argument("--notes", required=True)
    verify.add_argument("--report", required=True)
    verify.add_argument("--markdown")
    final = command.add_parser("check-result", help="verify explicit official result keys and case ID")
    final.add_argument("--case", required=True)
    final.add_argument("--result", required=True)
    args = parser.parse_args()
    if args.command == "index":
        mappings = {Path(pdf).resolve(): Path(transcript) for pdf, transcript in args.paged_transcript}
        input_paths = {Path(path).resolve() for path in args.input}
        if mappings.keys() - input_paths:
            parser.error("each --paged-transcript PDF must also be an --input")
        heading_map = load_json(args.heading_map) if args.heading_map else None
        result = make_index(args.input, mappings, heading_map)
        write_json(args.out, result)
        print(json.dumps({"sources": len(result["sources"]), "blocks": len(result["blocks"]),
                          "warnings": result["warnings"]}, ensure_ascii=True))
        return 0 if result["blocks"] else 2
    if args.command == "check-result":
        report = check_result(load_json(args.case), load_json(args.result))
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return 0 if report["ok"] else 2
    index = load_json(args.index)
    if args.command == "catalog":
        print(json.dumps({key: index[key] for key in ("sources", "sections", "warnings")}, ensure_ascii=True, indent=2))
        return 0
    if args.command == "find":
        print(json.dumps(find_blocks(index, args.query, min(max(args.limit, 1), 30), args.section),
                         ensure_ascii=True, indent=2))
        return 0
    notes = load_json(args.notes)
    report = audit(index, notes)
    write_json(args.report, report)
    if report["ok"] and args.markdown:
        destination = Path(args.markdown)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(render_notes(index, notes), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError) as exc:
        print(f"Evidence tool could not complete: {exc}", file=sys.stderr)
        sys.exit(2)
