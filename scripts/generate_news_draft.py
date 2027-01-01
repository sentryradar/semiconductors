"""Automated Semiconductors news generator with RSS/Atom pre-check and 4-stage model fallback."""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import random
import re
import signal
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Iterator, Literal
from urllib.parse import urlparse

import requests
from pydantic import BaseModel, Field, ValidationError, field_validator

ROOT_DIR = Path(__file__).resolve().parent.parent
REPORTED_PATH = ROOT_DIR / "data" / "reported_news.json"
INDEX_DATA_PATH = ROOT_DIR / "data" / "news_index.json"
TOPIC_TAGS_PATH = ROOT_DIR / "data" / "topic_tags.json"

DEFAULT_TRIAGE_MODEL = "gemini-3.5-flash-lite"
DEFAULT_DRAFT_MODEL_CHAIN: tuple[str, ...] = (
    "gemma-4-31b-it",
    "gemini-4-hydrogen",
    "gemini-helium",
    "gemini-3.8-flash",
)
TRIAGE_CHUNK_SIZE = 80
DRAFT_MEGA_BATCH_SIZE = 35
DRAFT_GEMMA_BATCH_SIZE = 3
MIN_CALL_INTERVAL_SECONDS = 13.0
GEMMA_BACKFILL_CALL_INTERVAL_SECONDS = 65.0
RETENTION_DAYS = 14
MAX_RUN_SECONDS = 780

_LAST_MODEL_CALL_AT: dict[str, float] = {}

ATOM_NS = "{http://www.w3.org/2005/Atom}"
HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SentryRadarBot/1.0; +https://sentryradar.github.io/)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
}
BROWSER_RSS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,ko;q=0.8",
}


def _fetch_rss_with_retry(url: str, timeout: int = 10) -> requests.Response:
    """Fetch an RSS/Atom feed, retrying 403/429/503 with a standard browser User-Agent."""
    resp = requests.get(url, headers=HTTP_HEADERS, timeout=timeout)
    for wait_sec in (2.0, 5.0):
        if resp.status_code not in (403, 429, 503):
            break
        time.sleep(wait_sec)
        resp = requests.get(url, headers=BROWSER_RSS_HEADERS, timeout=timeout)
    return resp

AllowedCompany = Literal[
    "NVIDIA",
    "AMD",
    "Broadcom",
    "Qualcomm",
    "Arm",
    "TSMC",
    "Intel",
    "삼성전자",
    "SMIC",
    "SK하이닉스",
    "Micron",
    "CXMT",
    "Texas Instruments",
    "ASML",
    "Applied Materials",
    "Lam Research",
    "Tokyo Electron",
]

TIER1_OFFICIAL_DOMAINS: tuple[str, ...] = (
    "nvidia.com",
    "nvidianews.nvidia.com",
    "blogs.nvidia.com",
    "amd.com",
    "ir.amd.com",
    "broadcom.com",
    "investors.broadcom.com",
    "qualcomm.com",
    "arm.com",
    "newsroom.arm.com",
    "tsmc.com",
    "pr.tsmc.com",
    "intel.com",
    "newsroom.intel.com",
    "samsung.com",
    "news.samsung.com",
    "semiconductor.samsung.com",
    "smics.com",
    "skhynix.com",
    "news.skhynix.com",
    "micron.com",
    "investors.micron.com",
    "cxmt.com",
    "ti.com",
    "news.ti.com",
    "asml.com",
    "appliedmaterials.com",
    "ir.appliedmaterials.com",
    "lamresearch.com",
    "newsroom.lamresearch.com",
    "tel.com",
    "commerce.gov",
    "bis.doc.gov",
    "gov.kr",
)

TIER2_WIRE_DOMAINS: tuple[str, ...] = (
    "reuters.com",
    "bloomberg.com",
    "wsj.com",
    "ft.com",
    "apnews.com",
    "afp.com",
    "yna.co.kr",
    "nikkei.com",
)

TIER3_MEDIA_DOMAINS: tuple[str, ...] = (
    "theguardian.com",
    "theinformation.com",
    "techcrunch.com",
    "theverge.com",
    "cnbc.com",
    "arstechnica.com",
    "wired.com",
    "technologyreview.com",
    "tomshardware.com",
    "eetimes.com",
    "semianalysis.com",
    "trendforce.com",
    "digitimes.com",
    "thelec.kr",
    "thelec.net",
    "semiengineering.com",
    "nhk.or.jp",
    "lemonde.fr",
    "36kr.com",
    "jiqizhixin.com",
    "qbitai.com",
    "zdnet.co.kr",
    "etnews.com",
    "hankyung.com",
    "mk.co.kr",
    "bbc.com",
    "bbc.co.uk",
    "feeds.bbci.co.uk",
    "cnn.com",
    "edition.cnn.com",
    "npr.org",
    "pbs.org",
    "news.kbs.co.kr",
    "kbs.co.kr",
    "dw.com",
    "france24.com",
    "tagesschau.de",
    "cbc.ca",
    "abc.net.au",
    "scmp.com",
    "news.rthk.hk",
    "rthk.hk",
    "caixin.com",
    "caixinglobal.com",
    "economictimes.indiatimes.com",
    "livemint.com",
    "prnewswire.com",
)

ALLOWED_SOURCE_DOMAINS: tuple[str, ...] = (
    TIER1_OFFICIAL_DOMAINS + TIER2_WIRE_DOMAINS + TIER3_MEDIA_DOMAINS
)

TIER1_OFFICIAL_MARKERS: tuple[str, ...] = (
    "nvidia",
    "amd",
    "broadcom",
    "qualcomm",
    "arm newsroom",
    "arm holdings",
    "tsmc",
    "intel newsroom",
    "samsung semiconductor",
    "samsung newsroom",
    "smic",
    "sk hynix",
    "sk하이닉스",
    "micron",
    "cxmt",
    "texas instruments",
    "asml",
    "applied materials",
    "lam research",
    "tokyo electron",
    "u.s. department of commerce",
    "bureau of industry and security",
)

TIER2_WIRE_MARKERS: tuple[str, ...] = (
    "reuters",
    "bloomberg",
    "wall street journal",
    "wsj",
    "financial times",
    "ap news",
    "associated press",
    "afp",
    "agence france-presse",
    "연합뉴스",
    "yonhap",
    "nikkei",
)

TIER3_MEDIA_MARKERS: tuple[str, ...] = (
    "the information",
    "techcrunch",
    "the verge",
    "wired",
    "mit technology review",
    "ars technica",
    "cnbc",
    "the guardian",
    "tom's hardware",
    "toms hardware",
    "ee times",
    "semianalysis",
    "trendforce",
    "digitimes",
    "the elec",
    "semiconductor engineering",
    "nhk",
    "le monde",
    "36kr",
    "机器之心",
    "jiqizhixin",
    "量子位",
    "qbitai",
    "zdnet",
    "전자신문",
    "etnews",
    "한국경제",
    "hankyung",
    "매일경제",
    "maeil business",
    "pr newswire",
    "prnewswire",
    "bbc",
    "cnn",
    "npr",
    "pbs",
    "kbs",
    "dw.com",
    "deutsche welle",
    "france 24",
    "france24",
    "tagesschau",
    "cbc",
    "abc news",
    "scmp",
    "south china morning post",
    "rthk",
    "caixin",
    "财新",
    "economic times",
    "economictimes.indiatimes.com",
    "livemint",
    "livemint.com",
)

FOREIGN_EDITION_SUBDOMAIN_PREFIXES: tuple[str, ...] = (
    "cn.",
    "jp.",
    "kr.",
    "zh.",
    "ar.",
    "es.",
    "ru.",
    "tw.",
    "hk.",
    "fr.",
    "sp.",
)

FOREIGN_EDITION_PATH_MARKERS: tuple[str, ...] = (
    "/zhongwen",
    "/korean",
    "/japanese",
    "/mundo",
    "/arabic",
    "/chinese",
    "/persian",
    "/hindi",
    "/russian",
)

FOREIGN_TRANSLATED_OUTLET_ALIASES: tuple[str, ...] = (
    "韓聯社",
    "韩联社",
    "路透社",
    "ロイター",
    "彭博",
    "ブルームバーグ",
    "华尔街日报",
    "金融时报",
    "ft中文网",
    "ftchinese",
)

WESTERN_GLOBAL_DOMAINS: tuple[str, ...] = (
    "reuters.com",
    "bloomberg.com",
    "wsj.com",
    "ft.com",
    "cnbc.com",
    "bbc.com",
    "bbc.co.uk",
    "cnn.com",
    "npr.org",
    "pbs.org",
    "dw.com",
    "france24.com",
    "theguardian.com",
    "techcrunch.com",
    "theverge.com",
    "wired.com",
)


def is_foreign_edition_source(url: str, source_name: str, publisher_url: str = "") -> bool:
    """Reject translated foreign-edition subdomains, paths, domains, and outlet aliases."""
    raw_name = str(source_name or "")
    lowered_name = raw_name.lower()
    if any(alias.lower() in lowered_name for alias in FOREIGN_TRANSLATED_OUTLET_ALIASES):
        return True
    if "yonhap" in lowered_name:
        return True
    for candidate_url in (publisher_url, url):
        if not candidate_url:
            continue
        parsed = urlparse(str(candidate_url))
        host = parsed.netloc.lower()
        path = parsed.path.lower()
        if "ftchinese.com" in host:
            return True
        if host.endswith("yna.co.kr") and host not in ("www.yna.co.kr", "yna.co.kr"):
            return True
        if any(host == dom or host.endswith(f".{dom}") for dom in WESTERN_GLOBAL_DOMAINS):
            if any(host.startswith(prefix) for prefix in FOREIGN_EDITION_SUBDOMAIN_PREFIXES):
                return True
            if any(marker in path for marker in FOREIGN_EDITION_PATH_MARKERS):
                return True
    return False


OFFICIAL_COMPANY_NAME_RULES: tuple[tuple[str, str], ...] = (
    (r"(?<![A-Za-z])(?:Nvidia|nVidia)(?![A-Za-z])", "NVIDIA"),
    (r"(?<![A-Za-z])ARM\s+Holdings(?![A-Za-z])", "Arm"),
    (r"(?<![A-Za-z])ARM(?![A-Za-z])", "Arm"),
    (r"(?<![A-Za-z])Open\s+AI(?![A-Za-z])", "OpenAI"),
    (r"(?<![A-Za-z])Deepseek(?![A-Za-z])", "DeepSeek"),
    (r"씨어스테크놀로지", "씨어스"),
    (r"현대차그룹", "현대자동차그룹"),
    (r"(?<![A-Za-z])Lunit(?![A-Za-z])", "루닛"),
    (r"(?<![A-Za-z])(?:VUNO|Vuno)(?![A-Za-z])", "뷰노"),
    (r"(?<![A-Za-z])AITRICS(?![A-Za-z])", "에이아이트릭스"),
    (r"(?<![A-Za-z])Sky\s*Labs(?![A-Za-z])", "스카이랩스"),
    (r"(?<![A-Za-z])Fanuc(?![A-Za-z])", "FANUC"),
    (r"(?<![A-Za-z])Kuka(?![A-Za-z])", "KUKA"),
    (r"(?<![A-Za-z])(?:Ubtech|UBTech)(?![A-Za-z])", "UBTECH"),
    (r"(?<![A-Za-z])Dji(?![A-Za-z])", "DJI"),
    (r"(?<![A-Za-z])Viz\s+AI(?![A-Za-z])", "Viz.ai"),
    (r"(?<![A-Za-z])Qure\s+AI(?![A-Za-z])", "Qure.ai"),
    (r"(?<![A-Za-z])Pony\s+AI(?![A-Za-z])", "Pony.ai"),
    (r"(?<![A-Za-z])Path\s+AI(?![A-Za-z])", "PathAI"),
    (r"(?<![A-Za-z])Concert\s+AI(?![A-Za-z])", "ConcertAI"),
    (r"(?<![A-Za-z])Heartflow(?![A-Za-z])", "HeartFlow"),
    (r"(?<![A-Za-z])Schrodinger(?![A-Za-z])", "Schrödinger"),
    (r"(?<![A-Za-z])Generate\s+Biomedicines(?![A-Za-z])", "Generate:Biomedicines"),
    (r"(?<![A-Za-z])InSilico\s+Medicine(?![A-Za-z])", "Insilico Medicine"),
)


