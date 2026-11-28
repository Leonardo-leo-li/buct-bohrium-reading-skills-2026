"""Prepare, protect, align and audit a scientific translation ledger."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

from source_facts import detect_terms, extract_facts, normalize_fact


VERSION = 1
KINDS = {
    "title", "heading", "paragraph", "caption", "table_header", "table_row",
    "equation", "reference", "note", "other",
}
SOURCE_STATES = {"ready", "unreadable", "missing", "not_reported", "conflicting"}
MODES = {"translate", "preserve"}
TABLE_KINDS = {"table_header", "table_row"}
ANCHORED_TEXT_KINDS = KINDS - TABLE_KINDS - {"equation"}
MARKER = re.compile(r"⟦B\d{4,}-[FT]\d{2,}⟧")
MARKER_FRAGMENT = re.compile(r"⟦|⟧|(?<![A-Za-z0-9])B\d{4,}-[FT]\d{2,}(?![A-Za-z0-9])")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    with Path(path).open(encoding="utf-8-sig") as file:
        return json.load(file)


def write_text(path, value):
    """Write a completed file before replacing the preceding checkpoint."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False,
        ) as file:
            tmp = Path(file.name)
            file.write(value)
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def write_json(path, data):
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def digest(data):
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def strings(value):
    return isinstance(value, list) and all(nonempty(item) for item in value)


def sentence_pairs(value):
    return isinstance(value, list) and all(
        isinstance(item, dict) and nonempty(item.get("anchor_id")) and nonempty(item.get("target"))
        for item in value
    )


def glossary_entries(entries):
    require(isinstance(entries, list), "glossary must be an array")
    glossary = []
    source_owners = {}
    for i, entry in enumerate(entries, 1):
        require(isinstance(entry, dict), f"glossary entry {i} must be an object")
        source, target, basis = (entry.get(key) for key in ("source", "target", "basis"))
        aliases = entry.get("aliases", [])
        case_sensitive = entry.get("case_sensitive", False)
        require(all(nonempty(item) for item in (source, target, basis)) and strings(aliases),
                f"glossary entry {i} requires source, target, basis and optional aliases")
        require(isinstance(case_sensitive, bool), f"glossary entry {i} has invalid case_sensitive")
        forms = list(dict.fromkeys([source, *aliases]))
        for form in forms:
            require(not MARKER_FRAGMENT.search(form), f"glossary entry {i} has reserved text")
            key = form.casefold()
            previous = source_owners.get(key)
            require(previous in (None, i), f"glossary form {form!r} belongs to multiple entries")
            source_owners[key] = i
        require(not MARKER_FRAGMENT.search(target), f"glossary entry {i} has reserved target text")
        glossary.append({"source": source, "target": target, "basis": basis, "forms": forms,
                         "case_sensitive": case_sensitive})
    return glossary


def literal_spans(source, literals):
    spans = []
    for literal in dict.fromkeys(literals):
        matches = list(re.finditer(re.escape(literal), source))
        require(matches, f"protected literal {literal!r} not found in source")
        for match in matches:
            spans.append({"kind": "manual_literal", "text": match[0],
                          "start": match.start(), "end": match.end()})
    spans.sort(key=lambda item: (item["start"], item["end"]))
    require(all(left["end"] <= right["start"] for left, right in zip(spans, spans[1:])),
            "manual protected literals overlap")
    return spans


def trimmed(value, kind):
    return value.strip(" \r\n") if kind in TABLE_KINDS else value.strip()


