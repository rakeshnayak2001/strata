"""Golden datasets: questions with expected answers and expected sources.

A dataset is a JSON file in `evals/datasets/`. Expected sources are written
the way a person would cite them ("Article 21"), not as chunk ids, so the
same dataset scores any chunking strategy. `metrics.SourceMatcher` decides
whether a retrieved chunk counts as one of those sources.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

CaseType = Literal["keyword", "paraphrase", "multi", "unanswerable"]


def _find_root() -> Path:
    """The directory holding `evals/` and `data/`: STRATA_ROOT if set, else the
    nearest parent that has `evals/datasets` (the repository root in a checkout,
    /app in the Docker image)."""
    if env := os.environ.get("STRATA_ROOT"):
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        if (parent / "evals" / "datasets").is_dir():
            return parent
    return Path.cwd()


REPO_ROOT = _find_root()
DATASETS_DIR = REPO_ROOT / "evals" / "datasets"
REPORTS_DIR = REPO_ROOT / "evals" / "reports"


class GoldenCase(BaseModel):
    id: str
    type: CaseType
    question: str
    expected_sources: list[str] = Field(default_factory=list)
    # None for unanswerable cases: the right answer is an abstention.
    expected_answer: str | None = None

    @property
    def answerable(self) -> bool:
        return bool(self.expected_sources)


class GoldenSet(BaseModel):
    name: str
    description: str = ""
    # Directory of the documents the set was written against (repo-relative).
    corpus: str
    cases: list[GoldenCase]

    @property
    def corpus_dir(self) -> Path:
        return REPO_ROOT / self.corpus

    def subset(self, limit: int | None = None, types: list[str] | None = None) -> GoldenSet:
        """Filter by type, then take `limit` cases round-robin across types, so a
        small CI subset still has multi-part and unanswerable questions."""
        cases = [c for c in self.cases if not types or c.type in types]
        if limit and limit < len(cases):
            groups: dict[str, list[GoldenCase]] = {}
            for case in cases:
                groups.setdefault(case.type, []).append(case)
            picked: list[GoldenCase] = []
            while len(picked) < limit:
                for group in groups.values():
                    if group and len(picked) < limit:
                        picked.append(group.pop(0))
            order = {c.id: i for i, c in enumerate(self.cases)}
            cases = sorted(picked, key=lambda c: order[c.id])
        return self.model_copy(update={"cases": cases})


def load_dataset(name_or_path: str) -> GoldenSet:
    """Load `evals/datasets/<name>.json`, or a JSON file at an explicit path."""
    path = Path(name_or_path)
    if not path.suffix:
        path = DATASETS_DIR / f"{name_or_path}.json"
    golden = GoldenSet.model_validate_json(path.read_text(encoding="utf-8"))
    ids = [c.id for c in golden.cases]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: case ids must be unique")
    return golden
