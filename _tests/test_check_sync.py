"""Freshness checks must fail stale or inconsistent data, not normal no-op runs."""

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "_scripts"))
import check_sync


@pytest.fixture
def saved_listing(tmp_path):
    (tmp_path / "today.json").write_text(json.dumps({
        "date": "2026-12-01", "total": 1,
        "fetched_at": "2026-12-01T02:00:00Z", "papers": [{"id": "2611.12345"}],
    }))
    (tmp_path / "index.json").write_text(json.dumps({"current": "2026-12-01"}))
    return tmp_path


def test_current_listing_accepts_unchanged_data(saved_listing):
    assert "No new commit is needed" in check_sync.validate_sync(saved_listing, "2026-12-01")


def test_stale_listing_fails(saved_listing):
    with pytest.raises(ValueError, match="arXiv currently publishes"):
        check_sync.validate_sync(saved_listing, "2026-12-02")


def test_wrong_index_fails(saved_listing):
    (saved_listing / "index.json").write_text('{"current": "2026-11-30"}')
    with pytest.raises(ValueError, match="index.json points"):
        check_sync.validate_sync(saved_listing, "2026-12-01")


@pytest.mark.parametrize("papers,total", [([], 0), ([{"id": "A"}], 2),
                                         ([{"id": "A"}, {"id": "A"}], 2), ([{}], 1)])
def test_invalid_papers_fail(saved_listing, papers, total):
    path = saved_listing / "today.json"
    listing = json.loads(path.read_text())
    listing.update(papers=papers, total=total)
    path.write_text(json.dumps(listing))
    with pytest.raises(ValueError):
        check_sync.validate_sync(saved_listing, "2026-12-01")


@pytest.mark.parametrize("papers", [[], [{}], [{"_listing_date": "2026-12-01"},
                                              {"_listing_date": "2026-11-30"}]])
def test_unverifiable_arxiv_response_fails(papers):
    with patch.object(check_sync, "fetch_latest_papers_from_listing", return_value=papers), \
         pytest.raises(SystemExit) as error:
        check_sync.main()
    assert error.value.code == 1


def test_missing_published_membership_fails(saved_listing):
    with pytest.raises(ValueError, match="membership differs"):
        check_sync.validate_sync(saved_listing, "2026-12-01", {"2611.12345", "2611.99999"})


def test_extra_saved_membership_fails(saved_listing):
    with pytest.raises(ValueError, match="membership differs"):
        check_sync.validate_sync(saved_listing, "2026-12-01", {"2611.99999"})


def test_exact_published_membership_passes(saved_listing):
    assert "Listing is current" in check_sync.validate_sync(saved_listing, "2026-12-01", {"2611.12345"})
