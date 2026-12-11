import importlib.util
import json
from pathlib import Path

EVALS = Path(__file__).parents[3] / "evals"

spec = importlib.util.spec_from_file_location("eval_runner", EVALS / "run.py")
assert spec and spec.loader
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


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
