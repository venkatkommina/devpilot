"""Score repository search on retrieval_dataset.json. No language model is called.

The repositories are downloaded from GitHub once, into their own database next to the test
databases, so your own data isn't touched. Later runs reuse it.

    docker compose up -d postgres
    uv run --project backend python evals/retrieval.py [--output FILE]

The server is TEST_DATABASE_URL, as in the integration tests. GITHUB_TOKEN is optional.
"""

import argparse
import asyncio
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from devpilot.core.config import Settings
from devpilot.db.engine import create_engine
from devpilot.db.models import RepositorySnapshot, SnapshotFile, SnapshotStatus
from devpilot.db.session import create_session_factory
from devpilot.github.client import GitHubClient
from devpilot.mcp_server.errors import ToolFailure
from devpilot.mcp_server.search import search_snapshot
from devpilot.services.ingestion import IngestionService
from devpilot.services.repositories import connect_repository

HERE = Path(__file__).parent
SERVER_URL = "postgresql+asyncpg://devpilot:devpilot@127.0.0.1:5433/devpilot"
DATABASE = "devpilot_retrieval"
K = 10
# search_repository's default, so the ranking is what the agent sees
MAX_RESULTS = 20
# a match this close to the expected lines counts: the agent reads around a match
NEAR_LINES = 10
LATENCY_REPEATS = 3


@dataclass(frozen=True)
class Match:
    path: str
    line: int


def first_hit(expected: dict[str, Any], matches: list[Match]) -> int | None:
    """The rank, from 1, of the first match in or near the expected lines."""
    low, high = expected["start_line"] - NEAR_LINES, expected["end_line"] + NEAR_LINES
    for rank, match in enumerate(matches, 1):
        if match.path == expected["path"] and low <= match.line <= high:
            return rank
    return None


def score(expected: dict[str, Any], matches: list[Match]) -> dict[str, Any]:
    rank = first_hit(expected, matches)
    return {
        "rank": rank,
        "hit": rank is not None and rank <= K,
        "file_hit": any(match.path == expected["path"] for match in matches[:K]),
        "reciprocal_rank": 1 / rank if rank else 0.0,
    }


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "queries": len(results),
        f"recall_at_{K}": round(mean(r["hit"] for r in results), 3),
        f"file_recall_at_{K}": round(mean(r["file_hit"] for r in results), 3),
        "mrr": round(mean(r["reciprocal_rank"] for r in results), 3),
        "timeouts": sum(r["timed_out"] for r in results),
    }


def summaries(results: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for split in ("heldout", "tune"):
        in_split = [r for r in results if r["split"] == split]
        groups[split] = summarize(in_split)
        for kind in ("concept", "identifier"):
            groups[f"{split}/{kind}"] = summarize([r for r in in_split if r["kind"] == kind])
    return groups


async def prepare_database(server_url: str) -> str:
    url = make_url(server_url)
    if url.host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("TEST_DATABASE_URL must point at this machine.")
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            exists = await connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": DATABASE}
            )
            if not exists:
                await connection.execute(text(f'CREATE DATABASE "{DATABASE}"'))
    finally:
        await engine.dispose()
    benchmark_url = url.set(database=DATABASE).render_as_string(hide_password=False)
    config = Config(str(HERE.parent / "backend" / "alembic.ini"))
    config.set_main_option("script_location", str(HERE.parent / "backend" / "migrations"))
    config.attributes["database_url"] = benchmark_url
    # the migration environment starts its own event loop
    await asyncio.to_thread(command.upgrade, config, "head")
    return benchmark_url


async def prepare_snapshots(
    sessions: async_sessionmaker[AsyncSession], settings: Settings, corpora: list[dict[str, Any]]
) -> list[RepositorySnapshot]:
    query = select(RepositorySnapshot).where(RepositorySnapshot.status == SnapshotStatus.READY)
    async with sessions() as session:
        ready = {snapshot.commit_sha: snapshot for snapshot in await session.scalars(query)}
    missing = [c for c in corpora if c["commit_sha"] not in ready]
    if missing:
        github = GitHubClient(settings.github_token)
        ingestion = IngestionService(sessions, github, settings)
        try:
            for corpus in missing:
                print(f"ingesting {corpus['repository']}", flush=True)
                url = f"https://github.com/{corpus['repository']}"
                async with sessions() as session:
                    await connect_repository(
                        session, github, ingestion, url, corpus["commit_sha"], owner_id=None
                    )
            await ingestion.wait_until_idle()
        finally:
            await github.aclose()
        async with sessions() as session:
            ready = {snapshot.commit_sha: snapshot for snapshot in await session.scalars(query)}
    if failed := [c["repository"] for c in corpora if c["commit_sha"] not in ready]:
        raise SystemExit(f"Ingestion failed: {', '.join(failed)}. Run again to retry.")
    return [ready[c["commit_sha"]] for c in corpora]