def protect(block_id, source, glossary, literals):
    facts = extract_facts(source)
    manual = literal_spans(source, literals)
    by_form = {form.casefold(): item for item in glossary for form in item["forms"]}
    term_candidates = []
    for case_sensitive in (False, True):
        forms = [form for item in glossary if item["case_sensitive"] == case_sensitive
                 for form in item["forms"]]
        for term in detect_terms(source, forms, case_sensitive=case_sensitive):
            form = term["term"].casefold()
            entry = by_form[form]
            # A term containing a unit or identifier can be enforced only if its
            # approved rendering preserves those facts too. The audit still tests them.
            term_candidates.append({
                **term, "kind": "term", "replacement": entry["target"],
                "term_source": entry["source"],
            })
    # Prefer a complete canonical term over its own embedded fact; forbid partial
    # overlap with a fact (e.g., a term matching a variable inside an equation).
    usable = []
    for term in term_candidates:
        overlapping = [
            fact for fact in facts
            if term["start"] < fact["end"] and term["end"] > fact["start"]
        ]
        if all(term["start"] <= fact["start"] and term["end"] >= fact["end"]
               for fact in overlapping) and not any(
                   term["start"] < span["end"] and term["end"] > span["start"] for span in manual
               ):
            usable.append(term)
    candidates = usable + manual + [
        fact for fact in facts
        if not any(fact["start"] < span["end"] and fact["end"] > span["start"] for span in manual)
    ]
    candidates.sort(key=lambda item: (
        item["start"], item["kind"] != "term", -(item["end"] - item["start"]),
    ))
    result = []
    parts = []
    cursor = 0
    counts = Counter()
    for item in candidates:
        start, end = item["start"], item["end"]
        if start < cursor:
            continue
        kind = item["kind"]
        symbol = "T" if kind == "term" else "F"
        counts[symbol] += 1
        token = f"⟦{block_id}-{symbol}{counts[symbol]:02d}⟧"
        raw = source[start:end]
        span = {"token": token, "kind": kind, "source": raw, "start": start, "end": end,
                "replacement": item.get("replacement", raw)}
        if kind == "term":
            span["term_source"] = item["term_source"]
        result.append(span)
        parts.extend((source[cursor:start], token))
        cursor = end
    parts.append(source[cursor:])
    return "".join(parts), result, facts


def prepare(data):
    require(isinstance(data, dict), "source inventory must be an object")
    for field in ("case_id", "scope", "target_language"):
        require(nonempty(data.get(field)), f"source inventory requires {field}")
    require(isinstance(data.get("blocks"), list), "blocks must be an array")
    require(strings(data.get("scope_notes", [])), "scope_notes must be an array of strings")
    require(data["blocks"] or data.get("scope_notes"), "empty inventory requires a scope note")
    glossary = glossary_entries(data.get("glossary", []))
    blocks = []
    seen = set()
    for i, record in enumerate(data["blocks"], 1):
        block_id = f"B{i:04d}"
        require(isinstance(record, dict), f"{block_id} must be an object")
        source_id = record.get("source_id")
        locators = record.get("locators")
        kind = record.get("kind")
        state = record.get("state", "ready")
        mode = record.get("mode", "translate")
        notes = record.get("notes", [])
        source = record.get("source", "")
        anchors = record.get("sentence_anchors", [])
        literals = record.get("protected_literals", [])
        require(nonempty(source_id) and strings(locators) and bool(locators),
                f"{block_id} requires source_id and nonempty locators")
        require(isinstance(kind, str) and kind in KINDS, f"{block_id} has an unknown kind")
        require(isinstance(state, str) and state in SOURCE_STATES, f"{block_id} has an unknown state")
        require(isinstance(mode, str) and mode in MODES, f"{block_id} has an unknown mode")
        require(isinstance(source, str) and strings(notes) and strings(anchors),
                f"{block_id} source must be text and notes/anchors arrays of strings")
        require(strings(literals), f"{block_id} protected_literals must be an array of strings")
        require(not MARKER_FRAGMENT.search(source), f"{block_id} has reserved source text")
        require(nonempty(source) if state == "ready" else bool(notes),
                f"{block_id} requires readable source, or notes for a source issue")
        source = trimmed(source, kind)
        identity = (source_id, tuple(locators), kind, source)
        require(identity not in seen, f"{block_id} duplicates a source block at the same location")
        seen.add(identity)
        sentence_anchors = []
        cursor = 0
        for number, quote in enumerate(anchors, 1):
            position = source.find(quote, cursor)
            require(position >= 0, f"{block_id} has a missing or out-of-order sentence anchor {number}")
            cursor = position + len(quote)
            sentence_anchors.append({"id": f"{block_id}.S{number}", "source": quote,
                                     "start": position, "end": cursor})
        anchor_coverage_complete = True
        if state == "ready" and mode == "translate" and kind in ANCHORED_TEXT_KINDS:
            anchor_coverage_complete = bool(sentence_anchors)
            if sentence_anchors:
                bounds = [(item["start"], item["end"]) for item in sentence_anchors]
                gaps = [source[:bounds[0][0]]]
                gaps.extend(source[left[1]:right[0]] for left, right in zip(bounds, bounds[1:]))
                gaps.append(source[bounds[-1][1]:])
                anchor_coverage_complete = all(not gap.strip() for gap in gaps)
        protected, spans, facts = protect(
            block_id, source, glossary if mode == "translate" else [], literals,
        )
        blocks.append({
            "id": block_id, "source_id": source_id, "locators": locators, "kind": kind,
            "state": state, "mode": mode, "source": source, "notes": notes,
            "sentence_anchors": sentence_anchors,
            "anchor_coverage_complete": anchor_coverage_complete,
            "protected_source": protected,
            "spans": spans, "facts": facts,
        })
    ledger = {
        "version": VERSION, "case_id": data["case_id"], "scope": data["scope"],
        "target_language": data["target_language"], "scope_notes": data.get("scope_notes", []),
        "glossary": glossary, "blocks": blocks,
    }
    return {**ledger, "ledger_digest": digest(ledger)}


