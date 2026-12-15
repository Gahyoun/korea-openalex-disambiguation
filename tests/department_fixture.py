"""A fictional university's department lineage in the department-evolution data format."""
from __future__ import annotations

import json
from pathlib import Path

YEARS = list(range(2014, 2022))
SCHOOL, SCHOOL_EN = "한빛대학교", "Hanbit University"
# (Korean name, English name, 소계열, 대계열, first year, last year)
DEPARTMENTS = [
    ("물리학과", "Physics", "물리학", "자연과학", 2014, 2019),
    ("에너지과학과", "Energy Science", "물리학", "자연과학", 2020, 2021),   # renamed 2020
    ("수학과", "Mathematics", "수학", "자연과학", 2014, 2021),
    ("스마트모빌리티공학과", "Smart Mobility Engineering", "기계공학", "공학", 2014, 2021),
]


def write_fixture(root: Path) -> Path:
    nodes, rows, labels, links, index = [], [], [], [], {}
    for ko, en, sub, broad, first, last in DEPARTMENTS:
        labels.append([ko, en, 0, None, SCHOOL, SCHOOL_EN, broad, sub, "본교", "주간", "x", "x", "1", str(len(labels))])
        for year in range(first, last + 1):
            index[(ko, year)] = len(nodes)
            rows.append([year, len(nodes), len(labels) - 1, "기존", 1, 0])
            nodes.append([year, ko, sub, broad, 1, 0, [], 0, None, None])
    for (ko, year), node in index.items():
        if (ko, year + 1) in index:
            links.append([node, index[(ko, year + 1)], 0, 0, 0])
    links.append([index[("물리학과", 2019)], index[("에너지과학과", 2020)], 3, 0, 0])
    (root / "alluvial").mkdir(parents=True, exist_ok=True)
    (root / "alluvial-en").mkdir(parents=True, exist_ok=True)
    (root / "alluvial" / f"{SCHOOL}.json").write_text(json.dumps(
        {"school": SCHOOL, "years": YEARS, "nodes": nodes, "links": links, "deaths": {}, "bands": []},
        ensure_ascii=False), encoding="utf-8")
    (root / "alluvial-en" / f"{SCHOOL}.json").write_text(json.dumps(
        {"school": SCHOOL, "labels": labels, "rows": rows, "changes": [], "bands": [], "evidence": []},
        ensure_ascii=False), encoding="utf-8")
    (root / "alluvial-en" / "_index.json").write_text(json.dumps({"years": YEARS, "schools": [
        {"school": SCHOOL, "name": SCHOOL_EN, "graph": f"alluvial/{SCHOOL}.json",
         "file": f"alluvial-en/{SCHOOL}.json", "aliases": []}]}, ensure_ascii=False), encoding="utf-8")
    return root