async def check_expected_lines(
    sessions: async_sessionmaker[AsyncSession],
    snapshot: RepositorySnapshot,
    questions: list[dict[str, Any]],
) -> None:
    async with sessions() as session:
        for question in questions:
            expected = question["expected"]
            content = await session.scalar(
                select(SnapshotFile.content).where(
                    SnapshotFile.snapshot_id == snapshot.id, SnapshotFile.path == expected["path"]
                )
            )
            lines = (content or "").split("\n")
            if expected["end_line"] > len(lines) or (
                expected["anchor"] not in lines[expected["start_line"] - 1]
            ):
                raise SystemExit(f"{question['id']}: the expected lines don't match the snapshot.")


async def run_query(
    sessions: async_sessionmaker[AsyncSession], snapshot: RepositorySnapshot, query: str
) -> tuple[list[Match], list[float], bool]:
    matches: list[Match] = []
    seconds = []
    for _ in range(LATENCY_REPEATS):
        started = time.perf_counter()
        try:
            found = await search_snapshot(sessions, snapshot.id, query, None, MAX_RESULTS)
        except ToolFailure:
            return [], [time.perf_counter() - started], True
        seconds.append(time.perf_counter() - started)
        matches = [Match(match.path, match.line) for match in found.matches]
    return matches, seconds, False


async def benchmark(server_url: str, corpora: list[dict[str, Any]]) -> dict[str, Any]:
    url = await prepare_database(server_url)
    # fixed here, so that a local .env can't change what is indexed; ADR-034's suggested limits
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=url,  # type: ignore[arg-type]
        ingest_max_tarball_bytes=20 * 1024 * 1024,
        ingest_max_uncompressed_bytes=20 * 1024 * 1024,
        ingest_max_files=3000,
        ingest_max_file_bytes=256 * 1024,
    )
    engine = create_engine(settings)
    sessions = create_session_factory(engine)
    results, latencies, sizes = [], [], []
    try:
        for corpus, snapshot in zip(
            corpora, await prepare_snapshots(sessions, settings, corpora), strict=True
        ):
            await check_expected_lines(sessions, snapshot, corpus["questions"])
            sizes.append(
                {
                    "repository": corpus["repository"],
                    "commit_sha": corpus["commit_sha"],
                    "files": snapshot.file_count,
                    "bytes": snapshot.total_bytes,
                }
            )
            for question in corpus["questions"]:
                matches, seconds, timed_out = await run_query(sessions, snapshot, question["query"])
                latencies.append(median(seconds))
                results.append(
                    {
                        "id": question["id"],
                        "kind": question["kind"],
                        "split": question["split"],
                        "timed_out": timed_out,
                        **score(question["expected"], matches),
                    }
                )
    finally:
        await engine.dispose()
    return {
        "repositories": sizes,
        "summary": summaries(results),
        # depends on the machine, unlike everything else in the report
        "latency_ms": {
            "median": round(median(latencies) * 1000),
            "max": round(max(latencies) * 1000),
        },
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, help="where to write the full results as JSON")
    arguments = parser.parse_args()

    dataset = json.loads((HERE / "retrieval_dataset.json").read_text(encoding="utf-8"))
    server_url = os.environ.get("TEST_DATABASE_URL", SERVER_URL)
    report = asyncio.run(benchmark(server_url, dataset["repositories"]))

    for result in report["results"]:
        rank = result["rank"] or "-"
        where = "lines" if result["hit"] else "file" if result["file_hit"] else "miss"
        print(f"{result['id']:24} {result['split']:8} rank {rank!s:>3}  {where}")
    print(json.dumps({**report["summary"], "latency_ms": report["latency_ms"]}, indent=2))
    if arguments.output:
        arguments.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
