from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict, deque
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from .department_history import DepartmentHistory, build_lineage, department_evidence
from .model import (
    Decision, Work, anonymized_token, centroid, cosine, semantic_families_for_work,
    stable_json, tfidf_vectors, token_scheme,
)


OPENALEX_AUTHOR_ID_PATTERN = re.compile(r"(?i)\bA\d+\b")


def openalex_author_ids(value: str | None) -> set[str]:
    """Extract normalized OpenAlex author IDs from IDs, URLs, or merged fields."""
    return {
        match.group(0).upper()
        for match in OPENALEX_AUTHOR_ID_PATTERN.finditer(value or "")
    }


def normalize_openalex_author_id(value: str) -> str:
    """Return one normalized ``A…`` author ID or raise a useful input error."""
    ids = openalex_author_ids(value)
    if len(ids) != 1:
        raise ValueError(
            "--openalex-id must contain exactly one OpenAlex author ID "
            "(for example A1234567890 or https://openalex.org/A1234567890)"
        )
    return next(iter(ids))


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def source_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def connect_read_only(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro&immutable=1", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def parse_json(value: str | None, fallback: Any) -> Any:
    try:
        return json.loads(value) if value else fallback
    except json.JSONDecodeError:
        return fallback


def _index_sets(works: list[Work], attribute: str, maximum: int) -> dict[str, list[int]]:
    result: dict[str, list[int]] = defaultdict(list)
    for index, work in enumerate(works):
        for value in getattr(work, attribute):
            result[value].append(index)
    return {key: value for key, value in result.items() if 1 < len(value) <= maximum}


def _subject_compatible(subject: str, field_name: str | None, config: dict[str, Any]) -> bool:
    allowed = config.get("subject_fields", {}).get(subject, [])
    return (field_name or "").casefold() in {value.casefold() for value in allowed}


DEPARTMENT_PATTERNS = {
    "physics": ("physics", "physical science", "물리"),
    "mathematics": ("mathemat", "statistics", "수학", "통계"),
    "chemistry": ("chem", "molecular science", "화학"),
    "biology": (
        "bio", "life science", "ecolog", "genetic", "microbiolog", "botan",
        "zoolog", "agricultur", "medicine", "pharmacy", "생명", "생물", "의학",
    ),
}
# Conflicts are whole words: a substring test reads "Lawrence Berkeley National Laboratory"
# as a law school and "Key Laboratory of X (Ministry of Education)" as an education department.
DEPARTMENT_CONFLICT_RE = re.compile(
    r"\b(accounting|architecture|business|civil engineering|construction|economics|"
    r"education|electrical engineering|law|mechanical engineering|nursing)\b"
)
DEPARTMENT_CONFLICT_KO = ("경영", "건설", "건축", "경제", "교육", "기계공", "법학", "토목")
# Funders and government bodies named inside lab names, not departments.
DEPARTMENT_NON_UNITS_RE = re.compile(r"ministry of education|교육부|교육과학기술부")


def _department_compatible(subject: str, unit_labels: set[str]) -> bool | None:
    labels = [label.casefold().strip() for label in unit_labels if label and label.strip()]
    if not labels:
        return None
    if any(pattern in label for label in labels for pattern in DEPARTMENT_PATTERNS.get(subject, ())):
        return True
    for label in labels:
        label = DEPARTMENT_NON_UNITS_RE.sub(" ", label)
        if DEPARTMENT_CONFLICT_RE.search(label) or any(p in label for p in DEPARTMENT_CONFLICT_KO):
            return False
    return None


def _work_department(subject: str, work: Work) -> bool | None:
    """Department evidence of a work: the official lineage when it decides, else the labels."""
    if work.department_lineage is not None:
        return work.department_lineage
    return _department_compatible(subject, work.unit_labels)


def _field_conflict(subject: str, work: Work, config: dict[str, Any]) -> bool:
    """The department contradicts the subject, or (no department) the field is not allowed, or
    the title carries an obviously unrelated phrase."""
    department = _work_department(subject, work)
    return (
        department is False
        or (department is None and not _subject_compatible(subject, work.field_name, config))
        or _obvious_title_conflict(work.title, config)
    )


def _obvious_title_conflict(title: str | None, config: dict[str, Any]) -> bool:
    normalized = (title or "").casefold()
    return any(
        phrase.casefold() in normalized
        for phrase in config.get("obvious_unrelated_title_phrases", [])
    )


def choose_seeds(
    works: list[Work],
    vectors: list[dict[str, float]],
    subject: str,
    phd_year: int | None,
    phd_unit: str | None,
    config: dict[str, Any],
) -> tuple[set[int], int | None, int | None, str]:
    doctoral_start = phd_year - int(config["doctoral_window_years"]) if phd_year else None
    in_window = [
        index for index, work in enumerate(works)
        if work.publication_year is not None
        and (doctoral_start is None or work.publication_year >= doctoral_start)
        and (phd_year is None or work.publication_year <= phd_year)
    ]
    anchored = []
    for index in in_window:
        work = works[index]
        at_phd_institution = work.anchor_flags.get("phd_institution") or (
            phd_unit is not None and phd_unit in work.institutions
        )
        department_match = _work_department(subject, work)
        if at_phd_institution and (
            department_match is True
            or (department_match is None and _subject_compatible(subject, work.field_name, config))
        ):
            anchored.append(index)
    source = "doctoral_institution"
    if not anchored:
        anchored = [
            index for index in in_window
            if works[index].prior_decision == "keep"
            and _subject_compatible(subject, works[index].field_name, config)
            and not works[index].anchor_flags.get("orcid_exact", False)
        ]
        source = "subject_compatible_fallback"
    if not anchored:
        anchored = [
            index for index, work in enumerate(works)
            if work.prior_decision == "keep" and work.publication_year is not None
        ]
        source = "earliest_prior_keep_fallback"
    if not anchored:
        return set(), None, doctoral_start, "no_seed"

    debut_year = min(works[index].publication_year for index in anchored if works[index].publication_year is not None)
    seeds = {index for index in anchored if works[index].publication_year == debut_year}
    initial_centroid = centroid(vectors[index] for index in seeds)
    seed_coauthors = set().union(*(works[index].coauthors for index in seeds)) if seeds else set()
    seed_institutions = set().union(*(works[index].institutions for index in seeds)) if seeds else set()
    for index, work in enumerate(works):
        if work.publication_year != debut_year or index in seeds:
            continue
        department_match = _work_department(subject, work)
        if (
            work.coauthors & seed_coauthors
            or (work.institutions & seed_institutions and department_match is not False)
            or cosine(vectors[index], initial_centroid) >= float(config["near_duplicate_similarity"])
        ):
            seeds.add(index)
    return seeds, debut_year, doctoral_start, source


def graph_reachable(
    works: list[Work], vectors: list[dict[str, float]], seeds: set[int],
    subject: str, config: dict[str, Any], strict: bool = True,
) -> set[int]:
    """Works reachable from the seeds.

    strict: a single shared coauthor ID is not an edge from a subject-compatible work into a
    subject-conflicting, topically far work. OpenAlex merges common-name coauthor IDs, so one
    shared ID is how a namesake's cluster attaches to the researcher's (docs/RELEASE_RULES.md,
    rule 1). Two shared coauthors, or a topic, institution or semantic edge, still connect.
    """
    if not seeds:
        return set()
    far = float(config["topic_similarity_far"])
    conflicts = [_field_conflict(subject, work, config) for work in works]
    maximum = int(config["max_shared_entity_component"])
    coauthor_index = _index_sets(works, "coauthors", maximum)
    institution_index = _index_sets(works, "institutions", maximum)
    topic_index: dict[str, list[int]] = defaultdict(list)
    for index, work in enumerate(works):
        if work.topic_id:
            topic_index[work.topic_id].append(index)
    topic_index = {key: value for key, value in topic_index.items() if 1 < len(value) <= maximum}
    work_families = [semantic_families_for_work(work, config) for work in works]
    family_index: dict[str, list[int]] = defaultdict(list)
    for index, families in enumerate(work_families):
        for family_name in families:
            family_index[family_name].append(index)
    family_index = {
        key: value for key, value in family_index.items() if 1 < len(value) <= maximum
    }

    reached = set(seeds)
    queue = deque(seeds)
    while queue:
        current = queue.popleft()
        work = works[current]
        neighbors: set[int] = set()
        for value in work.coauthors:
            neighbors.update(coauthor_index.get(value, ()))
        for value in work.institutions:
            neighbors.update(institution_index.get(value, ()))
        if work.topic_id:
            neighbors.update(topic_index.get(work.topic_id, ()))
        for family_name in work_families[current]:
            neighbors.update(family_index.get(family_name, ()))
        for other in neighbors - reached:
            candidate = works[other]
            similarity = cosine(vectors[current], vectors[other])
            shared_coauthors = work.coauthors & candidate.coauthors
            shared_coauthor = bool(shared_coauthors)
            if (
                strict and len(shared_coauthors) == 1 and similarity < far
                and conflicts[other] and not conflicts[current]
            ):
                shared_coauthor = False
            shared_institution = bool(work.institutions & candidate.institutions)
            if shared_institution:
                work_department = _work_department(subject, work)
                candidate_department = _work_department(subject, candidate)
                work_consistent = work_department is True or (
                    work_department is None and _subject_compatible(
                        subject, work.field_name, config
                    )
                )
                candidate_consistent = candidate_department is True or (
                    candidate_department is None and _subject_compatible(
                        subject, candidate.field_name, config
                    )
                )
                shared_institution = work_consistent and candidate_consistent
            year_gap = (
                abs(work.publication_year - candidate.publication_year)
                if work.publication_year is not None and candidate.publication_year is not None
                else 999
            )
            topic_edge = (
                work.topic_id is not None
                and work.topic_id == candidate.topic_id
                and year_gap <= int(config["graph_max_topic_year_gap"])
                and similarity >= float(config["graph_topic_similarity"])
            )
            duplicate_edge = (
                year_gap <= int(config["graph_max_topic_year_gap"])
                and similarity >= float(config["near_duplicate_similarity"])
            )
            semantic_edge = (
                bool(work_families[current] & work_families[other])
                and year_gap <= int(config["graph_max_semantic_year_gap"])
                and similarity >= float(config["graph_semantic_similarity"])
            )
            if shared_coauthor or shared_institution or topic_edge or semantic_edge or duplicate_edge:
                reached.add(other)
                queue.append(other)
    return reached


def classify_professor(
    professor: sqlite3.Row,
    works: list[Work],
    phd_unit: str | None,
    career_units: set[str],
    config: dict[str, Any],
) -> tuple[list[Decision], dict[str, Any]]:
    if not works:
        return [], {
            "professor_uid": professor["professor_uid"], "name": professor["name"],
            "professor_token": anonymized_token(professor["professor_uid"]),
            "subject": professor["subject"], "openalex_id": professor["openalex_id"],
            "phd_year": professor["phd_year"], "doctoral_start_year": (
                professor["phd_year"] - int(config["doctoral_window_years"])
                if professor["phd_year"] else None
            ),
            "debut_year": None, "seed_source": "no_works", "seed_work_ids": [],
            "paper_count": 0, "true_paper_count": 0, "namesake_paper_count": 0,
            "auto_drop_count": 0, "review_count": 0, "confidence_counts": {},
        }
    vectors = tfidf_vectors(works, config)
    seeds, debut_year, doctoral_start, seed_source = choose_seeds(
        works, vectors, professor["subject"], professor["phd_year"], phd_unit, config
    )
    root_centroid = centroid(vectors[index] for index in seeds)
    reached = graph_reachable(works, vectors, seeds, professor["subject"], config)
    # reachable only through a discounted single-coauthor link: neither a path nor isolation
    weakly_reached = graph_reachable(
        works, vectors, seeds, professor["subject"], config, strict=False
    ) - reached
    core_coauthors = set().union(*(works[index].coauthors for index in seeds)) if seeds else set()
    root_families = set().union(*(
        semantic_families_for_work(works[index], config) for index in seeds
    )) if seeds else set()
    known_institutions = set(career_units)
    if phd_unit:
        known_institutions.add(phd_unit)
    professor_token = anonymized_token(professor["professor_uid"])
    decisions: list[Decision] = []

    for index, work in enumerate(works):
        is_seed = index in seeds
        core_shared = len(work.coauthors & core_coauthors)
        core_connected = core_shared > 0 or is_seed
        department_compatible = _work_department(professor["subject"], work)
        # a lineage match names the researcher's own school (anchored on verified works)
        institution_raw_match = bool(work.institutions & known_institutions) or any(
            work.anchor_flags.get(key, False)
            for key in ("phd_institution", "current_institution", "faculty_chain")
        ) or work.department_lineage is True
        institution_connected = institution_raw_match and (
            department_compatible is True
            or (
                department_compatible is None
                and _subject_compatible(professor["subject"], work.field_name, config)
            )
        )
        topic_similarity = cosine(vectors[index], root_centroid) if root_centroid else 0.0
        semantic_families = semantic_families_for_work(work, config)
        semantic_bridge_connected = bool(semantic_families & root_families)
        topic_connected = (
            topic_similarity >= float(config["topic_similarity_keep"])
            or semantic_bridge_connected
        )
        topic_far = topic_similarity < float(config["topic_similarity_far"])
        path_connected = index in reached
        orcid_exact = bool(work.anchor_flags.get("orcid_exact"))
        verified_seed = seed_source == "doctoral_institution"
        strong_field_conflict = _field_conflict(professor["subject"], work, config)
        # One shared coauthor ID into another field with a far topic is the signature of a
        # merged common-name coauthor ID, not of collaboration: it may not keep the work, and
        # being so close to the researcher it may not auto-drop it either (review).
        core_discounted = (
            not is_seed and core_shared == 1 and not institution_connected
            and topic_far and strong_field_conflict
        )
        if core_discounted:
            core_connected = False
        weak_path = index in weakly_reached
        before_window = (
            doctoral_start is not None
            and work.publication_year is not None
            and work.publication_year < doctoral_start
        )
        before_debut_unlinked = (
            debut_year is not None
            and work.publication_year is not None
            and work.publication_year < debut_year
            and not core_connected and not institution_connected and not path_connected
        )
        negative_signature = (
            not core_connected and not institution_connected and topic_far and not path_connected
        )
        # the department under its official name of that year is evidence beyond the school
        independent_positive = sum((
            core_connected, institution_connected, topic_connected, path_connected,
            work.department_lineage is True,
        ))
        orcid_only = orcid_exact and independent_positive == 0
        reasons: list[str] = []
        score = 0
        if is_seed:
            score += 8; reasons.append("doctoral_debut_seed:+8")
        if core_connected:
            score += 3; reasons.append("core_coauthor_connected:+3")
        else:
            reasons.append("no_core_coauthor_connection:-3")
        if institution_connected:
            score += 3; reasons.append("career_institution_connected:+3")
        else:
            reasons.append("no_career_institution_connection:-3")
        if work.department_lineage is True:
            reasons.append("department_lineage_match:" + "|".join(work.department_lineage_names))
        elif work.department_lineage is False:
            reasons.append("department_lineage_conflict:" + "|".join(work.department_lineage_names))
        if department_compatible is False:
            score -= 4; reasons.append("department_conflict:-4")
        elif department_compatible is True:
            score += 1; reasons.append("department_compatible:+1")
        if topic_connected:
            score += 2; reasons.append("topic_embedding_close:+2")
        elif topic_far:
            score -= 3; reasons.append("topic_embedding_far:-3")
        else:
            reasons.append("topic_embedding_borderline:0")
        if semantic_bridge_connected:
            reasons.append("semantic_family_bridge")
        if path_connected:
            score += 3; reasons.append("verified_cluster_path:+3")
        else:
            reasons.append("no_verified_cluster_path:-3")
        if core_discounted:
            reasons.append("single_coauthor_cross_field_discounted")
        if weak_path:
            reasons.append("path_only_via_single_cross_field_coauthor")
        if orcid_exact:
            score += 1; reasons.append("orcid_exact_nonabsolute:+1")
        if orcid_only:
            reasons.append("orcid_only_without_independent_evidence")
        if not verified_seed:
            reasons.append("doctoral_institution_seed_unavailable:review_required")
        if strong_field_conflict:
            reasons.append("subject_or_department_conflict")
        if before_window:
            score -= 20; reasons.append("before_phd_minus_5_hard_gate:-20")
        elif before_debut_unlinked:
            score -= 10; reasons.append("before_verified_debut_without_path:-10")

        if before_window or (
            before_debut_unlinked and verified_seed and not core_discounted and not weak_path
        ):
            decision, confidence = "namesake_paper", "high"
        elif is_seed:
            decision, confidence = "true_paper", "high"
        elif (
            negative_signature and verified_seed and strong_field_conflict
            and not core_discounted and not weak_path
        ):
            decision, confidence = "namesake_paper", "high"
        elif path_connected and (core_connected or institution_connected):
            decision, confidence = "true_paper", "high"
        elif independent_positive >= 2:
            decision, confidence = "true_paper", "medium"
        elif not core_connected and not institution_connected and not path_connected:
            decision = "namesake_paper"
            confidence = "medium" if (topic_far or before_debut_unlinked) else "low"
        elif work.prior_decision == "duplicate_drop_candidate":
            decision, confidence = "namesake_paper", "low"
        else:
            decision, confidence = "true_paper", "low"

        if decision == "namesake_paper" and confidence in config["auto_drop_confidence"]:
            action = "drop"
        elif decision == "true_paper" and confidence in config["auto_keep_confidence"]:
            action = "keep"
        else:
            action = "review"
        decisions.append(Decision(
            professor_uid=work.professor_uid,
            professor_token=professor_token,
            work_id=work.work_id,
            publication_year=work.publication_year,
            publication_date=work.publication_date,
            title=work.title,
            topic_name=work.topic_name,
            field_name=work.field_name,
            domain_name=work.domain_name,
            decision=decision,
            confidence=confidence,
            recommended_action=action,
            score=score,
            debut_year=debut_year,
            is_seed=is_seed,
            core_coauthor_connected=core_connected,
            institution_connected=institution_connected,
            department_compatible=department_compatible,
            topic_similarity=round(topic_similarity, 6),
            semantic_families=sorted(semantic_families),
            semantic_bridge_connected=semantic_bridge_connected,
            graph_path_connected=path_connected,
            orcid_exact=orcid_exact,
            orcid_only=orcid_only,
            prior_decision=work.prior_decision,
            reasons=reasons,
            department_lineage=work.department_lineage,
        ))

    counts = Counter((decision.decision, decision.confidence) for decision in decisions)
    summary = {
        "professor_uid": professor["professor_uid"],
        "professor_token": professor_token,
        "name": professor["name"],
        "subject": professor["subject"],
        "openalex_id": professor["openalex_id"],
        "phd_year": professor["phd_year"],
        "doctoral_start_year": doctoral_start,
        "debut_year": debut_year,
        "seed_source": seed_source,
        "seed_work_ids": [works[index].work_id for index in sorted(seeds)],
        "paper_count": len(decisions),
        "true_paper_count": sum(d.decision == "true_paper" for d in decisions),
        "namesake_paper_count": sum(d.decision == "namesake_paper" for d in decisions),
        "auto_drop_count": sum(d.recommended_action == "drop" for d in decisions),
        "review_count": sum(d.recommended_action == "review" for d in decisions),
        "confidence_counts": {f"{key[0]}:{key[1]}": value for key, value in sorted(counts.items())},
    }
    return decisions, summary


LINEAGE_ANCHOR_WEIGHT = {"roster": 2, "seed": 2, "high_keep": 1}
LINEAGE_MIN_SUPPORT = 2


def lineage_observations(works: list[Work], decisions: list[Decision]) -> list[tuple[str, str, int, str, str]]:
    """(institution, unit label, year, source, work_id) of works that pass 1 verified: the
    doctoral seed or high-confidence true papers."""
    by_id = {work.work_id: work for work in works}
    observations = []
    for decision in decisions:
        if decision.is_seed:
            source = "seed"
        elif decision.decision == "true_paper" and decision.confidence == "high":
            source = "high_keep"
        else:
            continue
        work = by_id[decision.work_id]
        for institution in sorted(work.institution_names):
            for label in sorted(work.unit_labels):
                observations.append((institution, label, work.publication_year, source, work.work_id))
    return observations


def classify_with_department_history(
    professor: sqlite3.Row | dict[str, Any],
    works: list[Work],
    phd_unit: str | None,
    career_units: set[str],
    config: dict[str, Any],
    history: DepartmentHistory | None,
    roster_departments: Iterable[tuple[str, str, int]] = (),
) -> tuple[list[Decision], dict[str, Any]]:
    """Two passes. Pass 1 is the plain classification. Its verified works (and any roster
    record) anchor the researcher's departments in the official lineage of Korean
    universities; pass 2 reclassifies with each work's lineage evidence.

    An anchor needs support weight >= 2: a roster record or the doctoral seed alone, or two
    high-confidence works, so one stray paper cannot define the department."""
    for work in works:
        work.department_lineage, work.department_lineage_names = None, []
    decisions, summary = classify_professor(professor, works, phd_unit, career_units, config)
    if history is None or not works:
        return decisions, summary
    support: dict[tuple[str, str], int] = Counter()
    sources: dict[tuple[str, str], set[str]] = defaultdict(set)
    candidates = [(i, d, y, "roster", f"roster:{n}") for n, (i, d, y) in enumerate(roster_departments)]
    candidates += lineage_observations(works, decisions)
    for institution, label, year, source, origin in candidates:
        single = build_lineage(history, [(institution, label, year)])
        for anchor in single.anchors:
            for name in anchor["departments"]:
                key = (anchor["school"], name)
                if origin not in sources[key]:
                    sources[key].add(origin)
                    support[key] += LINEAGE_ANCHOR_WEIGHT[source]
    accepted = [
        (institution, label, year) for institution, label, year, source, origin in candidates
        if any(
            support[(anchor["school"], name)] >= LINEAGE_MIN_SUPPORT
            for anchor in build_lineage(history, [(institution, label, year)]).anchors
            for name in anchor["departments"]
        )
    ]
    lineage = build_lineage(history, accepted)
    if lineage.is_empty():
        summary["department_anchors"] = []
        return decisions, summary
    for work in works:
        work.department_lineage, work.department_lineage_names = department_evidence(
            history, lineage, work.institution_names, work.unit_labels, work.publication_year
        )
    decisions, summary = classify_professor(professor, works, phd_unit, career_units, config)
    summary["department_anchors"] = sorted(
        {(a["school"], name) for a in lineage.anchors for name in a["departments"]}
    )
    return decisions, summary


class OutputWriter:
    def __init__(self, output_dir: Path, manifest: dict[str, Any]):
        self.output_dir = output_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        self.paths = {
            "all": output_dir / "paper_identity_decisions.jsonl",
            "true": output_dir / "true_papers.jsonl",
            "namesake": output_dir / "namesake_papers.jsonl",
            "review": output_dir / "review_queue.jsonl",
            "summary": output_dir / "professor_identity_summary.jsonl",
        }
        self.streams = {key: path.open("w", encoding="utf-8") for key, path in self.paths.items()}
        self.database_path = output_dir / "identity_decisions.sqlite"
        if self.database_path.exists():
            self.database_path.unlink()
        self.database = sqlite3.connect(self.database_path)
        self.database.executescript("""
          PRAGMA journal_mode=WAL;
          CREATE TABLE run_manifest(key TEXT PRIMARY KEY,value_json TEXT NOT NULL);
          CREATE TABLE professor_summary(
            professor_uid TEXT PRIMARY KEY,professor_token TEXT NOT NULL,name TEXT NOT NULL,
            subject TEXT NOT NULL,openalex_id TEXT,phd_year INTEGER,doctoral_start_year INTEGER,
            debut_year INTEGER,seed_source TEXT NOT NULL,seed_work_ids_json TEXT NOT NULL,
            paper_count INTEGER NOT NULL,true_paper_count INTEGER NOT NULL,
            namesake_paper_count INTEGER NOT NULL,auto_drop_count INTEGER NOT NULL,
            review_count INTEGER NOT NULL,confidence_counts_json TEXT NOT NULL
          );
          CREATE TABLE work_decision(
            professor_uid TEXT NOT NULL,professor_token TEXT NOT NULL,work_id TEXT NOT NULL,
            publication_year INTEGER,publication_date TEXT,title TEXT,topic_name TEXT,
            field_name TEXT,domain_name TEXT,decision TEXT NOT NULL,confidence TEXT NOT NULL,
            recommended_action TEXT NOT NULL,score INTEGER NOT NULL,debut_year INTEGER,
            is_seed INTEGER NOT NULL,core_coauthor_connected INTEGER NOT NULL,
            institution_connected INTEGER NOT NULL,topic_similarity REAL NOT NULL,
            department_compatible INTEGER,
            semantic_families_json TEXT NOT NULL,semantic_bridge_connected INTEGER NOT NULL,
            graph_path_connected INTEGER NOT NULL,orcid_exact INTEGER NOT NULL,
            orcid_only INTEGER NOT NULL,prior_decision TEXT NOT NULL,reasons_json TEXT NOT NULL,
            department_lineage INTEGER,
            PRIMARY KEY(professor_uid,work_id)
          );
          CREATE INDEX idx_decision_action ON work_decision(recommended_action,confidence);
          CREATE INDEX idx_decision_prof_year ON work_decision(professor_uid,publication_year);
        """)
        self.database.executemany(
            "INSERT INTO run_manifest(key,value_json) VALUES(?,?)",
            ((key, stable_json(value)) for key, value in manifest.items()),
        )

    def write(self, decisions: list[Decision], summary: dict[str, Any]) -> None:
        summary_line = stable_json(summary) + "\n"
        self.streams["summary"].write(summary_line)
        self.database.execute(
            """INSERT INTO professor_summary VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                summary["professor_uid"], summary["professor_token"], summary["name"],
                summary["subject"], summary["openalex_id"], summary["phd_year"],
                summary["doctoral_start_year"], summary["debut_year"], summary["seed_source"],
                stable_json(summary["seed_work_ids"]), summary["paper_count"],
                summary["true_paper_count"], summary["namesake_paper_count"],
                summary["auto_drop_count"], summary["review_count"],
                stable_json(summary["confidence_counts"]),
            ),
        )
        for decision in decisions:
            record = decision.as_dict()
            line = stable_json(record) + "\n"
            self.streams["all"].write(line)
            self.streams["true" if decision.decision == "true_paper" else "namesake"].write(line)
            if decision.recommended_action == "review":
                self.streams["review"].write(line)
            self.database.execute(
                """INSERT INTO work_decision VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    decision.professor_uid, decision.professor_token, decision.work_id,
                    decision.publication_year, decision.publication_date, decision.title,
                    decision.topic_name, decision.field_name, decision.domain_name,
                    decision.decision, decision.confidence, decision.recommended_action,
                    decision.score, decision.debut_year, int(decision.is_seed),
                    int(decision.core_coauthor_connected), int(decision.institution_connected),
                    decision.topic_similarity,
                    None if decision.department_compatible is None else int(decision.department_compatible),
                    stable_json(decision.semantic_families),
                    int(decision.semantic_bridge_connected),
                    int(decision.graph_path_connected),
                    int(decision.orcid_exact), int(decision.orcid_only), decision.prior_decision,
                    stable_json(decision.reasons),
                    None if decision.department_lineage is None else int(decision.department_lineage),
                ),
            )

    def close(self) -> None:
        self.database.commit()
        self.database.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.database.close()
        for stream in self.streams.values():
            stream.close()