def read_ledger(path):
    ledger = read_json(path)
    require(isinstance(ledger, dict) and ledger.get("version") == VERSION, "unknown ledger version")
    expected = ledger.get("ledger_digest")
    actual = digest({key: value for key, value in ledger.items() if key != "ledger_digest"})
    require(expected == actual, "ledger digest mismatch; rerun prepare from the source inventory")
    return ledger


def batch(ledger, start, count):
    require(start >= 1 and count >= 1, "start and count must be positive")
    blocks = ledger["blocks"][start - 1:start - 1 + count]
    return {
        "ledger_digest": ledger["ledger_digest"], "target_language": ledger["target_language"],
        "scope": ledger["scope"],
        "left_context": ledger["blocks"][start - 2]["source"][-600:]
        if blocks and start > 1 else "",
        "right_context": ledger["blocks"][start - 1 + count]["source"][:600]
        if start - 1 + count < len(ledger["blocks"]) else "",
        "blocks": [
            {key: block[key] for key in (
                "id", "source_id", "locators", "kind", "mode", "state", "source",
                "protected_source", "notes", "sentence_anchors", "anchor_coverage_complete",
            )} | {"markers": {span["token"]: span["replacement"] for span in block["spans"]}}
            for block in blocks
        ],
    }


def read_shards(ledger, paths):
    eligible = {
        block["id"]: block["kind"] for block in ledger["blocks"]
        if block["state"] == "ready" and block["mode"] == "translate"
    }
    translations = {}
    for path in paths:
        shard = read_json(path)
        require(isinstance(shard, dict) and shard.get("ledger_digest") == ledger["ledger_digest"],
                f"shard {path} is for a different ledger")
        items = shard.get("translations")
        require(isinstance(items, list), f"shard {path} requires a translations array")
        for item in items:
            require(isinstance(item, dict), f"invalid translation entry in shard {path}")
            block_id = item.get("id")
            require(isinstance(block_id, str) and block_id in eligible,
                    f"{path}: ineligible or unknown block id {block_id!r}")
            require(block_id not in translations, f"duplicate draft for {block_id}; edit its shard")
            text = item.get("text")
            checked = item.get("meaning_checked", False)
            notes = item.get("uncertainties", [])
            decisions = item.get("decisions", [])
            pairs = item.get("sentence_pairs", [])
            require(nonempty(text) and isinstance(checked, bool) and strings(notes),
                    f"{block_id} requires text and valid meaning_checked/uncertainties")
            require(strings(decisions) and sentence_pairs(pairs),
                    f"{block_id} decisions or sentence_pairs has invalid structure")
            translations[block_id] = {
                "text": trimmed(text, eligible[block_id]), "checked": checked, "uncertainties": notes,
                "decisions": decisions, "sentence_pairs": pairs,
            }
    return translations


