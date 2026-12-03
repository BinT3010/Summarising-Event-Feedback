"""Đọc dữ liệu phản hồi từ CSV / TSV / JSON và xuất báo cáo CSV."""
from __future__ import annotations

import csv
import io
import json
import re

from .normalize import strip_accents

# Tên cột chấp nhận được -> trường chuẩn
_ALIASES = {
    "id": ["id", "feedback id", "response id", "response", "ref", "no", "#", "ma"],
    "respondent_id": ["respondent id", "respondent", "attendee id", "participant id", "user id",
                      "ma nguoi gui"],
    "attendee": ["attendee", "name", "full name", "attendee name", "submitted by", "ten",
                 "ho ten", "nguoi gui"],
    "email": ["email", "e-mail", "email address", "mail"],
    "time": ["time", "timestamp", "submitted at", "date time", "datetime", "submitted", "thoi gian", "gio"],
    "room": ["room", "location", "venue", "room name", "hall", "phong", "dia diem"],
    "session": ["session", "session id", "session name", "talk", "track", "phien"],
    "text": ["text", "feedback", "comment", "comments", "free text", "message", "noi dung", "y kien",
             "phan hoi"],
    "categories": ["categories", "category", "issue", "issue type", "problem type", "loai"],
    "placement": ["placement", "review", "review status"],
    "link_to": ["link to", "linked to", "link"],
}
_LOOKUP = {a: k for k, names in _ALIASES.items() for a in names}


def _canon(h: str) -> str | None:
    h = re.sub(r"[_\-]+", " ", strip_accents(h or "").casefold()).strip()
    return _LOOKUP.get(h)


def parse_records(content: str, filename: str = "") -> list[dict]:
    content = (content or "").lstrip("﻿")
    if not content.strip():
        raise ValueError("The file is empty.")
    stripped = content.lstrip()
    if filename.lower().endswith(".json") or stripped[:1] in "[{":
        data = json.loads(content)
        if isinstance(data, dict):
            data = data.get("records") or data.get("responses") or data.get("feedback") or []
        if not isinstance(data, list):
            raise ValueError("JSON must be an array of responses.")
        return [_map_row(row) for row in data if isinstance(row, dict)]

    sample = content[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(content), dialect)
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        raise ValueError("No data rows found.")
    header = [_canon(h) for h in rows[0]]
    if "text" not in header:
        raise ValueError("Could not find a feedback text column (text / feedback / comment). "
                         f"Columns found: {rows[0]}")
    out = []
    for r in rows[1:]:
        rec = {}
        for i, key in enumerate(header):
            if key and i < len(r) and key not in rec:
                rec[key] = r[i].strip()
        out.append(rec)
    return out


def _map_row(row: dict) -> dict:
    rec = {}
    for k, v in row.items():
        key = _canon(str(k))
        if key and key not in rec:
            rec[key] = v
    return rec


def incidents_csv(result: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["incident", "issue", "room", "date", "time_slot", "first_report", "last_report",
                "unique_reporters", "mentions", "needs_check", "linked_feedback", "possible_matches"])
    for i in result["incidents"]:
        w.writerow([i["id"], i["label"], i["room"] or "Unknown", i["date"] or "",
                    f'{i["slot"]["label"]} {i["slot"]["start"] or ""}-{i["slot"]["end"] or ""}'.strip(" -"),
                    i["first_time"] or "", i["last_time"] or "", i["unique_reporters"], i["mentions"],
                    "; ".join(i["reasons"]), " ".join(i["response_ids"]), " ".join(i["possible_matches"])])
    return buf.getvalue()


def issues_csv(result: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["issue", "unique_attendees", "total_mentions", "attendees", "incidents"])
    for i in result["issues"]:
        w.writerow([i["label"], i["unique_attendees"], i["total_mentions"],
                    "; ".join(a["name"] for a in i["attendees"]), " ".join(i["incident_ids"])])
    return buf.getvalue()
