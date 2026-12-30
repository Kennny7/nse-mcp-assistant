"""Deterministic date and fiscal/calendar window parsing in IST."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY_DATE_RE = re.compile(r"\b(\d{1,2})[-/](\d{1,2})[-/](\d{4})\b")
_TEXT_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+(\d{4})\b",
    re.IGNORECASE,
)
_MONTH_MAP = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_FY_RE = re.compile(r"\bFY\s?(\d{2,4})\b", re.IGNORECASE)
_CY_RE = re.compile(r"\b(?:CY\s?)?(20\d{2})\b", re.IGNORECASE)


@dataclass
class DateWindow:
    """Resolved date or range extracted from a user question."""

    mode: str  # "single" | "range" | "live" | "unspecified"
    start_date: date | None = None
    end_date: date | None = None
    label: str = ""
    relative_assumed: bool = False


def get_reference_date(override: str | None = None) -> date:
    """Return anchor date (explicit override or current IST date)."""
    if override:
        try:
            return date.fromisoformat(override.strip())
        except ValueError:
            pass
    return datetime.now(IST).date()


def _parse_single_dates(text: str) -> list[date]:
    found: list[date] = []
    for m in _ISO_DATE_RE.finditer(text):
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if d not in found:
                found.append(d)
        except ValueError:
            continue
    for m in _DMY_DATE_RE.finditer(text):
        try:
            d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            if d not in found:
                found.append(d)
        except ValueError:
            continue
    for m in _TEXT_DATE_RE.finditer(text):
        mon = _MONTH_MAP.get(m.group(2).lower())
        if mon:
            try:
                d = date(int(m.group(3)), mon, int(m.group(1)))
                if d not in found:
                    found.append(d)
            except ValueError:
                continue
    found.sort()
    return found


def resolve_date_window(text: str, reference_date: date | None = None) -> DateWindow:
    """Parse explicit dates, Indian FY ranges, CY years, or relative windows."""
    ref = reference_date or get_reference_date()
    lowered = text.lower()

    # 1. Explicit current-day / live intent.
    if any(
        phrase in lowered
        for phrase in (
            "today",
            "live price",
            "current price",
            "right now",
            "intraday",
            "ltp now",
            "latest quote",
            "current quote",
        )
    ):
        return DateWindow(mode="live", start_date=ref, end_date=ref, label="live_snapshot")

    # 2. Explicit FY (Indian fiscal year: Apr 1 (Y-1) to Mar 31 (Y)).
    fy_match = _FY_RE.search(text)
    if fy_match:
        yr_raw = int(fy_match.group(1))
        end_yr = 2000 + yr_raw if yr_raw < 100 else yr_raw
        start_d = date(end_yr - 1, 4, 1)
        end_d = min(date(end_yr, 3, 31), ref)
        return DateWindow(
            mode="range", start_date=start_d, end_date=end_d, label=f"FY{end_yr % 100:02d}"
        )

    # 3. Explicit single/multiple dates (ISO, DD-MM-YYYY, or "31 Dec 2024").
    dates = _parse_single_dates(text)
    if len(dates) >= 2:
        return DateWindow(
            mode="range",
            start_date=dates[0],
            end_date=dates[-1],
            label=f"{dates[0].isoformat()}_to_{dates[-1].isoformat()}",
        )
    if len(dates) == 1:
        return DateWindow(
            mode="single",
            start_date=dates[0],
            end_date=dates[0],
            label=dates[0].isoformat(),
        )

    # 4. Relative phrases.
    if (
        "last year" in lowered
        or "past year" in lowered
        or "past 12 months" in lowered
        or "1 year" in lowered
    ):
        end_d = ref
        start_d = date(ref.year - 1, ref.month, min(ref.day, 28))
        return DateWindow(
            mode="range",
            start_date=start_d,
            end_date=end_d,
            label=f"trailing_1y_to_{end_d.isoformat()}",
            relative_assumed=True,
        )
    if (
        "last month" in lowered
        or "past month" in lowered
        or "30 days" in lowered
        or "last 30 days" in lowered
    ):
        return DateWindow(
            mode="range",
            start_date=ref - timedelta(days=30),
            end_date=ref,
            label=f"trailing_30d_to_{ref.isoformat()}",
            relative_assumed=True,
        )
    if "last week" in lowered or "past week" in lowered or "7 days" in lowered:
        return DateWindow(
            mode="range",
            start_date=ref - timedelta(days=7),
            end_date=ref,
            label=f"trailing_7d_to_{ref.isoformat()}",
            relative_assumed=True,
        )
    if "ytd" in lowered or "year to date" in lowered or "this year" in lowered:
        return DateWindow(
            mode="range",
            start_date=date(ref.year, 1, 1),
            end_date=ref,
            label=f"YTD_{ref.year}",
            relative_assumed=True,
        )
    if "52-week" in lowered or "52 week" in lowered or "52w" in lowered:
        return DateWindow(
            mode="range",
            start_date=ref - timedelta(days=365),
            end_date=ref,
            label=f"52w_to_{ref.isoformat()}",
        )
    if "yesterday" in lowered:
        y = ref - timedelta(days=1)
        return DateWindow(mode="single", start_date=y, end_date=y, label=y.isoformat())

    # 5. Standalone calendar year (e.g., "in 2024" or "CY2025").
    cy_match = _CY_RE.search(text)
    if cy_match:
        yr = int(cy_match.group(1))
        return DateWindow(
            mode="range",
            start_date=date(yr, 1, 1),
            end_date=min(date(yr, 12, 31), ref),
            label=f"CY{yr}",
        )

    return DateWindow(mode="unspecified", label="unspecified")
