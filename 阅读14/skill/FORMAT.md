# Evidence ledger format v1.0

The ledger is a UTF-8 JSON object. Use [examples/ledger.json](examples/ledger.json) as a complete minimal input. Keys in the input are short case-local references. Output UUIDs are computed by the exporter.

## Root fields

| Field | Type | Use |
| --- | --- | --- |
| `case_id` | string | Exact identifier from the input case |
| `sources` | array | Source metadata and access state |
| `evidence` | array | Addressable excerpts from the supplied materials |
| `assertions` | array | One proposition per record |
| `uncertainties` | array of `{scope, reason}` objects | Gaps in coverage, input access, or interpretation. Use `[]` when none remain. |

Empty arrays are valid for unavailable material. Use `uncertainties` and the case's result fields to explain that outcome.

## Sources

Each source has a unique `key`, an `artifact` path relative to `--source-root`, `title`, `authors` as an array of strings, `year` as an integer, `version`, and `identifier`. Use `null` for unknown `title`, `year`, `version`, or `identifier`, and `[]` for unknown authors. Use the supplied DOI, accession, or document ID verbatim if verified. Use empty metadata values only for genuinely missing information. A source's `availability` is `available`, `partial`, or `unavailable`. `access_note` is required for `partial` or `unavailable`; otherwise it may be null. Optional `sha256` is the 64-digit SHA-256 digest of the original bytes. Keep distinct versions and artifacts as separate source records.

## Evidence

Each evidence record has `key`, `source` (a source key), `quote`, `locator`, `snapshot`, and `representation`. Keep quotes verbatim in the source language. Store a brief extract in the referenced UTF-8 snapshot file. A snapshot may contain a page of machine-extracted text or a small labeled transcription for a table or figure. `locator` is an object of nonempty scalar values. Include where in the original material to look, such as `pdf_page`, `printed_page`, `section`, `paragraph`, `figure`, `panel`, `table`, `row`, `column`, `equation`, `line`, `record_id`, or `field`. Also provide a region label for OCR/visual transcriptions if practical. A snapshot filename alone gives no original locator.

`representation` is one of `text_layer`, `ocr_transcription`, `visual_transcription`, `structured_text`. Double-check OCR/visual transcriptions against the supplied page and identify the page frame. The validator matches an exact quote or one differing solely in whitespace, reports the zero-based matched character range and SHA-256 of the snapshot, and flags ambiguous repeated matches. Use a one-based `occurrence` only if a particular match can be identified, or enlarge the excerpt enough to distinguish it. For UTF-8 `.txt`, `.md`, `.csv`, `.tsv`, and `.jsonl` sources with `structured_text` evidence and `--source-root`, it also checks the quote and any declared line directly in the original file. Use `text_layer` for a machine-extracted representation that reformats original CSV, PDF, or JSON text. In those cases the original quote check remains `review_required`. The scientific entailment judgment is recorded by the reviewer in the assertion.

## Assertions

| Field | Type and requirements |
| --- | --- |
| `key`, `statement`, `subject` | Unique short key, claim as a readable proposition, and named subject |
| `relation` | Directed value from the vocabulary below |
| `predicate_label` | Provide the actual directed relation when `relation` is `other` |
| `object` | `{kind: "text" or "quantity", value: string, unit: string or null}`. Quantities retain the source form and units. A textual object uses `unit: null`. |
| `qualifiers` | Object of essential scope restrictions with scalar values. Typical keys include condition, comparator, method, age, experimental scope, or reported uncertainty. Use `{}` when none are needed. |
| `evidence` | Array of `{evidence, role, contribution}` using evidence keys. A contribution names the part of the claim the excerpt addresses. |
| `status`, `assessment` | Status from the table below and a concise reasoning statement. For a negative search, include the inspected scope. For inference, give the premise-to-conclusion steps. |
| `confidence` | `{level, basis}` where level is `high`, `moderate`, `low`, or `not_assessable` and the basis states why. This is a qualitative review judgment. |
| `quantity_evidence` | Required for supported quantities. Use `{value: evidence_key, unit: evidence_key or null}`. The value anchor needs `direct` role and the unit anchor can be the same, or a `direct`/`context` header. Use `unit: null` for a dimensionless result. |
| `examined` | Required for `not_reported`. Supply one or more `{source, scope}` entries with a source key and inspected scope such as `Methods and Table 1, printed pp. 4–5`. |

