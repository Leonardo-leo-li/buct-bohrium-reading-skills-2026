"""Validate an evidence ledger and export versioned JSON and Nanopublication TriG."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
import unicodedata
import uuid


VERSION = "1.0"
NAMESPACE = uuid.UUID("866f233d-d75c-43fa-8c27-ea22236ec5a8")
RELATIONS = set(
    "has_property measured_as estimated_as observed_in greater_than less_than "
    "equivalent_to associated_with increases decreases causes inhibits predicts "
    "hypothesized_to did_not_detect uses_method reports_limitation other".split()
)
REPRESENTATIONS = {"text_layer", "ocr_transcription", "visual_transcription", "structured_text"}
LOCATION_KEYS = set(
    "pdf_page printed_page page section paragraph figure panel table row column "
    "equation line record_id field timestamp region sheet cell appendix footnote".split()
)
RAW_TEXT_SUFFIXES = {".txt", ".md", ".csv", ".tsv", ".jsonl"}
REQUIRED_ROLES = {
    "supported": {"direct"},
    "inferred": {"premise"},
    "conflicting": {"direct", "opposing"},
    "contradicted": {"opposing"},
    "not_reported": set(),
    "insufficient": set(),
    "unavailable": set(),
}
ALLOWED_ROLES = {
    **{status: required | {"context"} for status, required in REQUIRED_ROLES.items()},
    "insufficient": {"context", "premise"},
    "unavailable": set(),
}
CONFIDENCE = {
    "supported": {"high", "moderate", "low"},
    "inferred": {"moderate", "low"},
    "conflicting": {"low", "not_assessable"},
    "contradicted": {"high", "moderate", "low"},
    "not_reported": {"not_assessable"},
    "insufficient": {"not_assessable"},
    "unavailable": {"not_assessable"},
}
EXPORT_STATUSES = {"supported", "inferred"}


class LedgerError(ValueError):
    """An invalid ledger with its JSON path."""


def require(condition, location, message):
    if not condition:
        raise LedgerError(f"{location}: {message}")


def mapping(value, location):
    require(isinstance(value, dict), location, "expected object")
    return value


def array(value, location):
    require(isinstance(value, list), location, "expected array")
    return value


def string(value, location):
    require(isinstance(value, str) and value.strip(), location, "expected nonempty string")
    return value.strip()


def optional_string(record, field, location):
    require(field in record, location, f"supply {field}; use null when unknown")
    value = record[field]
    return string(value, f"{location}.{field}") if value is not None else None


def choice(value, options, location):
    value = string(value, location)
    require(value in options, location, f"expected one of {', '.join(sorted(options))}")
    return value


def scalar_fields(value, location):
    fields = mapping(value, location)
    parsed = {}
    for key, item in fields.items():
        field = string(key, location)
        require(field == key, location, "field names must have no surrounding whitespace")
        require(
            type(item) in (str, int, float, bool), f"{location}.{key}", "expected a scalar value"
        )
        parsed[key] = string(item, f"{location}.{key}") if isinstance(item, str) else item
    return parsed


def canonical(record):
    return json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def identifier(kind, record):
    return uuid.uuid5(NAMESPACE, canonical([VERSION, kind, record])).urn


def normalized(item):
    if isinstance(item, str):
        return " ".join(unicodedata.normalize("NFC", item).split())
    if isinstance(item, dict):
        return {key: normalized(value) for key, value in item.items()}
    return item


def safe_relative(path, location):
    raw = string(path, location)
    require(
        not any(char in raw for char in ("\\", ":", "\x00"))
        and all(part not in ("", ".", "..") for part in raw.split("/")),
        location,
        "expected a relative POSIX file path below the declared root",
    )
    return PurePosixPath(raw).as_posix()


def rooted_path(root, relative_path, location):
    candidate = root.joinpath(*PurePosixPath(relative_path).parts).resolve()
    require(candidate.is_relative_to(root), location, "resolved path lies outside its root")
    return candidate


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as reader:
        for chunk in iter(lambda: reader.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_records(records, source_root, files_used):
    sources = {}
    known_ids = set()
    for index, record in enumerate(records):
        location = f"sources[{index}]"
        record = mapping(record, location)
        key = string(record.get("key"), f"{location}.key")
        require(key not in sources, location, f"duplicate source key {key}")
        source = {"key": key, "artifact": safe_relative(record.get("artifact"), location)}
        for field in ("title", "version", "identifier"):
            source[field] = optional_string(record, field, location)
        year = record.get("year")
        require(
            "year" in record and (year is None or type(year) is int and 1 <= year <= 9999),
            f"{location}.year",
            "expected publication year in 1–9999 or null",
        )
        source["year"] = year
        source["authors"] = [
            string(author, f"{location}.authors[{position}]")
            for position, author in enumerate(array(record.get("authors"), f"{location}.authors"))
        ]
        source["availability"] = choice(
            record.get("availability"), {"available", "partial", "unavailable"}, f"{location}.availability"
        )
        source["access_note"] = optional_string(record, "access_note", location)
        require(
            source["availability"] == "available" or source["access_note"],
            location,
            "partially available and unavailable sources need an access note",
        )
        declared = record.get("sha256")
        if declared is not None:
            declared = string(declared, f"{location}.sha256").lower()
            require(bool(re.fullmatch(r"[a-f0-9]{64}", declared)), location, "invalid SHA-256 digest")
        source["sha256"] = declared
        identity_fields = ("artifact", "title", "version", "identifier", "year", "authors", "sha256")
        source["id"] = identifier("source", {field: source[field] for field in identity_fields})
        require(source["id"] not in known_ids, location, "duplicate source identity; reuse its key")
        known_ids.add(source["id"])
        source["byte_check"] = {"state": "unchecked", "observed_sha256": None}
        if source_root is not None:
            original = rooted_path(source_root, source["artifact"], location)
            files_used.add(original)
            if original.is_file():
                digest = file_digest(original)
                require(not declared or declared == digest, location, "original source digest mismatch")
                source["byte_check"] = {
                    "state": "matched" if declared else "computed",
                    "observed_sha256": digest,
                }
            else:
                require(source["availability"] == "unavailable", location, "original source file missing")
                source["byte_check"]["state"] = "missing"
        sources[key] = source
    return sources


def excerpt_hits(snapshot, quote):
    pattern = r"\s+".join(re.escape(token) for token in quote.split())
    return list(re.finditer(rf"(?=({pattern}))", snapshot))


def excerpt_match(snapshot, quote, occurrence, location):
    hits = excerpt_hits(snapshot, quote)
    require(hits, location, "quote has no verbatim or whitespace-equivalent snapshot match")
    if occurrence is None:
        require(len(hits) == 1, location, f"quote occurs {len(hits)} times; disambiguate the anchor")
        occurrence = 1
    require(type(occurrence) is int and 1 <= occurrence <= len(hits), location, "invalid one-based occurrence")
    match = hits[occurrence - 1]
    start, end = match.span(1)
    return {
        "occurrence": occurrence,
        "occurrences": len(hits),
        "start": start,
        "end_exclusive": end,
        "mode": "exact" if match.group(1) == quote else "whitespace_equivalent",
    }


def original_quote_check(anchor, source, source_root, originals, location):
    if source_root is None or anchor["representation"] != "structured_text":
        return {"state": "review_required"}
    original = rooted_path(source_root, source["artifact"], location)
    if original.suffix.lower() not in RAW_TEXT_SUFFIXES:
        return {"state": "review_required"}
    if original not in originals:
        try:
            originals[original] = original.read_bytes().decode("utf-8-sig")
        except UnicodeError:
            originals[original] = None
    raw = originals[original]
    if raw is None:
        return {"state": "review_required"}
    matches = excerpt_hits(raw, anchor["quote"])
    require(matches, location, "structured text quote is absent from the supplied original file")
    line = anchor["locator"].get("line")
    if line is not None:
        covered = [match for match in matches if raw.count("\n", 0, match.start()) + 1 == line]
        require(covered, location, f"quote does not start on original line {line}")
        return {"state": "matched_line", "matches_at_line": len(covered)}
    return {"state": "matched_text", "matches": len(matches)}


def evidence_records(records, sources, snapshot_root, source_root, files_used):
    evidence = {}
    known_ids = set()
    snapshots = {}
    originals = {}
    for index, record in enumerate(records):
        location = f"evidence[{index}]"
        record = mapping(record, location)
        key = string(record.get("key"), f"{location}.key")
        require(key not in evidence, location, f"duplicate evidence key {key}")
        source_key = string(record.get("source"), f"{location}.source")
        require(source_key in sources, location, f"unknown source key {source_key}")
        source = sources[source_key]
        require(source["availability"] != "unavailable", location, "source is unavailable")
        representation = choice(record.get("representation"), REPRESENTATIONS, location)
        locator = scalar_fields(record.get("locator"), f"{location}.locator")
        require(LOCATION_KEYS.intersection(locator), location, "provide a recognizable original-source locator")
        for page_field in ("pdf_page", "line"):
            if page_field in locator:
                page = locator[page_field]
                require(type(page) is int and page >= 1, location, f"{page_field} must be a one-based integer")
        relative_snapshot = safe_relative(record.get("snapshot"), f"{location}.snapshot")
        snapshot_path = rooted_path(snapshot_root, relative_snapshot, f"{location}.snapshot")
        require(snapshot_path.is_file(), location, "snapshot file missing")
        files_used.add(snapshot_path)
        if snapshot_path not in snapshots:
            raw = snapshot_path.read_bytes()
            try:
                snapshot = raw.decode("utf-8-sig")
            except UnicodeError as error:
                raise LedgerError(f"{location}.snapshot: expected UTF-8 text") from error
            snapshots[snapshot_path] = (snapshot, hashlib.sha256(raw).hexdigest())
        snapshot, digest = snapshots[snapshot_path]
        quote = string(record.get("quote"), f"{location}.quote")
        match = excerpt_match(snapshot, quote, record.get("occurrence"), f"{location}.quote")
        anchor = {
            "source_id": source["id"],
            "locator": locator,
            "representation": representation,
            "quote": quote,
            "occurrence": match["occurrence"],
        }
        anchor_id = identifier("evidence", normalized(anchor))
        require(anchor_id not in known_ids, location, "duplicate evidence anchor; reuse its key")
        known_ids.add(anchor_id)
        evidence[key] = {
            **anchor,
            "key": key,
            "id": anchor_id,
            "source": source_key,
            "snapshot": relative_snapshot,
            "snapshot_sha256": digest,
            "match": match,
            "original_quote_check": original_quote_check(anchor, source, source_root, originals, location),
        }
    return evidence


def claim_bindings(record, available, status, location):
    seen = set()
    results = []
    roles = set()
    for index, binding in enumerate(array(record.get("evidence"), f"{location}.evidence")):
        field = f"{location}.evidence[{index}]"
        binding = mapping(binding, field)
        key = string(binding.get("evidence"), f"{field}.evidence")
        require(key in available, field, f"unknown evidence key {key}")
        require(key not in seen, field, f"duplicate binding for {key}")
        seen.add(key)
        role = choice(binding.get("role"), ALLOWED_ROLES[status], f"{field}.role")
        roles.add(role)
        results.append({
            "evidence": key,
            "evidence_id": available[key]["id"],
            "role": role,
            "contribution": string(binding.get("contribution"), f"{field}.contribution"),
        })
    missing = REQUIRED_ROLES[status] - roles
    require(not missing, location, f"status {status} requires evidence roles {', '.join(sorted(missing))}")
    return results


def quantity_checks(record, claim_object, bindings, evidence, location):
    quantity = mapping(record.get("quantity_evidence"), f"{location}.quantity_evidence")
    roles = {binding["evidence"]: binding["role"] for binding in bindings}
    value_key = string(quantity.get("value"), f"{location}.quantity_evidence.value")
    require(roles.get(value_key) == "direct", location, "quantity value needs a direct evidence binding")
    value = normalized(claim_object["value"])
    quote = normalized(evidence[value_key]["quote"])
    number = rf"(?<![\w.+\-−])(?<!\d,){re.escape(value)}(?!\d|[.,]\d|[eE][+\-−]?\d)"
    require(re.search(number, quote), location, f"quantity value {value!r} is absent as a literal in {value_key}")
    unit = claim_object["unit"]
    unit_key = optional_string(quantity, "unit", f"{location}.quantity_evidence")
    if unit is None:
        require(unit_key is None, location, "dimensionless quantity must use null unit evidence")
    else:
        require(roles.get(unit_key) in {"direct", "context"}, location, "unit needs direct or context evidence")
        quote = normalized(evidence[unit_key]["quote"])
        unit_pattern = rf"(?<![^\W\d_]){re.escape(normalized(unit))}(?!\w)"
        require(re.search(unit_pattern, quote), location, f"quantity unit {unit!r} is absent in {unit_key}")
    return {"value": value_key, "unit": unit_key}


def reviewed_sources(value, sources, location):
    locations = array(value, location)
    require(locations, location, "record the examined source and scope for an absence claim")
    examined = []
    for index, entry in enumerate(locations):
        field = f"{location}[{index}]"
        entry = mapping(entry, field)
        source_key = string(entry.get("source"), f"{field}.source")
        require(source_key in sources, field, f"unknown source key {source_key}")
        source = sources[source_key]
        require(source["availability"] != "unavailable", field, "examined source must be readable")
        examined.append({
            "source": source_key,
            "source_id": source["id"],
            "scope": string(entry.get("scope"), f"{field}.scope"),
        })
    return examined


def assertion_records(records, evidence, sources):
    assertions = []
    known_keys = set()
    known_ids = set()
    for index, record in enumerate(records):
        location = f"assertions[{index}]"
        record = mapping(record, location)
        key = string(record.get("key"), f"{location}.key")
        require(key not in known_keys, location, f"duplicate assertion key {key}")
        known_keys.add(key)
        statement = string(record.get("statement"), f"{location}.statement")
        subject = string(record.get("subject"), f"{location}.subject")
        status = choice(record.get("status"), REQUIRED_ROLES, f"{location}.status")
        relation = choice(record.get("relation"), RELATIONS, f"{location}.relation")
        predicate_label = None
        if relation == "other":
            predicate_label = string(record.get("predicate_label"), f"{location}.predicate_label")
        claim_object = mapping(record.get("object"), f"{location}.object")
        claim_object = {
            "kind": choice(claim_object.get("kind"), {"text", "quantity"}, f"{location}.object.kind"),
            "value": string(claim_object.get("value"), f"{location}.object.value"),
            "unit": optional_string(claim_object, "unit", f"{location}.object"),
        }
        if claim_object["kind"] == "quantity":
            require(re.search(r"\d", claim_object["value"]), location, "quantity value needs a numeric literal")
        else:
            require(claim_object["unit"] is None, location, "text object must use null unit")
        qualifiers = scalar_fields(record.get("qualifiers"), f"{location}.qualifiers")
        atom = {
            "subject": subject,
            "relation": relation,
            "predicate_label": predicate_label,
            "object": claim_object,
            "qualifiers": qualifiers,
        }
        claim_id = identifier("assertion", normalized(atom))
        require(claim_id not in known_ids, location, "duplicate proposition; consolidate its evidence bindings")
        known_ids.add(claim_id)
        bindings = claim_bindings(record, evidence, status, location)
        confidence = mapping(record.get("confidence"), f"{location}.confidence")
        reviewed = {
            "statement": statement,
            "status": status,
            "assessment": string(record.get("assessment"), f"{location}.assessment"),
            "confidence": {
                "level": choice(confidence.get("level"), CONFIDENCE[status], f"{location}.confidence.level"),
                "basis": string(confidence.get("basis"), f"{location}.confidence.basis"),
            },
        }
        output = {**atom, **reviewed, "id": claim_id, "key": key, "evidence": bindings, "nanopublication_id": None}
        if claim_object["kind"] == "quantity" and status == "supported":
            output["quantity_evidence"] = quantity_checks(record, claim_object, bindings, evidence, location)
        if status == "not_reported":
            output["examined"] = reviewed_sources(record.get("examined"), sources, f"{location}.examined")
        if status in EXPORT_STATUSES:
            anchors = []
            for binding in bindings:
                anchor = evidence[binding["evidence"]]
                source = sources[anchor["source"]]
                anchors.append({
                    "evidence_id": anchor["id"],
                    "locator": anchor["locator"],
                    "quote": anchor["quote"],
                    "snapshot": anchor["snapshot"],
                    "role": binding["role"],
                    "contribution": binding["contribution"],
                    "snapshot_sha256": anchor["snapshot_sha256"],
                    "source_sha256": source["byte_check"]["observed_sha256"] or source["sha256"],
                    "source_availability": source["availability"],
                    "source_access_note": source["access_note"],
                })
            quantity_bindings = {
                field: evidence[evidence_key]["id"] if evidence_key else None
                for field, evidence_key in output.get("quantity_evidence", {}).items()
            }
            package = [atom, reviewed, quantity_bindings, sorted(anchors, key=lambda item: item["evidence_id"])]
            output["nanopublication_id"] = identifier("nanopublication", package)
        assertions.append(output)
    return assertions


def validate(ledger, snapshot_root, source_root, files_used):
    root = mapping(ledger, "root")
    case_id = string(root.get("case_id"), "case_id")
    require(case_id == root["case_id"], "case_id", "preserve the exact case identifier")
    sources = source_records(array(root.get("sources"), "sources"), source_root, files_used)
    evidence = evidence_records(array(root.get("evidence"), "evidence"), sources, snapshot_root, source_root, files_used)
    assertions = assertion_records(array(root.get("assertions"), "assertions"), evidence, sources)
    uncertainties = []
    for index, entry in enumerate(array(root.get("uncertainties"), "uncertainties")):
        location = f"uncertainties[{index}]"
        entry = mapping(entry, location)
        uncertainties.append({field: string(entry.get(field), f"{location}.{field}") for field in ("scope", "reason")})
    require(assertions or uncertainties, "root", "explain the outcome if there are no assertions")
    counts = Counter(claim["status"] for claim in assertions)
    exported = sum(counts[status] for status in EXPORT_STATUSES)
    if assertions and exported == len(assertions) and not uncertainties:
        ledger_status = "complete"
    elif exported or counts["conflicting"] or counts["contradicted"]:
        ledger_status = "partial"
    else:
        ledger_status = "undetermined"
    return {
        "schema_version": VERSION,
        "case_id": case_id,
        "ledger_status": ledger_status,
        "sources": list(sources.values()),
        "evidence": list(evidence.values()),
        "assertions": assertions,
        "uncertainties": uncertainties,
        "counts": dict(sorted(counts.items())),
        "exported_nanopublications": exported,
        "validation_scope": "Structural, lexical and literal checks completed. Claim assessments are reviewer judgments.",
    }


def rdf_literal(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def iri(value):
    return f"<{value}>"


def triples(subject, predicates):
    body = " ;\n    ".join(f"{predicate} {object_value}" for predicate, object_value in predicates)
    return f"  {subject} {body} ."


def rdf_fields(predicate, fields):
    return [
        (predicate, f"[ npv:key {rdf_literal(key)} ; npv:value {rdf_literal(value)} ]")
        for key, value in sorted(fields.items())
    ]


def rdf_assertion(claim):
    predicates = [
        ("a", "npv:Claim"),
        ("dct:description", rdf_literal(claim["statement"])),
        ("npv:subjectLabel", rdf_literal(claim["subject"])),
        ("npv:relation", f"npv:{claim['relation']}"),
        ("npv:objectKind", rdf_literal(claim["object"]["kind"])),
        ("npv:objectValue", rdf_literal(claim["object"]["value"])),
        ("npv:reviewStatus", f"npv:{claim['status']}"),
    ]
    if claim["object"]["unit"] is not None:
        predicates.append(("npv:unit", rdf_literal(claim["object"]["unit"])))
    if claim["predicate_label"] is not None:
        predicates.append(("npv:predicateLabel", rdf_literal(claim["predicate_label"])))
    predicates.extend(rdf_fields("npv:qualifier", claim["qualifiers"]))
    return triples(iri(claim["id"]), predicates)


def rdf_source(source):
    predicates = [
        ("a", "prov:Entity"),
        ("npv:artifactPath", rdf_literal(source["artifact"])),
        ("npv:sourceAvailability", rdf_literal(source["availability"])),
    ]
    for field, predicate in (("title", "dct:title"), ("version", "npv:sourceVersion"), ("identifier", "dct:identifier")):
        if source[field] is not None:
            predicates.append((predicate, rdf_literal(source[field])))
    if source["year"] is not None:
        predicates.append(("dct:date", f'"{source["year"]:04d}"^^xsd:gYear'))
    if source["access_note"] is not None:
        predicates.append(("npv:sourceAccessNote", rdf_literal(source["access_note"])))
    for author in source["authors"]:
        predicates.append(("dct:creator", f"[ a prov:Agent ; rdfs:label {rdf_literal(author)} ]"))
    sha256 = source["byte_check"]["observed_sha256"] or source["sha256"]
    if sha256 is not None:
        predicates.append(("npv:sourceSha256", rdf_literal(sha256)))
    return triples(iri(source["id"]), predicates)


def rdf_evidence(anchor):
    predicates = [
        ("a", "npv:EvidenceExcerpt"),
        ("prov:wasQuotedFrom", iri(anchor["source_id"])),
        ("npv:quote", rdf_literal(anchor["quote"])),
        ("npv:representation", rdf_literal(anchor["representation"])),
        ("npv:snapshotPath", rdf_literal(anchor["snapshot"])),
        ("npv:snapshotSha256", rdf_literal(anchor["snapshot_sha256"])),
        ("npv:startCharacter", rdf_literal(anchor["match"]["start"])),
        ("npv:endCharacterExclusive", rdf_literal(anchor["match"]["end_exclusive"])),
    ]
    predicates.extend(rdf_fields("npv:locator", anchor["locator"]))
    return triples(iri(anchor["id"]), predicates)


def rdf_graph(name, statements):
    return f"{name} {{\n" + "\n".join(statements) + "\n}\n"


def trig(audit):
    graphs = [
        "@prefix np: <http://www.nanopub.org/nschema#> .",
        f"@prefix npv: <urn:uuid:{NAMESPACE}#> .",
        "@prefix prov: <http://www.w3.org/ns/prov#> .",
        "@prefix dct: <http://purl.org/dc/terms/> .",
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n",
    ]
    evidence = {record["id"]: record for record in audit["evidence"]}
    evidence_ids_by_key = {record["key"]: record["id"] for record in audit["evidence"]}
    sources = {record["id"]: record for record in audit["sources"]}
    for claim in audit["assertions"]:
        publication_id = claim["nanopublication_id"]
        if publication_id is None:
            continue
        publication = iri(publication_id)
        assertion = iri(f"{publication_id}#assertion")
        provenance = iri(f"{publication_id}#provenance")
        info = iri(f"{publication_id}#pubinfo")
        head = triples(publication, [
            ("a", "np:Nanopublication"),
            ("np:hasAssertion", assertion),
            ("np:hasProvenance", provenance),
            ("np:hasPublicationInfo", info),
        ])
        graphs.append(rdf_graph(iri(f"{publication_id}#head"), [head]))
        graphs.append(rdf_graph(assertion, [rdf_assertion(claim)]))
        provenance_predicates = [
            ("npv:assessesClaim", iri(claim["id"])),
            ("npv:assessment", rdf_literal(claim["assessment"])),
        ]
        evidence_statements = []
        source_ids = set()
        for binding in sorted(claim["evidence"], key=lambda entry: entry["evidence_id"]):
            anchor = evidence[binding["evidence_id"]]
            node = iri(anchor["id"])
            role = f"npv:{binding['role']}"
            contribution = rdf_literal(binding["contribution"])
            if binding["role"] in {"direct", "premise"}:
                provenance_predicates.append(("prov:wasDerivedFrom", node))
            provenance_predicates.append(("npv:evidenceBinding", (
                f"[ npv:excerpt {node} ; npv:role {role} ; npv:contribution {contribution} ]"
            )))
            evidence_statements.append(rdf_evidence(anchor))
            source_ids.add(anchor["source_id"])
        source_statements = [rdf_source(sources[source_id]) for source_id in sorted(source_ids)]
        quantity_bindings = claim.get("quantity_evidence", {})
        for field, predicate in (("value", "npv:quantityValueEvidence"), ("unit", "npv:quantityUnitEvidence")):
            anchor_key = quantity_bindings.get(field)
            if anchor_key is not None:
                provenance_predicates.append((predicate, iri(evidence_ids_by_key[anchor_key])))
        graphs.append(rdf_graph(
            provenance,
            [triples(assertion, provenance_predicates)] + evidence_statements + source_statements,
        ))
        graphs.append(rdf_graph(info, [triples(publication, [
            ("npv:generatorVersion", rdf_literal(VERSION)),
            ("npv:confidenceLevel", f"npv:{claim['confidence']['level']}"),
            ("npv:confidenceBasis", rdf_literal(claim["confidence"]["basis"])),
        ])]))
    return "\n".join(graphs)


def unique_pairs(pairs):
    record = {}
    for key, value in pairs:
        require(key not in record, "JSON", f"duplicate object field {key}")
        record[key] = value
    return record


def invalid_json_constant(value):
    raise LedgerError(f"JSON: {value} is not a finite JSON number")


def write_exports(outputs):
    pending = []
    try:
        for path, content in outputs:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".nanopub-", delete=False) as writer:
                temporary = Path(writer.name)
                pending.append((temporary, path))
                writer.write(content)
        for temporary, path in pending:
            temporary.replace(path)
    finally:
        for temporary, _ in pending:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path, help="UTF-8 input ledger JSON")
    parser.add_argument("--snapshot-root", type=Path, help="default: input ledger directory")
    parser.add_argument("--source-root", type=Path, help="optional origin for source byte verification")
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--trig-out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        path = args.ledger.resolve()
        snapshot_root = (args.snapshot_root or path.parent).resolve()
        source_root = args.source_root.resolve() if args.source_root else None
        ledger = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_pairs,
                            parse_constant=invalid_json_constant)
        files_used = {path}
        audit = validate(ledger, snapshot_root, source_root, files_used)
        json_path, trig_path = args.json_out.resolve(), args.trig_out.resolve()
        require(json_path != trig_path, "outputs", "choose distinct JSON and TriG paths")
        require(not {json_path, trig_path} & files_used, "outputs", "keep all inputs and outputs separate")
        json_data = json.dumps(audit, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        write_exports([(json_path, json_data.encode("utf-8")), (trig_path, trig(audit).encode("utf-8"))])
    except (OSError, ValueError, RecursionError) as error:
        print(f"nanopub: {error}", file=sys.stderr)
        return 2
    print(f"{audit['case_id']}: {audit['ledger_status']}, {audit['exported_nanopublications']} nanopublication(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
