"""Chuẩn hoá dữ liệu thô: tên người, phòng, thời gian, văn bản."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

# Giá trị phòng được coi là "để trống"
_BLANK_ROOM = {"", "-", "--", "n/a", "na", "none", "null", "unknown", "?", "tbc", "tbd",
               "not sure", "dont know", "don't know", "blank", "khong ro", "không rõ"}


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def normalize_name(name: Optional[str]) -> str:
    """'  alice   TRAN ' -> 'alice tran' ; bỏ dấu để 'Nguyễn' == 'Nguyen'."""
    if not name:
        return ""
    s = strip_accents(str(name)).casefold()
    s = re.sub(r"[^\w@.+\- ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def attendee_key(name: Optional[str], email: Optional[str],
                 respondent_id: Optional[str] = None) -> Optional[str]:
    """Định danh người gửi: ưu tiên Respondent_ID, rồi email, rồi tên. None nếu ẩn danh."""
    if respondent_id and str(respondent_id).strip():
        return "rid:" + str(respondent_id).strip().casefold()
    if email and str(email).strip():
        return "email:" + str(email).strip().casefold()
    n = normalize_name(name)
    return "name:" + n if n else None


def normalize_room(room: Optional[str]) -> Optional[str]:
    """Chuẩn hoá tên phòng. Trả về None nếu trống / không rõ.

    'room a', 'Rm A', 'A', 'ROOM-A', 'Phòng A' -> 'Room A'
    'Hall 2', 'main hall' -> 'Hall 2', 'Main Hall'
    """
    if room is None:
        return None
    raw = re.sub(r"\s+", " ", str(room)).strip()
    if strip_accents(raw).casefold().strip(" .") in _BLANK_ROOM:
        return None
    s = strip_accents(raw)
    m = re.fullmatch(r"(?i)(?:room|rm\.?|phong|r)?[\s\-_#]*([a-z]|\d{1,4}[a-z]?)", s)
    if m:
        return "Room " + m.group(1).upper()
    return " ".join(w if w.isupper() else w.capitalize() for w in raw.split(" "))


@dataclass(frozen=True)
class ParsedTime:
    day: Optional[date]
    minutes: int  # phút tính từ 00:00

    @property
    def hhmm(self) -> str:
        return f"{self.minutes // 60:02d}:{self.minutes % 60:02d}"

    def sort_key(self):
        return (self.day or date.min, self.minutes)


_DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y"]


def parse_time(value: Optional[str]) -> Optional[ParsedTime]:
    """Hỗ trợ: '09:10', '9:10', '9:10 AM', '2:20pm', '14h20', '2025-06-12 14:20',
    '2025-06-12T14:20:00', '12/06/2025 14:20'. Trả None nếu không đọc được."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    day = None
    # Tách phần ngày (nếu có)
    m = re.match(r"^(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{4})[T\s]*(.*)$", s)
    if m:
        for fmt in _DATE_FORMATS:
            try:
                day = datetime.strptime(m.group(1), fmt).date()
                break
            except ValueError:
                continue
        s = m.group(2).strip()
        if not s:
            return None
    m = re.fullmatch(r"(?i)(\d{1,2})\s*[:h.]\s*(\d{2})(?::\d{2}(?:\.\d+)?)?\s*(am|pm|a\.m\.|p\.m\.)?\s*(z|[+-]\d{2}:?\d{2})?", s)
    if not m:
        m2 = re.fullmatch(r"(?i)(\d{1,2})\s*(am|pm)", s)
        if not m2:
            return None
        h, mi, ap = int(m2.group(1)), 0, m2.group(2)
    else:
        h, mi, ap = int(m.group(1)), int(m.group(2)), m.group(3)
    if ap:
        ap = ap.lower().replace(".", "")
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap == "pm" else 0)
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    return ParsedTime(day, h * 60 + mi)


def parse_hhmm(s: str) -> int:
    t = parse_time(s)
    if t is None:
        raise ValueError(f"Invalid time: {s!r}")
    return t.minutes


def fmt_minutes(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def tokens(text: str) -> list[str]:
    s = strip_accents(text or "").casefold()
    s = s.replace("’", "'").replace("‘", "'").replace("ʼ", "'")
    s = re.sub(r"(?<=[a-z])-(?=[a-z])", "", s)  # wi-fi -> wifi, e-mail -> email
    return _WORD.findall(s)


_STOP = {"the", "a", "an", "was", "were", "is", "are", "it", "to", "of", "and", "in", "on",
         "at", "during", "again", "i", "we", "my", "our", "this", "that", "for", "with",
         "kept", "keeps", "very", "so", "too", "whole", "time", "be", "been", "had", "has"}


def jaccard(a: str, b: str) -> float:
    """Độ giống nhau về từ ngữ (bỏ stop-words), 0..1."""
    ta = {t for t in tokens(a) if t not in _STOP}
    tb = {t for t in tokens(b) if t not in _STOP}
    if not ta and not tb:
        return 1.0
    return len(ta & tb) / len(ta | tb)
