"""Sync deduplication cache JSON files with Cloudflare R2 via S3 API."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

NOT_FOUND_CODES = frozenset({"NoSuchKey", "404", "NotFound"})
UNION_DICT_KEYS = ("reported", "seen_urls", "seen_sources")


def build_r2_client() -> tuple[Any, str] | tuple[None, str]:
    """Create a boto3 S3 client for Cloudflare R2 when all R2_* env vars are set."""
    account_id = os.environ.get("R2_ACCOUNT_ID", "").strip()
    access_key = os.environ.get("R2_ACCESS_KEY_ID", "").strip()
    secret_key = os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()
    bucket = os.environ.get("R2_BUCKET_NAME", "").strip()
    if not (account_id and access_key and secret_key and bucket):
        print("[R2] Env vars incomplete; skipping R2 cache sync.", flush=True)
        return None, ""
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3",
        endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name="auto",
        config=Config(retries={"max_attempts": 3, "mode": "standard"}),
    )
    return client, bucket


def load_local_json(path: Path) -> dict[str, Any] | None:
    """Load a local JSON object if present and valid."""
    if not path.exists():
        return None
    parsed = json.loads(path.read_text(encoding="utf-8"))
    return parsed if isinstance(parsed, dict) else None


def download_json(client: Any, bucket: str, key: str) -> dict[str, Any] | None:
    """Download a JSON object from R2, returning None only when absent."""
    from botocore.exceptions import ClientError

    try:
        resp = client.get_object(Bucket=bucket, Key=key)
        raw = resp["Body"].read().decode("utf-8")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError(f"Expected JSON object at {key}, got {type(parsed).__name__}")
        return parsed
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in NOT_FOUND_CODES:
            return None
        raise


def upload_json(client: Any, bucket: str, key: str, payload: dict[str, Any]) -> None:
    """Upload a JSON object to R2 with no-store cache headers."""
    body = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
        "utf-8"
    )
    client.put_object(
        Bucket=bucket,
        Key=key,
        Body=body,
        ContentType="application/json; charset=utf-8",
        CacheControl="no-store",
    )


def merge_cache_dicts(
    base: dict[str, Any] | None, overlay: dict[str, Any] | None
) -> dict[str, Any]:
    """Losslessly union-merge cache dictionaries, preferring overlay values on conflict."""
    base_dict = base if isinstance(base, dict) else {}
    overlay_dict = overlay if isinstance(overlay, dict) else {}
    merged: dict[str, Any] = {}

    for key in UNION_DICT_KEYS:
        if key not in base_dict and key not in overlay_dict:
            continue
        b_val = base_dict.get(key) if isinstance(base_dict.get(key), dict) else {}
        o_val = overlay_dict.get(key) if isinstance(overlay_dict.get(key), dict) else {}
        combined = dict(b_val)
        combined.update(o_val)
        merged[key] = combined

    for extra_key, extra_val in base_dict.items():
        if extra_key not in merged:
            merged[extra_key] = extra_val
    for extra_key, extra_val in overlay_dict.items():
        if extra_key not in merged:
            merged[extra_key] = extra_val
    return merged


def format_counts(payload: dict[str, Any]) -> str:
    """Format dict entry counts for compact CI logging."""
    parts = [
        f"{key}={len(payload[key])}"
        for key in UNION_DICT_KEYS
        if isinstance(payload.get(key), dict)
    ]
    return " ".join(parts) if parts else f"keys={len(payload)}"


def cmd_pull(local_path: Path, r2_key: str) -> int:
    """Download remote cache from R2 and union-merge it into the local cache file."""
    client, bucket = build_r2_client()
    if client is None:
        return 0
    remote = download_json(client, bucket, r2_key)
    local = load_local_json(local_path)
    if remote is None:
        seed_info = format_counts(local) if local is not None else "empty"
        print(
            f"[R2] No remote cache at s3://{bucket}/{r2_key}; keeping local seed ({seed_info}).",
            flush=True,
        )
        return 0

    merged = merge_cache_dicts(remote, local)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    local_path.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"[R2] Pulled s3://{bucket}/{r2_key} -> {local_path} ({format_counts(merged)})",
        flush=True,
    )
    return 0


def cmd_push(local_path: Path, r2_key: str) -> int:
    """Union-merge local cache with current R2 object and upload back to R2."""
    client, bucket = build_r2_client()
    if client is None:
        return 0
    local = load_local_json(local_path)
    if local is None:
        print(f"[R2] Local cache {local_path} missing; skipping push.", flush=True)
        return 0

    remote = download_json(client, bucket, r2_key)
    merged = merge_cache_dicts(remote, local)
    upload_json(client, bucket, r2_key, merged)
    print(
        f"[R2] Pushed {local_path} -> s3://{bucket}/{r2_key} ({format_counts(merged)})",
        flush=True,
    )
    return 0


def main(argv: list[str]) -> int:
    """CLI entrypoint: r2_cache.py <pull|push> <local_path> <r2_key>."""
    if len(argv) != 4 or argv[1] not in {"pull", "push"}:
        print("Usage: python scripts/r2_cache.py <pull|push> <local_path> <r2_key>", file=sys.stderr)
        return 2
    action, local_arg, r2_key = argv[1], Path(argv[2]), argv[3].strip()
    if action == "pull":
        return cmd_pull(local_arg, r2_key)
    return cmd_push(local_arg, r2_key)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
