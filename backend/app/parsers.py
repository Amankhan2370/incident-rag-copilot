"""
Log format detection and lightweight parsing.

Goals:
- Be robust to messy real-world logs.
- Extract best-effort timestamp + severity (ERROR/WARN/INFO/DEBUG) to support chunking.
- Never fail ingestion because of a few malformed lines.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Optional


_LEVEL_RE = re.compile(r"\b(?P<lvl>TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL|CRITICAL)\b", re.I)
_JAVA_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d{3,6})?)\s+(?P<lvl>[A-Z]+)\b"
)
# RFC3164-ish: "Mmm dd HH:MM:SS host app[pid]: msg"
_SYSLOG3164_RE = re.compile(
    r"^(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<hms>\d{2}:\d{2}:\d{2})\s+(?P<rest>.*)$"
)
# RFC5424-ish: "<PRI>1 2025-01-01T00:00:00Z host app - - - msg"
_SYSLOG5424_RE = re.compile(r"^<\d+>\d+\s+(?P<ts>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)\s+")

_MONTHS = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "May": 5,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Oct": 10,
    "Nov": 11,
    "Dec": 12,
}


@dataclass(frozen=True)
class ParsedLine:
    line_no: int
    raw: str
    message: str
    ts: Optional[datetime]
    level: Optional[str]

    @property
    def is_error(self) -> bool:
        if not self.level:
            return False
        return self.level.upper() in {"ERROR", "FATAL", "CRITICAL"}

    @property
    def is_warn(self) -> bool:
        if not self.level:
            return False
        return self.level.upper() in {"WARN", "WARNING"}


def detect_format(sample_lines: list[str]) -> str:
    """Heuristically detect a log format from a small sample."""

    if not sample_lines:
        return "unknown"

    json_hits = 0
    logfmt_hits = 0
    syslog_hits = 0
    java_hits = 0

    for ln in sample_lines:
        s = ln.strip()
        if not s:
            continue

        if (s.startswith("{") and s.endswith("}")) or (s.startswith("{") and ":" in s):
            try:
                json.loads(s)
                json_hits += 1
                continue
            except Exception:
                pass

        # logfmt: "key=value key2=value2 ..."
        if "=" in s and re.search(r"\b\w+=", s):
            logfmt_hits += 1

        if _SYSLOG5424_RE.match(s) or _SYSLOG3164_RE.match(s):
            syslog_hits += 1

        if _JAVA_RE.match(s):
            java_hits += 1

    # pick the strongest signal; require at least a couple hits when possible
    scores = {
        "json": json_hits,
        "logfmt": logfmt_hits,
        "syslog": syslog_hits,
        "java": java_hits,
    }
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        return "unknown"
    return best


def parse_lines(lines: Iterable[str], fmt: str) -> list[ParsedLine]:
    parsed: list[ParsedLine] = []
    for i, raw in enumerate(lines, start=1):
        raw = raw.rstrip("\n")
        if fmt == "json":
            parsed.append(_parse_json_line(i, raw))
        elif fmt == "logfmt":
            parsed.append(_parse_logfmt_line(i, raw))
        elif fmt == "syslog":
            parsed.append(_parse_syslog_line(i, raw))
        elif fmt == "java":
            parsed.append(_parse_java_line(i, raw))
        else:
            parsed.append(_parse_fallback_line(i, raw))
    return parsed


def _parse_json_line(line_no: int, raw: str) -> ParsedLine:
    try:
        obj = json.loads(raw)
        ts = _extract_ts(obj)
        lvl = _extract_level(obj)
        msg = _extract_message(obj) or raw
        return ParsedLine(line_no=line_no, raw=raw, message=msg, ts=ts, level=lvl)
    except Exception:
        return _parse_fallback_line(line_no, raw)


def _parse_logfmt_line(line_no: int, raw: str) -> ParsedLine:
    kv = _parse_logfmt(raw)
    ts = _extract_ts(kv)
    lvl = _extract_level(kv)
    msg = kv.get("msg") or kv.get("message") or raw
    return ParsedLine(line_no=line_no, raw=raw, message=str(msg), ts=ts, level=lvl)


def _parse_syslog_line(line_no: int, raw: str) -> ParsedLine:
    s = raw.strip()
    m = _SYSLOG5424_RE.match(s)
    ts: Optional[datetime] = None
    if m:
        ts = _parse_iso8601(m.group("ts"))
    else:
        m2 = _SYSLOG3164_RE.match(s)
        if m2:
            # no year/timezone; assume current year + local timezone unknown -> treat as UTC-ish
            now = datetime.now(timezone.utc)
            mon = _MONTHS.get(m2.group("mon"), now.month)
            day = int(m2.group("day"))
            h, mi, sec = (int(x) for x in m2.group("hms").split(":"))
            ts = datetime(now.year, mon, day, h, mi, sec, tzinfo=timezone.utc)
    lvl = _match_level(raw)
    return ParsedLine(line_no=line_no, raw=raw, message=raw, ts=ts, level=lvl)


def _parse_java_line(line_no: int, raw: str) -> ParsedLine:
    m = _JAVA_RE.match(raw)
    ts = None
    lvl = None
    if m:
        ts = _parse_java_ts(m.group("ts"))
        lvl = m.group("lvl")
    if not lvl:
        lvl = _match_level(raw)
    return ParsedLine(line_no=line_no, raw=raw, message=raw, ts=ts, level=lvl)


def _parse_fallback_line(line_no: int, raw: str) -> ParsedLine:
    # try to find any recognizable ISO timestamp and a level token
    ts = _find_any_ts(raw)
    lvl = _match_level(raw)
    return ParsedLine(line_no=line_no, raw=raw, message=raw, ts=ts, level=lvl)


def _match_level(text: str) -> Optional[str]:
    m = _LEVEL_RE.search(text)
    if not m:
        return None
    lvl = m.group("lvl").upper()
    if lvl == "WARNING":
        return "WARN"
    if lvl == "CRITICAL":
        return "ERROR"
    return lvl


def _parse_logfmt(s: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    # simple logfmt parser: handles quoted values; doesn't aim for full spec
    for m in re.finditer(r"(\w+)=((\"[^\"]*\")|(\S+))", s):
        k = m.group(1)
        v = m.group(2)
        if v.startswith('"') and v.endswith('"'):
            v = v[1:-1]
        out[k] = v
    return out


def _extract_message(obj: Any) -> Optional[str]:
    if isinstance(obj, dict):
        for k in ("message", "msg", "log", "event", "error"):
            if k in obj and isinstance(obj[k], (str, int, float)):
                return str(obj[k])
    return None


def _extract_level(obj: Any) -> Optional[str]:
    if isinstance(obj, dict):
        for k in ("level", "lvl", "severity", "log.level", "logLevel"):
            if k in obj:
                v = str(obj[k]).upper()
                if v == "WARNING":
                    v = "WARN"
                if v in {"TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL", "CRITICAL"}:
                    return "ERROR" if v in {"FATAL", "CRITICAL"} else v
    return None


def _extract_ts(obj: Any) -> Optional[datetime]:
    if isinstance(obj, dict):
        for k in ("@timestamp", "timestamp", "time", "ts", "datetime"):
            if k in obj:
                return _parse_any_ts(str(obj[k]))
    return None


def _parse_any_ts(s: str) -> Optional[datetime]:
    s = s.strip()
    if not s:
        return None
    dt = _parse_iso8601(s)
    if dt:
        return dt
    # java "YYYY-MM-DD HH:MM:SS,mmm"
    try:
        return _parse_java_ts(s)
    except Exception:
        return None


def _parse_iso8601(s: str) -> Optional[datetime]:
    try:
        if s.endswith("Z"):
            s = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _parse_java_ts(s: str) -> Optional[datetime]:
    s = s.replace(",", ".")
    # allow no fractional seconds
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def _find_any_ts(text: str) -> Optional[datetime]:
    # fast-ish ISO scan
    m = re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?", text)
    if m:
        return _parse_any_ts(m.group(0))
    m2 = re.search(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d{3,6})?", text)
    if m2:
        return _parse_any_ts(m2.group(0))
    return None

