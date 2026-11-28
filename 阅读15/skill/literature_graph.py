#!/usr/bin/env python3
"""Build and query a paper graph from independently checked JSON anchors."""

import argparse
from collections import Counter, defaultdict, deque
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata


VERSION = "1.0"
ID_KEYS = ("paragraph_id", "paragraphId", "para_id", "p_id", "id", "@id", "jats_id")
TEXT_KEYS = ("text", "plain_text", "paragraph_text", "raw_text", "content", "body")
DIRECT = {"reported_result", "reported_method"}
ASSERTIONS = DIRECT | {"author_interpretation", "hypothesis", "cited_background", "uncertain"}


class Invalid(ValueError):
    pass


def required(value, label):
    if not isinstance(value, str) or not value.strip():
        raise Invalid(f"missing or invalid {label}")
    return value.strip()


def identifier(value, label):
    name = required(value, label)
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+", name):
        raise Invalid(f"invalid characters in {label}")
    return name


def entries(obj, key):
    values = obj.get(key, [])
    if not isinstance(values, list):
        raise Invalid(f"{key} must be an array")
    return values


def object_value(value):
    if not isinstance(value, dict):
        raise Invalid("expected an object")
    return value


def unique_object(items):
    obj = {}
    for key, value in items:
        if key in obj:
            raise Invalid(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def read_json(path):
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object), raw


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def stable_id(prefix, value):
    return prefix + digest(json_text(value).encode("utf-8"))[:20]


def compact(text):
    return " ".join(text.split())


def canon(text):
    return compact(unicodedata.normalize("NFC", text)).casefold()


def phrase_present(label, quote):
    label, quote = canon(label), canon(quote)
    # Do not turn P1 into a hit for P10. CJK text does not require word spacing.
    first = r"(?<![\w-])" if label[0].isascii() and label[0].isalnum() else ""
    last = r"(?![\w-])" if label[-1].isascii() and label[-1].isalnum() else ""
    return re.search(first + re.escape(label) + last, quote) is not None


def doi_key(value):
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", canon(value))


def pointer_parts(pointer):
    if not isinstance(pointer, str) or (pointer and not pointer.startswith("/")):
        raise Invalid("invalid JSON Pointer")
    parts = []
    for part in pointer.split("/")[1:]:
        if re.search(r"~(?![01])", part):
            raise Invalid("invalid JSON Pointer escape")
        parts.append(part.replace("~1", "/").replace("~0", "~"))
    return parts


def at_pointer(value, pointer):
    for part in pointer_parts(pointer):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", part) and int(part) < len(value):
            value = value[int(part)]
        else:
            raise Invalid(f"JSON Pointer not found: {pointer}")
    return value


def paragraph_fields(obj, pointer, id_key=None, text_key=None):
    if id_key == "@key":
        parts = pointer_parts(pointer)
        paragraph_id = parts[-1] if parts else None
        id_field = "@key"
    else:
        id_field = next((key for key in ((id_key,) if id_key else ID_KEYS)
                         if isinstance(obj, dict) and isinstance(obj.get(key), (str, int))), None)
        paragraph_id = obj[id_field] if id_field else None
    if text_key == "@value":
        return paragraph_id, id_field, text_key, obj if isinstance(obj, str) else None
    text_field = next((key for key in ((text_key,) if text_key else TEXT_KEYS)
                       if isinstance(obj, dict) and isinstance(obj.get(key), str)), None)
    return paragraph_id, id_field, text_field, obj[text_field] if text_field else None


def walk_json(root):
    stack = [("", root)]
    while stack:
        pointer, value = stack.pop()
        yield pointer, value
        children = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
        for key, child in reversed(list(children)):
            escaped = str(key).replace("~", "~0").replace("/", "~1")
            stack.append((pointer + "/" + escaped, child))


def scan_file(path, limit):
    data, raw = read_json(path)
    paragraphs = []
    metadata = []
    for pointer, value in walk_json(data):
        if isinstance(value, str) and pointer.lower().endswith(("/doi", "/title", "/source_id", "/license")):
            metadata.append({"pointer": pointer, "value": value})
        if not isinstance(value, dict):
            continue
        paragraph_id, id_field, text_field, content = paragraph_fields(value, pointer)
        if paragraph_id is not None and content and content.strip():
            paragraphs.append({"pointer": pointer, "paragraph_id": str(paragraph_id),
                               "id_key": id_field, "text_key": text_field, "text": content[:limit],
                               "text_length": len(content), "truncated": len(content) > limit})
    counts = Counter(item["paragraph_id"] for item in paragraphs)
    return {"file": str(path), "sha256": digest(raw), "metadata": metadata, "paragraphs": paragraphs,
            "duplicate_paragraph_ids": sorted(key for key, count in counts.items() if count > 1)}


