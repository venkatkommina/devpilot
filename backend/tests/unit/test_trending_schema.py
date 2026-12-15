from datetime import timedelta

from devpilot.api.schemas import RepositoryListOut, RepositoryOut, TrendingRepositoryOut
from devpilot.services import repositories


def test_a_trending_entry_is_a_repository_and_a_count_and_nothing_about_people() -> None:
    assert set(TrendingRepositoryOut.model_fields) == set(RepositoryOut.model_fields) | {
        "user_count"
    }


def test_the_list_has_pages_and_trending() -> None:
    assert set(RepositoryListOut.model_fields) == {"items", "next_cursor", "trending"}


def test_the_documented_defaults() -> None:
    assert repositories.TRENDING_SIZE == 5
    assert timedelta(days=30) == repositories.TRENDING_WINDOW
    assert repositories.TRENDING_MIN_USERS == 2
