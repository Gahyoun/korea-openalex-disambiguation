import unittest
from collections import Counter

from koad.release_rules import (accept_candidate, allowed_fields, career_consistency, corroborated, name_matches,
                                name_signatures, norm_institution)

CAREER = ["Hanbit Institute of Science and Technology", "Nordvík University",
          "Institute for Advanced Theoretical Study", "Saebyeok National University"]


def work(wid, institutions=(), coauthors=(), subfield="Statistical and Nonlinear Physics",
         field="Physics and Astronomy", domain="Physical Sciences"):
    return {"id": wid, "institutions": list(institutions), "coauthors": list(coauthors),
            "subfield": subfield, "field": field, "domain": domain}


FOOD = dict(subfield="Food Science", field="Agricultural and Biological Sciences", domain="Life Sciences")


class CareerConsistencyTests(unittest.TestCase):
    """A researcher's OpenAlex ID also held a namesake's papers in an unrelated field."""

    def setUp(self):
        self.works = [
            work("W1", ["Hanbit Institute of Science and Technology"], ["A-c1", "A-c2"]),
            work("W2", ["Nordvik University"], ["A-c3", "A-c4"]),
            work("W3", ["Institute for Advanced Theoretical Study"], ["A-c4", "A-c5"]),
            work("W4", ["Saebyeok National University (Main Campus)"], ["A-c6", "A-c7"],
                 "Molecular Biology", "Biochemistry, Genetics and Molecular Biology", "Life Sciences"),
            work("W5", ["Westbrook University"], ["A-c4"]),                  # visit, home domain
            work("W6", [], ["A-food1", "A-food2"], **FOOD),                     # nobody shared, new subfield
            work("W7", ["Haneul National University"], ["A-c7", "A-food3"], **FOOD),   # one shared (common name)
            work("W8", [], ["A-food4"], "Molecular Biology", "Biochemistry, Genetics and Molecular Biology", "Life Sciences"),
            work("W9", [], [], **FOOD),                                         # solo: protected
        ]

    def test_physicist(self):
        self.assertEqual(career_consistency(self.works, CAREER, "physics"),
                         {"W6": "career_subfield_mismatch", "W7": "career_field_mismatch"})

    def test_home_domain_never_judged(self):
        self.assertEqual(career_consistency(self.works, CAREER, "biology"), {})

    def test_needs_three_anchors(self):
        self.assertEqual(career_consistency(self.works[4:], CAREER, "physics"), {})

    def test_institution_normalisation(self):
        self.assertEqual(norm_institution("Nordvík University"), norm_institution("NORDVIK university"))
        self.assertEqual(norm_institution("Example University (North Campus)"), norm_institution("Example University"))


class CandidateTests(unittest.TestCase):
    def test_names(self):
        sigs = name_signatures("Gil-Dong Hong")
        self.assertTrue(name_matches("Gil‐Dong Hong".replace("‐", "-"), sigs))
        self.assertTrue(name_matches("G.-D. Hong", sigs))
        self.assertFalse(name_matches("Gilsu Hong", sigs))
        self.assertFalse(name_matches("Lee", sigs))

    def test_allowed_fields(self):
        self.assertEqual(allowed_fields(Counter({"Physics and Astronomy": 20, "Materials Science": 8, "Medicine": 1})),
                         {"Physics and Astronomy", "Materials Science"})

    def test_accept_candidate(self):
        segs = [("Dasol University", 2018, 2020), ("Gaon National University", 2025, 2026)]
        sigs = name_signatures("Gil Dong Hong")
        ok = {"Physics and Astronomy"}
        w = {"publication_year": 2021, "type": "article", "primary_topic": {"field": {"display_name": "Physics and Astronomy"}}}
        a = {"raw_author_name": "Gil Dong Hong", "institutions": [{"display_name": "Dasol University"}]}
        self.assertTrue(accept_candidate(w, a, segs, ok, sigs))                    # within segment + 1 year
        self.assertFalse(accept_candidate({**w, "publication_year": 2023}, a, segs, ok, sigs))
        self.assertFalse(accept_candidate(w, {**a, "raw_author_name": "Gil Su Hong"}, segs, ok, sigs))
        self.assertFalse(accept_candidate({**w, "primary_topic": {"field": {"display_name": "Medicine"}}}, a, segs, ok, sigs))


class CorroborationTests(unittest.TestCase):
    """A researcher's ID also held a namesake's papers, one sharing a coauthor ID."""

    def test_identity_and_subject_both_required(self):
        segs = [("Hanbit University", 2011, 2016), ("Northfield Institute for Evolutionary Biology", 2017, 2021),
                ("Dasol University", 2022, 2026)]
        sp = dict(subfield="Statistical and Nonlinear Physics", domain="Physical Sciences")
        food = dict(subfield="Food Science", domain="Life Sciences")
        works = [
            dict(id="W1", year=2014, institutions=["Hanbit University"], coauthors=["A-c1"], **sp),
            dict(id="W2", year=2019, institutions=["Northfield Institute for Evolutionary Biology"], coauthors=["A-c9"],
                 subfield="Genetics", domain="Life Sciences"),
            dict(id="W3", year=2024, institutions=["Dasol University"], coauthors=["A-c1"], **sp),
            dict(id="W4", year=2020, institutions=[], coauthors=["A-c9"], subfield="Genetics", domain="Life Sciences"),
            dict(id="W5", year=2013, institutions=[], coauthors=[], **food),
            dict(id="W6", year=2015, institutions=[], coauthors=["A-c1"], **food),
            dict(id="W7", year=2016, institutions=[], coauthors=[], subfield="Pollution", domain="Physical Sciences"),
        ]
        self.assertEqual(corroborated(works, segs, "physics"),
                         {"W5": "uncorroborated", "W6": "uncorroborated", "W7": "uncorroborated"})


if __name__ == "__main__":
    unittest.main()
