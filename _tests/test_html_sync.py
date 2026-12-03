"""HTML-first sync: exact snapshots, completeness, safe failure, and no API dependency."""
import json
import re
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "_scripts"))
from scraper import arxiv_api, arxiv_html, history, metadata, workflows
from test_scrape import SAMPLE_LISTING_HTML


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "authors.json").write_text('{"authors": ["Chang-Goo Kim"]}')
    return tmp_path


def install_html(monkeypatch, html=SAMPLE_LISTING_HTML):
    calls = []

    def fetch(url):
        calls.append(url)
        return html

    monkeypatch.setattr(arxiv_html, "fetch_html", fetch)
    monkeypatch.setattr(arxiv_api, "fetch_latest_papers", lambda **kw: pytest.fail("API must not run"))
    return calls


def read(repo, filename="today.json"):
    return json.loads((repo / filename).read_text())


def test_html_date_overrides_clock_and_no_api_is_used(repo, monkeypatch):
    calls = install_html(monkeypatch)
    workflows.run_scrape(repo, repo, "2026-06-08")
    assert read(repo)["date"] == "2026-06-05"
    assert read(repo)["scrape_source"] == "html"
    assert read(repo)["total"] == 2  # new + cross-list, excludes replacements
    assert read(repo)["papers"][0]["local_match"] == "strong"
    assert read(repo, "index.json")["current"] == "2026-06-05"
    assert len(calls) == 1 and "show=2000" in calls[0]


def test_same_day_snapshot_repairs_membership_and_noop_preserves_timestamp(repo, monkeypatch):
    install_html(monkeypatch)
    workflows.run_scrape(repo, repo)
    snapshot = (repo / "today.json").read_bytes()
    workflows.run_scrape(repo, repo)
    assert (repo / "today.json").read_bytes() == snapshot
    old = read(repo)
    old["papers"][0]["id"] = "2606.99999"
    (repo / "today.json").write_text(json.dumps(old))
    (repo / "index.json").write_text('{"current": "2026-06-08"}')
    workflows.run_scrape(repo, repo)
    assert {p["id"] for p in read(repo)["papers"]} == {"2606.01234", "2606.01235"}
    assert read(repo, "index.json")["current"] == "2026-06-05"
    assert not (repo / "today-1.json").exists()


def test_new_day_rotates_once_and_same_day_does_not(repo, monkeypatch):
    install_html(monkeypatch)
    workflows.run_scrape(repo, repo)
    install_html(monkeypatch, SAMPLE_LISTING_HTML.replace("Friday, 5 June 2026", "Monday, 8 June 2026"))
    workflows.run_scrape(repo, repo)
    assert read(repo)["date"] == "2026-06-08"
    assert read(repo)["total"] == 2  # papers can appear in more than one snapshot
    assert read(repo, "today-1.json")["date"] == "2026-06-05"
    workflows.run_scrape(repo, repo)
    assert not (repo / "today-2.json").exists()


def test_older_response_cannot_roll_back_history(repo, monkeypatch):
    install_html(monkeypatch)
    workflows.run_scrape(repo, repo)
    before = (repo / "today.json").read_bytes()
    install_html(monkeypatch, SAMPLE_LISTING_HTML.replace("Friday, 5 June 2026", "Thursday, 4 June 2026"))
    with pytest.raises(ValueError, match="Refusing older"):
        workflows.run_scrape(repo, repo)
    assert (repo / "today.json").read_bytes() == before
    assert not (repo / "today-1.json").exists()


