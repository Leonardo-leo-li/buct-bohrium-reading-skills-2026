# Graph input format

Write UTF-8 JSON at /app/work/graph-input.json. All source paths are relative to the corpus directory passed to the builder. The builder never edits source files; its output directory must be outside the corpus.

~~~json
{
  "sources": [
    {
      "source_id": "paper-a",
      "file": "primary-material.json",
      "identity": {
        "doi": {
          "file": "corpus-manifest.json",
          "pointer": "/papers/0/doi",
          "value": "10.example/a"
        }
      }
    }
  ],
  "mentions": [
    {
      "id": "method-a",
      "label": "Bayesian optimization",
      "type": "method",
      "scope": "concept",
      "evidence": {
        "source_id": "paper-a",
        "pointer": "/paragraphs/0",
        "paragraph_id": "p-a-1",
        "id_key": "paragraph_id",
        "text_key": "text",
        "quote": "Bayesian optimization reduced the error."
      }
    }
  ],
  "alignments": [],
  "relations": [
    {
      "id": "edge-a",
      "source_id": "paper-a",
      "subject": "method-a",
      "predicate": "reduced_error_for",
      "object": "sample-a",
      "assertion_type": "reported_result",
      "polarity": "positive",
      "condition": "only the condition stated in the cited paragraph",
      "evidence": []
    }
  ],
  "queries": [
    {
      "id": "q1",
      "question": "Which sample was linked to the method in this paper?",
      "where": {"subject": "Bayesian optimization", "predicate": "reduced_error_for", "source_id": "paper-a"}
    }
  ]
}
~~~

Every entity mention needs id, label, type, scope, and one evidence anchor. An anchor needs source_id, a JSON Pointer to the paragraph object, the exact paragraph_id, and a short quote; supply id_key and text_key when the source uses different paragraph field names. If the quote occurs more than once in a paragraph, give its 1-based occurrence.

An alignment has left, right, decision (same, different, or uncertain), basis, rationale, and an evidence-anchor array. Supported merge bases are identical_concept, explicit_alias, and same_source_repetition. A same decision cannot merge source-specific objects across papers.

Every relation connects two distinct mentions from one paper. assertion_type is reported_result, reported_method, author_interpretation, hypothesis, cited_background, or uncertain. polarity is positive, negative, or uncertain. Relation evidence is an array of anchors from that same paper; at least one excerpt must include both endpoint labels. condition is optional and remains a source-specific qualifier.

Each query has a unique id, a human-readable question, and where filters. Supported filters are subject, predicate, object, source_id, assertion_type, and polarity. Entity filters match the canonical label or a recorded alias. A no-match response is explicitly limited to the extracted graph and never establishes absence from source material.

The builder writes knowledge_graph.json, queries.json, review.json, nodes.csv, and edges.csv. Rejected evidence, unresolved same-label pairs, blocked merges, and malformed relations remain visible in review.json.
