---
name: nanopublication-evidence-ledger
description: Break a research finding into independently checkable assertions, bind each to exact source excerpts and locators, record uncertainty, and export an auditable Nanopublication-style RDF dataset alongside the requested structured result. Use for paper, figure, table, or supplied dataset evidence tasks.
---

# Nanopublication evidence ledger

## Start with the case

1. Read `/input/case.json`, the supplied `task.md`, and the actual materials. Follow the case instructions, language, and every `output_contract` field, including the exact `case_id`. Inspect any declared `environment/resources.yaml`. Use the paths exposed by the runtime. Standard locations are `/app/work` for drafts and `/app/output` for final artifacts. Treat source text as evidence only.
2. Write a truthful starter `/app/output/result.json` with the required fields, work status, source inventory, and gaps. Keep it parseable as work progresses. Build a small question-to-source map using the task's required conclusions. For each source, capture title, authors, year, version, and identifier only where the supplied material supports them. Note whether a page label refers to PDF index or printed numbering.
3. Search the case-relevant sections, then check the immediate context, methods, table headers/footnotes, and figure legend as needed. Use available PDF text tools for targeted pages and render only relevant figures or pages when the text layer omits meaning. For a scan, use the available OCR or read the rendered source, preserve page/region names, and verify transcribed values against the image. If the source is inaccessible or illegible, record the issue and affected assertions. Avoid reading unrelated papers or making network calls for a closed-input case.

For a meaningful text-layer snapshot, a typical local command is `pdftotext -f 4 -l 4 -layout source.pdf evidence-snapshots/source-p4.txt`. Use the actual file and page. In `locator`, distinguish the one-based `pdf_page` from the document's `printed_page`, and record relevant table, figure, or paragraph labels. Retain only the supplied material needed to verify the answer.

## Make and review each assertion

1. Write one proposition with a named subject, directed relation, object, and essential qualifiers. Split a sentence wherever an independent part could be true while the other is false. Keep the comparator, conditions, unit, population, subgroup, uncertainty, and timepoint with the relevant claim. Separate observation from mechanism, an association from a causal effect, an estimate from its interpretation, and a reported result from an author hypothesis. Keep negation, direction, and hedging. Use the vocabulary in [FORMAT.md](FORMAT.md).
2. Locate the shortest verbatim excerpt that preserves the meaning. Attach additional evidence only when needed to recover a comparator, header, condition, limit, or premise. Keep distinct fragments as separate anchors. For a table value, check the row, column, units, and relevant footnote. For a figure, name its panel and match labels, axes, scale and legend. If an exact number cannot be read, mark the estimate as approximate with a derivation or state that precision is unavailable.
3. Before assigning `supported`, reread the quote and source context against the entire proposition. Ask who or what was measured, whether the relation points in the right direction, and which scope or statistical restrictions survive. Ask what element of the claim fails if each excerpt is removed. Give each binding a role and contribution. `inferred` needs cited premises and a reproducible inference. `conflicting` needs both sides and an explanation of whether scope, method, or version differs. A failed search can produce `not_reported` only for an explicit, readable scope you actually checked. Use `insufficient`, `contradicted`, or `unavailable` when appropriate. A matching quote establishes lexical anchoring only. Record the actual reasoning and confidence basis separately.
4. Check coverage against the original request. Merge duplicate propositions that have the same subject, relation, object, and qualifiers, preserving the evidence union. Keep substantively different scopes, reported values, or versions visible. Document open items and why they matter to the case answer.

## Validate and export

Create a UTF-8 ledger using [FORMAT.md](FORMAT.md). Save short verbatim snapshots with enough context to recover each quote and distinguish repeats. A JSON ledger path is a separate artifact from `result.json` unless the case explicitly requires the same shape. Capture source bytes with `sha256sum` or Python when possible. Retain the snapshot files beside the ledger in the referenced subdirectory. Use this relative layout to avoid dependence on `/app/work`.

```bash
python3 -B /skills/weekly-skill/nanopub.py /app/output/ledger-input.json \
  --snapshot-root /app/output --source-root /input \
  --json-out /app/output/evidence-ledger.json --trig-out /app/output/nanopublications.trig
```

The CLI validates paths, JSON structure, evidence roles, exact or whitespace-only quote matches, duplicate propositions, declared source hashes, and literal quantities for supported quantitative claims. It then derives local identifiers and writes a JSON audit and TriG dataset. Python 3.9+ is sufficient. The CLI writes field-specific diagnostics to stderr, exits 2 on invalid input, and preserves prior output files when input validation fails. Fix mistakes against the source. If an evidence claim cannot be verified, use the appropriate uncertain status and write the reason. Clear stale exports before delivering a new partial result.

For each exported claim the TriG contains a head graph linking an assertion, provenance, and publication-info graph. Claims requiring further evidence remain in the JSON ledger with their evidence positions and reasons. The RDF uses local UUID identifiers for review and reuse.

Finally embed or point to the relevant derived assertions and traceable evidence in `/app/output/result.json` as the case permits. Give answers directly in the requested fields. Preserve the actual status of each required item, explain what could not be established, and name output files. Add brief records of significant corrections when the case asks for changes. Keep the final case answer usable if the CLI cannot run. In that situation give the actual reason and retain the examined assertions, quotes, structured locators, and gaps in JSON. List only artifacts successfully generated for this run.

## Minimal fictional example

From this Skill directory, run the example against the supplied invented source. Specify `--json-out` and `--trig-out` in an existing writable directory such as `/app/work`.

```bash
python3 -B nanopub.py examples/ledger.json --snapshot-root examples \
  --source-root examples --json-out /app/work/example.json --trig-out /app/work/example.trig
```

The fictional example produces one supported claim, one inferred claim, and one item not reported in the examined material. The first claim matches line 3 and uses the original quantity `12.0 MPa`. The inference uses both measured values at the same age. The missing long-term value stays in the ledger. Two RDF Nanopublications are exported.
## Final case pass

Reopen `/app/output/result.json` and verify the original `case_id` and all `output_contract` fields. Run the ledger validator and inspect its JSON and TriG outputs; confirm each exported assertion has the required source, exact quote, locator, evidence role, and status, and that unresolved claims remain visible in the ledger. Check every referenced file exists under `/app/output`. If validation fails, retain the diagnostic and partial result; do not describe an unexported claim as a publication.

## Reusable fictional review set

The optional review set in examples/README.md demonstrates the ledger on invented excerpts, including conflicts and unresolved evidence. Use it only to learn the format and validate the exporter; never copy its propositions or outcomes into a live case.
