"""Losslessly merge concurrent origin/main data updates with local backfill output."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"


def load_git_json(ref_path: str) -> dict[str, Any] | None:
    """Load a JSON document from a git ref, returning None if absent or invalid."""
    try:
        raw = subprocess.check_output(
            ["git", "show", ref_path],
            cwd=str(ROOT_DIR),
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
        )
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except (subprocess.CalledProcessError, json.JSONDecodeError, OSError):
        return None


def load_local_json(path: Path) -> dict[str, Any] | None:
    """Load a local JSON document, returning None if absent or invalid."""
    if not path.exists():
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (json.JSONDecodeError, OSError):
        return None


def merge_reported_file(base_ref: str = "origin/main") -> None:
    """Merge data/reported_news.json using key-wise lossless dict union."""
    rel = "data/reported_news.json"
    local_path = ROOT_DIR / rel
    remote = load_git_json(f"{base_ref}:{rel}") or {"reported": {}, "seen_urls": {}}
    local = load_local_json(local_path) or {"reported": {}, "seen_urls": {}}

    merged: dict[str, Any] = {}
    for key in ("reported", "seen_urls"):
        r_dict = remote.get(key) if isinstance(remote.get(key), dict) else {}
        l_dict = local.get(key) if isinstance(local.get(key), dict) else {}
        combined = dict(r_dict)
        combined.update(l_dict)
        merged[key] = combined

    for extra_key, extra_val in remote.items():
        if extra_key not in merged:
            merged[extra_key] = extra_val
    for extra_key, extra_val in local.items():
        if extra_key not in merged:
            merged[extra_key] = extra_val

    local_path.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"[Merge] {rel}: reported={len(merged['reported'])} seen_urls={len(merged['seen_urls'])}",
        flush=True,
    )


def merge_index_file(base_ref: str = "origin/main") -> None:
    """Merge data/news_index.json deduplicating by id and source_url, newest first."""
    rel = "data/news_index.json"
    local_path = ROOT_DIR / rel
    remote = load_git_json(f"{base_ref}:{rel}") or {"items": []}
    local = load_local_json(local_path) or {"items": []}

    r_items = remote.get("items") if isinstance(remote.get("items"), list) else []
    l_items = local.get("items") if isinstance(local.get("items"), list) else []

    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    merged_items: list[dict[str, Any]] = []

    for entry in l_items + r_items:
        if not isinstance(entry, dict):
            continue
        item_id = str(entry.get("id", "")).strip()
        src_url = str(entry.get("source_url", "")).strip()
        if item_id and item_id in seen_ids:
            continue
        if src_url and src_url in seen_urls:
            continue
        if item_id:
            seen_ids.add(item_id)
        if src_url:
            seen_urls.add(src_url)
        merged_items.append(entry)

    merged_items.sort(
        key=lambda e: (str(e.get("date", "")), str(e.get("id", ""))),
        reverse=True,
    )
    merged: dict[str, Any] = dict(remote)
    merged.update({k: v for k, v in local.items() if k != "items"})
    merged["items"] = merged_items

    local_path.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[Merge] {rel}: items={len(merged_items)}", flush=True)


def merge_topic_tags_file(base_ref: str = "origin/main") -> None:
    """Merge data/topic_tags.json preserving order without duplicates."""
    rel = "data/topic_tags.json"
    local_path = ROOT_DIR / rel
    remote = load_git_json(f"{base_ref}:{rel}") or {"tags": []}
    local = load_local_json(local_path) or {"tags": []}

    r_tags = remote.get("tags") if isinstance(remote.get("tags"), list) else []
    l_tags = local.get("tags") if isinstance(local.get("tags"), list) else []

    merged_tags: list[str] = []
    seen: set[str] = set()
    for tag in r_tags + l_tags:
        clean = str(tag or "").strip()
        if clean and clean not in seen:
            seen.add(clean)
            merged_tags.append(clean)

    local_path.write_text(
        json.dumps({"tags": merged_tags}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[Merge] {rel}: tags={len(merged_tags)}", flush=True)


def main() -> int:
    base_ref = sys.argv[1].strip() if len(sys.argv) > 1 and sys.argv[1].strip() else "origin/main"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    merge_reported_file(base_ref)
    merge_index_file(base_ref)
    merge_topic_tags_file(base_ref)
    return 0


if __name__ == "__main__":
    sys.exit(main())
