"""Conservative long-table audit. No inference, imputation or external calls."""
import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from decimal import Decimal, localcontext, Inexact, InvalidOperation
from pathlib import Path


def require(valid, error):
    if not valid:
        raise ValueError(error)


def pairs(items):
    require(len(items) == len(dict(items)), "repeated JSON key")
    return dict(items)


def decimal(s):
    require(isinstance(s, (str, int)) and not isinstance(s, bool), "use decimal strings")
    s = str(s)
    require(len(s) <= 80 and re.fullmatch(r"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[Ee][+-]?[0-9]+)?", s), "invalid_number")
    try:
        x = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError("extreme_number") from exc
    require(abs(x.adjusted()) <= 100 and abs(x.as_tuple().exponent) <= 180, "extreme_number")
    return x


def render(x):
    if x == 0:
        return "0"
    s = format(x, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def validate(p):
    necessary = {"keys", "metric", "unit", "value", "rules"}
    allowed = necessary | {"encoding", "delimiter", "strip", "fold", "aliases", "allow", "merge_equal"}
    require(necessary <= set(p) <= allowed, "missing or unrecognized profile fields")
    keys = p["keys"]
    require(isinstance(keys, list) and keys and len(keys) == len(set(keys)), "invalid keys")
    columns = keys + [p[k] for k in ("metric", "unit", "value")]
    require(len(columns) == len(set(columns)), "metric already participates in identity, use only other keys")
    require(isinstance(p.get("merge_equal", False), bool), "merge_equal must be boolean")
    for flag in ["strip", "fold"]:
        require(isinstance(p.get(flag, []), list), "normalization needs field names")
    require(set(p.get("fold", [])) <= set(keys), "case folding only valid for authorized keys")
    require(p["value"] not in p.get("aliases", {}), "do not replace source values")
    for vals in p.get("allow", {}).values():
        require(isinstance(vals, list) and all(isinstance(s, str) for s in vals), "invalid allow list")
    for mapping in p.get("aliases", {}).values():
        require(all(s.strip() for s in mapping), "empty alias source")
        require(all(isinstance(s, str) and s for s in mapping.values()), "invalid alias")
    require(isinstance(p["rules"], dict) and p["rules"], "empty metric rules")
    for metric, r in p["rules"].items():
        require(metric.strip() and {"target", "factors"} <= set(r) <=
                {"target", "factors", "missing", "invalid", "censored", "operators", "min", "max", "qc", "allow_unitless_missing", "allow_limit_separator_space"}, "check metric rule")
        require(isinstance(r.get("allow_unitless_missing", False), bool), "allow_unitless_missing must be boolean")
        require(isinstance(r.get("allow_limit_separator_space", False), bool), "allow_limit_separator_space must be boolean")
        require(r["target"].strip() and r["factors"], "empty conversion")
        for unit, scale in r["factors"].items():
            require(unit.strip() and decimal(scale) > 0, "invalid scale")
            require(unit != r["target"] or decimal(scale) == 1, "target factor must be one")
        qc = r.get("qc", {})
        require(isinstance(qc, dict), "qc must map fields to allowed codes")
        for col, allowed_codes in qc.items():
            require(col.strip() and col not in (p["value"],p["unit"],p["metric"])
                    and isinstance(allowed_codes,list) and allowed_codes
                    and all(isinstance(v,str) for v in allowed_codes)
                    and len(allowed_codes)==len(set(allowed_codes)), "bad qc codes: "+col)
        tokens = []
        for tag in ("missing", "invalid", "censored", "operators"):
            require(isinstance(r.get(tag, []), list) and all(isinstance(t, str) for t in r.get(tag, [])), "bad tokens")
            if tag != "operators":
                tokens.extend(r.get(tag, []))
        require(len(tokens) == len(set(tokens)), "ambiguous marker")
        require(set(r.get("operators", [])) <= {"<", ">", "<=", ">=", "≤", "≥"}, "unsupported comparator")
        for bound in ("min", "max"):
            if bound in r:
                decimal(r[bound])
        if "min" in r and "max" in r:
            require(decimal(r["min"]) <= decimal(r["max"]), "inverted interval")


def evaluate(raw, p, line, end):
    row = {}
    actions = {}
    for col, text in raw.items():
        value = text.strip() if col in p.get("strip", []) else text
        ops = ["strip"] if value != text else []
        if col in p.get("fold", []) and value.casefold() != value:
            value = value.casefold()
            ops.append("casefold")
        if value in p.get("aliases", {}).get(col, {}):
            value = p["aliases"][col][value]
            ops.append("alias")
        row[col] = value
        actions[col] = ops or ["copy"]
    metric, unit, measure = (p[k] for k in ("metric", "unit", "value"))
    key = [row[k] for k in p["keys"] + [metric]]
    rec = dict(start=line, end=end, raw=raw, normalized=row, actions=actions, key=key,
               state="rejected", value=None, limit=None, operator=None, unit=None,
               factor=None, reasons=[], route="quarantine", linked_to=None)
    if any("\ufffd" in word for word in raw.values()):
        rec["reasons"].append("encoding_replacement")
    if any(not s.strip() for s in key):
        rec["reasons"].append("incomplete_key")
    for field, allowed in p.get("allow", {}).items():
        if row[field] not in allowed:
            rec["reasons"].append("disallowed:" + field)
    r = p["rules"].get(row[metric])
    if not r:
        rec["reasons"].append("unknown_metric")
        return rec
    for col, valid in r.get("qc", {}).items():
        if row[col] not in valid:
            rec["reasons"].append("metric_qc:" + col)
    s = row[measure]
    tag = next((t for t in ("missing", "invalid", "censored") if s in r.get(t, [])), "observed")
    rec["marker"] = tag if tag != "observed" else None
    if tag == "invalid":
        rec["reasons"].append("invalid_marker")
    if tag == "missing" and row[unit] == "" and r.get("allow_unitless_missing", False):
        if rec["reasons"]:
            return rec
        rec.update(state="missing", route="keep")
        actions[measure].append("preserve_missing")
        return rec
    if row[unit] not in r["factors"]:
        rec["reasons"].append("unmapped_unit")
    if rec["reasons"]:
        return rec
    factor = decimal(r["factors"][row[unit]])
    rec.update(unit=r["target"], factor=render(factor))
    if tag in ("missing", "censored"):
        rec.update(state=tag, route="keep")
        actions[measure].append("preserve_" + tag)
        return rec
    op = next((o for o in sorted(r.get("operators", []), key=len, reverse=True) if s.startswith(o)), "")
    trimmed_limit_separator = False
    try:
        with localcontext() as ctx:
            ctx.prec = 180
            ctx.traps[Inexact] = True
            number = s[len(op):]
            if op and measure in p.get("strip", []):
                number = number.strip()
            elif op and r.get("allow_limit_separator_space", False):
                parsed = number.lstrip(" ")
                trimmed_limit_separator = (parsed != number)
                number = parsed
            y = decimal(number) * factor
        require(not ("min" in r and y < decimal(r["min"]) or "max" in r and y > decimal(r["max"])), "out_of_bounds")
    except ValueError as exc:
        rec["reasons"].append(str(exc))
        return rec
    actions[unit].append("target_unit")
    if trimmed_limit_separator:
        actions[measure].append("strip_limit_separator_space")
    actions[measure].append("scale_limit" if op else "scale_observation")
    if op:
        rec.update(state="censored", operator=op, limit=render(y))
    else:
        rec.update(state="observed", value=render(y))
    rec["route"] = "keep"
    return rec


def classify(records, p):
    groups = defaultdict(list)
    for row in records:
        if "incomplete_key" not in row["reasons"]:
            groups[tuple(row["key"])].append(row)
    for group in groups.values():
        if len(group) < 2:
            continue
        def signature(rec):
            # Preserve all additional fields and distinguish missing/censor codes.
            fields = rec["normalized"].copy()
            if rec["value"] is not None or rec["limit"] is not None:
                del fields[p["value"]]
            del fields[p["unit"]]
            return (fields, rec["state"], rec["value"], rec["limit"], rec["operator"], rec["unit"])
        eligible = [r for r in group if r["route"] == "keep"]
        has_ineligible = len(eligible) != len(group)
        has_conflict = any(signature(r) != signature(eligible[0]) for r in eligible[1:])
        identical = not has_ineligible and not has_conflict
        for r in group:
            r["group_first"] = group[0]["start"]
            r["group_size"] = len(group)
        if identical and p.get("merge_equal", False):
            for r in group[1:]:
                r.update(route="duplicate", linked_to=group[0]["start"])
                r["reasons"].append("equivalent_after_rules")
        else:
            for r in group:
                r.update(route="quarantine")
                if identical:
                    r["reasons"].append("merge_not_authorized")
                if has_conflict:
                    r["reasons"].append("key_conflict")
                if has_ineligible:
                    r["reasons"].append("group_has_ineligible_member")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(source, profile, destination):
    p = json.loads(profile.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs)
    require("\ufffd" not in json.dumps(p, ensure_ascii=False), "encoding replacement in profile")
    validate(p)
    rows, blanks = [], []
    with source.open("r", encoding=p.get("encoding", "utf-8-sig"), newline="") as f:
        reader = csv.reader(f, delimiter=p.get("delimiter", ","), strict=True)
        names = next(reader, [])
        require(names and all(n.strip() and "\ufffd" not in n for n in names) and len(names) == len(set(names)), "invalid header")
        wanted = set(p["keys"] + [p["unit"], p["value"], p["metric"]])
        for k in ("strip", "fold", "aliases", "allow"):
            wanted.update(p.get(k, []))
        require(wanted <= set(names), "missing columns " + repr(sorted(wanted - set(names))))
        for rule in p["rules"].values():
            wanted.update(rule.get("qc", {}))
        require(wanted <= set(names), "missing QC columns " + repr(sorted(wanted-set(names))))
        last = reader.line_num
        for fields in reader:
            start, last = last + 1, reader.line_num
            if not fields:
                blanks.append(start)
                continue
            require(len(fields) == len(names), "check record width at line " + str(start))
            rows.append(evaluate(dict(zip(names, fields)), p, start, last))
    classify(rows, p)
    parts = {kind: [r for r in rows if r["route"] == kind] for kind in ("keep", "duplicate", "quarantine")}
    n = {kind: len(items) for kind, items in parts.items()}
    require(sum(n.values()) == len(rows), "unaccounted input")
    kept = parts["keep"]
    require(len({tuple(r["key"]) for r in kept}) == len(kept), "nonunique output")
    clean = [dict(start=r["start"], key=r["key"], state=r["state"], value=r["value"],
                  unit=r["unit"], operator=r["operator"], limit=r["limit"],
                  attributes={k: v for k, v in r["normalized"].items() if k not in [p["unit"], p["value"]]})
             for r in kept]
    counts = defaultdict(Counter)
    for row in rows:
        counts[row["normalized"][p["metric"]]][row["route"]] += 1
    report = dict(source=source.name, sha256=digest(source), rules_sha256=digest(profile),
                  columns=names, key_fields=p["keys"] + [p["metric"]], blank_lines=blanks,
                  n=len(rows), routes=n, retained_states=Counter(r["state"] for r in kept),
                  routes_by_metric=counts,
                  retained_zeros=sum(r["value"] == "0" for r in kept),
                  reasons_nonexclusive=Counter(s for r in rows for s in r["reasons"]))
    # Each denominator is explicit. A blank cell need not be a missing measurement.
    fields = {col:dict(blank=0,normalized_changed=0,invalid_codes=0,actions=Counter()) for col in names}
    summaries = {}
    for x in rows:
        failed = {reason.split(":",1)[1] for reason in x["reasons"]
                  if reason.startswith(("metric_qc:", "disallowed:"))}
        for col,count in fields.items():
            count["blank"] += not x["raw"][col].strip()
            count["normalized_changed"] += x["normalized"][col]!=x["raw"][col]
            count["invalid_codes"] += col in failed
            count["actions"].update(x["actions"][col])
        v = summaries.setdefault(x["normalized"][p["metric"]],Counter(
            input_rows=0,missing_codes=0,censored_codes=0,invalid_codes=0,quality_rejected=0,
            range_violations=0,duplicate_groups=0,conflict_groups=0,ineligible_member_groups=0,scaled_rows=0))
        v["input_rows"] += 1
        for label in ("missing","invalid","censored"):
            v[label+"_codes"] += x.get("marker")==label
        v["quality_rejected"] += bool(failed)
        v["range_violations"] += "out_of_bounds" in x["reasons"]
        v["duplicate_groups"] += x.get("group_first")==x["start"]
        v["conflict_groups"] += x.get("group_first")==x["start"] and "key_conflict" in x["reasons"]
        v["ineligible_member_groups"] += x.get("group_first")==x["start"] and "group_has_ineligible_member" in x["reasons"]
        v["scaled_rows"] += x["factor"] not in (None,"1") and (x["value"] is not None or x["limit"] is not None)
    report.update(fields=fields,quality_by_metric=summaries)
    destination.mkdir(parents=True, exist_ok=False)
    for name, obj in (("audit", rows), ("clean", clean), ("quarantine", parts["quarantine"]),
                      ("duplicates", parts["duplicate"]), ("report", report), ("rules", p)):
        (destination / (name + ".json")).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("source", "profile", "destination"):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.source, args.profile, args.destination), ensure_ascii=True))