def restore_markers(text, spans):
    expected = {item["token"]: item["replacement"] for item in spans}
    present = Counter(MARKER.findall(text))
    issues = []
    for marker, count in present.items():
        if marker not in expected:
            issues.append({"type": "unknown_marker", "marker": marker})
        if count > 1:
            issues.append({"type": "duplicated_marker", "marker": marker, "count": count})
    # Raw drafts are supported. A missing marker in a mixed draft can still
    # be valid if its literal or locked term is present exactly where needed.
    restored = MARKER.sub(lambda match: expected.get(match[0], match[0]), text)
    if MARKER_FRAGMENT.search(restored) and not any(
        issue["type"] == "unknown_marker" for issue in issues
    ):
        issues.append({"type": "broken_marker"})
    return restored, issues


def fact_counts(facts):
    return Counter((fact["kind"], normalize_fact(fact["kind"], fact["text"])) for fact in facts)


def differences(before, after, labels, kind, issue_type):
    return [{
        "type": issue_type, "kind": kind(key), "text": labels.get(key, key),
        "expected": before[key], "found": after[key],
    } for key in sorted(before.keys() | after.keys()) if before[key] != after[key]]


def audit_sentences(block, target, pairs):
    anchors = {item["id"]: item for item in block["sentence_anchors"]}
    valid = []
    issues = []
    previous_source = -1
    target_cursor = 0
    for pair in pairs:
        anchor_id = pair["anchor_id"]
        quote, marker_issues = restore_markers(pair["target"], block["spans"])
        position = target.find(quote, target_cursor)
        anchor = anchors.get(anchor_id)
        if anchor is None or anchor["start"] <= previous_source or marker_issues or position < 0:
            issues.append({"type": "sentence_alignment", "text": anchor_id})
            continue
        previous_source = anchor["start"]
        target_cursor = position + len(quote)
        valid.append({"anchor_id": anchor_id, "target": quote, "start": position, "end": target_cursor})
        if fact_counts(extract_facts(anchor["source"])) != fact_counts(extract_facts(quote)):
            issues.append({"type": "sentence_literals", "text": anchor_id})
    covered = {pair["anchor_id"] for pair in pairs if pair["anchor_id"] in anchors}
    for anchor_id in anchors:
        if anchor_id not in covered:
            issues.append({"type": "sentence_pair_missing", "text": anchor_id})
    return valid, issues


