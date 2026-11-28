"""Seed source inventory from a page text export with clear paragraph boundaries."""

import argparse
from pathlib import Path
import re
import sys

from translate import write_json


HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+\S")
CAPTION = re.compile(
    r"^(?:Figure|Fig\.|Table|Scheme|图|表|图式)[ \t]*[A-Za-z]?\d+[\w.-]*[ \t]*[:：.\s]",
    re.IGNORECASE,
)


def groups(page):
    group = []
    for number, line in enumerate(page.splitlines(), 1):
        if not line.strip() or HEADING.match(line):
            if group:
                yield group
                group = []
        if HEADING.match(line):
            yield [(number, line)]
        elif line.strip():
            group.append((number, line))
    if group:
        yield group


def block_kind(source):
    if HEADING.match(source):
        return "heading"
    if CAPTION.match(source):
        return "caption"
    if (source.startswith("$$") and source.endswith("$$")) or (
        source.startswith(r"\[") and source.endswith(r"\]")
    ):
        return "equation"
    return "paragraph"


def seed(text, source_id, case_id, scope, target_language, first_page):
    pages = text.removesuffix("\f").split("\f")
    page_number = first_page if first_page is not None else (1 if "\f" in text else None)
    blocks = []
    for index, page in enumerate(pages):
        position = f"PDF page {page_number + index}" if page_number is not None else "text export"
        if not page.strip():
            blocks.append({
                "source_id": source_id, "locators": [position], "kind": "other",
                "state": "unreadable",
                "notes": ["文本导出为空，核对原页是否为空白、扫描件或图像内容。"],
            })
            continue
        for group in groups(page):
            source = "\n".join(line.strip() for _, line in group)
            first_line = group[0][0]
            last_line = group[-1][0]
            kind = block_kind(source)
            block = {
                "source_id": source_id, "locators": [f"{position}, extract lines {first_line}–{last_line}"],
                "kind": kind, "source": source,
            }
            if kind == "equation":
                block["mode"] = "preserve"
            blocks.append(block)
    return {
        "case_id": case_id, "scope": scope, "target_language": target_language,
        "glossary": [], "blocks": blocks,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export")
    parser.add_argument("inventory")
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--target-language", required=True)
    parser.add_argument("--first-page", type=int)
    args = parser.parse_args(argv)
    if args.first_page is not None and args.first_page < 1:
        parser.error("--first-page must be positive")
    try:
        text = Path(args.export).read_text(encoding="utf-8-sig")
        inventory = seed(text, args.source_id, args.case_id, args.scope,
                         args.target_language, args.first_page)
        write_json(args.inventory, inventory)
        print(f"{len(inventory['blocks'])} candidate blocks; verify against the source before prepare")
    except (OSError, ValueError) as error:
        print(f"seed.py: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