def normalize_official_company_names(text: str) -> str:
    """Enforce official canonical company names across generated Korean copy."""
    out = str(text or "")
    if not out:
        return out
    for pattern, replacement in OFFICIAL_COMPANY_NAME_RULES:
        out = re.sub(pattern, replacement, out)
    return out


def is_korean_news_source(source_name: str, source_url: str = "") -> bool:
    """Return True if the article publisher or domain belongs to South Korea."""
    host = urlparse(str(source_url or "")).netloc.lower()
    if host.endswith(".kr"):
        return True
    name = str(source_name or "").strip()
    if re.search(r"[가-힣]", name):
        return True
    low = name.lower()
    return any(
        k in low
        for k in (
            "yonhap", "zdnet korea", "etnews", "hankyung", "mk.co.kr", "chosun",
            "joongang", "donga", "kbs", "mbc", "sbs", "bank of korea", "kosis", "mfds",
        )
    )


def strip_publisher_suffix(title: str, source_name: str = "", source_url: str = "") -> str:
    """Remove trailing Google News RSS suffixes and suppress Korean subtitles."""
    cleaned = str(title or "").strip()
    if not cleaned:
        return cleaned
    if is_korean_news_source(source_name, source_url) or re.search(r"[가-힣]", cleaned):
        return ""
    for sep in (" - ", " | ", " — ", " – "):
        if sep in cleaned:
            head, tail = cleaned.rsplit(sep, 1)
            tail_s = tail.strip()
            if not head.strip() or not tail_s:
                continue
            low_tail = tail_s.lower()
            src_low = str(source_name or "").strip().lower()
            is_known = (
                (src_low and (low_tail == src_low or src_low in low_tail or low_tail in src_low))
                or any(
                    k in low_tail
                    for k in (
                        "reuters", "bloomberg", "financial times", "wsj", "wall street journal",
                        "techcrunch", "the verge", "cnbc", "bbc", "cnn", "npr", "pbs", "dw",
                        "france 24", "scmp", "south china morning post", "caixin", "xinhua",
                        "cgtn", "nikkei", "nhk", "wired", "ars technica", "guardian", "verge",
                        "tom's hardware", "ee times", "stat news", "fierce", "nature", "nejm",
                        "연합뉴스", "전자신문", "zdnet", "kbs", ".com", ".co.kr", ".org", ".net",
                    )
                )
            )
            if is_known or (len(tail_s) <= 32 and len(tail_s.split()) <= 4 and sep == " - "):
                cleaned = head.strip()
                break
    return cleaned


def normalize_publisher_name(source_name: str, source_url: str = "") -> str:
    """Normalize foreign-script or regional publisher aliases into canonical outlet names."""
    cleaned = str(source_name or "").strip()
    host = urlparse(str(source_url or "")).netloc.lower()
    lowered = cleaned.lower()
    if host.endswith("yna.co.kr") or any(k in cleaned for k in ("韓聯社", "韩联社")) or "yonhap" in lowered:
        return "연합뉴스"
    if host.endswith("reuters.com") or any(k in cleaned for k in ("路透社", "ロイター", "로이터")):
        return "Reuters"
    if host.endswith("bloomberg.com") or any(k in cleaned for k in ("彭博", "ブルームバーグ", "블룸버그")):
        return "Bloomberg"
    if host.endswith("ft.com") or any(k in cleaned for k in ("金融时报", "フィナンシャル・タイムズ")):
        return "Financial Times"
    if host.endswith("wsj.com") or any(k in cleaned for k in ("华尔街日报", "ウォール・ストリート・ジャーナル")):
        return "WSJ"
    if host.endswith("nikkei.com") or any(k in cleaned for k in ("日经", "日本経済新聞")):
        return "Nikkei"
    if host.endswith("nhk.or.jp"):
        return "NHK"
    if host.endswith("zdnet.co.kr"):
        return "ZDNet Korea"
    if host.endswith("etnews.com"):
        return "전자신문"
    return cleaned


def classify_semi_source_tier(
    url: str,
    source_name: str,
    title: str = "",
    publisher_url: str = "",
) -> str | None:
    """Classify candidate source into tier1_official, tier2_wire, tier3_media, or None."""
    if is_foreign_edition_source(url, source_name, publisher_url=publisher_url):
        return None
    host = urlparse(url).netloc.lower()
    if any(host == dom or host.endswith(f".{dom}") for dom in TIER1_OFFICIAL_DOMAINS):
        return "tier1_official"
    if any(host == dom or host.endswith(f".{dom}") for dom in TIER2_WIRE_DOMAINS):
        return "tier2_wire"
    if any(host == dom or host.endswith(f".{dom}") for dom in TIER3_MEDIA_DOMAINS):
        return "tier3_media"
    if host == "news.google.com" or host.endswith(".news.google.com"):
        if publisher_url:
            pub_host = urlparse(publisher_url).netloc.lower()
            if any(pub_host == dom or pub_host.endswith(f".{dom}") for dom in TIER1_OFFICIAL_DOMAINS):
                return "tier1_official"
            if any(pub_host == dom or pub_host.endswith(f".{dom}") for dom in TIER2_WIRE_DOMAINS):
                return "tier2_wire"
            if any(pub_host == dom or pub_host.endswith(f".{dom}") for dom in TIER3_MEDIA_DOMAINS):
                return "tier3_media"
            return None
        publisher_hint = title.rsplit(" - ", 1)[-1].strip().lower() if " - " in title else ""
        source_lower = source_name.lower()
        effective_pub = publisher_hint or ("" if "google news" in source_lower else source_lower)
        if effective_pub and any(m in effective_pub for m in TIER1_OFFICIAL_MARKERS):
            return "tier1_official"
        hint = f"{effective_pub} {title}".lower()
        if any(m in hint for m in TIER2_WIRE_MARKERS):
            return "tier2_wire"
        if any(m in hint for m in TIER3_MEDIA_MARKERS):
            return "tier3_media"
        return None
    return None


