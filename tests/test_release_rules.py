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


class CareerConflictTests(unittest.TestCase):
    """During the PhD at one university, a paper from another university under the same name is a
    namesake's; co-located institutes, the same institution family, moves and real collaborations
    are not."""

    def test_conflict(self):
        from koad.release_rules import career_conflict
        career = [dict(stage='doctoral', institution='Hanbit University', start_year=2011, end_year=2016, is_estimated=True),
                  dict(stage='postdoc', institution='Northfield Institute for Evolutionary Biology', start_year=2017, end_year=2021),
                  dict(stage='faculty', institution='Dasol University', start_year=2022, end_year=2026)]
        meta = {'I-phd': {'type': 'education', 'lineage': ['I-phd']}, 'I-fac': {'type': 'education', 'lineage': ['I-fac']},
                'I-u1': {'type': 'education', 'lineage': ['I-u1']}, 'I-u2': {'type': 'education', 'lineage': ['I-u2']},
                'I-ifs': {'type': 'facility', 'lineage': ['I-ifs']}, 'I-phdmed': {'type': 'healthcare', 'lineage': ['I-phdmed', 'I-phd']},
                'I-hosp': {'type': 'healthcare', 'lineage': ['I-hosp']}}
        sp = 'Statistical and Nonlinear Physics'

        def w(i, y, inst, iid, co=(), sub=sp):
            return dict(id=i, year=y, institutions=[inst], institution_ids=[iid], coauthors=list(co), subfield=sub)
        works = [w('A1', 2013, 'Hanbit University', 'I-phd', ['A-c1', 'A-c8']),
                 w('A2', 2014, 'Hanbit University', 'I-phd', ['A-c1']),
                 w('A3', 2023, 'Dasol University', 'I-fac', ['A-c1', 'A-c6']),
                 w('N1', 2015, 'Haneul National University', 'I-u1', [], 'Food Science'),   # PhD years, other university
                 w('K10', 2014, 'Gaon National University', 'I-u2', ['A-x']),                # PhD years, same subfield
                 w('N2', 2024, 'Gaon National University', 'I-u2', ['A-x']),                 # faculty years, no shared coauthor
                 w('N3', 2014, 'Example General Hospital', 'I-hosp', ['A-c1'], 'Oncology'),           # one shared, other subfield
                 w('K1', 2014, 'Institute for Fundamental Science', 'I-ifs'),                          # co-located institute
                 w('K2', 2014, 'Hanbit University School of Medicine', 'I-phdmed'),      # same lineage
                 w('K3', 2016, 'Gaon National University', 'I-u2'),                           # boundary year (PhD end)
                 w('K7', 2012, 'Gaon National University', 'I-u2'),                           # 2nd year of the PhD
                 w('K8', 2023, 'Gaon National University', 'I-u2'),                           # 2nd faculty year (publication lag)
                 w('K9', 2025, 'Gaon National University', 'I-u2'),                           # year before a faculty move
                 w('K4', 2014, 'Gaon National University', 'I-u2', ['A-c1', 'A-c8']),      # two shared coauthors
                 w('K5', 2019, 'Gaon National University', 'I-u2'),                           # postdoc years: not whereabouts
                 w('K6', 2014, 'Gaon National University', 'I-u2', ['A-c1'])]               # one shared, same subfield
        self.assertEqual(career_conflict(works, career, 'physics', meta),
                         {'N1': 'career_conflict', 'N2': 'career_conflict', 'N3': 'career_conflict'})

    def test_core_names(self):
        from koad.release_rules import same_institution
        self.assertTrue(same_institution('New York at Stony Brook', 'Stony Brook University'))
        self.assertTrue(same_institution('Stanford Medicine', 'Stanford University'))
        self.assertFalse(same_institution('Seoul National University', 'University of Seoul'))
        self.assertFalse(same_institution('Kunsan National University', 'Ulsan National Institute of Science and Technology'))


if __name__ == "__main__":
    unittest.main()
