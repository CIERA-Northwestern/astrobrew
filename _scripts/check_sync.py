#!/usr/bin/env python3
"""Verify saved listings against the listing date currently published by arXiv."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from scraper.arxiv_html import fetch_latest_papers_from_listing


def validate_sync(data_dir, published_date, published_ids=None):
    """Reject stale, inconsistent, or empty published data; return a summary."""
    listing = json.loads((data_dir / "today.json").read_text())
    index = json.loads((data_dir / "index.json").read_text())
    date = listing.get("date")
    if date != published_date:
        raise ValueError(f"Saved listing is {date}; arXiv currently publishes {published_date}")
    if index.get("current") != date:
        raise ValueError(f"index.json points to {index.get('current')}, but today.json is {date}")
    papers = listing.get("papers", [])
    if not papers or listing.get("total") != len(papers):
        raise ValueError("Saved listing is empty or its total does not match its papers")
    ids = [paper.get("id") for paper in papers]
    if not all(ids) or len(ids) != len(set(ids)):
        raise ValueError("Saved listing contains missing or duplicate paper IDs")
    if published_ids is not None and set(ids) != set(published_ids):
        raise ValueError("Saved paper membership differs from the complete published HTML listing")
    return (f"Listing is current: {date}; {len(papers)} papers. "
            f"Data last changed at {listing.get('fetched_at', 'unknown')}. "
            "No new commit is needed when the listing is unchanged.")


def report(message):
    """Write both console diagnostics and the Actions job summary."""
    print(message, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as stream:
            stream.write(f"\n{message}\n")


def main():
    """Independently verify the complete saved snapshot against published HTML."""
    report(f"Sync verification at {datetime.now(timezone.utc).isoformat()}")
    try:
        papers = fetch_latest_papers_from_listing(n=2000, include_listing_date=True)
        dates = {paper.get("_listing_date") for paper in papers}
        if len(dates) != 1 or not next(iter(dates), None):
            raise ValueError("Could not establish one authoritative arXiv listing date")
        published_date = dates.pop()
        report(f"arXiv published listing: {published_date}")
        report(validate_sync(
            Path(__file__).resolve().parent.parent / "data", published_date,
            published_ids={paper["id"] for paper in papers},
        ))
    except Exception as error:
        report(f"Sync verification FAILED: {error}")
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
