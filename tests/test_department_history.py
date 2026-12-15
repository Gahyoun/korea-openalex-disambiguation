"""Department-lineage evidence. The university, its departments and every person are fictional."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from department_fixture import SCHOOL_EN, write_fixture
from koad.department_history import (
    DepartmentHistory, build_lineage, department_evidence, department_keys, department_segments,
)
from koad.engine import classify_professor, classify_with_department_history
from koad.model import Work
from koad.release_rules import accept_candidate, name_signatures
from test_engine import CONFIG, work

HANBIT = [SCHOOL_EN]


class KeyTests(unittest.TestCase):
    def test_korean_and_english_keys(self):
        self.assertEqual(department_keys("Department of Physics"), {"en:physics"})
        self.assertEqual(department_keys("Physics Department"), {"en:physics"})
        self.assertEqual(department_keys("Dept. of Physics & Astronomy"), {"en:physics astronomy"})
        self.assertEqual(department_keys("물리학과"), {"ko:물리학", "ko:물리"})
        self.assertTrue(department_keys("물리학과") & department_keys("물리전공"))
        self.assertEqual(department_keys("화학과"), department_keys("화학전공"))
        self.assertEqual(department_keys("수학과(심화전공)"), {"ko:수학"})

    def test_department_segments(self):
        self.assertEqual(
            department_segments("Department of Energy Science, Hanbit University, Seoul, Korea"),
            ["Department of Energy Science"],
        )


class LineageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.history = DepartmentHistory(write_fixture(Path(cls.tmp.name)))
        cls.lineage = build_lineage(cls.history, [(SCHOOL_EN, "Department of Physics", 2016)])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def evidence(self, label, year):
        return department_evidence(self.history, self.lineage, HANBIT, [label], year)[0]

    def test_rename_is_followed(self):
        self.assertTrue(self.evidence("Department of Energy Science", 2021))
        self.assertTrue(self.evidence("에너지과학과", 2020))
        self.assertTrue(self.evidence("Department of Physics", 2020))      # publication lag

    def test_new_name_before_the_rename_is_not_the_department(self):
        self.assertIsNone(self.evidence("Department of Energy Science", 2016))

    def test_other_broad_field_at_the_same_school_conflicts(self):
        self.assertFalse(self.evidence("Department of Smart Mobility Engineering", 2017))

    def test_same_broad_field_and_unknown_units_are_neutral(self):
        self.assertIsNone(self.evidence("Department of Mathematics", 2017))
        self.assertIsNone(self.evidence("Research Institute of Natural Science", 2017))

    def test_outside_coverage_matches_but_never_conflicts(self):
        self.assertTrue(self.evidence("Department of Physics", 2010))
        self.assertIsNone(self.evidence("Department of Smart Mobility Engineering", 2010))

    def test_other_school_is_neutral(self):
        evidence = department_evidence(self.history, self.lineage, ["Another University"],
                                       ["Department of Smart Mobility Engineering"], 2017)
        self.assertEqual(evidence, (None, []))


def hanbit_work(work_id, year, title, field_name, unit, **kwargs) -> Work:
    result = work(work_id, year, title, field_name, topic_id=work_id, topic_name=title,
                  institutions={"hanbit"}, units={unit}, **kwargs)
    result.institution_names = {SCHOOL_EN}
    return result


class EngineTests(unittest.TestCase):
    PROFESSOR = {"professor_uid": "prof:test", "name": "테스트", "subject": "physics",
                 "openalex_id": "A1", "phd_year": 2016}
    CONFIG = {**CONFIG, "subject_fields": {"physics": [*CONFIG["subject_fields"]["physics"], "engineering"]}}

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.history = DepartmentHistory(write_fixture(Path(cls.tmp.name)))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def works(self):
        return [
            hanbit_work("seed", 2014, "Statistical properties of sampled networks", "Physics and Astronomy",
                        "Department of Physics", coauthors={"C1"}),
            # the researcher's own department under its 2020 name, on a new subject
            hanbit_work("renamed", 2021, "Lithium transport in solid electrolytes", "Energy",
                        "Department of Energy Science"),
            # a namesake in an engineering department of the same school, field nominally allowed
            hanbit_work("namesake", 2018, "Vehicle platooning control under packet loss", "Engineering",
                        "Department of Smart Mobility Engineering"),
        ]

    def classify(self, history):
        decisions, summary = classify_with_department_history(
            self.PROFESSOR, self.works(), "hanbit", {"hanbit"}, self.CONFIG, history)
        return {d.work_id: d for d in decisions}, summary

    def test_without_history(self):
        decisions, _ = self.classify(None)
        self.assertEqual(decisions["renamed"].recommended_action, "drop")      # looked unrelated
        self.assertNotEqual(decisions["namesake"].recommended_action, "drop")  # looked like a colleague

    def test_with_history(self):
        decisions, summary = self.classify(self.history)
        self.assertEqual(summary["department_anchors"], [("한빛대학교", "물리학과")])
        self.assertTrue(decisions["renamed"].department_lineage)
        self.assertEqual(decisions["renamed"].recommended_action, "keep")
        self.assertFalse(decisions["namesake"].department_lineage)
        self.assertEqual(decisions["namesake"].recommended_action, "drop")
        self.assertTrue(any(r.startswith("department_lineage_conflict:스마트모빌리티공학과")
                            for r in decisions["namesake"].reasons))

    def test_one_high_keep_alone_does_not_anchor(self):
        works = self.works()
        works[0].unit_labels = {"Research Institute of Natural Science"}   # seed names no department
        works.append(hanbit_work("keep1", 2015, "Percolation on sampled networks", "Physics and Astronomy",
                                 "Department of Physics", coauthors={"C1"}))
        decisions, summary = classify_with_department_history(
            self.PROFESSOR, works, "hanbit", {"hanbit"}, self.CONFIG, self.history)
        self.assertEqual(summary.get("department_anchors"), [])
        self.assertTrue(all(d.department_lineage is None for d in decisions))

    def test_roster_record_anchors(self):
        works = self.works()
        works[0].unit_labels = set()
        decisions, summary = classify_with_department_history(
            self.PROFESSOR, works, "hanbit", {"hanbit"}, self.CONFIG, self.history,
            roster_departments=[(SCHOOL_EN, "물리학과", 2018)])
        self.assertEqual(summary["department_anchors"], [("한빛대학교", "물리학과")])

    def test_first_pass_is_unchanged_without_anchor(self):
        plain, _ = classify_professor(self.PROFESSOR, self.works(), "hanbit", {"hanbit"}, self.CONFIG)
        none, _ = self.classify(None)
        self.assertEqual([d.recommended_action for d in plain], [d.recommended_action for d in none.values()])


class SplitProfileTests(unittest.TestCase):
    """Works of an extra OpenAlex author ID of the same researcher (rule 2)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.history = DepartmentHistory(write_fixture(Path(cls.tmp.name)))
        cls.lineage = build_lineage(cls.history, [(SCHOOL_EN, "Department of Physics", 2016)])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def candidate(self, raw_affiliation, field):
        work_ = {"publication_year": 2021, "type": "article", "primary_topic": {"field": {"display_name": field}}}
        authorship = {"raw_author_name": "Gil Dong Hong", "institutions": [{"display_name": SCHOOL_EN}],
                      "raw_affiliation_strings": [raw_affiliation]}
        return work_, authorship

    def accept(self, raw_affiliation, field, **kwargs):
        work_, authorship = self.candidate(raw_affiliation, field)
        return accept_candidate(work_, authorship, [(SCHOOL_EN, 2014, 2026)], {"Physics and Astronomy"},
                                name_signatures("Gil Dong Hong"), **kwargs)

    def test_own_renamed_department_merges_outside_the_usual_fields(self):
        raw = "Department of Energy Science, Hanbit University, Korea"
        self.assertFalse(self.accept(raw, "Energy"))
        self.assertTrue(self.accept(raw, "Energy", history=self.history, lineage=self.lineage))

    def test_other_broad_field_department_is_rejected(self):
        raw = "Department of Smart Mobility Engineering, Hanbit University, Korea"
        self.assertTrue(self.accept(raw, "Physics and Astronomy"))
        self.assertFalse(self.accept(raw, "Physics and Astronomy", history=self.history, lineage=self.lineage))


if __name__ == "__main__":
    unittest.main()