def load_sources(items, directory, review):
    sources, files, hashes, dois = {}, set(), set(), set()
    for source in items:
        try:
            source = object_value(source)
            source_id = identifier(source.get("source_id"), "source_id")
            path = (directory / required(source.get("file"), "source file")).resolve(strict=True)
            if source_id in sources or path in files:
                raise Invalid("source_id and source file must have a one-to-one mapping")
            data, raw = read_json(path)
            file_hash = digest(raw)
            if file_hash in hashes:
                raise Invalid("identical input file already registered as a paper")
            source_record = {"source_id": source_id, "file": source["file"], "file_sha256": file_hash,
                             "identity": {}}
            for field, anchor in object_value(source.get("identity", {})).items():
                if field not in {"doi", "title", "license", "authors", "source_id"}:
                    raise Invalid(f"unsupported identity field: {field}")
                anchor = object_value(anchor)
                if not isinstance(anchor.get("pointer"), str):
                    raise Invalid(f"missing identity pointer: {field}")
                meta_path = (directory / anchor["file"]).resolve(strict=True) if "file" in anchor else path
                meta_data, meta_raw = read_json(meta_path) if meta_path != path else (data, raw)
                actual = at_pointer(meta_data, anchor["pointer"])
                if not actual or actual != anchor.get("value"):
                    raise Invalid(f"source identity value did not match: {field}")
                if field == "source_id" and actual != source_id:
                    raise Invalid("source_id differs from identity field")
                source_record["identity"][field] = {"value": actual, "pointer": anchor["pointer"],
                                                       "file": anchor.get("file", source["file"]),
                                                       "file_sha256": digest(meta_raw)}
            if "doi" in source_record["identity"]:
                doi = doi_key(required(source_record["identity"]["doi"]["value"], "DOI"))
                if doi in dois:
                    raise Invalid("same DOI already registered as a paper")
                # A corroborating DOI in the actual paper must agree with the cited identity.
                if isinstance(data, dict) and isinstance(data.get("doi"), str) and doi_key(data["doi"]) != doi:
                    raise Invalid("paper DOI conflicts with the identity anchor")
            else:
                direct_doi = data.get("doi") if isinstance(data, dict) else None
                doi = doi_key(direct_doi) if isinstance(direct_doi, str) and direct_doi.strip() else None
                if doi in dois:
                    raise Invalid("same DOI already registered as a paper")
            sources[source_id] = (source_record, data)
            files.add(path)
            hashes.add(file_hash)
            if doi:
                dois.add(doi)
        except (OSError, TypeError, ValueError) as error:
            review.append({"kind": "source_rejected", "source_id": source.get("source_id") if isinstance(source, dict) else None,
                           "reason": str(error)})
    return sources