def load_roster_departments(connection: sqlite3.Connection, professor_uid: str) -> list[tuple[str, str, int]]:
    """Optional table professor_departments(professor_uid, institution_name, department, year):
    official roster records of a researcher's department (e.g. 대학알리미 faculty lists)."""
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='professor_departments'"
    ).fetchone()
    if not exists:
        return []
    return [
        (row[0], row[1], row[2]) for row in connection.execute(
            """SELECT institution_name,department,year FROM professor_departments
               WHERE professor_uid=? AND institution_name IS NOT NULL AND department IS NOT NULL
                 AND year IS NOT NULL ORDER BY year,institution_name,department""",
            (professor_uid,),
        )
    ]


def load_professor_evidence(
    connection: sqlite3.Connection, professor_uid: str
) -> tuple[list[Work], str | None, set[str]]:
    phd = connection.execute(
        """SELECT institution_unit_id FROM education
           WHERE professor_uid=? AND degree_level='phd'
           ORDER BY confidence='high' DESC,education_id LIMIT 1""",
        (professor_uid,),
    ).fetchone()
    phd_unit = phd[0] if phd else None
    career_units = {
        row[0] for row in connection.execute(
            """SELECT DISTINCT institution_unit_id FROM career_positions_v2
               WHERE professor_uid=? AND institution_unit_id IS NOT NULL""",
            (professor_uid,),
        )
    }
    affiliation_rows: dict[str, dict[str, set[str]]] = defaultdict(
        lambda: {"ids": set(), "names": set(), "units": set()}
    )
    for row in connection.execute(
        """SELECT work_id,institution_unit_id,institution_name,unit_label
           FROM raw_affiliation_units WHERE professor_uid=?""",
        (professor_uid,),
    ):
        if row["institution_unit_id"]:
            affiliation_rows[row["work_id"]]["ids"].add(row["institution_unit_id"])
        if row["institution_name"]:
            affiliation_rows[row["work_id"]]["names"].add(row["institution_name"])
        if row["unit_label"]:
            affiliation_rows[row["work_id"]]["units"].add(row["unit_label"])
    works = []
    for row in connection.execute(
        """SELECT professor_uid,work_id,publication_year,publication_date,title,raw_orcid,
                  topic_id,topic_name,subfield_name,field_name,domain_name,
                  identity_decision,duplicate_candidate_score,anchor_flags_json,coauthor_ids_json
           FROM work_authorship_evidence WHERE professor_uid=?
           ORDER BY publication_year,publication_date,work_id""",
        (professor_uid,),
    ):
        evidence = affiliation_rows.get(
            row["work_id"], {"ids": set(), "names": set(), "units": set()}
        )
        works.append(Work(
            professor_uid=row["professor_uid"], work_id=row["work_id"],
            publication_year=row["publication_year"], publication_date=row["publication_date"],
            title=row["title"], raw_orcid=row["raw_orcid"], topic_id=row["topic_id"],
            topic_name=row["topic_name"], subfield_name=row["subfield_name"],
            field_name=row["field_name"], domain_name=row["domain_name"],
            prior_decision=row["identity_decision"], prior_score=row["duplicate_candidate_score"],
            anchor_flags=parse_json(row["anchor_flags_json"], {}),
            coauthors=set(parse_json(row["coauthor_ids_json"], [])),
            institutions=set(evidence["ids"]), institution_names=set(evidence["names"]),
            unit_labels=set(evidence["units"]),
        ))
    return works, phd_unit, career_units


