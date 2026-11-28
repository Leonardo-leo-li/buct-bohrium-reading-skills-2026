---
name: evidence-literature-graph
description: Build a source-separated literature graph from supplied JSON paper text, validate exact paragraph evidence, record cautious entity alignments, and execute evidence-returning graph queries. Use for multi-paper scientific evidence mapping and literature knowledge graph tasks.
---

# Evidence linked literature graph

## Read the case and inventory its sources

1. Read /input/case.json, the actual task.md, and the declared resource list. Preserve every required case_id and output-contract field in /app/output/result.json. Identify the requested papers, questions, entity and relation types, evidence locators, deliverables, and limits before extraction.
2. Copy only the supplied source files needed for the case into /app/work/corpus/. Keep each paper separate. Do not apply the root title, DOI, author list, condition, sample, or result to another paper. Treat a combined index as a locator only when the original paper files are also present.
3. Inspect source structure before extraction. For JSON/JATS paragraph indexes, record the exact JSON file, paragraph ID, and paragraph text field. Preserve the supplied JATS IDs; do not invent page numbers. Check a source manifest against the original per-paper metadata. Do not treat an identical file under two formats as a second paper.
4. Save a brief inventory and file hashes in /app/work. If the input is not supported JSON, use the case-provided parser and preserve its locators; do not force it through the JSON graph builder.

## Extract only anchored evidence

5. Create /app/work/graph-input.json using the schema in FORMAT.md. Add one source record for each independent paper. Use identity pointers into the provided manifest only after verifying the exact pointer and value. Keep all paths relative to /app/work/corpus/.
6. Add a mention for each useful scientific object. Give it a stable ID, source-derived label, type, scope (concept only for cross-paper concepts; otherwise source), and an evidence anchor. Each anchor must point to the actual paragraph, repeat its exact paragraph ID, and provide the shortest unique quote that contains the entity label. When the quote repeats, set the correct 1-based occurrence.
7. Add a relation only after checking its direction and meaning against the complete source sentence and neighboring context. Each relation is directed from subject to object, has one allowed assertion_type, an explicit polarity, the source paper, and at least one exact paragraph anchor containing both endpoint labels. Preserve comparator, condition, sample, timepoint, and unit in the source-specific edge. Keep author interpretation, cited background, hypotheses, and uncertainty distinct from reported results.
8. Propose an alignment only with a stated basis and evidence. Use explicit_alias only when the cited wording explicitly connects a long form and abbreviation. An exact repeated label is not enough to merge different samples, data sets, people, study arms, or experimental conditions. Record different or uncertain pairs when the paper supports that choice; leave unsupported pairs unresolved.
9. Define at least three case-relevant queries in the input. Make each query a structured filter over subject, predicate, object, source, assertion type, or polarity. Do not translate a zero-row query into a claim that a relation was absent from the literature.

## Build, query and report

10. Run the builder from the Skill directory:

~~~sh
python3 scripts/literature_graph.py --input /app/work/graph-input.json --corpus /app/work/corpus --out /app/output/graph
~~~

11. Read knowledge_graph.json, queries.json, and review.json back. Check every accepted edge’s paper, paragraph ID, quote, direction, assertion type, condition, and endpoints. Resolve only errors supported by the sources; retain conflicts and rejected claims in the review file. Inspect all three query results and their returned excerpts.
12. Write /app/output/result.json with every original contract field and case_id, then add the requested answer, source inventory, graph/query artifact paths, actual counts, unresolved items, and honest validation status. Distinguish extracted and validated records from review items. Report parser limits, inaccessible sources, absent evidence, and source conflicts. Do not report a model score or official benchmark result.

The builder is deterministic validation and query software, not an automatic truth judge. It verifies JSON pointers, paragraph IDs, exact quotes, endpoint labels, same-paper boundaries, and alignment constraints. Human or agent review must establish whether the quoted sentence actually supports the relation and whether its scientific scope is preserved.
## Final case pass

Reopen `/app/output/result.json` and verify `case_id` and all fields from the original `output_contract`. Read `knowledge_graph.json`, `queries.json`, and `review.json` back; confirm the requested queries actually ran, their excerpts resolve to source paragraphs, and reported counts match the graph. Check each accepted edge's source, direction, exact quote, type, polarity, and scope. Ensure every referenced output exists under `/app/output`, and describe unresolved items as partial rather than as absent from the literature.
