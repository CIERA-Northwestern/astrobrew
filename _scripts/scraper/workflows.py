"""Top-level scraper workflows used by the CLI."""

import json

from .authors import annotate_papers, load_favorite_authors
from .arxiv_html import fetch_latest_papers_from_listing, validate_listing_papers
from .config import BOOTSTRAP_FETCH_SIZE, HISTORY_DAYS
from .discussed import annotate_discussed_papers, load_discussed_papers
from .history import (
    group_papers_by_listing_date,
    history_path,
    save_listing,
    save_published_listing,
    update_index,
)
from .metadata import enrich_html_papers, papers_missing_abstract
from .paper import utc_now_iso


def load_annotation_context(repo_root, data_dir):
    """Load author and discussed-paper context for annotation."""
    return load_favorite_authors(repo_root), load_discussed_papers(data_dir)


def annotate_all(papers, fav_authors, discussed_papers=None):
    """Annotate papers with local-author and optional discussed metadata."""
    annotate_papers(papers, fav_authors)
    if discussed_papers is not None:
        annotate_discussed_papers(papers, discussed_papers)


def reannotate(data_dir, repo_root):
    """Re-run author tagging on rolling today*.json files without re-scraping."""
    fav_authors, discussed_papers = load_annotation_context(repo_root, data_dir)
    print(f"  {len(fav_authors)} favorites loaded.")
    now = utc_now_iso()

    for offset in range(HISTORY_DAYS + 1):
        path = history_path(data_dir, offset)
        if not path.exists():
            print(f"  {path.name} not found, skipping.")
            continue
        with open(path) as f:
            data = json.load(f)
        papers = data.get("papers", [])
        print(f"  Re-annotating {len(papers)} papers in {path.name} ...")
        annotate_all(papers, fav_authors, discussed_papers)
        data["papers"] = papers
        data["fetched_at"] = now
        with open(path, "w") as f:
            json.dump(data, f, indent=2)
        print(f"  Saved {path.name}.")


def bootstrap_history(data_dir, repo_root, api_enrich=False):
    """Seed today.json through today-5.json from arXiv's recent HTML listing."""
    print(f"Fetching latest {BOOTSTRAP_FETCH_SIZE} arXiv astro-ph papers from recent listing ...")
    fetched = fetch_latest_papers_from_listing(
        n=BOOTSTRAP_FETCH_SIZE,
        include_listing_date=True,
        source="recent",
    )
    if not fetched:
        print("  No papers fetched. Skipping.")
        return
    if papers_missing_abstract(fetched):
        enrich_html_papers(fetched, data_dir=data_dir, use_api=api_enrich)

    fav_authors, discussed_papers = load_annotation_context(repo_root, data_dir)
    print(f"  Annotating local author matches ({len(fav_authors)} favorites) ...")
    annotate_all(fetched, fav_authors, discussed_papers)

    groups = group_papers_by_listing_date(fetched)
    listing_dates = sorted(groups.keys(), reverse=True)
    if len(listing_dates) < HISTORY_DAYS + 1:
        print(f"  Warning: only found {len(listing_dates)} listing days in bootstrap fetch.")

    for offset, listing_date in enumerate(listing_dates[:HISTORY_DAYS + 1]):
        papers = groups[listing_date]
        save_listing(history_path(data_dir, offset), listing_date, papers, skip_unchanged=True)

    for offset in range(len(listing_dates[:HISTORY_DAYS + 1]), HISTORY_DAYS + 1):
        path = history_path(data_dir, offset)
        if path.exists():
            path.unlink()

    update_index(data_dir)
    print("Done.")


def run_scrape(data_dir, repo_root, arxiv_date=None, explicit_date=False, bootstrap_n=None, api_enrich=False):
    """Use HTML announcement dates and membership; the API is optional enrichment only."""
    source = "recent" if explicit_date else "new"
    print(f"Fetching the published arXiv astro-ph HTML {source} listing ...", flush=True)
    fetched = fetch_latest_papers_from_listing(n=2000, include_listing_date=True, source=source)
    if not fetched:
        raise ValueError("No papers in HTML response; keeping saved listings unchanged")
    validate_listing_papers(fetched)
    grouped = group_papers_by_listing_date(fetched)
    if explicit_date:
        listing_date = arxiv_date
    else:
        if len(grouped) != 1:
            raise ValueError("The published new listing must contain exactly one announcement date")
        listing_date = next(iter(grouped))
    papers = grouped.get(listing_date, [])
    if not papers:
        raise ValueError(f"Requested date {listing_date} is not in the HTML listing")
    print(f"Published arXiv listing: {listing_date}; {len(papers)} papers.", flush=True)
    if papers_missing_abstract(papers):
        enrich_html_papers(papers, data_dir=data_dir, use_api=api_enrich)
    fav_authors, discussed_papers = load_annotation_context(repo_root, data_dir)
    annotate_all(papers, fav_authors, discussed_papers)
    if bootstrap_n is not None:
        if bootstrap_n < 1:
            raise ValueError("Bootstrap size must be positive")
        papers = sorted(papers, key=lambda paper: paper["id"], reverse=True)[:bootstrap_n]
    save_published_listing(data_dir, listing_date, papers)
    print("Done.")