def checked_anchor(anchor, sources):
    anchor = object_value(anchor)
    source_id = identifier(anchor.get("source_id"), "evidence source_id")
    if source_id not in sources:
        raise Invalid(f"unknown or rejected evidence source_id: {source_id}")
    source, data = sources[source_id]
    pointer = anchor.get("pointer")
    obj = at_pointer(data, pointer)
    explicit_id, explicit_text = anchor.get("id_key"), anchor.get("text_key")
    if explicit_id is not None and not isinstance(explicit_id, str):
        raise Invalid("id_key must be a string")
    if explicit_text is not None and not isinstance(explicit_text, str):
        raise Invalid("text_key must be a string")
    para_id, id_field, text_field, content = paragraph_fields(obj, pointer, explicit_id, explicit_text)
    claimed = required(anchor.get("paragraph_id"), "paragraph_id")
    if para_id is None or isinstance(para_id, bool) or str(para_id) != claimed:
        raise Invalid(f"paragraph_id does not match the JSON Pointer: {claimed}")
    if not content or not content.strip():
        raise Invalid("paragraph text missing at the declared pointer")
    quote = required(anchor.get("quote"), "quote")
    words = list(re.finditer(r"\S+", content))
    normalized = " ".join(word.group() for word in words)
    normalized_quote = compact(quote)
    offsets = []
    # Keep raw offsets even when the extract spans line breaks or double spaces.
    current = 0
    for word in words:
        offsets.extend(range(word.start(), word.end()))
        current = word.end()
        offsets.append(current)
    matches = list(re.finditer(re.escape(normalized_quote), normalized))
    if "occurrence" in anchor:
        occurrence = anchor["occurrence"]
        if type(occurrence) is not int or not 1 <= occurrence <= len(matches):
            raise Invalid("explicit occurrence must be a valid 1-based quote match")
    else:
        if len(matches) != 1:
            raise Invalid(f"quote must match uniquely inside paragraph (found {len(matches)})")
        occurrence = 1
    match = matches[occurrence - 1]
    start, end = offsets[match.start()], offsets[match.end() - 1] + 1
    return {"source_id": source_id, "file": source["file"], "paragraph_id": claimed, "pointer": pointer,
            "id_key": id_field, "text_key": text_field, "quote": content[start:end],
            "start": start, "end": end, "occurrence": occurrence,
            "paragraph_sha256": digest(content.encode("utf-8")), "file_sha256": source["file_sha256"],
            "location_type": "source_json_paragraph"}


def check_mentions(items, sources, review):
    mentions = {}
    duplicate_counts = Counter(item.get("id") for item in items
                               if isinstance(item, dict) and isinstance(item.get("id"), str))
    for item in items:
        try:
            item = object_value(item)
            mention_id = identifier(item.get("id"), "mention id")
            if duplicate_counts[mention_id] > 1:
                raise Invalid("duplicate mention id")
            label = required(item.get("label"), "label")
            scope = item.get("scope")
            if scope not in ("concept", "source"):
                raise Invalid("scope must be concept or source")
            anchor = checked_anchor(item.get("evidence"), sources)
            if not phrase_present(label, anchor["quote"]):
                raise Invalid("mention label does not appear in its quoted evidence")
            mentions[mention_id] = {"mention_id": mention_id, "label": label,
                                    "type": required(item.get("type"), "type"), "scope": scope,
                                    "evidence": anchor}
        except (TypeError, ValueError) as error:
            review.append({"kind": "mention_rejected", "id": item.get("id") if isinstance(item, dict) else None,
                           "reason": str(error)})
    return mentions


def alias_evidence(left, right, anchors):
    for long_form, short_form in ((left, right), (right, left)):
        for anchor in anchors:
            text = unicodedata.normalize("NFC", anchor["quote"]).replace("（", "(").replace("）", ")")
            pattern = (re.escape(canon(long_form)) +
                       r"\s*(?:\(\s*|,?\s+(?:also known as|abbreviated as|hereafter referred to as)\s+|简称|又称)" +
                       re.escape(canon(short_form)))
            match = re.search(pattern, canon(text))
            if match and phrase_present(long_form, text) and phrase_present(short_form, text):
                expression = match.group()
                remaining = canon(text)[match.end():]
                if "(" in expression and not remaining.lstrip().startswith(")"):
                    continue
                if remaining and remaining[0].isascii() and remaining[0].isalnum():
                    continue
                return True
    return False


