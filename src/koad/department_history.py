"""Department lineage of Korean universities as identity evidence.

Source: the static data API of korea-university-department-evolution (대학알리미 "학교별
학부(과) 리스트" 2014–2026), i.e. a checkout or build output holding

    alluvial/<school>.json      yearly department nodes and continuity / merge / split /
                                rename links (docs/SCHEMA.md of that repository)
    alluvial-en/_index.json     school list with English names and aliases
    alluvial-en/<school>.json   official English names, colleges and codes per node

A researcher's department is anchored once (from verified works or an explicit roster
record) and expanded to its lineage: the anchor nodes, their ancestors and their
descendants. A work at the same school is then compared with the department names that
were valid in its publication year:

    match     a unit label names a department of the lineage (in Korean or English,
              under the name it had at that time) -> identity evidence
    conflict  no label names the lineage, and a label names another official department of
              the school in a different 대계열 (broad field) at that time -> namesake evidence
    None      no anchor at that school, no recognizable label, or outside coverage

Standard library only. Public institutional data; nothing about any person is stored here.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

PUBLICATION_LAG = 2      # a paper may carry the department name of up to 2 years earlier
EARLY_NAME = 1           # ... or the name of the following year (renames announced early)
EN_UNRESOLVED = 4        # alluvial-en label match method "unresolved": English name unusable

_EN_UNIT_PREFIX = re.compile(
    r"^(?:the\s+)?(?:(?:graduate\s+)?(?:department|dept|school|division|faculty|college|"
    r"program|programme|major|track|section)s?\.?\s*(?:of|in|for)?\s+)+"
)
_EN_STOP = re.compile(r"\b(?:the|of|and|in|for)\b|&")
_EN_UNIT_SUFFIX = re.compile(r"\s+(?:department|dept|program|programme|major|division)\.?$")
# unit suffixes only: '학' stays, so 화학과 -> 화학 (not 화) and matches 화학전공 -> 화학
_KO_SUFFIX = re.compile(r"(?:과정|전공|트랙|과|부)$")
_PAREN = re.compile(r"[\(\[（].*?[\)\]）]")
_DEPARTMENT_HINT = re.compile(r"(?i)\b(?:department|dept|school|division|faculty|program|major)\b|학과|학부|전공")


def _nfkc(text: str | None) -> str:
    return unicodedata.normalize("NFKC", text or "").casefold().strip()


def department_keys(label: str | None) -> set[str]:
    """Comparable keys of a department name, Korean or English.

    'Department of Physics' -> {'en:physics'}; '물리학과' -> {'ko:물리학', 'ko:물리'};
    '화학과' and '화학전공' -> {'ko:화학'};
    'Dept. of Physics & Astronomy' -> {'en:physics astronomy'}; campus or track notes in
    parentheses are ignored."""
    text = _PAREN.sub(" ", _nfkc(label))
    text = re.sub(r"\s+", " ", text).strip(" ,.;")
    if not text:
        return set()
    keys: set[str] = set()
    if re.search(r"[가-힣]", text):
        core = re.sub(r"[^0-9a-z가-힣]", "", text)
        while _KO_SUFFIX.search(core) and len(core) > 2:
            core = _KO_SUFFIX.sub("", core)
        if core:
            keys.add(f"ko:{core}")
            if core.endswith("학") and len(core) >= 3:
                keys.add(f"ko:{core[:-1]}")       # 물리학 ~ 물리 (물리학과 / 물리전공)
    else:
        core = _EN_UNIT_SUFFIX.sub("", _EN_UNIT_PREFIX.sub("", text))
        core = re.sub(r"[^a-z0-9& ]", " ", core)
        core = re.sub(r"\s+", " ", _EN_STOP.sub(" ", core)).strip()
        if core:
            keys.add(f"en:{core}")
    return keys


def department_segments(raw_affiliation: str | None) -> list[str]:
    """Department-like segments of a raw affiliation string (comma separated)."""
    return [
        segment.strip() for segment in re.split(r"[,;]", raw_affiliation or "")
        if segment.strip() and _DEPARTMENT_HINT.search(segment)
    ]


def _school_key(name: str | None) -> str:
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    if not text.strip():
        text = _nfkc(name)
    text = _PAREN.sub(" ", text)
    text = re.sub(r"\b(?:the|of|campus)\b", " ", text)
    return re.sub(r"[^0-9a-z가-힣]+", "", text)


@dataclass(slots=True)
class Node:
    year: int
    name_ko: str
    sub: str | None
    broad: str | None
    names_en: set[str] = field(default_factory=set)
    keys: set[str] = field(default_factory=set)


@dataclass(slots=True)
class School:
    name: str
    years: tuple[int, int]
    nodes: list[Node]
    parents: dict[int, set[int]]
    children: dict[int, set[int]]
    by_year_key: dict[tuple[int, str], set[int]]

    def lineage(self, anchors: Iterable[int]) -> set[int]:
        """Anchors, their ancestors and their descendants (never siblings: a merged 학부's
        other predecessors are not the researcher's department)."""
        anchors = set(anchors)
        result = set(anchors)
        for edges in (self.parents, self.children):
            stack = list(anchors)
            while stack:
                for other in edges.get(stack.pop(), ()):
                    if other not in result:
                        result.add(other)
                        stack.append(other)
        return result

    def nodes_named(self, label: str, year: int | None, exact_year_only: bool = False) -> set[int]:
        """Nodes whose name (Korean or English) matches the label around the given year.
        Before the coverage starts, the earliest names stand in when exact_year_only is false."""
        keys = department_keys(label)
        if not keys or year is None:
            return set()
        first, last = self.years
        window = range(year - PUBLICATION_LAG, year + EARLY_NAME + 1)
        years = [y for y in window if first <= y <= last]
        if not years and not exact_year_only:
            years = [first] if year < first else [last]
        return {index for y in years for key in keys for index in self.by_year_key.get((y, key), ())}

    def covers(self, year: int | None) -> bool:
        first, last = self.years
        return year is not None and first - EARLY_NAME <= year <= last + PUBLICATION_LAG


class DepartmentHistory:
    """Lazy reader of the department-evolution static data API."""

    def __init__(self, root: Path):
        self.root = Path(root)
        index_path = self.root / "alluvial-en" / "_index.json"
        if not index_path.exists():
            raise FileNotFoundError(f"department history index not found: {index_path}")
        index = json.loads(index_path.read_text(encoding="utf-8"))
        self.years = tuple(index.get("years") or (2014, 2026))
        self._entries = {entry["school"]: entry for entry in index["schools"]}
        self._by_name: dict[str, set[str]] = defaultdict(set)
        for entry in index["schools"]:
            for name in (entry["school"], entry.get("name"), *(entry.get("aliases") or [])):
                if name:
                    self._by_name[_school_key(name)].add(entry["school"])
        self._cache: dict[str, School] = {}
        self.fingerprint = hashlib.sha256(index_path.read_bytes()).hexdigest()[:12]

    def schools_for(self, institution_name: str | None) -> set[str]:
        """Schools whose Korean name, English name or alias is this institution name.
        English names of absorbed schools resolve through the per-school files."""
        return set(self._by_name.get(_school_key(institution_name), ()))

    def school(self, name: str) -> School | None:
        if name in self._cache:
            return self._cache[name]
        entry = self._entries.get(name)
        if not entry:
            return None
        graph = json.loads((self.root / entry["graph"]).read_text(encoding="utf-8"))
        english_path = self.root / entry["file"]
        english = json.loads(english_path.read_text(encoding="utf-8")) if english_path.exists() else {}
        nodes = [Node(year=n[0], name_ko=n[1], sub=n[2], broad=n[3]) for n in graph["nodes"]]
        labels = english.get("labels") or []
        for year, node, label_id, *_ in english.get("rows") or []:
            if node is None or label_id is None or not (0 <= node < len(nodes)):
                continue
            label = labels[label_id]
            if label[1] and label[2] != EN_UNRESOLVED:
                nodes[node].names_en.add(label[1])
            # absorbed schools keep their own English names (bands)
            if label[5]:
                self._by_name[_school_key(label[5])].add(name)
            if label[4]:
                self._by_name[_school_key(label[4])].add(name)
        parents: dict[int, set[int]] = defaultdict(set)
        children: dict[int, set[int]] = defaultdict(set)
        for source, target, *_ in graph["links"]:
            children[source].add(target)
            parents[target].add(source)
        by_year_key: dict[tuple[int, str], set[int]] = defaultdict(set)
        for index, node in enumerate(nodes):
            node.keys = department_keys(node.name_ko).union(*(department_keys(n) for n in node.names_en))
            for key in node.keys:
                by_year_key[(node.year, key)].add(index)
        years = graph.get("years") or list(self.years)
        school = School(name, (min(years), max(years)), nodes, dict(parents), dict(children), dict(by_year_key))
        self._cache[name] = school
        return school

    def load_all_names(self) -> None:
        """Read every school once so absorbed schools' English names resolve."""
        for name in self._entries:
            self.school(name)


# --------------------------------------------------------------------------- researcher lineage
@dataclass(slots=True)
class Lineage:
    """The researcher's department lineage, per school."""
    nodes: dict[str, set[int]] = field(default_factory=dict)
    anchors: list[dict] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not any(self.nodes.values())


def build_lineage(history: DepartmentHistory, observations: Iterable[tuple[str, str, int]]) -> Lineage:
    """observations: (institution name, department label, year) known to be the researcher's
    (verified works or a roster). Each that names an official department becomes an anchor."""
    anchors: dict[str, set[int]] = defaultdict(set)
    record = []
    for institution, label, year in observations:
        for school_name in sorted(history.schools_for(institution)):
            school = history.school(school_name)
            matched = school.nodes_named(label, year) if school else set()
            if matched:
                anchors[school_name] |= matched
                record.append({"school": school_name, "label": label, "year": year,
                               "departments": sorted({school.nodes[i].name_ko for i in matched})})
    lineage = Lineage(anchors=record)
    for school_name, nodes in anchors.items():
        lineage.nodes[school_name] = history.school(school_name).lineage(nodes)
    return lineage


def department_evidence(
    history: DepartmentHistory, lineage: Lineage, institution_names: Iterable[str],
    unit_labels: Iterable[str], year: int | None,
) -> tuple[bool | None, list[str]]:
    """True (lineage match), False (an official department of another broad field at the same
    school and time) or None, with the department names that decided it."""
    labels = [label for label in unit_labels if label]
    if lineage.is_empty() or not labels or year is None:
        return None, []
    conflicts: list[str] = []
    for institution in institution_names:
        for school_name in sorted(history.schools_for(institution)):
            family = lineage.nodes.get(school_name)
            school = history.school(school_name) if family else None
            if not school:
                continue
            family_broads = {school.nodes[i].broad for i in family if school.nodes[i].broad}
            outside: set[int] = set()
            for label in labels:
                named = school.nodes_named(label, year)
                if named & family:
                    return True, sorted({school.nodes[i].name_ko for i in named & family})
                # conflicts only inside the coverage years, under that year's official names;
                # unrecognized labels (institutes, centers) are neutral
                if school.covers(year):
                    outside |= school.nodes_named(label, year, exact_year_only=True)
            # another 대계열 only: within one (math beside physics in a 수학물리학부, a joint
            # appointment in chemistry) the lineage cannot tell a namesake from a colleague
            if outside and not {school.nodes[i].broad for i in outside} & family_broads:
                conflicts += sorted({school.nodes[i].name_ko for i in outside})
    return (False, conflicts) if conflicts else (None, [])
