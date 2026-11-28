"""Original synthetic fixtures for local checks. These are not platform cases."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SUBMISSION = Path(__file__).resolve().parents[1] / "submission"
sys.path.insert(0, str(SUBMISSION))

from seed import seed
from translate import audit, prepare, read_shards, write_json


def block(source, locator, kind="paragraph", **extras):
    return {"source_id": "demonstration.txt", "locators": [locator],
            "kind": kind, "source": source, **extras}


def inventory(*blocks, glossary=None):
    return {"case_id": "synthetic", "scope": "Synthetic demonstration",
            "target_language": "zh-CN", "glossary": glossary or [], "blocks": list(blocks)}


def draft(text, checked=True, notes=None):
    return {"text": text, "checked": checked, "uncertainties": notes or []}


TERM = {"source": "reading speed", "target": "阅读速度", "basis": "合成指标名"}


class TranslationTests(unittest.TestCase):
    def test_marker_restore_and_cross_page_anchors(self):
        source = "Reading speed rose by 5% (Fig. 2) [3]. The result was limited to this group."
        item = block(
            source, "page 1, bottom",
            sentence_anchors=["Reading speed rose by 5% (Fig. 2) [3].",
                              "The result was limited to this group."],
        )
        item["locators"].append("page 2, top")
        ledger = prepare(inventory(item, glossary=[TERM]))
        result = audit(ledger, {"B0001": draft("阅读速度提高了⟦B0001-F01⟧（图2）⟦B0001-F03⟧。结果仅限这一组。")})
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["blocks"][0]["translation"], "阅读速度提高了5%（图2）[3]。结果仅限这一组。")
        self.assertEqual(result["blocks"][0]["sentence_anchors"][1]["id"], "B0001.S2")
        self.assertEqual(len(result["blocks"][0]["locators"]), 2)
        self.assertEqual(result["glossary"][0]["used_in"], ["B0001"])

    def test_numeric_formula_reference_and_term_drift(self):
        source = r"Reading speed was 10.0 ± 0.4 ms with $v=d/t$ in Fig. 2a [1–3]."
        target = r"读速为 −10 ± 0.4 ms，且 $v=t/d$，见图2b【1–2】。"
        ledger = prepare(inventory(block(source, "para 1"), glossary=[TERM]))
        result = audit(ledger, {"B0001": draft(target)})
        self.assertEqual(result["status"], "partial")
        kinds = {(issue["type"], issue["kind"]) for issue in result["blocks"][0]["audit_issues"]}
        for kind in ("math", "quantity", "xref", "citation"):
            self.assertIn(("literal_mismatch", kind), kinds)
        self.assertIn(("terminology_mismatch", "term"), kinds)

    def test_protection_of_unmarked_math(self):
        item = block("The only relationship was c = a + b.", "para 1",
                     protected_literals=["c = a + b"])
        ledger = prepare(inventory(item))
        protected = ledger["blocks"][0]["protected_source"]
        self.assertIn("⟦B0001-F01⟧", protected)
        report = audit(ledger, {"B0001": draft("唯一关系是⟦B0001-F01⟧。")})
        self.assertEqual(report["status"], "success")
        amended = audit(ledger, {"B0001": draft("唯一关系是c = a - b。")})
        self.assertEqual(amended["blocks"][0]["audit_issues"][0]["kind"], "manual_literal")

    def test_table_cell_drift_with_same_totals_and_empty_cell(self):
        item = block("\t10 ms\t30 ms\t", "Table 1, row 2", kind="table_row")
        ledger = prepare(inventory(item))
        good = audit(ledger, {"B0001": draft("\t10 ms\t30 ms\t")})
        self.assertEqual(good["status"], "success")
        moved = audit(ledger, {"B0001": draft("\t30 ms\t10 ms\t")})
        self.assertEqual(moved["status"], "partial")
        columns = [issue["column"] for issue in moved["blocks"][0]["audit_issues"]]
        self.assertEqual(columns, [2, 3])

    def test_sentence_comparison_detects_swapped_facts(self):
        first = "The first group used 10 cards [2]."
        second = "The second group used 30 cards [4]."
        ledger = prepare(inventory(block(
            first + " " + second, "p. 3, para 2", sentence_anchors=[first, second],
        )))
        target_first = "第一组使用了30张卡片[4]。"
        target_second = "第二组使用了10张卡片[2]。"
        candidate = draft(target_first + target_second)
        candidate["sentence_pairs"] = [
            {"anchor_id": "B0001.S1", "target": target_first},
            {"anchor_id": "B0001.S2", "target": target_second},
        ]
        report = audit(ledger, {"B0001": candidate})
        self.assertEqual(report["status"], "partial")
        self.assertEqual(
            report["blocks"][0]["audit_issues"],
            [{"type": "sentence_literals", "text": "B0001.S1"},
             {"type": "sentence_literals", "text": "B0001.S2"}],
        )

    def test_pending_unreadable_reviewable_and_preserved(self):
        blocks = (
            block("Reading speed stayed similar.", "para 1"),
            block("Second paragraph.", "para 2"),
            block("only title readable", "Figure 2 image", "caption",
                  state="unreadable", notes=["Use a higher resolution source."]),
            block(r"$$y=2x$$", "Eq. 4", "equation", mode="preserve"),
        )
        ledger = prepare(inventory(*blocks))
        result = audit(ledger, {"B0001": draft("阅读速度相近。", False, ["需确认比较对象。"])})
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["counts"], {
            "in_scope": 4, "needs_review": 1, "pending": 1, "source_issue": 1, "preserved": 1,
        })
        self.assertEqual(result["blocks"][2]["source"], "only title readable")
        self.assertIsNone(result["blocks"][2]["translation"])
        self.assertEqual(result["blocks"][3]["translation"], r"$$y=2x$$")
        empty = prepare({**inventory(), "scope_notes": ["The assigned PDF is absent."]})
        self.assertEqual(audit(empty, {})["status"], "unable_to_determine")

    def test_case_sensitive_glossary_aliases_and_overlap(self):
        terms = [
            {"source": "RA", "target": "读者甲", "basis": "Short label", "case_sensitive": True},
            {"source": "reading", "target": "阅读", "basis": "Action"},
            {"source": "reading speed", "target": "阅读速度", "basis": "Measure",
             "aliases": ["reading speeds"]},
        ]
        ledger = prepare(inventory(block("READING SPEED: ra / RA. Reading speeds.", "p. 1"),
                                   glossary=terms))
        spans = ledger["blocks"][0]["spans"]
        self.assertEqual([item["source"] for item in spans], ["READING SPEED", "RA", "Reading speeds"])

    def test_unknown_or_repeated_marker_surfaces(self):
        ledger = prepare(inventory(block("Reading speed fell.", "p. 1"), glossary=[TERM]))
        result = audit(ledger, {"B0001": draft("⟦B0001-T01⟧⟦B0001-T01⟧⟦B0002-F01⟧下降。")})
        issues = {issue["type"] for issue in result["blocks"][0]["audit_issues"]}
        self.assertTrue({"unknown_marker", "duplicated_marker", "terminology_mismatch"} <= issues)

    def test_reject_duplicate_or_stale_shard(self):
        ledger = prepare(inventory(block("One result.", "para 1")))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "draft.json"
            first = {"id": "B0001", "text": "一项结果。"}
            write_json(path, {"ledger_digest": ledger["ledger_digest"], "translations": [first, first]})
            with self.assertRaisesRegex(ValueError, "duplicate draft"):
                read_shards(ledger, [path])
            write_json(path, {"ledger_digest": "old_version", "translations": [first]})
            with self.assertRaisesRegex(ValueError, "different ledger"):
                read_shards(ledger, [path])

    def test_cli_from_example_through_output(self):
        source = "In Fig. 2, reading speed rose by 5% [3]."
        entry = inventory(block(source, "Results, paragraph 1"), glossary=[TERM])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            inputs = folder / "inventory.json"
            ledger_path = folder / "ledger.json"
            shard = folder / "draft.json"
            outputs = folder / "output"
            write_json(inputs, entry)

            def run(*args):
                return subprocess.run(
                    [sys.executable, "-B", str(SUBMISSION / "translate.py"), *map(str, args)],
                    encoding="utf-8", capture_output=True, check=True,
                ).stdout

            run("prepare", inputs, ledger_path)
            batch = json.loads(run("batch", ledger_path, "--start", 1, "--count", 1))
            run("audit", ledger_path, outputs)
            early = json.loads((outputs / "translation.json").read_text(encoding="utf-8"))
            self.assertEqual(early["status"], "partial")
            self.assertEqual(early["blocks"][0]["status"], "pending")
            write_json(shard, {
                "ledger_digest": batch["ledger_digest"],
                "translations": [{"id": "B0001", "meaning_checked": True,
                                  "text": "图2显示，⟦B0001-T01⟧提高了⟦B0001-F02⟧⟦B0001-F03⟧。"}],
            })
            run("audit", ledger_path, outputs, shard)
            report = json.loads((outputs / "translation.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "success")
            self.assertIn("图2显示，阅读速度提高了5%[3]。",
                          (outputs / "bilingual.md").read_text(encoding="utf-8"))

    def test_seed_keeps_blank_pages_and_explicit_structure(self):
        text = "# Results\nText one.\n\nFig. 2: Caption.\f\f$$y=x$$\f"
        seeded = seed(text, "fixture.pdf", "synthetic", "Pages 4–6", "zh-CN", 4)
        self.assertEqual([row["kind"] for row in seeded["blocks"]],
                         ["heading", "paragraph", "caption", "other", "equation"])
        self.assertEqual(seeded["blocks"][3]["state"], "unreadable")
        self.assertEqual(seeded["blocks"][3]["locators"], ["PDF page 5"])
        self.assertEqual(seeded["blocks"][4]["mode"], "preserve")


if __name__ == "__main__":
    unittest.main()