def resolve_entities(mentions, items, sources, review):
    groups = {key: {key} for key in mentions}
    membership = {key: key for key in mentions}
    proposed, blocked, considered = [], set(), set()
    for item in items:
        try:
            item = object_value(item)
            left, right = sorted([identifier(item.get(name), name) for name in ("left", "right")])
            if left == right or left not in mentions or right not in mentions:
                raise Invalid("alignment must name two accepted mentions")
            pair = (left, right)
            decision = item.get("decision")
            if decision not in ("same", "different", "uncertain"):
                raise Invalid("alignment decision must be same, different or uncertain")
            if decision != "same":
                blocked.add(pair)
            rationale = required(item.get("rationale"), "alignment rationale")
            basis = required(item.get("basis"), "alignment basis")
            anchors = [checked_anchor(anchor, sources) for anchor in entries(item, "evidence")]
            first, second = mentions[left], mentions[right]
            record = {"kind": "alignment", "pair": list(pair), "decision": decision, "basis": basis,
                      "rationale": rationale, "evidence": [first["evidence"], second["evidence"]] + anchors}
            considered.add(pair)
            if decision == "same":
                proposed.append((left, right, anchors, record))
            else:
                review.append(record)
        except (TypeError, ValueError) as error:
            review.append({"kind": "alignment_rejected", "proposal": item, "reason": str(error)})
    for left, right, anchors, record in sorted(proposed, key=lambda entry: (entry[0], entry[1], json_text(entry[3]))):
        first, second = mentions[left], mentions[right]
        first_root, second_root = membership[left], membership[right]
        cross_source = first["evidence"]["source_id"] != second["evidence"]["source_id"]
        union_blocked = any(tuple(sorted((one, two))) in blocked for one in groups[first_root] for two in groups[second_root])
        reason = None
        if first["type"] != second["type"] or first["scope"] != second["scope"]:
            reason = "type or scope differs"
        elif cross_source and first["scope"] != "concept":
            reason = "source-scoped objects cannot be merged across papers"
        elif union_blocked:
            reason = "would override a different or uncertain alignment"
        elif record["basis"] == "identical_concept":
            if first["scope"] != "concept" or canon(first["label"]) != canon(second["label"]):
                reason = "identical_concept requires identical normalized labels and concept scope"
        elif record["basis"] == "explicit_alias":
            if not alias_evidence(first["label"], second["label"], anchors):
                reason = "alias construction was not located in the additional evidence"
        elif record["basis"] == "same_source_repetition":
            if cross_source or canon(first["label"]) != canon(second["label"]):
                reason = "same-source repetition requires a shared source and identical normalized labels"
        else:
            reason = "unsupported basis for merging"
        record["merge_status"] = "blocked" if reason else "merged"
        if reason:
            record["reason"] = reason
        elif first_root != second_root:
            keep, remove = sorted((first_root, second_root))
            for mention_id in groups.pop(remove):
                membership[mention_id] = keep
                groups[keep].add(mention_id)
        review.append(record)

    by_surface = defaultdict(list)
    for key, mention in sorted(mentions.items()):
        by_surface[canon(mention["label"])].append(key)
    for keys in by_surface.values():
        for index, left in enumerate(keys):
            for right in keys[index + 1:]:
                if membership[left] != membership[right] and (left, right) not in considered:
                    review.append({"kind": "unresolved_same_label", "pair": [left, right],
                                   "evidence": [mentions[left]["evidence"], mentions[right]["evidence"]],
                                   "reason": "shared surface form only"})
    nodes, lookup = {}, {}
    for members in groups.values():
        members = sorted(members)
        records = [mentions[key] for key in members]
        labels = sorted({record["label"] for record in records}, key=lambda label: (-len(label), canon(label), label))
        node_id = stable_id("n-", members)
        nodes[node_id] = {"id": node_id, "label": labels[0], "aliases": labels[1:], "type": records[0]["type"],
                          "scope": records[0]["scope"], "mentions": records,
                          "source_ids": sorted({record["evidence"]["source_id"] for record in records})}
        lookup.update({member: node_id for member in members})
    return nodes, lookup


def safe_child(directory, value, label):
    value = required(value, label)
    candidate = Path(value)
    if candidate.is_absolute():
        raise Invalid(f"{label} must be relative to the corpus directory")
    root = directory.resolve(strict=True)
    path = (root / candidate).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise Invalid(f"{label} must resolve to a regular file inside the corpus directory")
    return path