def audit_block(block, draft):
    if block["state"] != "ready":
        return "source_issue", None, [], [], []
    if block["mode"] == "preserve":
        return "preserved", block["source"], [], [], []
    if draft is None:
        return "pending", None, [], [], []
    target, issues = restore_markers(draft["text"], block["spans"])
    # Count repeated observations and surface additions.
    before = fact_counts(block["facts"])
    after = fact_counts(extract_facts(target))
    labels = {
        (item["kind"], normalize_fact(item["kind"], item["text"])): item["text"]
        for item in block["facts"]
    }
    labels.update({key: key[1] for key in after if key not in labels})
    issues.extend(differences(before, after, labels, lambda key: key[0], "literal_mismatch"))
    manual = Counter(span["source"] for span in block["spans"] if span["kind"] == "manual_literal")
    if manual:
        present = Counter({literal: target.count(literal) for literal in manual})
        issues.extend(differences(manual, present, {}, lambda _: "manual_literal", "literal_mismatch"))
    locked = Counter(span["replacement"] for span in block["spans"] if span["kind"] == "term")
    if locked:
        seen = Counter(item["term"] for item in detect_terms(target, list(locked))
                       if item["text"] == item["term"])
        issues.extend(differences(locked, seen, {}, lambda _: "term", "terminology_mismatch"))
    if block["kind"] in TABLE_KINDS:
        expected_cells = block["source"].count("\t") + 1
        actual_cells = target.count("\t") + 1
        if expected_cells != actual_cells:
            issues.append({"type": "table_columns", "expected": expected_cells, "found": actual_cells})
        else:
            for index, (source_cell, target_cell) in enumerate(
                zip(block["source"].split("\t"), target.split("\t")), 1,
            ):
                if fact_counts(extract_facts(source_cell)) != fact_counts(extract_facts(target_cell)):
                    issues.append({"type": "table_cell_literals", "column": index})
    pairs, sentence_issues = audit_sentences(block, target, draft.get("sentence_pairs", []))
    issues.extend(sentence_issues)
    if not block.get("anchor_coverage_complete", True):
        issues.append({"type": "sentence_anchor_coverage"})
    notes = draft["uncertainties"]
    if issues or notes or not draft["checked"]:
        if not draft["checked"]:
            issues.append({"type": "meaning_not_reviewed"})
        return "needs_review", target, issues, notes, pairs
    return "reviewed", target, [], [], pairs


def audit(ledger, translations):
    blocks = []
    for block in ledger["blocks"]:
        draft = translations.get(block["id"])
        state, target, issues, notes, pairs = audit_block(block, draft)
        entry = {
            key: block[key] for key in (
                "id", "source_id", "locators", "kind", "source", "sentence_anchors",
            )
        }
        entry["anchor_coverage_complete"] = block.get("anchor_coverage_complete", True)
        locked_terms = sorted({span["term_source"] for span in block["spans"] if span["kind"] == "term"})
        blocks.append({
            **entry, "status": state, "source_status": block["state"], "translation": target,
            "locked_terms": locked_terms, "source_notes": block["notes"], "uncertainties": notes,
            "audit_issues": issues, "sentence_pairs": pairs,
            "decisions": draft.get("decisions", []) if draft else [],
        })
    counts = Counter(block["status"] for block in blocks)
    delivered = counts["reviewed"] + counts["preserved"] + counts["needs_review"]
    if counts["source_issue"] == len(blocks):
        status = "unable_to_determine"
    elif delivered != len(blocks) or counts["needs_review"]:
        status = "partial"
    else:
        status = "success"
    glossary = []
    for term in ledger["glossary"]:
        used_in = [block["id"] for block in blocks if term["source"] in block["locked_terms"]]
        glossary.append({**term, "used_in": used_in})
    return {
        "case_id": ledger["case_id"], "status": status, "scope": ledger["scope"],
        "target_language": ledger["target_language"], "scope_notes": ledger["scope_notes"],
        "counts": {"in_scope": len(blocks), **counts}, "ledger_digest": ledger["ledger_digest"],
        "glossary": glossary, "blocks": blocks,
    }


STATUS_LABELS = {
    "reviewed": "已翻译并复核", "preserved": "按要求保留原文", "needs_review": "译文待核",
    "source_issue": "原文待核", "pending": "尚未翻译",
}
ISSUE_LABELS = {
    "unknown_marker": "出现其他段落或未知的标记",
    "duplicated_marker": "同一标记被多次使用",
    "broken_marker": "标记损坏",
    "literal_mismatch": "受保护项数量不一致",
    "terminology_mismatch": "锁定译名出现次数不一致",
    "table_columns": "表格列数不一致",
    "table_cell_literals": "表格单元格的受保护项不一致",
    "sentence_alignment": "句子锚点或译文片段待核",
    "sentence_literals": "对照句内的受保护项不一致",
    "sentence_pair_missing": "有原文句子未提供对应译文证据",
    "sentence_anchor_coverage": "原文文本未被句子锚点完整覆盖",
    "meaning_not_reviewed": "语义关系尚未复核",
}


