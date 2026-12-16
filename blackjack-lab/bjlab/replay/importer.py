"""Read an event CSV into ordered per-table streams, rejecting what cannot be trusted.

Nothing here looks at card ranks to make a decision.  The importer only:
  * checks each row's syntax,
  * orders rows by event_index inside each (source_id, table_id) stream,
  * marks duplicate rows and duplicate event_index values as rejected,
  * detects the same shoe recorded by more than one source (repeated views),
  * plans the chronological exploration/holdout split from shuffle events alone.

A rejected row stays in the stream as a marker.  When the replay engine meets
it, it stops trusting the count until the next confirmed shuffle.
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from pathlib import Path

from .schema import BASE_COLUMNS, Event, RowError, parse_row


@dataclass
class ImportResult:
    streams: dict  # (source_id, table_id) -> list[Event] in replay order
    rejections: list = field(default_factory=list)  # dicts: line, table_id, event_index, reason
    rows_read: int = 0
    repeated_views: set = field(default_factory=set)  # (source_id, table_id, shoe_id) to skip
    has_timestamps: bool = False
    extra_columns_present: bool = True


class ImportError_(ValueError):
    """The file as a whole cannot be used (for example a missing column)."""


def _invalid(table_id, source_id, event_index, line, reason, shoe_id="", round_id=None) -> Event:
    return Event(
        table_id=table_id, shoe_id=shoe_id, round_id=round_id, event_index=event_index, timestamp="", ts=None,
        event_type="_invalid", seat="", hand_id="", rank=None, amount=None, rule_set="", source_id=source_id,
        card_id="", action="", line=line, invalid_reason=reason,
    )


def read_rows(path: Path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise ImportError_("empty file")
        missing = [c for c in BASE_COLUMNS if c not in reader.fieldnames]
        if missing:
            raise ImportError_(f"missing required columns: {', '.join(missing)}")
        yield reader.fieldnames
        for line, row in enumerate(reader, start=2):
            yield line, row


def build_streams(rows, fieldnames=None) -> ImportResult:
    """`rows` yields (line, dict).  Usable directly for in-memory event sources."""
    result = ImportResult(streams={})
    if fieldnames is not None:
        result.extra_columns_present = "card_id" in fieldnames and "action" in fieldnames
    seen_rows = {}
    last_index = {}
    for line, row in rows:
        result.rows_read += 1
        table_id = (row.get("table_id") or "").strip()
        source_id = (row.get("source_id") or "").strip()
        key = (source_id, table_id)
        fingerprint = tuple((row.get(c) or "").strip() for c in sorted(row))
        try:
            ev = parse_row(row, line)
        except RowError as exc:
            reason = f"row rejected: {exc}"
            try:
                idx = int((row.get("event_index") or "").strip())
            except ValueError:
                idx = last_index.get(key, -1)
            result.rejections.append({"line": line, "table_id": table_id, "event_index": idx, "reason": reason})
            if table_id:
                result.streams.setdefault(key, []).append(_invalid(table_id, source_id, idx, line, reason))
            continue
        if fingerprint in seen_rows:
            reason = f"duplicate row (same as line {seen_rows[fingerprint]})"
            result.rejections.append({"line": line, "table_id": table_id, "event_index": ev.event_index, "reason": reason})
            result.streams.setdefault(key, []).append(_invalid(table_id, source_id, ev.event_index, line, reason, ev.shoe_id, ev.round_id))
            continue
        seen_rows[fingerprint] = line
        last_index[key] = ev.event_index
        if ev.ts is not None:
            result.has_timestamps = True
        result.streams.setdefault(key, []).append(ev)

    for key, events in result.streams.items():
        events.sort(key=lambda e: (e.event_index, e.line))
        prev = None
        for i, ev in enumerate(events):
            if prev is not None and ev.event_type != "_invalid" and prev.event_type != "_invalid" and ev.event_index == prev.event_index:
                reason = f"duplicate event_index {ev.event_index} (first seen on line {prev.line})"
                result.rejections.append({"line": ev.line, "table_id": ev.table_id, "event_index": ev.event_index, "reason": reason})
                events[i] = _invalid(ev.table_id, ev.source_id, ev.event_index, ev.line, reason, ev.shoe_id, ev.round_id)
                continue
            if ev.event_type != "_invalid":
                prev = ev

    # the same shoe seen through more than one source: keep one view only
    owners = {}
    for (source_id, table_id), events in sorted(result.streams.items()):
        for ev in events:
            if ev.event_type == "shuffle":
                first = owners.setdefault((table_id, ev.shoe_id), source_id)
                if first != source_id:
                    result.repeated_views.add((source_id, table_id, ev.shoe_id))
                    result.rejections.append({
                        "line": ev.line, "table_id": table_id, "event_index": ev.event_index,
                        "reason": f"repeated view of shoe {ev.shoe_id} (already provided by source {first!r}); excluded",
                    })
    return result


def read_events(path: Path) -> ImportResult:
    gen = read_rows(Path(path))
    fieldnames = next(gen)
    return build_streams(gen, fieldnames)


def plan_holdout(result: ImportResult, holdout_fraction: float) -> dict:
    """Chronological split by whole shoe, decided from shuffle events only.

    Returns {"holdout": set of (source_id, table_id, shoe_id), "order": [...], "cutoff": ...}.
    Shoes are ordered by the timestamp of their shuffle; without timestamps, by
    their ordinal position inside each table.  The latest shoes are reserved.
    """
    shoes = []
    for (source_id, table_id), events in sorted(result.streams.items()):
        ordinal = 0
        for ev in events:
            if ev.event_type == "shuffle" and (source_id, table_id, ev.shoe_id) not in result.repeated_views:
                ordinal += 1
                when = ev.ts if ev.ts is not None else float(ordinal)
                shoes.append((when, ordinal, source_id, table_id, ev.shoe_id, ev.timestamp))
    shoes.sort()
    n = len(shoes)
    n_holdout = min(n, max(0, math.ceil(holdout_fraction * n))) if holdout_fraction > 0 else 0
    if n_holdout >= n and n > 1:
        n_holdout = n - 1  # always keep at least one exploration shoe
    reserved = shoes[n - n_holdout:] if n_holdout else []
    return {
        "holdout": {(s, t, shoe) for _w, _o, s, t, shoe, _ts in reserved},
        "shoes_total": n,
        "shoes_exploration": n - n_holdout,
        "shoes_holdout": n_holdout,
        "ordered_by": "shuffle timestamp" if result.has_timestamps else "shoe ordinal within table",
        "holdout_starts_at": reserved[0][5] if reserved else None,
    }