def build_relations(items, mentions, sources, node_lookup, nodes, review):
    edges = {}
    duplicate_ids = Counter(item.get("id") for item in items if isinstance(item, dict) and isinstance(item.get("id"), str))
    for item in items:
        try:
            item = object_value(item)
            edge_id = identifier(item.get("id"), "relation id")
            if duplicate_ids[edge_id] > 1 or edge_id in edges:
                raise Invalid("duplicate relation id")
            subject_id = identifier(item.get("subject"), "subject mention id")
            object_id = identifier(item.get("object"), "object mention id")
            if subject_id not in mentions or object_id not in mentions:
                raise Invalid("relation endpoints must be accepted mentions")
            subject, obj = mentions[subject_id], mentions[object_id]
            if subject_id == object_id or subject["evidence"]["source_id"] != obj["evidence"]["source_id"]:
                raise Invalid("a relation must connect two distinct mentions from one source")
            source_id = identifier(item.get("source_id"), "relation source_id")
            if source_id not in sources or source_id != subject["evidence"]["source_id"]:
                raise Invalid("relation source_id must match both endpoints")
            predicate = required(item.get("predicate"), "predicate")
            assertion_type = item.get("assertion_type")
            if assertion_type not in ASSERTIONS:
                raise Invalid("assertion_type must distinguish reported facts from interpretation or uncertainty")
            polarity = item.get("polarity", "positive")
            if polarity not in ("positive", "negative", "uncertain"):
                raise Invalid("polarity must be positive, negative or uncertain")
            anchors = [checked_anchor(anchor, sources) for anchor in entries(item, "evidence")]
            if not anchors:
                raise Invalid("a relation needs at least one source anchor")
            if any(anchor["source_id"] != source_id for anchor in anchors):
                raise Invalid("relation evidence must come from the same paper as both endpoints")
            if not any(phrase_present(subject["label"], anchor["quote"]) and
                       phrase_present(obj["label"], anchor["quote"]) for anchor in anchors):
                raise Invalid("one relation excerpt must contain both endpoint labels")
            edge = {
                "id": stable_id("e-", [edge_id, subject_id, predicate, object_id, source_id]),
                "relation_id": edge_id,
                "subject": node_lookup[subject_id],
                "predicate": predicate,
                "object": node_lookup[object_id],
                "source_id": source_id,
                "assertion_type": assertion_type,
                "polarity": polarity,
                "condition": item.get("condition"),
                "evidence": anchors,
            }
            if edge["condition"] is not None:
                edge["condition"] = required(edge["condition"], "condition")
            edges[edge_id] = edge
        except (TypeError, ValueError) as error:
            review.append({"kind": "relation_rejected",
                           "id": item.get("id") if isinstance(item, dict) else None,
                           "reason": str(error)})
    return edges


def matches_label(node, value):
    if value is None:
        return True
    wanted = canon(required(value, "query label"))
    return wanted in {canon(node["label"])} | {canon(alias) for alias in node["aliases"]}


def execute_queries(items, nodes, edges, review):
    results, seen = [], set()
    for item in items:
        try:
            item = object_value(item)
            query_id = identifier(item.get("id"), "query id")
            if query_id in seen:
                raise Invalid("duplicate query id")
            seen.add(query_id)
            question = required(item.get("question"), "query question")
            where = object_value(item.get("where", {}))
            allowed = {"subject", "predicate", "object", "source_id", "assertion_type", "polarity"}
            if set(where) - allowed:
                raise Invalid("unsupported query filter")
            source_filter = where.get("source_id")
            if source_filter is not None:
                source_filter = identifier(source_filter, "query source_id")
            predicate_filter = canon(required(where["predicate"], "query predicate")) if "predicate" in where else None
            selected = []
            for edge in edges.values():
                subject, obj = nodes[edge["subject"]], nodes[edge["object"]]
                if not matches_label(subject, where.get("subject")):
                    continue
                if not matches_label(obj, where.get("object")):
                    continue
                if predicate_filter is not None and canon(edge["predicate"]) != predicate_filter:
                    continue
                if source_filter is not None and edge["source_id"] != source_filter:
                    continue
                if "assertion_type" in where and edge["assertion_type"] != where["assertion_type"]:
                    continue
                if "polarity" in where and edge["polarity"] != where["polarity"]:
                    continue
                selected.append({
                    "edge": edge,
                    "subject_node": subject,
                    "object_node": obj,
                })
            results.append({
                "id": query_id,
                "question": question,
                "where": where,
                "status": "matched" if selected else "no_matching_extracted_edge",
                "match_count": len(selected),
                "matches": sorted(selected, key=lambda value: value["edge"]["id"]),
                "interpretation_limit": (
                    None if selected else
                    "No extracted edge matched these filters; this is not evidence that the relation is absent from the papers."
                ),
            })
        except (TypeError, ValueError) as error:
            review.append({"kind": "query_rejected",
                           "id": item.get("id") if isinstance(item, dict) else None,
                           "reason": str(error)})
    if len(results) < 3:
        review.append({"kind": "query_coverage",
                       "reason": "At least three executable, case-relevant queries are required.",
                       "executed": len(results)})
    return results