def enforce_formal_korean_style(text: str) -> str:
    """Normalize plain-form Korean sentence endings into consistent '~습니다/~입니다' style."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return cleaned

    def _replace_past_ss(match: re.Match[str]) -> str:
        syl = match.group(1)
        punct = match.group(2)
        code = ord(syl)
        if 0xAC00 <= code <= 0xD7A3 and (code - 0xAC00) % 28 == 20:
            return f"{syl}습니다{punct}"
        return match.group(0)

    cleaned = re.sub(r"([가-힣])다([.?!])", _replace_past_ss, cleaned)

    replacements: tuple[tuple[str, str], ...] = (
        (r"([가-힣])하고 있다([.?!])", r"\1하고 있습니다\2"),
        (r"([가-힣])되고 있다([.?!])", r"\1되고 있습니다\2"),
        (r"([가-힣])고 있다([.?!])", r"\1고 있습니다\2"),
        (r"수 있다([.?!])", r"수 있습니다\1"),
        (r"수 없다([.?!])", r"수 없습니다\1"),
        (r"([가-힣])된다([.?!])", r"\1됩니다\2"),
        (r"([가-힣])한다([.?!])", r"\1합니다\2"),
        (r"([가-힣])인다([.?!])", r"\1입니다\2"),
        (r"([가-힣])보인다([.?!])", r"\1보입니다\2"),
        (r"([가-힣])나타난다([.?!])", r"\1나타납니다\2"),
        (r"([가-힣])커진다([.?!])", r"\1커집니다\2"),
        (r"([가-힣])높아진다([.?!])", r"\1높아집니다\2"),
        (r"([가-힣])낮아진다([.?!])", r"\1낮아집니다\2"),
        (r"([가-힣])있다([.?!])", r"\1있습니다\2"),
        (r"([가-힣])없다([.?!])", r"\1없습니다\2"),
        (r"([가-힣])이다([.?!])", r"\1입니다\2"),
    )
    for pattern, repl in replacements:
        cleaned = re.sub(pattern, repl, cleaned)
    return cleaned


SEMICONDUCTOR_KEYWORDS: tuple[str, ...] = (
    "nvidia",
    "amd",
    "broadcom",
    "qualcomm",
    "snapdragon",
    "arm ",
    "arm holdings",
    "tsmc",
    "intel",
    "samsung",
    "삼성전자",
    "파운드리",
    "시스템lsi",
    "exynos",
    "엑시노스",
    "smic",
    "中芯国际",
    "sk hynix",
    "sk하이닉스",
    "하이닉스",
    "micron",
    "cxmt",
    "长鑫",
    "changxin",
    "texas instruments",
    "asml",
    "applied materials",
    "lam research",
    "tokyo electron",
    "東京エレクトロン",
    "semiconductor",
    "반도체",
    "wafer",
    "웨이퍼",
    "foundry",
    "hbm",
    "dram",
    "nand",
    "euv",
    "cowos",
    "blackwell",
    "rubin",
    "gaa",
    "2nm",
    "3nm",
    "chipmaker",
    "etch",
    "lithography",
)

NVIDIA_HARDWARE_REQUIRED_KEYWORDS: tuple[str, ...] = (
    "gpu",
    "chip",
    "칩",
    "blackwell",
    "rubin",
    "b200",
    "b300",
    "gb200",
    "gb300",
    "h100",
    "h200",
    "rtx",
    "wafer",
    "tsmc",
    "cowos",
    "hbm",
    "foundry",
    "파운드리",
    "packaging",
    "패키징",
    "semiconductor",
    "반도체",
    "nvlink",
    "infiniband",
    "spectrum-x",
    "수출",
    "export",
    "tariff",
    "관세",
    "fab",
    "node",
)

EXCLUDED_DOMAIN_KEYWORDS: tuple[str, ...] = (
    "휴머노이드",
    "로보틱스",
    "피지컬 ai",
    "physical ai",
    "humanoid",
    "자율주행 로보택시",
    "임상시험",
    "병원 ai",
    "환자 진단",
    "의료기기",
    "디지털치료제",
    "hospital ai",
    "clinical trial",
    "신약 개발",
    "유전체",
    "galaxy s",
    "갤럭시 s",
    "갤럭시 z",
    "galaxy z",
    "냉장고",
    "세탁기",
    "에어컨",
    "목표주가",
    "price target",
    "affair",
    "scandal",
    "찌라시",
    "열애설",
    "사생활",
)

BANNED_SLOP_PHRASES: tuple[str, ...] = (
    "혁명적",
    "게임 체인저",
    "충격적",
    "압도적",
    "기적",
    "반드시 주목해야",
    "세상을 바꿀",
    "독점 체제가 무너졌다",
    "완전히 따라잡았다",
    "시장을 장악했다",
)


def load_topic_tags() -> list[str]:
    """Load managed single-label semiconductor topic dictionary."""
    default_tags = [
        "AI 칩",
        "파운드리",
        "메모리",
        "장비",
        "패키징",
        "공정 기술",
        "아날로그",
        "수출 규제",
        "설비투자",
        "실적",
        "공급망",
        "아키텍처",
        "인수합병",
    ]
    if not TOPIC_TAGS_PATH.exists():
        return default_tags
    try:
        data = json.loads(TOPIC_TAGS_PATH.read_text(encoding="utf-8"))
        tags = data.get("tags", [])
        return [str(t).strip() for t in tags if str(t).strip()] or default_tags
    except (OSError, json.JSONDecodeError):
        return default_tags


def normalize_single_topic(raw_topic: str, known_tags: list[str]) -> str:
    """Normalize slash-combined or verbose topics into a clean single semiconductor tag."""
    cleaned = str(raw_topic or "").strip()
    if "/" in cleaned:
        cleaned = cleaned.split("/", 1)[0].strip()
    lowered = cleaned.lower()
    mapping = (
        (("규제", "관세", "제재", "export", "tariff", "sanction"), "수출 규제"),
        (("패키징", "cowos", "packaging"), "패키징"),
        (("장비", "노광", "식각", "증착", "euv", "etch", "deposition", "wfe"), "장비"),
        (("메모리", "hbm", "dram", "nand", "ddr"), "메모리"),
        (("파운드리", "foundry"), "파운드리"),
        (("공정", "수율", "나노", "2nm", "3nm", "gaa", "node", "yield"), "공정 기술"),
        (("아날로그", "analog", "전력", "embedded"), "아날로그"),
        (("설비투자", "capex", "팹", "fab", "보조금", "chips act"), "설비투자"),
        (("인수", "합병", "m&a", "acquisition"), "인수합병"),
        (("실적", "매출", "가이던스", "earnings", "revenue"), "실적"),
        (("공급망", "수주", "계약", "supply"), "공급망"),
        (("아키텍처", "architecture", "코어", "isa"), "아키텍처"),
        (("gpu", "가속기", "ai 칩", "asic", "cpu", "soc", "chip"), "AI 칩"),
    )
    if cleaned in known_tags:
        return cleaned
    for keywords, target in mapping:
        if any(k in lowered for k in keywords):
            return target
    if cleaned and len(cleaned) <= 24:
        if cleaned not in known_tags:
            known_tags.append(cleaned)
        return cleaned
    return "공급망"


class SemiNewsItem(BaseModel):
    """Validated compressed card-first semiconductor news item emitted by Gemini."""

    item_id: str = Field(..., pattern=r"^[A-Z0-9-]{6,64}$")
    story_key: str = Field(..., pattern=r"^[A-Z0-9-]{4,48}$")
    company: AllowedCompany
    source_type: Literal["공식", "뉴스"] = "공식"
    topic: str = Field(..., min_length=2, max_length=32)
    title: str = Field(..., min_length=8, max_length=140)
    original_title: str = Field(default="", max_length=180)
    published_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    summary: str = Field(..., min_length=160, max_length=560)
    takeaway: str = Field(..., min_length=12, max_length=220)
    source_name: str = Field(..., min_length=2, max_length=60)
    candidate_index: int | None = None
    source_url: str = Field(default="", max_length=1000)
    is_material_followup: bool = False
    followup_type: Literal["양산·출시", "설비투자", "수출 규제", "해당 없음"] = "해당 없음"
    is_semiconductor_scope: bool = True

    @field_validator("item_id", mode="before")
    @classmethod
    def normalize_item_id(cls, value: Any) -> str:
        cleaned = re.sub(r"[^A-Z0-9-]+", "-", str(value).strip().upper()).strip("-")
        return cleaned[:64].strip("-")

    @field_validator("story_key", mode="before")
    @classmethod
    def normalize_story_key(cls, value: Any) -> str:
        cleaned = re.sub(r"[^A-Z0-9-]+", "-", str(value).strip().upper()).strip("-")
        return cleaned[:48].strip("-")

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if not cleaned.startswith(("https://", "http://")):
            raise ValueError("source_url must start with https:// or http://")
        if re.search(r"[\s\x00-\x1f\x7f]", cleaned):
            raise ValueError("source_url must not contain whitespace or control characters")
        host = urlparse(cleaned).netloc.lower()
        if not host:
            raise ValueError("source_url must include a valid host")
        return cleaned


class TriageSelectionResponse(BaseModel):
    """Strict minimal JSON schema returned by Stage 1 Flash-Lite triage."""

    selected_indices: list[int] = Field(default_factory=list)


class SemiNewsBatchResponse(BaseModel):
    """Top-level JSON container returned by Stage 2 Gemini drafting."""

    items: list[SemiNewsItem] = Field(default_factory=list, max_length=40)


class QuotaExhaustedError(RuntimeError):
    """Raised when every configured Gemini model in the chain hit rate/quota limits."""


def strip_schema_constraints(node: Any) -> Any:
    """Recursively remove regex and length constraints to keep Gemini schemas compact."""
    if isinstance(node, dict):
        excluded = {"pattern", "minLength", "maxLength", "minItems", "maxItems"}
        return {
            key: strip_schema_constraints(value)
            for key, value in node.items()
            if key not in excluded
        }
    if isinstance(node, list):
        return [strip_schema_constraints(item) for item in node]
    return node


def resolve_triage_model() -> str:
    return os.getenv("GEMINI_TRIAGE_MODEL", DEFAULT_TRIAGE_MODEL).strip() or DEFAULT_TRIAGE_MODEL


def resolve_model_chain() -> list[str]:
    chain_env = os.getenv("GEMINI_MODEL_CHAIN", "").strip()
    if chain_env:
        models = [m.strip() for m in chain_env.split(",") if m.strip()]
        if models:
            return models
    single_env = os.getenv("GEMINI_MODEL", "").strip()
    if single_env:
        return [single_env]
    return list(DEFAULT_DRAFT_MODEL_CHAIN)


def parse_rss_pubdate(raw_date: str | None) -> datetime | None:
    if not raw_date:
        return None
    cleaned = raw_date.strip()
    try:
        dt = parsedate_to_datetime(cleaned)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def is_semiconductor_candidate_text(text: str) -> bool:
    lowered = text.lower()
    if any(banned in lowered for banned in EXCLUDED_DOMAIN_KEYWORDS):
        return False
    return any(keyword in lowered for keyword in SEMICONDUCTOR_KEYWORDS)


def _extract_feed_entries(
    root: ET.Element,
) -> list[tuple[str, str, str | None, str, str, str]]:
    records: list[tuple[str, str, str | None, str, str, str]] = []
    rss_items = root.findall(".//item")
    if rss_items:
        for item_el in rss_items[:60]:
            title_el = item_el.find("title")
            link_el = item_el.find("link")
            pub_el = item_el.find("pubDate")
            desc_el = item_el.find("description")
            src_el = item_el.find("source")
            title = title_el.text.strip() if title_el is not None and title_el.text else ""
            link = link_el.text.strip() if link_el is not None and link_el.text else ""
            raw_date = pub_el.text if pub_el is not None else None
            desc = desc_el.text.strip() if desc_el is not None and desc_el.text else ""
            src_pub = src_el.text.strip() if src_el is not None and src_el.text else ""
            src_url = (src_el.get("url") or "").strip() if src_el is not None else ""
            records.append((title, link, raw_date, desc, src_pub, src_url))
        return records

    for entry_el in root.findall(f".//{ATOM_NS}entry")[:60]:
        title_el = entry_el.find(f"{ATOM_NS}title")
        pub_el = entry_el.find(f"{ATOM_NS}published")
        if pub_el is None:
            pub_el = entry_el.find(f"{ATOM_NS}updated")
        summary_el = entry_el.find(f"{ATOM_NS}summary")
        if summary_el is None:
            summary_el = entry_el.find(f"{ATOM_NS}content")
        link = ""
        for link_el in entry_el.findall(f"{ATOM_NS}link"):
            rel = (link_el.get("rel") or "alternate").lower()
            href = (link_el.get("href") or "").strip()
            if href and rel == "alternate":
                link = href
                break
            if href and not link:
                link = href
        title = title_el.text.strip() if title_el is not None and title_el.text else ""
        raw_date = pub_el.text if pub_el is not None else None
        desc = summary_el.text.strip() if summary_el is not None and summary_el.text else ""
        records.append((title, link, raw_date, desc, "", ""))
    return records


def _month_bounds(target_month: str) -> tuple[str, str]:
    year, month = map(int, target_month.split("-"))
    start = f"{year:04d}-{month:02d}-01"
    if month == 12:
        end = f"{year + 1:04d}-01-01"
    else:
        end = f"{year:04d}-{month + 1:02d}-01"
    return start, end


def _date_range_5day_windows(start_date: str, end_date: str) -> list[tuple[str, str]]:
    """Split inclusive YYYY-MM-DD range into 5-day [cur, nxt) windows for Google News RSS."""
    start_d = date.fromisoformat(start_date)
    end_excl = date.fromisoformat(end_date) + timedelta(days=1)
    windows: list[tuple[str, str]] = []
    cur = start_d
    while cur < end_excl:
        nxt = min(cur + timedelta(days=5), end_excl)
        windows.append((cur.isoformat(), nxt.isoformat()))
        cur = nxt
    return windows


def _month_5day_windows(target_month: str) -> list[tuple[str, str]]:
    """Split YYYY-MM into 6 five-day windows to avoid Google News RSS 100-item cap."""
    start_s, next_month_s = _month_bounds(target_month)
    end_s = (date.fromisoformat(next_month_s) - timedelta(days=1)).isoformat()
    return _date_range_5day_windows(start_s, end_s)


def _validate_and_normalize_range(
    start_date: str,
    end_date: str,
    target_month: str,
    today_utc: date,
) -> tuple[str, str]:
    """Validate and normalize inclusive backfill date range."""
    s_raw = start_date.strip()
    e_raw = end_date.strip()
    if s_raw or e_raw:
        if not s_raw or not e_raw:
            raise ValueError("Both --start-date and --end-date must be provided together.")
        start_d = date.fromisoformat(s_raw)
        end_d = date.fromisoformat(e_raw)
        if start_d > end_d:
            raise ValueError(f"start_date ({s_raw}) must be <= end_date ({e_raw}).")
        if end_d > today_utc:
            print(f"[Range] Clamping end_date {end_d.isoformat()} -> {today_utc.isoformat()}", flush=True)
            end_d = today_utc
        span_days = (end_d - start_d).days + 1
        if span_days > 60:
            print(
                f"[Range Warning] {span_days} days requested (>60d); run may stop at budget_sec and resume on re-run.",
                flush=True,
            )
        return start_d.isoformat(), end_d.isoformat()
    if target_month:
        s_str, next_m_str = _month_bounds(target_month)
        end_d = min(date.fromisoformat(next_m_str) - timedelta(days=1), today_utc)
        return s_str, end_d.isoformat()
    return "", ""


def _gn_url(query: str, loc: str = "hl=en-US&gl=US&ceid=US:en") -> str:
    return f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&{loc}"


def collect_semi_news_candidates(
    lookback_days: int,
    reported_map: dict[str, Any],
    seen_urls: dict[str, Any],
    target_month: str = "",
    start_date: str = "",
    end_date: str = "",
    ignore_seen_cache: bool = False,
    company_filters: tuple[str, ...] = (),
) -> list[dict[str, str]]:
    """Collect unseen semiconductor candidates across all 17 companies and Tier 1-3 feeds."""
    is_range_mode = bool((start_date and end_date) or target_month)
    if is_range_mode:
        windows = (
            _date_range_5day_windows(start_date, end_date)
            if (start_date and end_date)
            else _month_5day_windows(target_month)
        )
        feeds = []
        if company_filters:
            filter_set = {c.strip() for c in company_filters if c.strip()}
            kr_sites = "(site:www.yna.co.kr OR site:zdnet.co.kr OR site:etnews.com)"
            direct_by_company: dict[str, list[tuple[str, str]]] = {
                "Arm": [("Arm Newsroom", "https://newsroom.arm.com/feed")],
            }
            for company_name in company_filters:
                if company_name in filter_set and company_name in direct_by_company:
                    feeds.extend(direct_by_company[company_name])
            en_by_company: dict[str, list[tuple[str, str]]] = {
                "Arm": [
                    (
                        "Google News Arm Backfill",
                        '("Arm Holdings" OR "Arm chip" OR "Arm Cortex" OR "Arm Neoverse" OR "Arm Lumex" OR "Arm CSS")',
                    ),
                ],
                "Texas Instruments": [
                    (
                        "Google News Texas Instruments Backfill",
                        '("Texas Instruments" OR "TI analog" OR "TI semiconductor" OR "TXN") (chip OR fab OR wafer OR analog OR embedded OR earnings OR plant)',
                    ),
                    (
                        "Google News Texas Instruments Official/PR",
                        '("Texas Instruments" (site:news.ti.com OR site:prnewswire.com))',
                    ),
                ],
                "Tokyo Electron": [
                    (
                        "Google News Tokyo Electron Backfill",
                        '("Tokyo Electron" OR "TEL semiconductor") (chip OR wafer OR etch OR lithography OR fab OR equipment OR earnings)',
                    ),
                ],
            }
            kr_by_company: dict[str, list[tuple[str, str]]] = {
                "Arm": [
                    (
                        "Google News Arm KR Backfill",
                        f'(Arm 반도체 OR 암 홀딩스 OR Arm 칩 OR Arm Neoverse OR Arm Cortex) {kr_sites}',
                    ),
                ],
                "Texas Instruments": [
                    (
                        "Google News Texas Instruments KR Backfill",
                        f'("텍사스 인스트루먼트" OR "Texas Instruments") {kr_sites}',
                    ),
                ],
                "Tokyo Electron": [
                    (
                        "Google News Tokyo Electron KR Backfill",
                        f'(도쿄일렉트론 OR "Tokyo Electron") {kr_sites}',
                    ),
                ],
            }
            for w_start, w_end in windows:
                tag = f"{w_start[5:]}~{w_end[5:]}"
                for company_name in company_filters:
                    if company_name not in filter_set:
                        continue
                    en_specs = en_by_company.get(
                        company_name,
                        [
                            (
                                f"Google News {company_name} Backfill",
                                f'"{company_name}" (semiconductor OR chip OR wafer OR fab OR AI)',
                            )
                        ],
                    )
                    for label, query in en_specs:
                        feeds.append(
                            (f"{label} ({tag})", _gn_url(f"{query} after:{w_start} before:{w_end}"))
                        )
                    for label, query in kr_by_company.get(company_name, []):
                        feeds.append(
                            (
                                f"{label} ({tag})",
                                _gn_url(
                                    f"{query} after:{w_start} before:{w_end}",
                                    "hl=ko&gl=KR&ceid=KR:ko",
                                ),
                            )
                        )
        else:
            for w_start, w_end in windows:
                tag = f"{w_start[5:]}~{w_end[5:]}"
                feeds.extend(
                    [
                        (
                            f"Google News Semi Fabless Backfill ({tag})",
                            _gn_url(f"(Nvidia OR AMD OR Broadcom OR Qualcomm OR \"Arm Holdings\" OR \"Arm chip\" OR \"Arm Cortex\" OR \"Arm Neoverse\") after:{w_start} before:{w_end}"),
                        ),
                        (
                            f"Google News Semi Foundry/Memory Backfill ({tag})",
                            _gn_url(f"(TSMC OR Intel OR SMIC OR \"SK Hynix\" OR Micron OR CXMT OR \"Texas Instruments\" OR \"Samsung Foundry\" OR \"Samsung Semiconductor\") after:{w_start} before:{w_end}"),
                        ),
                        (
                            f"Google News Semi Equipment Backfill ({tag})",
                            _gn_url(f"(ASML OR \"Applied Materials\" OR \"Lam Research\" OR \"Tokyo Electron\" OR \"TEL\") after:{w_start} before:{w_end}"),
                        ),
                        (
                            f"Google News Semi KR Backfill ({tag})",
                            _gn_url(f"(삼성전자 반도체 OR 삼성 파운드리 OR SK하이닉스 OR HBM OR TSMC OR ASML OR 도쿄일렉트론) (site:www.yna.co.kr OR site:zdnet.co.kr OR site:etnews.com) after:{w_start} before:{w_end}", "hl=ko&gl=KR&ceid=KR:ko"),
                        ),
                    ]
                )
    else:
        gn_days = max(lookback_days, 3)
        gn_wide_days = max(lookback_days, 7)
        feeds = [
            ("Nvidia Newsroom", "https://nvidianews.nvidia.com/releases.xml"),
            ("Arm Newsroom", "https://newsroom.arm.com/feed"),
            ("AMD IR Press Releases", "https://ir.amd.com/news-events/press-releases/rss"),
            ("Google News Nvidia Hardware", _gn_url(f"Nvidia (chip OR GPU OR Blackwell OR Rubin OR HBM OR CoWoS OR TSMC OR tariff OR export) when:{gn_days}d")),
            ("Google News AMD/Broadcom", _gn_url(f"(AMD OR Broadcom) (chip OR CPU OR GPU OR ASIC OR wafer OR foundry OR earnings OR AI) when:{gn_days}d")),
            ("Google News Qualcomm/Arm", _gn_url(f"(Qualcomm OR Snapdragon OR \"Arm Holdings\" OR \"Arm chip\" OR \"Arm Cortex\" OR \"Arm Neoverse\") when:{gn_wide_days}d")),
            ("Google News TSMC/Intel", _gn_url(f"(TSMC OR Intel) (foundry OR 2nm OR 3nm OR fab OR packaging OR CoWoS OR wafer OR chip OR earnings) when:{gn_days}d")),
            ("Google News Memory (Hynix/Micron)", _gn_url(f"(\"SK Hynix\" OR Micron OR \"Samsung Semiconductor\" OR \"Samsung Foundry\" OR HBM OR DRAM OR NAND) when:{gn_days}d")),
            ("Google News China Semi (SMIC/CXMT)", _gn_url(f"(SMIC OR CXMT OR \"ChangXin\") when:{gn_wide_days}d")),
            ("Google News Texas Instruments", _gn_url(f"\"Texas Instruments\" when:{gn_wide_days}d")),
            ("Google News Texas Instruments Official/PR", _gn_url(f'("Texas Instruments" (site:news.ti.com OR site:prnewswire.com)) when:{gn_wide_days}d')),
            ("Google News Equipment (WFE)", _gn_url(f"(ASML OR \"Applied Materials\" OR \"Lam Research\" OR \"Tokyo Electron\" OR \"TEL\") when:{gn_wide_days}d")),
            ("Google News KR Semi", _gn_url(f"(삼성전자 반도체 OR 삼성전자 파운드리 OR SK하이닉스 OR HBM OR TSMC OR ASML OR 도쿄일렉트론 OR 엔비디아) (site:www.yna.co.kr OR site:zdnet.co.kr OR site:etnews.com) when:{gn_days}d", "hl=ko&gl=KR&ceid=KR:ko")),
            ("BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml"),
            ("CNBC Tech", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=19854910"),
            ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/technology-lab"),
            ("NHK 과학·IT", "https://www3.nhk.or.jp/rss/news/cat3.xml"),
        ]

    reported_source_urls = {
        str(entry.get("source_url", "")).strip()
        for entry in reported_map.values()
        if isinstance(entry, dict)
    }
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    candidates: list[dict[str, str]] = []
    batch_urls: set[str] = set()

    for source_label, feed_url in feeds:
        added_from_feed = 0
        try:
            if "news.google.com" in feed_url:
                time.sleep(1.2 if is_range_mode else 0.8)
            resp = _fetch_rss_with_retry(feed_url, timeout=10)
            if not resp.ok:
                print(f"[Feed] {source_label}: HTTP {resp.status_code}", flush=True)
                continue
            root = ET.fromstring(resp.text)
            for title, link, raw_date, desc, src_pub, src_url in _extract_feed_entries(root):
                if not title or not link or link in batch_urls:
                    continue
                if link in reported_source_urls:
                    continue
                if not ignore_seen_cache and link in seen_urls:
                    continue
                pub_dt = parse_rss_pubdate(raw_date)
                if start_date and end_date:
                    if pub_dt is not None:
                        pub_iso_check = pub_dt.strftime("%Y-%m-%d")
                        if pub_iso_check < start_date or pub_iso_check > end_date:
                            continue
                elif target_month:
                    if pub_dt is not None and not pub_dt.strftime("%Y-%m-%d").startswith(target_month):
                        continue
                elif pub_dt is not None and pub_dt < cutoff_dt:
                    continue
                clean_desc = re.sub(r"<[^>]+>", " ", desc)[:320].strip()
                if not is_semiconductor_candidate_text(f"{title} {clean_desc}"):
                    continue
                raw_source = src_pub if src_pub else source_label
                source_tier = classify_semi_source_tier(link, raw_source, title, publisher_url=src_url)
                if source_tier is None:
                    continue
                effective_source = normalize_publisher_name(raw_source, src_url if src_url else link)
                batch_urls.add(link)
                pub_iso = (
                    pub_dt.strftime("%Y-%m-%d")
                    if pub_dt is not None
                    else datetime.now(timezone.utc).strftime("%Y-%m-%d")
                )
                candidates.append(
                    {
                        "source_name": effective_source,
                        "source_tier": source_tier,
                        "title": title,
                        "url": link,
                        "published_date": pub_iso,
                        "snippet": clean_desc,
                    }
                )
                added_from_feed += 1
            print(f"[Feed] {source_label}: {added_from_feed} unseen candidate(s)", flush=True)
        except (requests.RequestException, ET.ParseError) as exc:
            print(f"[Feed] {source_label}: skipped ({exc})", flush=True)
            continue

    candidates.sort(key=lambda item: item.get("published_date", ""), reverse=True)
    print(f"[Candidates] total={len(candidates)}", flush=True)
    return candidates


def build_triage_prompt(
    active_story_keys: list[str],
    candidates: list[dict[str, str]],
    company_filters: tuple[str, ...] = (),
) -> str:
    """Build ultra-compact Stage 1 triage prompt for Gemini 3.5 Flash Lite."""
    compact_candidates = [
        {
            "idx": idx,
            "date": item.get("published_date", ""),
            "source": item.get("source_name", ""),
            "source_tier": item.get("source_tier", "tier3_media"),
            "title": item.get("title", ""),
            "snippet": str(item.get("snippet", ""))[:200],
        }
        for idx, item in enumerate(candidates)
    ]
    filter_line = (
        f"- [기업 필터 제한] 이번 실행은 반드시 다음 기업 관련 발표만 선택하십시오: {', '.join(company_filters)}\n"
        if company_filters
        else ""
    )
    active_keys_json = json.dumps(active_story_keys, ensure_ascii=False)
    candidates_json = json.dumps(compact_candidates, ensure_ascii=False, indent=2)
    return (
        '아래 RSS/Atom 신규 후보 목록에서 반도체 카드 브리핑으로 작성할 가치가 있는 후보의 idx만 선별하여 '
        '{"selected_indices": [...]} 형식으로 반환하십시오.\n\n'
        "[1. 포함 기준 (Include)]\n"
        + filter_line
        + "- 대상 17개 기업: NVIDIA(GPU·AI 가속기·네트워킹·패키징·수출 규제 등 하드웨어 한정), "
        "AMD, Broadcom, Qualcomm, Arm, TSMC, Intel, 삼성전자(DS부문: 메모리·파운드리·시스템LSI·Exynos 한정), "
        "SMIC, SK하이닉스, Micron, CXMT, Texas Instruments, ASML, Applied Materials, Lam Research, Tokyo Electron\n"
        "- 주제: AI 가속기·GPU·CPU·ASIC·SoC·아날로그 칩 발표, 선단 파운드리 공정(2nm·3nm·GAA 등)·수율·첨단 패키징(CoWoS 등), "
        "HBM·DRAM·NAND 메모리 양산 및 공급 계약, 반도체 장비(EUV·식각·증착·도포현상), 신규 팹(Fab)·설비투자(CapEx)·보조금(CHIPS Act 등), "
        "반도체 수출 통제·관세·제재, 공급망·수요 지표가 포함된 실적 발표 및 대규모 수주·M&A\n"
        "- 단독 공식 발표나 단일 매체 기사라도 위 기준에 부합하는 실질적 뉴스라면 반드시 선택하십시오. 화제성(중복 보도 수)은 선택 기준이 아닙니다.\n"
        "- [공식 출시 및 중대 사고 보호] source_tier가 'tier1_official'인 공식 발표(신규 칩·공정·장비·수주·투자)는 기존 유사 기사와 대상 제품·고객사가 다르면 별도 신규 사건으로 반드시 선택하십시오. "
        "또한 주요 팹 사고(화재·지진·가동 중단), 보안 침해·기술 유출, 수출통제·제재 위반 및 기소·조치 기사도 반드시 포함하십시오.\n\n"
        "[2. 제외 기준 (Exclude)]\n"
        "- NVIDIA의 순수 AI 파운데이션 모델·에이전트 SW·LLM 벤치마크 등 소프트웨어 전용 기사 (프론티어 AI 섹터 관할)\n"
        "- 삼성전자의 스마트폰(갤럭시)·가전(TV·냉장고 등)·디스플레이 완제품 기사 (반도체 DS부문만 포함)\n"
        "- 휴머노이드·로보틱스·완성차 자율주행·드론 등 피지컬 AI 완제품 기사\n"
        "- 병원·임상시험·의료기기·신약 개발 등 헬스케어·바이오 AI 기사\n"
        '- 단순 주가 등락 중계("오늘 주가 몇 % 급등/급락"), 증권사 목표주가 리포트, 미확인 루머, 찌라시, 단순 의견·칼럼 기사\n'
        "- 아래 [최근 14일 기보도 스토리 키]의 단순 재보도 (단, '양산·출시', '설비투자', '수출 규제'에 해당하는 실질적 후속 사실이 추가된 경우는 포함)\n\n"
        "[3. 동일 사건 중복 제거 및 출처 신뢰도 우선순위]\n"
        "- 여러 후보가 동일한 사건·발표를 다루는 경우, 반드시 가장 권위 있는 출처 딱 1건만 선택하십시오.\n"
        "- 출처 신뢰도 우선순위: tier1_official(반도체 기업 공식 뉴스룸·정부 기관) > tier2_wire(Reuters·Bloomberg·WSJ·FT·연합뉴스·NHK·Nikkei 등 1차 통신사/경제지) > tier3_media(BBC·CNN·CNBC·SCMP·전자신문·ZDNet·TechCrunch·The Verge·Ars Technica·Wired 등 공영방송·IT/경제 전문지)\n"
        "- tier3_media 미만의 출처(비공식 블로그·커뮤니티·미검증 매체 등)는 반드시 제외하십시오.\n"
        "- 같은 등급 내에서는 공식 발표 수치·사실이 가장 구체적인 1건을 선택하십시오.\n\n"
        "[4. 출력 규칙]\n"
        '- 기준에 맞는 신규 뉴스가 없으면 {"selected_indices": []}를 반환하십시오.\n'
        "- 입력 목록에 존재하는 idx 정수만 중복 없이 오름차순으로 반환하십시오.\n\n"
        f"[최근 14일 기보도 스토리 키]\n{active_keys_json}\n\n"
        f"[신규 후보 목록]\n{candidates_json}\n"
    )


def _is_google_news_host(url: str) -> bool:
    host = urlparse(str(url or "").strip()).netloc.lower()
    return host == "news.google.com" or host.endswith(".news.google.com")


def _is_bad_redirect_host(url: str) -> bool:
    host = urlparse(str(url or "").strip()).netloc.lower()
    return any(
        host == bh or host.endswith(f".{bh}")
        for bh in ("news.google.com", "consent.google.com", "accounts.google.com")
    )


def resolve_google_news_url(url: str) -> tuple[str, str]:
    """Decode a Google News RSS URL into the canonical publisher URL.

    Returns (resolved_url, status) where status is 'ok', 'broken', or 'fallback'.
    """
    cleaned = str(url or "").strip()
    if not _is_google_news_host(cleaned):
        return cleaned, "ok"
    if re.search(r"[\s\x00-\x1f\x7f]", cleaned):
        return "", "broken"
    browser_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    try:
        resp = requests.get(cleaned, headers=browser_headers, timeout=10, allow_redirects=True)
        if resp.status_code in (400, 404, 410):
            return "", "broken"
        if resp.status_code == 429 or resp.status_code >= 500 or not resp.ok:
            return cleaned, "fallback"
        final_host = urlparse(resp.url).netloc.lower()
        if any(
            final_host == bh or final_host.endswith(f".{bh}")
            for bh in ("consent.google.com", "accounts.google.com")
        ):
            return cleaned, "fallback"
        html_text = resp.text
        m_sig = re.search(r'data-n-a-sg="([^"]+)"', html_text)
        m_ts = re.search(r'data-n-a-ts="([^"]+)"', html_text)
        m_id = re.search(r'data-n-a-id="([^"]+)"', html_text)
        if not (m_sig and m_ts and m_id):
            return cleaned, "fallback"
        payload = [
            [
                [
                    "Fbv4je",
                    json.dumps(
                        [
                            "garturlreq",
                            [
                                ["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
                                "X",
                                "X",
                                1,
                                [1, 1, 1],
                                1,
                                1,
                                None,
                                0,
                                0,
                                None,
                                0,
                            ],
                            m_id.group(1),
                            int(m_ts.group(1)),
                            m_sig.group(1),
                        ]
                    ),
                    None,
                    "generic",
                ]
            ]
        ]
        batch_resp = requests.post(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute",
            data={"f.req": json.dumps(payload)},
            headers={
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                "User-Agent": browser_headers["User-Agent"],
            },
            timeout=10,
        )
        if batch_resp.status_code == 429 or batch_resp.status_code >= 500 or not batch_resp.ok:
            return cleaned, "fallback"
        for line in batch_resp.text.splitlines():
            s = line.strip()
            if s.startswith("[") and "garturlres" in s:
                outer = json.loads(s)
                inner = json.loads(outer[0][2])
                if isinstance(inner, list) and len(inner) >= 2 and isinstance(inner[1], str):
                    candidate = inner[1].strip()
                    if (
                        candidate.startswith(("https://", "http://"))
                        and not re.search(r"[\s\x00-\x1f\x7f]", candidate)
                        and not _is_bad_redirect_host(candidate)
                    ):
                        return candidate, "ok"
        if '["wrb.fr","Fbv4je",null,null,null,[5]' in batch_resp.text:
            return "", "broken"
        return cleaned, "fallback"
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return cleaned, "fallback"


def bind_grounded_source_url(raw_item: Any, chunk: list[dict[str, str]]) -> bool:
    """Deterministically bind source_url from the input candidate chunk before Pydantic validation."""
    if not isinstance(raw_item, dict):
        return False
    chunk_urls = {str(c.get("url", "")).strip() for c in chunk if str(c.get("url", "")).strip()}
    chunk_rss_to_url = {
        str(c.get("rss_url", "")).strip(): str(c.get("url", "")).strip()
        for c in chunk
        if str(c.get("rss_url", "")).strip() and str(c.get("url", "")).strip()
    }
    cand_idx = raw_item.get("candidate_index")
    if isinstance(cand_idx, int) and not isinstance(cand_idx, bool) and 0 <= cand_idx < len(chunk):
        bound_url = str(chunk[cand_idx].get("url", "")).strip()
        if bound_url:
            raw_item["source_url"] = bound_url
            return True
    raw_url = str(raw_item.get("source_url", "")).strip()
    if raw_url in chunk_urls:
        return True
    if raw_url in chunk_rss_to_url:
        raw_item["source_url"] = chunk_rss_to_url[raw_url]
        return True
    print(f"[SKIP ungrounded source_url] {raw_url}", flush=True)
    return False


def enrich_selected_candidates_with_body(
    candidates: list[dict[str, str]],
    max_chars: int = 2500,
) -> list[dict[str, str]]:
    """Resolve Google News URLs and fetch public article body excerpts for Stage 1-selected candidates."""
    enriched_list: list[dict[str, str]] = []
    browser_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    for cand in candidates:
        enriched = dict(cand)
        rss_url = str(cand.get("rss_url") or cand.get("url") or "").strip()
        if not rss_url:
            continue
        enriched["rss_url"] = rss_url
        resolved_url, status = resolve_google_news_url(str(cand.get("url", "")).strip())
        if status == "broken":
            print(f"[SKIP broken Google News URL] {rss_url}", flush=True)
            continue
        if resolved_url != rss_url and _is_google_news_host(rss_url):
            print(f"[ResolveGNews] {rss_url[:60]} -> {resolved_url[:80]}", flush=True)
        enriched["url"] = resolved_url
        url = resolved_url
        host = urlparse(url).netloc.lower()
        if not url or _is_google_news_host(url):
            enriched_list.append(enriched)
            continue
        try:
            resp = requests.get(url, headers=browser_headers, timeout=6)
            if not resp.ok or "text/html" not in resp.headers.get("Content-Type", "").lower():
                enriched_list.append(enriched)
                continue
            article_match = re.search(r"(?is)<article\b.*?</article>", resp.text)
            raw_html = article_match.group(0) if article_match else resp.text
            cleaned_html = re.sub(
                r"(?is)<(script|style|noscript|header|footer|nav|aside|svg)\b.*?</\1>",
                " ",
                raw_html,
            )
            text = html_lib.unescape(re.sub(r"<[^>]+>", " ", cleaned_html))
            text = re.sub(r"\s+", " ", text).strip()
            current_snippet = str(cand.get("snippet", ""))
            if len(text) >= 300 and len(text) > len(current_snippet):
                enriched["snippet"] = text[:max_chars]
                print(
                    f"[BodyFetch] Enriched {host} ({len(current_snippet)} -> {len(enriched['snippet'])} chars)",
                    flush=True,
                )
        except requests.RequestException:
            pass
        enriched_list.append(enriched)
    return enriched_list


def build_prompt(
    lookback_days: int,
    active_story_keys: list[str],
    candidates: list[dict[str, str]],
    target_month: str = "",
    start_date: str = "",
    end_date: str = "",
    company_filters: tuple[str, ...] = (),
) -> str:
    """Build deterministic Stage 2 drafting prompt grounded solely on triaged candidates."""
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if start_date and end_date:
        period_line = (
            f"오늘 날짜(UTC): {today_utc}. 일회성 기간 백필 대상 기간: {start_date} ~ {end_date} "
            "(일회성 기간 백필 모드이므로 오늘 날짜가 아닌 해당 기간의 후보를 모두 정상 평가하십시오.).\n\n"
        )
    elif target_month:
        start_str, next_month_str = _month_bounds(target_month)
        end_dt = datetime.strptime(next_month_str, "%Y-%m-%d") - timedelta(days=1)
        end_str = end_dt.strftime("%Y-%m-%d")
        period_line = (
            f"오늘 날짜(UTC): {today_utc}. 과거 월 백필 대상 기간: {start_str} ~ {end_str} "
            "(역사적 백필 모드이므로 오늘 날짜가 아닌 해당 월 기간의 후보를 모두 정상 평가하십시오.).\n\n"
        )
    else:
        cutoff_date = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
        period_line = f"오늘 날짜(UTC): {today_utc}. 탐색 대상 기간: {cutoff_date} ~ {today_utc}.\n\n"
    filter_line = (
        f"- [기업 필터 제한] 이번 실행에서는 company 필드가 {', '.join(company_filters)}에 해당하는 카드만 생성하십시오.\n"
        if company_filters
        else ""
    )
    active_keys_text = ", ".join(active_story_keys) if active_story_keys else "없음"
    indexed_candidates = [dict(cand, candidate_index=idx) for idx, cand in enumerate(candidates)]
    candidates_json = json.dumps(indexed_candidates, ensure_ascii=False, indent=2)
    return (
        period_line
        + "포함 범위 (오직 아래 글로벌 반도체 기업 및 공급망 주제만 수집):\n"
        + filter_line
        + "- 대상 기업 (17개): NVIDIA(하드웨어·칩·패키징·수출 규제 한정), AMD, Broadcom, Qualcomm, Arm, "
        "TSMC, Intel, 삼성전자(DS부문 한정), SMIC, SK하이닉스, Micron, CXMT, Texas Instruments, "
        "ASML, Applied Materials, Lam Research, Tokyo Electron\n"
        "- 대상 주제: AI 가속기·GPU·CPU·ASIC·SoC·아날로그 칩, 선단 파운드리 공정·수율, 첨단 패키징, "
        "HBM·DRAM·NAND 메모리, 반도체 전공정 장비(노광·식각·증착·도포현상), 신규 팹·설비투자·보조금, "
        "반도체 수출 규제·관세, 공급망 수주·M&A·실적 가이던스\n\n"
        "엄격한 제외 범위 (하나라도 해당하면 절대 포함하지 말 것):\n"
        "- NVIDIA의 순수 AI 모델·소프트웨어·플랫폼 기사 (NVIDIA는 오직 GPU·가속기·네트워킹·패키징·파운드리·수출 규제 등 반도체 하드웨어 소식만 수록)\n"
        "- 삼성전자의 스마트폰·가전·디스플레이 등 비반도체 완제품 기사\n"
        "- 피지컬 AI / 로보틱스 / 휴머노이드 / 완성차 자율주행\n"
        "- 임상·병원 헬스케어 AI / 바이오·신약 연구\n"
        "- 단순 주가 등락 중계, 증권사 목표주가 리포트, 미확인 루머 및 의견 칼럼\n\n"
        "문체·어조 강제 통일 규칙 (어느 모델로 실행되든 반드시 준수):\n"
        "- 기업명은 반드시 공식 사명 표기(NVIDIA, Arm, TSMC, AMD, ASML, SMIC, CXMT, 삼성전자, SK하이닉스, Texas Instruments, Applied Materials, Lam Research, Tokyo Electron)를 따르십시오.\n"
        "- summary와 takeaway의 모든 문장은 예외 없이 정중한 격식체('~습니다.', '~입니다.')로만 종결하십시오.\n"
        "- 평서체('~다.', '~했다.', '~된다.', '~있다.'), 개조식('~함', '~임'), 해요체('~요.'), 감정적 과장 수식어는 절대 사용하지 마십시오.\n"
        "- 단정적·과장된 평가 금지: 특히 공식 확인 전인 수율·양산 루머나 단일 기업의 전망치에 대해 '독점 체제가 무너졌다', '완전히 따라잡았다', '시장을 장악했다' 같은 단정 표현을 쓰지 마십시오. '~라고 밝혔습니다', '~로 보도되었습니다', '양산 검증이 남아 있습니다'처럼 출처 귀속과 확인 상태를 객관적으로 서술하십시오.\n"
        "- 사실·수치·공정·공급망 영향 중심의 건조하고 객관적인 리서치 에디터 어조를 일관되게 유지하십시오.\n\n"
        "출처 및 카드 압축 작성 원칙 (Google Search 그라운딩 미사용):\n"
        "1. 아래 1차 선별을 통과한 후보 목록의 사실만 바탕으로 작성하고, 반드시 해당 후보의 정수 `candidate_index`를 그대로 반환하십시오. 후보에 없는 수치나 URL을 지어내지 마십시오.\n"
        "2. 공신력 검증, source_type 및 원문 제목 병기: tier1_official(기업 공식 뉴스룸·정부 기관)은 source_type='공식', tier2_wire/tier3_media(신뢰 통신사·국영/공영 방송·전문 매체)는 source_type='뉴스'로 표기하십시오. tier3_media 미만 출처는 절대 포함하지 마십시오. 특히 tier2_wire 및 tier3_media의 외국어 기사는 반드시 original_title에 원문 제목을 그대로 병기하되, ' - Reuters', ' - Bloomberg.com' 같은 언론사 접미사는 절대 포함하지 마십시오(한국어 원문 기사 또는 공식 발표는 original_title=\"\").\n"
        "3. 태그 규칙: topic에는 '/'로 여러 주제를 묶지 말고 반드시 단일 태그(예: 'AI 칩', '파운드리', '메모리', '장비', '패키징', '공정 기술', '아날로그', '수출 규제', '설비투자', '실적', '공급망', '아키텍처', '인수합병') 1개만 작성하십시오.\n"
        "4. 요약 길이(최소 3줄~최대 5줄) 및 핵심 키워드 보존: summary는 PC 기준 최소 3줄~최대 5줄(180~520자, 최소 3문장, 모든 문장 '~습니다/~입니다' 체)로 작성하십시오. 기사에 등장하는 핵심 고유명사(칩셋명·아키텍처·공정 노드·장비명·팹 위치·규제 기관명)와 핵심 수치(투자 금액·수율·대역폭·출하 일정·매출)를 절대 빠뜨리지 말고 구체적으로 반영하십시오. takeaway에는 과장 없이 1줄 공급망·산업 시사점('~습니다/~입니다' 체)을 작성하십시오.\n"
        f"5. 최근 14일 내 이미 다룬 story_key 목록: [{active_keys_text}]. "
        "단순 재보도는 제외하고, 양산·출시·설비투자·수출 규제 등 실질적 신규 사실이 있을 때만 "
        "is_material_followup=true, followup_type=('양산·출시'|'설비투자'|'수출 규제')로 작성하십시오.\n"
        "6. 기준에 부합하는 신규 소식이 없으면 items를 빈 배열 []로 반환하십시오.\n\n"
        f"1차 선별 통과 후보 목록:\n{candidates_json}\n"
    )


def extract_json_text(interaction: Any) -> str:
    direct = getattr(interaction, "output_text", None)
    if isinstance(direct, str) and direct.strip():
        raw = direct.strip()
    else:
        chunks: list[str] = []
        for output in getattr(interaction, "outputs", []) or []:
            text = getattr(output, "text", None)
            if isinstance(text, str) and text.strip():
                chunks.append(text.strip())
        raw = "\n".join(chunks).strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL).strip()
    return raw


def is_retryable_api_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    markers = (
        "429",
        "503",
        "resource_exhausted",
        "rate limit",
        "quota",
        "service_unavailable",
        "high demand",
        "unavailable",
        "overloaded",
        "timeout",
        "timed out",
    )
    return any(marker in msg for marker in markers)


def is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(m in msg for m in ("429", "resource_exhausted", "rate limit", "quota"))


@contextmanager
def _wall_clock_timeout(seconds: int) -> Iterator[None]:
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def _raise_timeout(_signum: int, _frame: Any) -> None:
        raise TimeoutError(f"Gemini call exceeded {seconds}s wall-clock timeout")

    prev_handler = signal.signal(signal.SIGALRM, _raise_timeout)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev_handler)


def is_daily_quota_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(m in msg for m in ("perday", "per day", "per_day", "requestsperday", "daily", "rpd"))


def is_model_unavailable_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        m in msg
        for m in ("404", "not found", "not_found", "unsupported model", "invalid model", "does not exist", "is not supported")
    )


def is_bad_request_error(exc: Exception) -> bool:
    """Detect HTTP 400 / invalid_request client errors so fallback chain and batch-skip can recover."""
    text = f"{type(exc).__name__} {exc}".lower()
    return any(
        m in text
        for m in ("400", "invalid_request", "invalid argument", "badrequesterror", "createinteractionclienterror")
    )


def _create_genai_client(api_key: str) -> Any:
    from google import genai  # pylint: disable=import-outside-toplevel

    try:
        return genai.Client(api_key=api_key, http_options={"retry_options": {"attempts": 1}})
    except Exception:  # noqa: BLE001
        return genai.Client(api_key=api_key)


def _pace_model_call(model_name: str, min_interval: float = MIN_CALL_INTERVAL_SECONDS) -> None:
    last_ts = _LAST_MODEL_CALL_AT.get(model_name)
    if last_ts is not None:
        elapsed = time.monotonic() - last_ts
        if elapsed < min_interval:
            wait_sec = min_interval - elapsed
            print(f"[Pace] Waiting {wait_sec:.1f}s before next {model_name} call...", flush=True)
            time.sleep(wait_sec)
    _LAST_MODEL_CALL_AT[model_name] = time.monotonic()


def call_gemini_with_retry_and_fallback(
    client: Any,
    system_instruction: str,
    prompt: str,
    schema: dict[str, Any],
    models: list[str] | None = None,
    max_output_tokens: int = 8192,
    gemma_min_interval: float | None = None,
) -> tuple[str, str]:
    """Call Gemini across ordered fallback models with RPD circuit-breaking and RPM pacing."""
    model_chain = models if models is not None else resolve_model_chain()
    http_timeout = float(os.getenv("GEMINI_HTTP_TIMEOUT", "45") or "45")
    wall_timeout = int(os.getenv("GEMINI_WALL_TIMEOUT", "75") or "75")
    last_error: Exception | None = None
    saw_quota_error = False

    for model_name in model_chain:
        max_attempts = 3
        rpm_retried = False
        pace_interval = (
            gemma_min_interval
            if (gemma_min_interval is not None and model_name.startswith("gemma"))
            else MIN_CALL_INTERVAL_SECONDS
        )
        for attempt in range(1, max_attempts + 1):
            _pace_model_call(model_name, min_interval=pace_interval)
            print(f"[Gemini] Requesting {model_name} (attempt {attempt}/{max_attempts})...", flush=True)
            try:
                with _wall_clock_timeout(wall_timeout):
                    gen_config: dict[str, Any] = {"max_output_tokens": max_output_tokens}
                    if not model_name.startswith("gemma"):
                        gen_config["thinking_level"] = "low"
                    interaction = client.interactions.create(
                        model=model_name,
                        system_instruction=system_instruction,
                        input=prompt,
                        generation_config=gen_config,
                        response_format={
                            "type": "text",
                            "mime_type": "application/json",
                            "schema": schema,
                        },
                        store=False,
                        timeout=http_timeout,
                    )
                return extract_json_text(interaction), model_name
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                err_snippet = str(exc).replace("\n", " ")[:200]
                if is_model_unavailable_error(exc):
                    print(f"[Fallback] {model_name} unavailable ({err_snippet}); switching model immediately.", flush=True)
                    break
                if is_rate_limit_error(exc):
                    saw_quota_error = True
                    if is_daily_quota_error(exc):
                        print(f"[CircuitBreaker] {model_name} daily RPD quota exhausted ({err_snippet}); switching model immediately.", flush=True)
                        break
                    if not rpm_retried and attempt < max_attempts:
                        rpm_retried = True
                        wait_sec = 18.0 + random.uniform(0.0, 2.0)
                        print(f"[RPM-Wait] {model_name} hit 429 RPM limit ({err_snippet}); waiting {wait_sec:.1f}s once...", flush=True)
                        time.sleep(wait_sec)
                        continue
                    print(f"[Fallback] {model_name} still rate-limited ({err_snippet}); switching to next fallback model.", flush=True)
                    break
                if is_retryable_api_error(exc):
                    if attempt < max_attempts:
                        wait_sec = (10.0 * attempt) + random.uniform(0.0, 2.0)
                        print(f"[Retry] {model_name} transient error ({type(exc).__name__}: {err_snippet}); waiting {wait_sec:.1f}s...", flush=True)
                        time.sleep(wait_sec)
                        continue
                    print(f"[Fallback] {model_name} failed after {max_attempts} attempts; switching model.", flush=True)
                    break
                if is_bad_request_error(exc):
                    print(f"[Fallback] {model_name} rejected request with 400 ({err_snippet}); switching model.", flush=True)
                    break
                raise

    if saw_quota_error:
        raise QuotaExhaustedError(f"All models exhausted quota/rate limits: {last_error}")
    if last_error is not None:
        raise last_error
    return "", ""


def parse_iso_date(date_text: str) -> datetime | None:
    if not date_text:
        return None
    try:
        cleaned = date_text.strip()
        if len(cleaned) == 10:
            return datetime.strptime(cleaned, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def prune_expired_reports(
    reported_map: dict[str, Any],
    now_utc: datetime,
    ttl_days: int = RETENTION_DAYS,
) -> dict[str, Any]:
    cutoff = now_utc - timedelta(days=ttl_days)
    kept: dict[str, Any] = {}
    for key, entry in reported_map.items():
        if isinstance(entry, dict):
            dt = parse_iso_date(str(entry.get("recorded_at") or entry.get("published_date") or ""))
        else:
            dt = parse_iso_date(str(entry))
        if dt is None or dt >= cutoff:
            kept[key] = entry
    return kept


def verify_live_source_url(url: str) -> bool:
    cleaned = str(url or "").strip()
    if not cleaned.startswith(("https://", "http://")) or re.search(r"[\s\x00-\x1f\x7f]", cleaned):
        return False
    browser_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    try:
        resp = requests.get(cleaned, headers=browser_headers, timeout=6, allow_redirects=True, stream=True)
        if resp.status_code in (400, 404, 410):
            return False
        final_path = urlparse(resp.url).path.rstrip("/").lower()
        if final_path in ("", "/changelog", "/news", "/blog", "/articles", "/press"):
            return False
        return True
    except requests.RequestException:
        return True


def is_clean_semi_news_item(item: SemiNewsItem) -> bool:
    """Enforce semiconductor scope, Nvidia hardware-only, Samsung DS-only, and anti-slop."""
    if not item.is_semiconductor_scope:
        return False
    combined = " ".join([item.title, item.topic, item.summary, item.takeaway])
    lowered = combined.lower()
    if any(banned in lowered for banned in EXCLUDED_DOMAIN_KEYWORDS):
        return False
    if item.company == "NVIDIA" and not any(hw in lowered for hw in NVIDIA_HARDWARE_REQUIRED_KEYWORDS):
        return False
    if any(slop in combined for slop in BANNED_SLOP_PHRASES):
        return False
    if not verify_live_source_url(item.source_url):
        print(f"[SKIP dead/generic URL] {item.source_url}", flush=True)
        return False
    return True


def load_reported() -> dict[str, Any]:
    if not REPORTED_PATH.exists():
        return {"reported": {}, "seen_urls": {}}
    data = json.loads(REPORTED_PATH.read_text(encoding="utf-8"))
    data.setdefault("reported", {})
    data.setdefault("seen_urls", {})
    return data


def load_news_index() -> dict[str, Any]:
    if not INDEX_DATA_PATH.exists():
        return {"items": []}
    return json.loads(INDEX_DATA_PATH.read_text(encoding="utf-8"))


def triage_semi_news_candidates(
    client: Any,
    active_story_keys: list[str],
    candidates: list[dict[str, str]],
    company_filters: tuple[str, ...] = (),
) -> tuple[list[dict[str, str]], list[dict[str, str]], str, bool]:
    triage_model = resolve_triage_model()
    system_instruction = (
        "당신은 글로벌 반도체 산업 뉴스의 1차 선별(Triage)만 수행하는 엄격한 분류기입니다. "
        "기사를 요약하거나 문장을 작성하지 말고, 규칙에 따라 카드화할 가치가 있는 후보의 idx 정수 목록만 JSON으로 반환하십시오."
    )
    schema = strip_schema_constraints(TriageSelectionResponse.model_json_schema())
    schema["additionalProperties"] = False
    selected: list[dict[str, str]] = []
    triaged_ok: list[dict[str, str]] = []
    quota_exhausted = False

    total_chunks = (len(candidates) + TRIAGE_CHUNK_SIZE - 1) // TRIAGE_CHUNK_SIZE
    for chunk_idx in range(total_chunks):
        chunk = candidates[chunk_idx * TRIAGE_CHUNK_SIZE : (chunk_idx + 1) * TRIAGE_CHUNK_SIZE]
        print(
            f"[Triage] Stage 1 chunk {chunk_idx + 1}/{total_chunks} ({len(chunk)} candidates -> {triage_model})",
            flush=True,
        )
        try:
            raw_json, used_model = call_gemini_with_retry_and_fallback(
                client=client,
                system_instruction=system_instruction,
                prompt=build_triage_prompt(
                    active_story_keys,
                    chunk,
                    company_filters=company_filters,
                ),
                schema=schema,
                models=[triage_model],
                max_output_tokens=1024,
            )
            triage_model = used_model or triage_model
        except QuotaExhaustedError as exc:
            print(f"[Triage] Stage 1 quota exhausted ({exc}); halting triage cleanly.", flush=True)
            quota_exhausted = True
            break
        except Exception as exc:  # noqa: BLE001
            if is_retryable_api_error(exc):
                print(
                    f"[Triage] Stage 1 chunk {chunk_idx + 1}/{total_chunks} failed ({type(exc).__name__}); "
                    "leaving chunk unrecorded for retry.",
                    flush=True,
                )
                continue
            raise

        triaged_ok.extend(chunk)
        if not raw_json:
            continue
        try:
            parsed = TriageSelectionResponse.model_validate_json(raw_json)
        except ValidationError as exc:
            print(f"[Triage] Invalid JSON schema response ({exc}); treating chunk as 0 selected.", flush=True)
            continue

        seen_idx: set[int] = set()
        for idx in sorted(parsed.selected_indices):
            if 0 <= idx < len(chunk) and idx not in seen_idx:
                seen_idx.add(idx)
                selected.append(chunk[idx])

    print(
        f"[Triage] Completed: triaged={len(triaged_ok)}/{len(candidates)}, selected={len(selected)}",
        flush=True,
    )
    return selected, triaged_ok, triage_model, quota_exhausted


def request_gemini_semi_news(
    client: Any,
    lookback_days: int,
    active_story_keys: list[str],
    candidates: list[dict[str, str]],
    backfill_mode: bool = False,
    target_month: str = "",
    start_date: str = "",
    end_date: str = "",
    company_filters: tuple[str, ...] = (),
) -> tuple[list[SemiNewsItem], str, bool, set[str], set[str], int]:
    system_instruction = (
        "당신은 글로벌 반도체 기업과 공급망 소식만 엄선해 카드 한 장으로 압축하는 중립적 리서치 에디터입니다. "
        "어느 모델로 실행되든 summary와 takeaway의 모든 문장은 예외 없이 정중한 격식체('~습니다.', '~입니다.')로만 작성하고, "
        "평서체('~다.', '~했다.', '~된다.')나 개조식('~함', '~임')은 절대 사용하지 마십시오. 1카드 1뉴스 원칙을 반드시 지키십시오."
    )
    schema = strip_schema_constraints(SemiNewsBatchResponse.model_json_schema())
    validated_items: list[SemiNewsItem] = []
    used_model = "none"
    quota_exhausted = False
    succeeded_urls: set[str] = set()
    failed_urls: set[str] = set()
    failed_batches = 0
    consecutive_failures = 0

    is_range_bf = bool(backfill_mode or target_month or (start_date and end_date))
    is_gemma_backfill = bool(is_range_bf and resolve_model_chain()[0].startswith("gemma"))
    batch_size = DRAFT_GEMMA_BATCH_SIZE if is_gemma_backfill else DRAFT_MEGA_BATCH_SIZE
    gemma_interval = GEMMA_BACKFILL_CALL_INTERVAL_SECONDS if is_gemma_backfill else None

    total_chunks = (len(candidates) + batch_size - 1) // batch_size
    run_start = time.monotonic()
    budget_sec = 2100 if is_gemma_backfill else (1320 if is_range_bf else MAX_RUN_SECONDS)

    for chunk_idx in range(total_chunks):
        chunk = candidates[chunk_idx * batch_size : (chunk_idx + 1) * batch_size]
        chunk_urls = {
            u
            for c in chunk
            for u in (str(c.get("url", "")).strip(), str(c.get("rss_url", "")).strip())
            if u
        }
        if time.monotonic() - run_start > budget_sec:
            print(
                f"[TimeGuard] Budget {budget_sec}s exceeded at batch {chunk_idx + 1}/{total_chunks}; keeping remaining URLs unseen.",
                flush=True,
            )
            for rem_cand in candidates[chunk_idx * batch_size :]:
                for u in (str(rem_cand.get("url", "")).strip(), str(rem_cand.get("rss_url", "")).strip()):
                    if u:
                        failed_urls.add(u)
            break
        print(
            f"[Draft] Stage 2 batch {chunk_idx + 1}/{total_chunks} ({len(chunk)} selected candidates, gemma_safe={is_gemma_backfill})",
            flush=True,
        )
        try:
            raw_json, used_model = call_gemini_with_retry_and_fallback(
                client=client,
                system_instruction=system_instruction,
                prompt=build_prompt(
                    lookback_days,
                    active_story_keys,
                    chunk,
                    target_month=target_month,
                    start_date=start_date,
                    end_date=end_date,
                    company_filters=company_filters,
                ),
                schema=schema,
                max_output_tokens=8192,
                gemma_min_interval=gemma_interval,
            )
        except Exception as exc:  # noqa: BLE001
            if not (isinstance(exc, QuotaExhaustedError) or is_retryable_api_error(exc) or is_bad_request_error(exc)):
                raise
            failed_batches += 1
            consecutive_failures += 1
            failed_urls.update(chunk_urls)
            print(
                f"[BatchSkip] Stage 2 batch {chunk_idx + 1}/{total_chunks} failed "
                f"(consecutive={consecutive_failures}/3, {type(exc).__name__}): {str(exc)[:180]}",
                flush=True,
            )
            if consecutive_failures >= 3:
                quota_exhausted = True
                for rem_cand in candidates[(chunk_idx + 1) * batch_size :]:
                    for u in (str(rem_cand.get("url", "")).strip(), str(rem_cand.get("rss_url", "")).strip()):
                        if u:
                            failed_urls.add(u)
                print("[CircuitBreaker] 3 consecutive batch failures; stopping early to preserve remaining URLs.", flush=True)
                break
            continue
        succeeded_urls.update(chunk_urls)
        consecutive_failures = 0
        if not raw_json:
            continue
        payload = json.loads(raw_json)
        raw_items = payload.get("items", []) if isinstance(payload, dict) else []
        if not isinstance(raw_items, list):
            continue
        for raw_item in raw_items:
            if not bind_grounded_source_url(raw_item, chunk):
                continue
            try:
                validated_items.append(SemiNewsItem.model_validate(raw_item))
            except ValidationError as exc:
                print(f"[SKIP invalid schema item] {exc}", flush=True)
    return validated_items, used_model, quota_exhausted, succeeded_urls, failed_urls, failed_batches


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate SentryRadar card-first semiconductor news.")
    parser.add_argument("--lookback-days", type=int, default=2)
    parser.add_argument("--month", default="")
    parser.add_argument("--start-date", default="")
    parser.add_argument("--end-date", default="")
    parser.add_argument("--ignore-seen-cache", action="store_true")
    parser.add_argument("--backfill-mode", action="store_true")
    parser.add_argument("--company-filter", default="")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    company_filters = tuple(x.strip() for x in args.company_filter.split(",") if x.strip())
    now_utc = datetime.now(timezone.utc)
    now_iso = now_utc.isoformat()
    target_month = args.month.strip()
    start_date, end_date = _validate_and_normalize_range(
        args.start_date, args.end_date, target_month, now_utc.date()
    )
    is_range_bf = bool(args.backfill_mode or target_month or (start_date and end_date))

    reported_payload = load_reported()
    raw_reported: dict[str, Any] = reported_payload.get("reported", {})
    raw_seen_urls: dict[str, Any] = reported_payload.get("seen_urls", {})

    reported_map = prune_expired_reports(raw_reported, now_utc, ttl_days=RETENTION_DAYS)
    seen_urls = prune_expired_reports(raw_seen_urls, now_utc, ttl_days=RETENTION_DAYS)
    pruned_changed = (len(reported_map) != len(raw_reported)) or (len(seen_urls) != len(raw_seen_urls))
    reported_payload["reported"] = reported_map
    reported_payload["seen_urls"] = seen_urls

    active_story_keys = sorted(
        {
            str(entry.get("story_key", ""))
            for entry in reported_map.values()
            if isinstance(entry, dict) and entry.get("story_key")
        }
    )

    rss_candidates = collect_semi_news_candidates(
        args.lookback_days,
        reported_map,
        seen_urls,
        target_month=target_month,
        start_date=start_date,
        end_date=end_date,
        ignore_seen_cache=bool(args.ignore_seen_cache),
        company_filters=company_filters,
    )
    candidate_source_by_url = {
        str(cand.get("url", "")).strip(): str(cand.get("source_name", "")).strip()
        for cand in rss_candidates
        if cand.get("url") and cand.get("source_name")
    }
    if not rss_candidates:
        print("No new semiconductor news candidates detected; skipping Gemini API call.")
        print(
            "[Summary] triage_model=none draft_model=none triaged=0 selected=0 created=0 quota_exhausted=false",
            flush=True,
        )
        return 0

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY environment variable is not set.")
    client = _create_genai_client(api_key)

    selected_candidates, triaged_candidates, triage_model, triage_quota_hit = triage_semi_news_candidates(
        client=client,
        active_story_keys=active_story_keys,
        candidates=rss_candidates,
        company_filters=company_filters,
    )
    quota_exhausted = triage_quota_hit
    succeeded_urls: set[str] = set()
    failed_urls: set[str] = set()
    failed_batches = 0
    if selected_candidates:
        is_gemma_bf = bool(is_range_bf and resolve_model_chain()[0].startswith("gemma"))
        enriched_selected = enrich_selected_candidates_with_body(
            selected_candidates, max_chars=1200 if is_gemma_bf else 2500
        )
        for cand in enriched_selected:
            src_name = str(cand.get("source_name", "")).strip()
            if src_name:
                for u in (str(cand.get("url", "")).strip(), str(cand.get("rss_url", "")).strip()):
                    if u:
                        candidate_source_by_url[u] = src_name
        (
            candidates,
            draft_model,
            draft_quota_hit,
            succeeded_urls,
            failed_urls,
            failed_batches,
        ) = request_gemini_semi_news(
            client=client,
            lookback_days=args.lookback_days,
            active_story_keys=active_story_keys,
            candidates=enriched_selected,
            backfill_mode=is_range_bf,
            target_month=target_month,
            start_date=start_date,
            end_date=end_date,
            company_filters=company_filters,
        )
        quota_exhausted = quota_exhausted or draft_quota_hit
    else:
        candidates = []
        draft_model = "none"

    index_payload = load_news_index()
    index_items: list[dict[str, Any]] = index_payload.setdefault("items", [])
    existing_ids = {str(entry.get("id", "")) for entry in index_items}
    existing_source_urls = {str(entry.get("source_url", "")) for entry in index_items}

    known_tags = load_topic_tags()
    tags_before = list(known_tags)
    created_count = 0
    for item in candidates:
        item.title = normalize_official_company_names(item.title)
        item.summary = normalize_official_company_names(enforce_formal_korean_style(item.summary))
        item.takeaway = normalize_official_company_names(enforce_formal_korean_style(item.takeaway))
        if item.item_id in reported_map or item.item_id in existing_ids:
            print(f"[SKIP duplicate item_id] {item.item_id}")
            continue
        if item.source_url in existing_source_urls:
            print(f"[SKIP duplicate source_url] {item.source_url}")
            continue
        if not is_clean_semi_news_item(item):
            print(f"[SKIP excluded/filtered] {item.item_id}")
            continue
        if company_filters and item.company not in company_filters:
            print(f"[SKIP company_filter mismatch] {item.item_id} ({item.company})")
            continue

        story_exists = item.story_key in active_story_keys
        is_followup = False
        if story_exists:
            if not item.is_material_followup or item.followup_type not in (
                "양산·출시",
                "설비투자",
                "수출 규제",
            ):
                print(f"[SKIP re-report without material update] {item.story_key}")
                continue
            is_followup = True

        display_title = item.title
        if is_followup and not display_title.startswith("[후속]"):
            display_title = f"[후속] {display_title}"

        clean_topic = normalize_single_topic(item.topic, known_tags)

        reported_map[item.item_id] = {
            "story_key": item.story_key,
            "company": item.company,
            "title": display_title,
            "published_date": item.published_date,
            "source_url": item.source_url,
            "recorded_at": now_iso,
        }
        active_story_keys.append(item.story_key)
        index_items.insert(
            0,
            {
                "id": item.item_id,
                "title": display_title,
                "original_title": strip_publisher_suffix(item.original_title, item.source_name, item.source_url),
                "date": item.published_date,
                "company": item.company,
                "source_type": item.source_type,
                "topic": clean_topic,
                "summary": item.summary,
                "takeaway": item.takeaway,
                "source_name": normalize_publisher_name(
                    candidate_source_by_url.get(item.source_url, item.source_name),
                    item.source_url,
                ),
                "source_url": item.source_url,
                "is_followup": is_followup,
            },
        )
        existing_ids.add(item.item_id)
        existing_source_urls.add(item.source_url)
        seen_urls[item.source_url] = now_iso
        created_count += 1
        print(f"[CREATED] {item.item_id} ({item.company})")

    seen_added = 0
    selected_url_set = {
        str(cand.get("url", "")).strip()
        for cand in selected_candidates
        if cand.get("url")
    }
    rejected_urls = {
        str(cand.get("url", "")).strip()
        for cand in triaged_candidates
        if str(cand.get("url", "")).strip() and str(cand.get("url", "")).strip() not in selected_url_set
    }
    urls_to_mark: set[str] = set()
    urls_to_mark.update(succeeded_urls)
    if succeeded_urls or (triaged_candidates and not selected_candidates):
        urls_to_mark.update(rejected_urls)
    urls_to_mark.difference_update(failed_urls)
    for cand_url in urls_to_mark:
        if cand_url and cand_url not in seen_urls:
            seen_urls[cand_url] = now_iso
            seen_added += 1

    if known_tags != tags_before:
        TOPIC_TAGS_PATH.write_text(
            json.dumps({"tags": known_tags}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    if created_count > 0:
        REPORTED_PATH.write_text(
            json.dumps(reported_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        INDEX_DATA_PATH.write_text(
            json.dumps(index_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    elif seen_added > 0 or pruned_changed:
        REPORTED_PATH.write_text(
            json.dumps(reported_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Updated seen_urls (+{seen_added}) / pruned entries; no new semiconductor news cards created.")
    else:
        print("No new semiconductor news cards created.")

    print(
        f"[Summary] triage_model={triage_model} draft_model={draft_model} "
        f"triaged={len(triaged_candidates)} selected={len(selected_candidates)} "
        f"created={created_count} seen_added={seen_added} "
        f"failed_batches={failed_batches} failed_urls={len(failed_urls)} "
        f"quota_exhausted={'true' if quota_exhausted else 'false'}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
