"""Deterministic data sorter, monthly sharder, and sitemap.xml builder for SentryRadar Semiconductors."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
INDEX_DATA_PATH = DATA_DIR / "news_index.json"
MANIFEST_PATH = DATA_DIR / "index_manifest.json"
SITEMAP_PATH = ROOT_DIR / "sitemap.xml"

BASE_URL = "https://sentryradar.github.io/semiconductors"
SHARD_RE = re.compile(r"^\d{6}_news_index\.json$")


def load_news_items(
    path: Path = INDEX_DATA_PATH,
    data_dir: Path = DATA_DIR,
) -> list[dict[str, Any]]:
    """Load and merge deduplicated semiconductor news items from legacy JSON and YYYYMM shards."""
    merged_by_id: dict[str, dict[str, Any]] = {}
    sources: list[Path] = []
    if path.exists():
        sources.append(path)
    if data_dir.exists():
        for p in sorted(data_dir.iterdir()):
            if p.is_file() and SHARD_RE.match(p.name):
                sources.append(p)

    for src in sources:
        try:
            payload = json.loads(src.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        items_list = payload.get("items", []) if isinstance(payload, dict) else []
        for item in items_list:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id", "")).strip()
            if item_id:
                merged_by_id[item_id] = item

    items = list(merged_by_id.values())
    items.sort(
        key=lambda item: (str(item.get("date", "")), str(item.get("id", ""))),
        reverse=True,
    )
    return items


def save_sorted_and_sharded(
    items: list[dict[str, Any]],
    path: Path = INDEX_DATA_PATH,
    data_dir: Path = DATA_DIR,
    manifest_path: Path = MANIFEST_PATH,
) -> None:
    """Persist YYYYMM_news_index.json shards, index_manifest.json, and legacy news_index.json."""
    data_dir.mkdir(parents=True, exist_ok=True)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        raw_date = str(item.get("date", "")).strip()
        ym = raw_date[:7].replace("-", "") if re.match(r"^\d{4}-\d{2}", raw_date) else "000000"
        grouped[ym].append(item)

    months_meta: list[dict[str, Any]] = []
    for ym in sorted(grouped.keys(), reverse=True):
        shard_items = grouped[ym]
        shard_name = f"{ym}_news_index.json"
        shard_path = data_dir / shard_name
        shard_path.write_text(
            json.dumps({"items": shard_items}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        months_meta.append(
            {
                "ym": ym,
                "file": f"data/{shard_name}",
                "count": len(shard_items),
            }
        )

    manifest_path.write_text(
        json.dumps({"months": months_meta, "total": len(items)}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    path.write_text(
        json.dumps({"items": items}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_sitemap_xml(
    items: list[dict[str, Any]],
    sitemap_path: Path = SITEMAP_PATH,
) -> None:
    """Generate deterministic sitemap.xml for the Semiconductors sub-site."""
    latest_date = "2026-12-24"
    dated = [str(item.get("date", "")) for item in items if item.get("date")]
    if dated:
        latest_date = max(dated)

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        "  <url>",
        f"    <loc>{xml_escape(f'{BASE_URL}/')}</loc>",
        f"    <lastmod>{xml_escape(latest_date)}</lastmod>",
        "    <changefreq>daily</changefreq>",
        "    <priority>1.0</priority>",
        "  </url>",
        "</urlset>",
    ]
    sitemap_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    """Entry point for sorting/sharding Semiconductors JSON and rebuilding sitemap.xml."""
    items = load_news_items()
    save_sorted_and_sharded(items)
    build_sitemap_xml(items)
    print(f"Sorted and sharded Semiconductors index with {len(items)} entry(ies).")


if __name__ == "__main__":
    main()