def render_markdown(report):
    lines = ["# 文献双语对照", "", f"- 案例　{report['case_id']}", f"- 范围　{report['scope']}",
             f"- 目标语言　{report['target_language']}",
             f"- 运行状态　{report['status']}", ""]
    for note in report["scope_notes"]:
        lines.append(f"- 范围说明　{note}")
    if report["glossary"]:
        lines.extend(("", "## 术语表", ""))
        for term in report["glossary"]:
            first = ", ".join(term["used_in"][:6])
            if len(term["used_in"]) > 6:
                first += f" 等 {len(term['used_in'])} 处"
            lines.append(f"- **{term['source']} → {term['target']}**　{term['basis']}"
                         + (f"（{first}）" if first else "（本范围未匹配）"))
    for block in report["blocks"]:
        lines.extend(("", f"## {block['id']} · {block['kind']}", "",
                      f"{block['source_id']} · {' / '.join(block['locators'])}  ",
                      STATUS_LABELS[block["status"]], "", "**原文**", ""))
        source = block["source"] or "〔无可转录原文〕"
        target = block["translation"] or "〔无译文〕"
        # Keep tabs confined to visual cell dividers. The editable JSON keeps exact cells.
        lines.extend(f"> {line.replace(chr(9), ' │ ')}  " for line in source.splitlines())
        lines.extend(("", "**译文**", "", target.replace("\t", " │ "), ""))
        for note in block["source_notes"] + block["uncertainties"]:
            lines.append(f"- 待核　{note}")
        for decision in block["decisions"]:
            lines.append(f"- 译法依据　{decision}")
        if block["sentence_pairs"]:
            references = "、".join(pair["anchor_id"] for pair in block["sentence_pairs"])
            lines.append(f"- 句级对照　{references}（详见 translation.json）")
        for issue in block["audit_issues"]:
            label = ISSUE_LABELS[issue["type"]]
            detail = issue.get("text", issue.get("marker", issue.get("column", "")))
            counts = f"（原文或约定 {issue['expected']}，译文 {issue['found']}）" if "expected" in issue else ""
            lines.append(f"- {label}　{detail}{counts}".rstrip())
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    prep = actions.add_parser("prepare", help="freeze a source inventory and generate protected spans")
    prep.add_argument("inventory")
    prep.add_argument("ledger")
    work = actions.add_parser("batch", help="show one batch with read-only neighboring context")
    work.add_argument("ledger")
    work.add_argument("--start", type=int, default=1)
    work.add_argument("--count", type=int, default=8)
    check = actions.add_parser("audit", help="restore, audit and assemble zero or more translation shards")
    check.add_argument("ledger")
    check.add_argument("output_dir")
    check.add_argument("shards", nargs="*")
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            ledger = prepare(read_json(args.inventory))
            write_json(args.ledger, ledger)
            print(f"{len(ledger['blocks'])} blocks, digest {ledger['ledger_digest']}")
        elif args.action == "batch":
            ledger = read_ledger(args.ledger)
            print(json.dumps(batch(ledger, args.start, args.count), ensure_ascii=False, indent=2))
        else:
            ledger = read_ledger(args.ledger)
            report = audit(ledger, read_shards(ledger, args.shards))
            out = Path(args.output_dir)
            write_json(out / "translation.json", report)
            write_text(out / "bilingual.md", render_markdown(report))
            print(json.dumps({"status": report["status"], "counts": report["counts"]}, ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"translate.py: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
