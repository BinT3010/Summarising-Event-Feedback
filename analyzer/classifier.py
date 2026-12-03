"""Phân loại phản hồi tự do thành các loại vấn đề (multi-label, có giải thích).

Cách hoạt động
--------------
1. Tách phản hồi thành các mệnh đề (theo dấu câu và các từ nối "but", "however", ...).
2. Với mỗi mệnh đề, cộng điểm cho từng loại vấn đề dựa trên các mẫu từ khoá có trọng số
   (từ khoá "mạnh" = 2 điểm, từ khoá "yếu"/mơ hồ như "speaker", "dim" = 1 điểm).
3. Một loại chỉ được gán khi tổng điểm >= THRESHOLD (2). Vì vậy "The speaker was boring"
   (chỉ có từ yếu "speaker") KHÔNG bị tính là sự cố âm thanh, nhưng
   "Speaker was crackling" (speaker + crackling) thì có.
4. Mệnh đề mang ý khen (great, clear, no issues...) mà không có từ chỉ vấn đề sẽ bị bỏ qua:
   "Audio was great but the Wi-Fi dropped" -> chỉ Connectivity.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .normalize import strip_accents

THRESHOLD = 2


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    icon: str
    patterns: tuple  # ((regex, weight), ...)


def _p(*items):
    return tuple((re.compile(r"\b(?:" + rx + r")\b"), w) for rx, w in items)


CATEGORIES: list[Category] = [
    Category("audio", "Audio", "audio", _p(
        (r"audio", 2), (r"sound(?:s|ed|ing)?", 2), (r"mics?|microphones?", 2),
        (r"crackl\w*", 2), (r"buzz\w*", 2), (r"hiss\w*", 2), (r"static", 2),
        (r"echo\w*", 2), (r"muffled", 2), (r"inaudible", 2), (r"volume", 2),
        (r"distort\w*", 2), (r"feedback (?:noise|loop|squeal)", 2), (r"squeal\w*", 2),
        (r"(?:could ?n'?t|could not|can'?t|cannot|can not|hard to|unable to|barely|did ?n'?t) hear\w*", 2),
        (r"pa system|loudspeakers?|headsets?|earpieces?", 2),
        (r"speakers?", 1), (r"cut(?:s|ting)? (?:out|off)", 1), (r"quiet", 1), (r"loud", 1),
        (r"noise|noisy", 1), (r"hear\w*", 1),
    )),
    Category("visual", "Visual / Projector", "visual", _p(
        (r"projectors?", 2), (r"projection", 2), (r"screens?", 2), (r"displays?", 2),
        (r"slides?", 1), (r"blurr?y", 2), (r"flicker\w*", 1), (r"hdmi|vga|adapter|dongle", 2),
        (r"(?:could ?n'?t|could not|can'?t|cannot|hard to|unable to|barely) (?:see|read)", 2),
        (r"resolution", 1), (r"dim", 1), (r"washed out", 2), (r"out of focus", 2),
    )),
    Category("connectivity", "Connectivity", "wifi", _p(
        (r"wi ?-?fi|wifi|wlan", 2), (r"internet", 2), (r"wireless", 2), (r"network", 2),
        (r"connection|connectivity|disconnect\w*|connect\w*", 2), (r"signal", 2),
        (r"bandwidth|hotspot|router|ethernet|4g|5g|lte", 2), (r"online", 1),
        (r"drop(?:s|ped|ping)?", 1), (r"slow", 1), (r"lag\w*", 1),
    )),
    Category("climate", "Temperature / Air", "climate", _p(
        (r"too (?:hot|cold|warm|chilly)", 2), (r"freezing|boiling|sweltering", 2),
        (r"air ?-?con\w*|aircon|a/?c|hvac|ventilation", 2), (r"heating|heater", 2),
        (r"temperature", 2), (r"stuffy", 2), (r"humid\w*", 2),
        (r"hot|cold|warm|chilly", 1),
    )),
    Category("lighting", "Lighting", "light", _p(
        (r"lights?|lighting|lamps?|bulbs?", 2), (r"too (?:dark|bright)", 2), (r"glare", 2),
        (r"dark|bright|dim", 1),
    )),
    Category("seating", "Seating / Capacity", "seat", _p(
        (r"seats?|seating|chairs?", 2), (r"over ?crowded|crowded|packed|overflow", 2),
        (r"standing room|had to stand|no room|no space|at capacity", 2),
        (r"full", 1), (r"cramped", 2),
    )),
    Category("schedule", "Schedule / Timing", "clock", _p(
        (r"(?:ran|running|run|started|starting|start) (?:late|over|behind)", 2),
        (r"overr?an|over ?ran|overtime", 2), (r"delay\w*", 2), (r"schedule\w*|agenda|timetable", 2),
        (r"rushed|cut short", 2), (r"late", 1),
    )),
    Category("facilities", "Facilities / Venue", "building", _p(
        (r"toilets?|restrooms?|bathrooms?|washrooms?", 2), (r"signage|signs?", 2),
        (r"parking|lift|elevator|stairs|wheelchair|accessib\w*", 2), (r"door|entrance", 1),
        (r"dirty|smell\w*|clean\w*", 1),
    )),
]

CATEGORY_BY_KEY = {c.key: c for c in CATEGORIES}
UNCLASSIFIED = Category("other", "Unclassified", "other", ())

# Từ chỉ vấn đề (dùng để quyết định một mệnh đề có phải lời khen thuần tuý không)
_PROBLEM = re.compile(
    r"\b(?:not|no|never|n't|could ?n'?t|can'?t|cannot|did ?n'?t|wasn'?t|weren'?t|isn'?t|"
    r"bad|poor|terrible|awful|horrible|broken|issue|issues|problem|problems|fail\w*|"
    r"cut\w*|drop\w*|crackl\w*|buzz\w*|distort\w*|dim|blurr?y|slow|lag\w*|too|hard|"
    r"keeps?|kept|again|constantly|annoying|unusable|worse|worst|unreadable|missing|late|"
    r"noisy|muffled|freezing|stuffy|crowded|disconnect\w*|flicker\w*|echo\w*|hiss\w*|"
    r"static|squeal\w*|barely|unable|lack\w*|nothing|stopped|died|dead|down)\b")
_POSITIVE = re.compile(
    r"\b(?:great|good|excellent|perfect|clear|crystal|fine|loved?|amazing|awesome|"
    r"fantastic|smooth|smoothly|nice|brilliant|superb|helpful|enjoyed|worked)\b")
_NEG_POSITIVE = re.compile(
    r"\b(?:not|n't|never|hardly)\s+(?:\w+\s+)?(?:great|good|clear|fine|well|nice|smooth)\b")
_NO_ISSUES = re.compile(r"\bno (?:real |major )?(?:issues?|problems?|complaints?)\b")

_CLAUSE_SPLIT = re.compile(r"[.!?;\n]+|,\s*(?:but|however|although|though|whereas)\b|"
                           r"\s(?:but|however|although|though|whereas|while)\s")


_SEGMENT_SPLIT = re.compile(r",|\s(?:and|plus|also)\s")


@dataclass
class Classification:
    categories: list[str] = field(default_factory=list)  # sắp theo điểm giảm dần
    scores: dict[str, int] = field(default_factory=dict)
    evidence: dict[str, list[str]] = field(default_factory=dict)  # từ khoá đã khớp
    ignored_clauses: list[str] = field(default_factory=list)  # mệnh đề khen, bị bỏ qua
    kept_clauses: list[str] = field(default_factory=list)  # mệnh đề còn lại sau khi bỏ lời khen

    @property
    def no_problem(self) -> bool:
        """True khi phản hồi chỉ gồm lời khen (NONE trong báo cáo): không tính vào bước đếm."""
        return not self.categories and not self.kept_clauses and bool(self.ignored_clauses)

    @property
    def primary(self) -> str:
        return self.categories[0] if self.categories else UNCLASSIFIED.key


def _prep(text: str) -> str:
    s = strip_accents(text or "").casefold()
    s = s.replace("’", "'").replace("‘", "'").replace("ʼ", "'").replace("`", "'")
    return re.sub(r"[\"“”]", " ", s)


def _is_purely_positive(clause: str) -> bool:
    if _NEG_POSITIVE.search(clause):
        return False
    if _NO_ISSUES.search(clause):
        # "no issues with audio" -> khen, trừ khi còn từ chỉ vấn đề khác
        rest = _NO_ISSUES.sub(" ", clause)
        return not _PROBLEM.search(rest)
    return bool(_POSITIVE.search(clause)) and not _PROBLEM.search(clause)


def classify(text: str) -> Classification:
    result = Classification()
    for clause in _CLAUSE_SPLIT.split(_prep(text)):
        clause = clause.strip(" ,")
        if not clause:
            continue
        # Bỏ các đoạn khen thuần tuý nối bằng "and"/dấu phẩy:
        # "audio was great and the wifi dropped" -> chỉ giữ "the wifi dropped"
        kept = []
        for seg in _SEGMENT_SPLIT.split(clause):
            seg = seg.strip(" ,")
            if not seg:
                continue
            if _is_purely_positive(seg):
                result.ignored_clauses.append(seg)
            else:
                kept.append(seg)
        if not kept:
            continue
        clause = " , ".join(kept)
        result.kept_clauses.append(clause)
        for cat in CATEGORIES:
            score, hits = 0, []
            for rx, w in cat.patterns:
                for m in rx.finditer(clause):
                    score += w
                    hits.append(m.group(0))
            if score >= THRESHOLD:
                result.scores[cat.key] = result.scores.get(cat.key, 0) + score
                ev = result.evidence.setdefault(cat.key, [])
                ev.extend(h for h in hits if h not in ev)
    order = {c.key: i for i, c in enumerate(CATEGORIES)}
    result.categories = sorted(result.scores, key=lambda k: (-result.scores[k], order[k]))
    return result


def category_info(key: str) -> Category:
    return CATEGORY_BY_KEY.get(key, UNCLASSIFIED)