@pytest.mark.parametrize("broken", [
    "<html>Access denied</html>",
    SAMPLE_LISTING_HTML.replace("showing 1 of 1", "showing 1 of 2", 1),
    SAMPLE_LISTING_HTML.replace("Cross submissions (showing 1 of 1", "Cross submissions (showing 2 of 2"),
    SAMPLE_LISTING_HTML.replace("Friday, 5 June 2026", "unrecognized date"),
    SAMPLE_LISTING_HTML.replace("2606.01235", "2606.01234"),
    SAMPLE_LISTING_HTML.replace("Title: First Listing Paper", "Title:"),
    SAMPLE_LISTING_HTML.split("Cross submissions")[0],
])
def test_invalid_responses_leave_all_saved_files_unchanged(repo, monkeypatch, broken):
    install_html(monkeypatch)
    workflows.run_scrape(repo, repo)
    before = {p.name: p.read_bytes() for p in repo.glob("*.json")}
    install_html(monkeypatch, broken)
    with pytest.raises(ValueError):
        workflows.run_scrape(repo, repo)
    assert {p.name: p.read_bytes() for p in repo.glob("*.json")} == before


def test_new_listing_is_not_truncated_at_200(monkeypatch):
    block = re.search(r"<dt>.*?</dd>", SAMPLE_LISTING_HTML, re.S).group()
    blocks = [block.replace("2606.01234", f"2606.{i:05d}") for i in range(205)]
    html = ('<html><h3>Showing new listings for Friday, 5 June 2026</h3>'
            '<h3>New submissions (showing 205 of 205 entries)</h3><dl>' + ''.join(blocks) + '</dl></html>')
    install_html(monkeypatch, html)
    assert len(arxiv_html.fetch_latest_papers_from_listing(n=200, include_listing_date=True)) == 205


def test_missing_explicit_date_fails_without_writing(repo, monkeypatch):
    install_html(monkeypatch)
    with pytest.raises(ValueError, match="not in the HTML listing"):
        workflows.run_scrape(repo, repo, "2026-05-01", explicit_date=True)
    assert not (repo / "today.json").exists()


def test_optional_api_failure_does_not_block_html_metadata(monkeypatch):
    papers = [{"id": "2606.12345", "abstract": ""}]
    monkeypatch.setattr(metadata, "enrich_from_api", lambda *args: (_ for _ in ()).throw(ValueError("bad XML")))
    assert metadata.enrich_html_papers(papers, use_api=True) is papers


def test_html_fetch_retries_transient_errors(monkeypatch):
    attempts = []

    def fetch(url, timeout):
        attempts.append(url)
        if len(attempts) < 3:
            raise urllib.error.HTTPError(url, 503, "busy", {}, None)
        return "ok"

    monkeypatch.setattr(arxiv_html, "fetch_text", fetch)
    monkeypatch.setattr(arxiv_html.time, "sleep", lambda delay: None)
    assert arxiv_html.fetch_html("https://example.org") == "ok"
    assert len(attempts) == 3


def test_atomic_listing_write_preserves_original_on_failure(repo, monkeypatch):
    history.save_listing(repo / "today.json", "2026-06-05", [{"id": "2606.12345"}])
    before = (repo / "today.json").read_bytes()
    monkeypatch.setattr(history.json, "dump", lambda *args, **kw: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        history.save_listing(repo / "today.json", "2026-06-08", [{"id": "2606.12346"}])
    assert (repo / "today.json").read_bytes() == before
    assert not (repo / "today.json.tmp").exists()


def test_cli_does_not_predict_date_from_clock(monkeypatch):
    import scrape
    calls = []
    monkeypatch.setattr(sys, "argv", ["scrape.py"])
    monkeypatch.setattr(scrape, "run_scrape", lambda **kwargs: calls.append(kwargs))
    scrape.main()
    assert calls[0]["arxiv_date"] is None
    assert calls[0]["explicit_date"] is False


def test_html_429_does_not_retry_immediately(monkeypatch):
    calls = []

    def fetch(url, timeout):
        calls.append(url)
        raise urllib.error.HTTPError(url, 429, "rate limited", {}, None)

    monkeypatch.setattr(arxiv_html, "fetch_text", fetch)
    with pytest.raises(urllib.error.HTTPError):
        arxiv_html.fetch_html("https://example.org")
    assert len(calls) == 1