Vocabulary for `relation` is `has_property`, `measured_as`, `estimated_as`, `observed_in`, `greater_than`, `less_than`, `equivalent_to`, `associated_with`, `increases`, `decreases`, `causes`, `inhibits`, `predicts`, `hypothesized_to`, `did_not_detect`, `uses_method`, `reports_limitation`, `other`. Use `increases` or `decreases` for a change against a named condition or baseline. Choose `causes` only when the stated design and reported result support the direction and causal interpretation. Give a clear predicate label for `other`.

| Status | Binding requirements | Output meaning |
| --- | --- | --- |
| `supported` | One or more `direct` excerpts; optional `context` | Reviewer identifies a proposition materially supported by the source. |
| `inferred` | One or more `premise` excerpts; optional `context`; confidence `moderate` or `low` | Inference identified as such, with explicit reasoning. |
| `conflicting` | Both `direct` and `opposing`; optional `context`; confidence `low` or `not_assessable` | Substantive unresolved support and opposition. |
| `contradicted` | `opposing`; optional `context`; confidence `high`, `moderate` or `low` | The examined source supplies contrary evidence. |
| `not_reported` | Optional `context`; confidence `not_assessable` | The examined and accessible scope did not report the requested item. |
| `insufficient` | Optional `context`/`premise`; confidence `not_assessable` | Evidence is too weak or incomplete to establish the proposition. |
| `unavailable` | No excerpts; confidence `not_assessable` | Relevant evidence could not be inspected. |

The validator rejects duplicate propositions using subject, directed relation, object, and qualifiers. Matching facts from multiple sources share one proposition and preserve each source's binding. Add a version or experiment qualifier only if it materially changes the proposition. Preserve the distinction between a stated result for a sample and a claim about a larger population.

## Outputs and versioning

The JSON audit retains the authored fields and adds per-record IDs, resolved evidence roles, matched snapshot offsets, source byte checks, a claim-count summary, and `ledger_status`. `complete` means all recorded claims are supported or inferred and the ledger has no listed uncertainty. `partial` means there is some positively supported, inferred, conflicting, or contrary evidence with unresolved items. `undetermined` covers ledgers without those findings. These statuses describe ledger coverage. Follow the case's own criteria for its final `result.json` status.

TriG uses the standard `np:Nanopublication`, `np:hasAssertion`, `np:hasProvenance`, and `np:hasPublicationInfo` terms with PROV-O and Dublin Core terms where appropriate. Every exported assertion and provenance link has typed RDF terms. A custom local vocabulary represents the claim labels, qualifiers, evidence roles, locators, and verification metadata. The asserted proposition and its review status are encoded together as a claim resource. Evidence and source RDF nodes resolve to the corresponding records in `evidence-ledger.json`; repeated nodes across provenance graphs are intentional. Each source ID reflects its original relative artifact and supplied metadata. Evidence IDs reflect source, excerpt, locator, representation, and repeat occurrence. Proposition IDs reflect normalized semantics. Nanopublication IDs reflect the proposition, assertion wording, review state, and bundled evidence. Versioned deterministic UUIDs are local artifact identifiers for inspection and reuse.

Python 3.9 or newer is sufficient. Keep every snapshot with the ledger in paths relative to `--snapshot-root`. Running without `--source-root` still checks snapshots and records original bytes as unchecked. To adapt the evidence vocabulary, keep `FORMAT.md`, `nanopub.py`, and the example synchronized. The fictional example files were authored for this Skill and can be reused as an interface demonstration.
