"""Strict numeric provenance verifier: every numeric claim in prose must match claims[]."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from src.schemas import Claim

# Matches ISO dates so date components are recognised explicitly and not mistaken for prices.
_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY_MON_DATE_RE = re.compile(
    r"\b(\d{1,2})[-\s](?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-\s](\d{4})\b",
    re.IGNORECASE,
)
_FY_RE = re.compile(r"\bFY\s?(\d{2,4})\b", re.IGNORECASE)
_CY_RE = re.compile(r"\bCY\s?(\d{2,4})\b", re.IGNORECASE)
# Matches Indian/Western comma-grouped numbers, decimals, signed numbers, and optional %.
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])([+\-−]?(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?)(%?)")
_SHA_PREFIX_RE = re.compile(r"sha256:[0-9a-f]{8,}", re.IGNORECASE)
# Non-metric NSE structural labels (index names, horizon tags, dict path indices, tool names).
_NON_METRIC_LABELS_RE = re.compile(
    r"(?:"
    r"\bnifty\s+(?:next\s+)?(?:50|100|200|500)"
    r"|\bnifty\s+(?:midcap|smallcap|smlcap)\s+(?:50|100|250)"
    r"|\b52[-_\s]?w(?:eek)?(?:[-_\s]?(?:high|low|range))?"
    r"|from_52w_(?:high|low)(?:_pct|_date)?"
    r"|52w_(?:high|low)(?:_pct|_date)?"
    r"|\bget_52_week_high_low\b"
    r"|(?:^|[\s_:(])(?:1|2|3|6|12)[DWMY](?=$|[\s_:),.])"
    r"|\bp\d{2}\b"
    r")",
    re.IGNORECASE,
)
_ARRAY_INDEX_RE = re.compile(r"\[\d+\]")
_TIME_HM_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?Z?\b")
_RATIO_TAG_RE = re.compile(r"\b\d{1,2}:\d{1,2}\b")
_UNIT_HORIZON_RE = re.compile(r"\b(?:10|20|30|50|100|200|252)[-\s]?day\b", re.IGNORECASE)


@dataclass
class NumericVerificationResult:
    """Outcome of numeric provenance verification."""

    verified: bool
    checked_count: int = 0
    matched_count: int = 0
    unmatched_tokens: list[str] = field(default_factory=list)


def _normalise_number_str(raw: str) -> float | None:
    cleaned = raw.replace(",", "").replace("−", "-").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _collect_allowed_values(claims: list[Claim], question_text: str) -> set[float]:
    allowed: set[float] = set()

    def add_float(val: float) -> None:
        allowed.add(val)
        allowed.add(abs(val))
        for decimals in (0, 1, 2, 3, 4):
            r = round(val, decimals)
            allowed.add(r)
            allowed.add(abs(r))

    symbols_seen: set[str] = set()
    for claim in claims:
        if claim.symbol:
            symbols_seen.add(claim.symbol)
        if isinstance(claim.value, (int, float)) and not isinstance(claim.value, bool):
            add_float(float(claim.value))
        elif isinstance(claim.value, str):
            parsed = _normalise_number_str(claim.value.replace("%", ""))
            if parsed is not None:
                add_float(parsed)

        # Numbers embedded in structured claim text/date metadata are grounded too.
        for date_source in (claim.source.as_of or "", claim.source.fetched_at or ""):
            norm_ds = _normalise_text(date_source)
            for m in _ISO_DATE_RE.finditer(norm_ds):
                for part in m.groups():
                    add_float(float(int(part)))
            for m in _DMY_MON_DATE_RE.finditer(norm_ds):
                for part in m.groups():
                    add_float(float(int(part)))
        for arg_val in claim.source.arguments.values():
            if isinstance(arg_val, (int, float)) and not isinstance(arg_val, bool):
                add_float(float(arg_val))
            elif isinstance(arg_val, str):
                for m in _ISO_DATE_RE.finditer(_normalise_text(arg_val)):
                    for part in m.groups():
                        add_float(float(int(part)))

    # Allow structural counts (e.g., ranking positions 1..len(claims) or len(symbols)).
    if claims:
        add_float(float(len(claims)))
        max_rank = max(len(symbols_seen), len(claims))
        for idx in range(1, min(max_rank, 20) + 1):
            add_float(float(idx))

    # Allow ISO date tokens echoed from the user question (never arbitrary currency/percent).
    for m in _ISO_DATE_RE.finditer(question_text):
        for part in m.groups():
            add_float(float(int(part)))
    for m in _FY_RE.finditer(question_text):
        add_float(float(int(m.group(1))))
    for m in _CY_RE.finditer(question_text):
        add_float(float(int(m.group(1))))

    return allowed


def _normalise_text(text: str) -> str:
    """Normalise narrow no-break spaces and non-breaking unicode hyphens from LLM outputs."""
    norm = unicodedata.normalize("NFKC", text)
    return (
        norm.replace("\u2011", "-")
        .replace("\u2010", "-")
        .replace("\u2013", "-")
        .replace("\u2212", "-")
    )


def _strip_non_metric_spans(text: str) -> str:
    """Remove SHA hashes, array indices, tool/index labels, and FY/CY tags before scanning."""
    cleaned = _normalise_text(text)
    cleaned = _SHA_PREFIX_RE.sub("", cleaned)
    cleaned = _ARRAY_INDEX_RE.sub("", cleaned)
    cleaned = _NON_METRIC_LABELS_RE.sub("LABEL", cleaned)
    cleaned = _UNIT_HORIZON_RE.sub("HORIZON", cleaned)
    cleaned = _TIME_HM_RE.sub(" ", cleaned)
    cleaned = _FY_RE.sub("FY", cleaned)
    cleaned = _CY_RE.sub("CY", cleaned)
    # Remove corporate action ratio tags only when preceded by bonus/split wording.
    cleaned = re.sub(
        r"(?i)(bonus|split)\s+\d{1,2}:\d{1,2}",
        r"\1 RATIO",
        cleaned,
    )
    return cleaned


def _matches_any(value: float, allowed: set[float], tolerance: float) -> bool:
    return any(abs(value - ref) <= tolerance for ref in allowed)


def verify_numeric_provenance(
    answer_text: str,
    claims: list[Claim],
    question_text: str = "",
    tolerance: float = 0.05,
) -> NumericVerificationResult:
    """Verify every numeric literal in answer_text maps to a grounded Claim within tolerance."""
    if not answer_text.strip():
        return NumericVerificationResult(verified=True)

    allowed = _collect_allowed_values(claims, question_text)
    scrubbed = _strip_non_metric_spans(answer_text)

    # Validate ISO date tokens only if date parts exist in allowed grounded dates.
    checked = 0
    matched = 0
    unmatched: list[str] = []

    for date_match in _ISO_DATE_RE.finditer(scrubbed):
        date_str = date_match.group(0)
        parts = [float(int(p)) for p in date_match.groups()]
        if not all(_matches_any(p, allowed, 0.0) for p in parts):
            unmatched.append(date_str)
            checked += 1
        else:
            matched += 1
            checked += 1
    scrubbed = _ISO_DATE_RE.sub(" ", scrubbed)

    # Validate DD-Mon-YYYY dates (used by NSE live index quotes).
    for dmy_match in _DMY_MON_DATE_RE.finditer(scrubbed):
        date_str = dmy_match.group(0)
        parts = [float(int(p)) for p in dmy_match.groups()]
        if not all(_matches_any(p, allowed, 0.0) for p in parts):
            unmatched.append(date_str)
            checked += 1
        else:
            matched += 1
            checked += 1
    scrubbed = _DMY_MON_DATE_RE.sub(" ", scrubbed)

    # Strip remaining standalone HH:MM:SS timestamps (already scrubbed in helper too).
    scrubbed = _TIME_HM_RE.sub(" ", scrubbed)

    for match in _NUMBER_RE.finditer(scrubbed):
        raw_num, pct_flag = match.group(1), match.group(2)
        token_display = f"{raw_num}{pct_flag}"
        value = _normalise_number_str(raw_num)
        if value is None:
            continue

        # Small list ordinals like "1." or "2)" at line start are structural if claims exist.
        start_pos = match.start()
        end_pos = match.end()
        if (
            pct_flag == ""
            and "." not in raw_num
            and start_pos >= 0
            and end_pos < len(scrubbed)
            and scrubbed[end_pos] in {".", ")"}
            and 1 <= abs(value) <= max(10, len(claims))
            and (start_pos == 0 or scrubbed[start_pos - 1] in {"\n", " "})
            and (start_pos == 0 or scrubbed[:start_pos].rstrip().endswith(("\n", "")))
            and end_pos + 1 < len(scrubbed)
            and scrubbed[end_pos + 1].isspace()
        ):
            # Treat bare bullet numbering as structural only when not followed by a decimal.
            continue

        checked += 1
        # Check exact signed value first; for unsigned mentions (e.g. "fell 3.2%"), allow abs match.
        is_explicit_negative = raw_num.startswith(("-", "−"))
        if is_explicit_negative:
            signed_allowed = {
                float(c.value)
                for c in claims
                if isinstance(c.value, (int, float)) and not isinstance(c.value, bool)
            }
            ctx = scrubbed[max(0, start_pos - 25) : start_pos].lower()
            neg_cue = any(
                w in ctx
                for w in ("fell", "drop", "declin", "down", "loss", "decreas", "minus", "negative")
            )
            if _matches_any(value, signed_allowed, tolerance) or (
                _matches_any(abs(value), allowed, tolerance) and neg_cue
            ):
                matched += 1
            else:
                unmatched.append(token_display)
        elif _matches_any(value, allowed, tolerance):
            matched += 1
        else:
            unmatched.append(token_display)

    return NumericVerificationResult(
        verified=(len(unmatched) == 0),
        checked_count=checked,
        matched_count=matched,
        unmatched_tokens=unmatched,
    )