def run_classification(
    database_path: Path,
    output_dir: Path,
    config_path: Path,
    professor_uid: str | None = None,
    openalex_id: str | None = None,
    limit: int | None = None,
    with_works_only: bool = False,
    department_history: Path | None = None,
) -> dict[str, Any]:
    if professor_uid and openalex_id:
        raise ValueError("Use only one of professor_uid and openalex_id")
    normalized_openalex_id = (
        normalize_openalex_author_id(openalex_id) if openalex_id else None
    )
    config = load_json(config_path)
    history = None
    history_manifest: dict[str, Any] | None = None
    if department_history:
        history = DepartmentHistory(department_history)
        history.load_all_names()
        manifest_path = Path(department_history) / "manifest.json"
        source = load_json(manifest_path) if manifest_path.exists() else {}
        history_manifest = {
            "path": str(Path(department_history).resolve()),
            "index_sha256_12": history.fingerprint,
            "data_version": source.get("data_version"),
            "coverage_years": (source.get("source") or {}).get("coverage_years"),
        }
    generated_at = datetime.now(timezone.utc).isoformat()
    manifest = {
        "library_version": __version__, "schema_version": config["schema_version"],
        "generated_at": generated_at, "source_database": str(database_path.resolve()),
        "source_database_sha256": source_fingerprint(database_path), "config": config,
        "selector": {
            "professor_uid": professor_uid,
            "openalex_id": normalized_openalex_id,
        },
        "privacy": "Outputs are private; Git ignores outputs/. External adjudicators receive anonymized evidence only.",
        "professor_token_scheme": token_scheme(),
        "department_history": history_manifest,
    }
    writer = OutputWriter(output_dir, manifest)
    totals: Counter[str] = Counter()
    with connect_read_only(database_path) as connection:
        query = "SELECT professor_uid,name,subject,openalex_id,phd_year FROM professors"
        params: tuple[Any, ...] = ()
        if professor_uid:
            query += " WHERE professor_uid=?"
            params = (professor_uid,)
        elif with_works_only:
            query += (
                " WHERE EXISTS(SELECT 1 FROM work_authorship_evidence w "
                "WHERE w.professor_uid=professors.professor_uid)"
            )
        query += " ORDER BY professor_uid"
        professors = list(connection.execute(query, params))
        if normalized_openalex_id:
            professors = [
                professor for professor in professors
                if normalized_openalex_id in openalex_author_ids(professor["openalex_id"])
            ]
            if not professors:
                raise ValueError(
                    f"OpenAlex author ID {normalized_openalex_id} was not found in professors.openalex_id"
                )
        for professor_index, professor in enumerate(professors):
            if limit is not None and professor_index >= limit:
                break
            works, phd_unit, career_units = load_professor_evidence(
                connection, professor["professor_uid"]
            )
            decisions, summary = classify_with_department_history(
                professor, works, phd_unit, career_units, config, history,
                load_roster_departments(connection, professor["professor_uid"]) if history else (),
            )
            totals["department_anchored"] += bool(summary.get("department_anchors"))
            writer.write(decisions, summary)
            totals["professors"] += 1
            totals["works"] += len(decisions)
            totals["true_papers"] += summary.get("true_paper_count", 0)
            totals["namesake_papers"] += summary.get("namesake_paper_count", 0)
            totals["auto_drop"] += summary.get("auto_drop_count", 0)
            totals["review"] += summary.get("review_count", 0)
    writer.close()
    result = {**manifest, "totals": dict(totals)}
    (output_dir / "run_manifest.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result