def write_json(path, value):
    path.write_text(json_text(value), encoding="utf-8")


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def build_graph(payload, corpus_directory, output_directory):
    if not isinstance(payload, dict):
        raise Invalid("input root must be a JSON object")
    corpus = Path(corpus_directory).resolve(strict=True)
    output = Path(output_directory).resolve()
    if output == corpus or output.is_relative_to(corpus):
        raise Invalid("output directory must be outside the source corpus")
    output.mkdir(parents=True, exist_ok=True)
    review = []
    safe_sources = []
    for item in entries(payload, "sources"):
        try:
            record = dict(object_value(item))
            path = safe_child(corpus, record.get("file"), "source file")
            record["file"] = str(path.relative_to(corpus))
            for identity in object_value(record.get("identity", {})).values():
                if isinstance(identity, dict) and identity.get("file") is not None:
                    identity["file"] = str(safe_child(corpus, identity["file"], "identity file").relative_to(corpus))
            safe_sources.append(record)
        except (OSError, TypeError, ValueError) as error:
            review.append({"kind": "source_rejected",
                           "source_id": item.get("source_id") if isinstance(item, dict) else None,
                           "reason": str(error)})
    sources = load_sources(safe_sources, corpus, review)
    for source_id, (source_record, data) in sources.items():
        scanned = scan_file(corpus / source_record["file"], 250000)
        if scanned["duplicate_paragraph_ids"]:
            review.append({"kind": "duplicate_paragraph_ids", "source_id": source_id,
                           "paragraph_ids": scanned["duplicate_paragraph_ids"]})
        if not scanned["paragraphs"]:
            review.append({"kind": "no_indexed_paragraphs", "source_id": source_id})
    mentions = check_mentions(entries(payload, "mentions"), sources, review)
    nodes, node_lookup = resolve_entities(mentions, entries(payload, "alignments"), sources, review)
    edges = build_relations(entries(payload, "relations"), mentions, sources, node_lookup, nodes, review)
    queries = execute_queries(entries(payload, "queries"), nodes, edges, review)
    graph = {
        "schema_version": VERSION,
        "sources": [sources[key][0] for key in sorted(sources)],
        "nodes": [nodes[key] for key in sorted(nodes)],
        "edges": [edges[key] for key in sorted(edges)],
        "statistics": {"sources": len(sources), "mentions_accepted": len(mentions),
                       "nodes": len(nodes), "edges": len(edges), "review_items": len(review)},
    }
    write_json(output / "knowledge_graph.json", graph)
    write_json(output / "queries.json", {"schema_version": VERSION, "queries": queries})
    write_json(output / "review.json", {"schema_version": VERSION, "items": review})
    write_csv(output / "nodes.csv", [
        {"id": node["id"], "label": node["label"], "aliases": "; ".join(node["aliases"]),
         "type": node["type"], "scope": node["scope"], "source_ids": "; ".join(node["source_ids"])}
        for node in graph["nodes"]
    ], ["id", "label", "aliases", "type", "scope", "source_ids"])
    write_csv(output / "edges.csv", [
        {"id": edge["id"], "subject": nodes[edge["subject"]]["label"], "predicate": edge["predicate"],
         "object": nodes[edge["object"]]["label"], "source_id": edge["source_id"],
         "assertion_type": edge["assertion_type"], "polarity": edge["polarity"],
         "evidence_quotes": " | ".join(anchor["quote"] for anchor in edge["evidence"])}
        for edge in graph["edges"]
    ], ["id", "subject", "predicate", "object", "source_id", "assertion_type", "polarity", "evidence_quotes"])
    return graph, queries, review


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="UTF-8 JSON with sources, mentions, alignments, relations and queries")
    parser.add_argument("--corpus", required=True, help="Directory containing the source JSON files")
    parser.add_argument("--out", required=True, help="Output directory outside the source corpus")
    args = parser.parse_args(argv)
    try:
        payload, _ = read_json(Path(args.input))
        graph, queries, review = build_graph(payload, args.corpus, args.out)
        print(json.dumps({"status": "built_with_reviews" if review else "built",
                          "counts": graph["statistics"], "queries_executed": len(queries),
                          "output_files": ["knowledge_graph.json", "queries.json", "review.json",
                                           "nodes.csv", "edges.csv"]},
                         ensure_ascii=False, sort_keys=True))
        return 0
    except (OSError, TypeError, ValueError) as error:
        print(json.dumps({"status": "failed", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
