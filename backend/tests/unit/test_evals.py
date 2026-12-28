import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType

import pytest

EVALS = Path(__file__).parents[3] / "evals"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"evals_{name}", EVALS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # dataclasses look their module up while it is being executed
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runner = load("run")
retrieval = load("retrieval")


def citation(path: str, start: int, end: int, verified: bool = True) -> dict[str, object]:
    return {"path": path, "start_line": start, "end_line": end, "verified": verified}


def test_only_verified_citations_count_towards_recall() -> None:
    expected = [citation("a.py", 10, 20), citation("b.py", 1, 5)]

    result = runner.score(
        expected, [citation("a.py", 18, 30), citation("b.py", 1, 5, verified=False)]
    )

    assert result == {
        "citations": 2,
        "verified_citations": 1,
        "file_recall": 0.5,
        "line_recall": 0.5,
    }


def test_citing_the_right_file_at_the_wrong_lines() -> None:
    result = runner.score([citation("a.py", 10, 20)], [citation("a.py", 40, 50)])

    assert (result["file_recall"], result["line_recall"]) == (1.0, 0.0)


def test_the_dataset_has_ten_distinct_questions() -> None:
    dataset = json.loads((EVALS / "dataset.json").read_text(encoding="utf-8"))

    questions = dataset["questions"]
    assert len({q["id"] for q in questions}) == len(questions) == 10
    assert len(dataset["commit_sha"]) == 40
    for question in questions:
        assert question["expected"]
        assert all(1 <= e["start_line"] <= e["end_line"] for e in question["expected"])


EXPECTED = {"path": "a.py", "start_line": 100, "end_line": 120}


@pytest.mark.parametrize(
    ("line", "hit"), [(89, False), (90, True), (110, True), (130, True), (131, False)]
)
def test_a_match_counts_in_or_near_the_expected_lines(line: int, hit: bool) -> None:
    result = retrieval.score(EXPECTED, [retrieval.Match("a.py", line)])

    assert result["hit"] is hit
    assert result["file_hit"] is True


def test_the_same_lines_of_another_file_are_a_miss() -> None:
    result = retrieval.score(EXPECTED, [retrieval.Match("b.py", 110)])

    assert result == {"rank": None, "hit": False, "file_hit": False, "reciprocal_rank": 0.0}


def test_a_match_below_the_cutoff_only_counts_towards_the_rank() -> None:
    others = [retrieval.Match("b.py", 1)] * retrieval.K

    result = retrieval.score(EXPECTED, [*others, retrieval.Match("a.py", 100)])

    assert (result["rank"], result["hit"], result["file_hit"]) == (retrieval.K + 1, False, False)
    assert result["reciprocal_rank"] == 1 / (retrieval.K + 1)


def test_the_retrieval_dataset_is_balanced_and_well_formed() -> None:
    dataset = json.loads((EVALS / "retrieval_dataset.json").read_text(encoding="utf-8"))
    questions = [q for r in dataset["repositories"] for q in r["questions"]]

    assert all(len(r["commit_sha"]) == 40 for r in dataset["repositories"])
    assert len({q["id"] for q in questions}) == len(questions)
    assert Counter((q["split"], q["kind"]) for q in questions) == {
        ("heldout", "concept"): 18,
        ("heldout", "identifier"): 12,
        ("tune", "concept"): 12,
        ("tune", "identifier"): 6,
    }
    for question in questions:
        assert 2 <= len(question["query"]) <= 200  # what search_repository accepts
        assert 1 <= question["expected"]["start_line"] <= question["expected"]["end_line"]
        assert question["expected"]["anchor"]


def test_concept_questions_name_no_identifiers() -> None:
    dataset = json.loads((EVALS / "retrieval_dataset.json").read_text(encoding="utf-8"))

    for repository in dataset["repositories"]:
        for question in repository["questions"]:
            if question["kind"] == "concept":
                assert not re.search(r"[a-z][A-Z]|[_()`]", question["query"]), question["id"]
