"""Ask every question in dataset.json through a running DevPilot API and report the metrics.

This calls a real language model, so it costs money.

    uv run --project backend python evals/run.py [--only ID ...] [--output FILE]
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from statistics import mean
from typing import Any

import httpx
from dotenv import dotenv_values

HERE = Path(__file__).parent
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}
POLL_SECONDS = 2


def score(expected: list[dict[str, Any]], citations: list[dict[str, Any]]) -> dict[str, Any]:
    verified = [c for c in citations if c["verified"]]
    expected_files = {e["path"] for e in expected}
    cited_files = {c["path"] for c in verified}
    ranges_hit = [
        any(
            c["path"] == e["path"]
            and c["start_line"] <= e["end_line"]
            and c["end_line"] >= e["start_line"]
            for c in verified
        )
        for e in expected
    ]
    return {
        "citations": len(citations),
        "verified_citations": len(verified),
        "file_recall": len(expected_files & cited_files) / len(expected_files),
        "line_recall": sum(ranges_hit) / len(ranges_hit),
    }


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    total = sum(r["citations"] for r in results)
    return {
        "questions": len(results),
        "answered": sum(r["status"] == "succeeded" for r in results),
        "citation_precision": (
            sum(r["verified_citations"] for r in results) / total if total else 0.0
        ),
        "file_recall": mean(r["file_recall"] for r in results),
        "line_recall": mean(r["line_recall"] for r in results),
        "mean_tool_calls": mean(r["tool_calls"] for r in results),
        "input_tokens": sum(r["input_tokens"] for r in results),
        "output_tokens": sum(r["output_tokens"] for r in results),
        "mean_latency_seconds": mean(r["latency_seconds"] for r in results),
    }


def request(client: httpx.Client, method: str, url: str, **kwargs: Any) -> Any:
    while True:
        response = client.request(method, url, **kwargs)
        if response.status_code == 429 and "rate-limited" in response.text:
            time.sleep(int(response.headers["retry-after"]))
            continue
        if response.is_error:
            sys.exit(f"{method} {url} returned {response.status_code}: {response.text}")
        return response.json()


def prepare_repository(client: httpx.Client, repository: str, commit_sha: str) -> str:
    connected = request(
        client,
        "POST",
        "/repositories",
        json={"url": f"https://github.com/{repository}", "ref": commit_sha},
    )
    snapshot = connected["snapshot"]
    while snapshot["status"] in ("pending", "ingesting"):
        time.sleep(POLL_SECONDS)
        snapshot = request(client, "GET", f"/snapshots/{snapshot['id']}")
    if snapshot["status"] != "ready":
        sys.exit(f"Ingestion failed: {snapshot['error']}")
    repository_id: str = connected["repository"]["id"]
    return repository_id


def ask(
    client: httpx.Client, repository_id: str, commit_sha: str, item: dict[str, Any]
) -> dict[str, Any]:
    conversation = request(client, "POST", "/conversations", json={"repository_id": repository_id})
    if conversation["commit_sha"] != commit_sha:
        sys.exit("A newer snapshot of the repository exists, so questions can't be pinned.")
    url = f"/conversations/{conversation['id']}"
    started = time.monotonic()
    run = request(client, "POST", f"{url}/messages", json={"content": item["question"]})["run"]
    while run["status"] not in TERMINAL:
        time.sleep(POLL_SECONDS)
        run = request(client, "GET", f"/runs/{run['id']}")
    latency = time.monotonic() - started
    messages = request(client, "GET", url)["messages"]
    answer = next((m for m in messages if m["role"] == "assistant"), None)
    return {
        "id": item["id"],
        "status": run["status"],
        "error_code": run["error_code"],
        "tool_calls": run["tool_call_count"],
        "input_tokens": run["input_tokens"],
        "output_tokens": run["output_tokens"],
        "latency_seconds": round(latency, 1),
        "model": run["model"],
        **score(item["expected"], answer["citations"] if answer else []),
        "answer": answer["content"] if answer else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--only", nargs="+", help="question ids to run")
    parser.add_argument("--output", type=Path, help="where to write the full results as JSON")
    arguments = parser.parse_args()

    dataset = json.loads((HERE / "dataset.json").read_text(encoding="utf-8"))
    questions = [q for q in dataset["questions"] if not arguments.only or q["id"] in arguments.only]
    access_key = os.environ.get("DEVPILOT_ACCESS_KEY") or dotenv_values(HERE.parent / ".env").get(
        "DEVPILOT_ACCESS_KEY"
    )
    headers = {"X-DevPilot-Access-Key": access_key} if access_key else {}

    results = []
    with httpx.Client(base_url=arguments.api, headers=headers, timeout=60) as client:
        repository_id = prepare_repository(client, dataset["repository"], dataset["commit_sha"])
        for item in questions:
            result = ask(client, repository_id, dataset["commit_sha"], item)
            results.append(result)
            print(
                f"{result['id']:28} {result['status']:10} "
                f"cited {result['verified_citations']}/{result['citations']}  "
                f"files {result['file_recall']:.0%}  lines {result['line_recall']:.0%}  "
                f"tools {result['tool_calls']:2}  "
                f"tokens {result['input_tokens'] + result['output_tokens']:6}  "
                f"{result['latency_seconds']}s",
                flush=True,
            )

    summary = summarize(results)
    print(json.dumps(summary, indent=2))
    if arguments.output:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        report = {"summary": summary, "model": results[0]["model"], "results": results}
        arguments.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
