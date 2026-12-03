"""Pipeline phân tích phản hồi sự kiện (theo mục 4 "System/Algorithm Design" của báo cáo).

Đầu vào : danh sách phản hồi thô
          (Response_ID, Respondent_ID, attendee, email, Submitted_At, Session, Room, text).
Đầu ra  :
  * Organiser view – mỗi Problem_Type có bao nhiêu NGƯỜI (Respondent_ID khác nhau)
                     và bao nhiêu LƯỢT nhắc (mọi phản hồi, kể cả gửi lặp).
  * Technical view – incident log: Incident_ID, Problem_Type, Room, time window,
                     phản hồi liên kết và Confidence (confirmed / tentative / unresolved).

Các bước
  1. Chuẩn hoá: room ("room a", "A" -> "Room A"; trống -> None), thời gian, người gửi.
  2. Phân loại Problem_Type bằng NLP từ khoá có trọng số (classifier.py), bỏ qua lời khen.
  3. Đếm người: số Respondent_ID khác nhau cho từng Problem_Type.
  4. Gom phản hồi ĐÃ BIẾT PHÒNG thành sự cố: cùng Problem_Type + cùng Room
     + (cùng khung giờ HOẶC cùng session)  -> Confidence = confirmed.
  5. Phản hồi thiếu phòng (hoặc thiếu giờ): tìm sự cố ứng viên cùng Problem_Type, thời gian gần
     (cùng slot / cách <= tentative_window_minutes / cùng session).
       - đúng 1 ứng viên  -> gắn vào với Link_Confidence = tentative (vào hàng chờ xác minh);
                             Overall_Confidence của sự cố vẫn confirmed (có >= 1 link confirmed)
       - 0 hoặc >1 ứng viên -> unresolved (chờ xếp chỗ), liệt kê ứng viên nếu có.
  6. Người dùng xác minh: điền phòng thật, bấm "confirm" (placement=confirmed)
     hoặc "keep separate" (placement=separate) rồi phân tích lại.
  7. Đếm sự cố và trả về hai báo cáo.
"""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

from .classifier import CATEGORIES, CATEGORY_BY_KEY, UNCLASSIFIED, category_info, classify
from .normalize import (ParsedTime, attendee_key, fmt_minutes, jaccard, normalize_name,
                        normalize_room, parse_hhmm, parse_time)

DEFAULT_SETTINGS: dict[str, Any] = {
    "slots": [
        {"label": "Morning", "start": "09:00", "end": "12:00"},
        {"label": "Afternoon", "start": "12:00", "end": "17:00"},
        {"label": "Evening", "start": "17:00", "end": "22:00"},
    ],
    # 0 = chỉ tách theo slot; >0 = tách thêm nếu 2 báo cáo liên tiếp cách nhau quá X phút
    "max_gap_minutes": 0,
    # Phản hồi thiếu phòng được coi là "gần" một sự cố nếu cách <= X phút (hoặc cùng slot)
    "tentative_window_minutes": 60,
    # Dưới ngưỡng này => "Different wording / Same issue"
    "similar_wording_threshold": 0.5,
    # Trên ngưỡng này (cùng người) => "Near-identical resubmission"
    "near_duplicate_threshold": 0.8,
}

FLAG_LABELS = {
    "duplicate_sender": "Duplicate Sender",
    "near_duplicate": "Near-identical Resubmission",
    "different_wording": "Different Wording / Same Issue",
    "missing_room": "Missing Room (Unknown / Needs Check)",
    "missing_time": "Missing Time (Needs Check)",
    "invalid_time": "Unreadable Time (Needs Check)",
    "outside_slots": "Outside Scheduled Slots",
    "tentative": "Tentative Placement",
    "awaiting": "Awaiting Placement",
    "unclassified": "Unclassified (Needs Review)",
    "no_problem": "No Problem Reported",
    "anonymous": "Anonymous",
    "ambiguous_name": "Ambiguous Name",
    "manual_category": "Category Set Manually",
}

VERIFY_STEPS = [
    "Check the session schedule to see which rooms were in use at that time.",
    "Check the A/V or help-desk logs for that time.",
    "If the respondent is identifiable, ask them to confirm the room.",
]


@dataclass
class Slot:
    index: int
    label: str
    start: int
    end: int

    def contains(self, m: int) -> bool:
        if self.start <= self.end:
            return self.start <= m < self.end
        return m >= self.start or m < self.end  # slot qua nửa đêm

    def to_dict(self):
        return {"label": self.label, "start": fmt_minutes(self.start), "end": fmt_minutes(self.end)}


@dataclass
class Resp:
    idx: int
    id: str
    respondent_id: str
    attendee: str
    email: str
    akey: str
    anonymous: bool
    text: str
    time_raw: str
    time: Optional[ParsedTime]
    room_raw: str
    room: Optional[str]
    session: str
    placement: str  # "", "confirmed", "separate" (do người dùng đặt)
    link_to: str  # người xác minh gắn phản hồi này vào sự cố chứa phản hồi link_to
    categories: list[str]
    evidence: dict
    ignored: list[str]
    overridden: bool
    slot: Optional[Slot] = None
    flags: list[dict] = field(default_factory=list)
    incident_ids: list[str] = field(default_factory=list)
    status: dict = field(default_factory=dict)  # category -> confirmed/tentative/unresolved
    suggested_room: Optional[str] = None

    @property
    def session_key(self) -> str:
        return normalize_name(self.session)

    @property
    def day(self):
        return self.time.day if self.time else None

    def flag(self, code: str, detail: str = ""):
        if not any(f["code"] == code for f in self.flags):
            self.flags.append({"code": code, "label": FLAG_LABELS[code], "detail": detail})

    def has(self, code: str) -> bool:
        return any(f["code"] == code for f in self.flags)

    def order_key(self):
        if self.time is None:
            return (1, (None, 0), self.idx)
        return (0, self.time.sort_key(), self.idx)


# ---------------------------------------------------------------- bước 1–2

def _merge_settings(settings: Optional[dict]) -> dict:
    s = {**DEFAULT_SETTINGS, **{k: v for k, v in (settings or {}).items() if v is not None}}
    s["slots"] = [dict(x) for x in (s.get("slots") or DEFAULT_SETTINGS["slots"])]
    s["max_gap_minutes"] = max(0, int(s["max_gap_minutes"] or 0))
    s["tentative_window_minutes"] = max(0, int(s["tentative_window_minutes"] or 0))
    s["similar_wording_threshold"] = float(s["similar_wording_threshold"])
    s["near_duplicate_threshold"] = float(s["near_duplicate_threshold"])
    return s


def _build_slots(cfg: list[dict]) -> list[Slot]:
    return [Slot(i, str(x.get("label") or f"Slot {i + 1}").strip(),
                 parse_hhmm(x["start"]), parse_hhmm(x["end"])) for i, x in enumerate(cfg)]


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _prepare(records: list[dict], slots: list[Slot]) -> list[Resp]:
    out: list[Resp] = []
    used_ids: set[str] = set()
    for i, r in enumerate(records):
        rid = _s(r.get("id"))
        if not rid or rid in used_ids:
            if rid:
                rid = f"{rid}#{i + 1}"
            else:
                n = i + 1
                while f"F-{n:03d}" in used_ids:
                    n += 1
                rid = f"F-{n:03d}"
        used_ids.add(rid)

        name, email = _s(r.get("attendee") or r.get("name")), _s(r.get("email"))
        respondent = _s(r.get("respondent_id"))
        key = attendee_key(name, email, respondent)
        anonymous = key is None
        if anonymous:
            key = f"anon:{rid}"  # không có định danh -> tính là 1 người riêng (không gộp nhầm)

        text = _s(r.get("text") or r.get("feedback") or r.get("comment"))
        override = r.get("categories")
        if isinstance(override, str):
            override = [c.strip().lower() for c in override.replace(";", ",").split(",") if c.strip()]
        cls = classify(text)
        cats = [c for c in override if c in CATEGORY_BY_KEY] if override else list(cls.categories)

        time_raw = _s(r.get("time") or r.get("timestamp"))
        room_raw = _s(r.get("room") or r.get("location"))
        placement = _s(r.get("placement")).lower()
        resp = Resp(i, rid, respondent, name or respondent or "Anonymous", email, key, anonymous, text,
                    time_raw, parse_time(time_raw), room_raw, normalize_room(room_raw),
                    _s(r.get("session")), placement if placement in ("confirmed", "separate") else "",
                    _s(r.get("link_to")),
                    cats, cls.evidence, cls.ignored_clauses, bool(override))

        if anonymous:
            resp.flag("anonymous", "No respondent ID, name or email - counted as a separate person.")
        if resp.overridden:
            resp.flag("manual_category")
        if not cats and not override and cls.no_problem:
            resp.flag("no_problem", "Praise only (Problem_Type = NONE) - excluded from both counts.")
        elif not cats:
            resp.flag("unclassified", "No known problem keywords found - assign a category manually.")
        if resp.room is None:
            resp.flag("missing_room", f'Room given as "{room_raw}".' if room_raw else "Room left blank.")
        if resp.time is None:
            if time_raw:
                resp.flag("invalid_time", f'Could not read time "{time_raw}".')
            else:
                resp.flag("missing_time", "Submission time left blank.")
        else:
            resp.slot = next((s for s in slots if s.contains(resp.time.minutes)), None)
            if resp.slot is None:
                resp.flag("outside_slots", f"{resp.time.hhmm} is outside every configured time slot.")
        out.append(resp)
    _resolve_name_only(out)
    return out


def _resolve_name_only(resps: list[Resp]) -> None:
    """Phản hồi chỉ có tên (không email/ID) được gộp vào người đã biết có cùng tên,
    nhưng CHỈ khi tên đó ứng với đúng 1 người (email/ID). Trùng tên nhiều người -> giữ riêng."""
    owners: dict[str, set[str]] = defaultdict(set)
    for r in resps:
        n = normalize_name(r.attendee)
        if n and not r.akey.startswith(("name:", "anon:")):
            owners[n].add(r.akey)
    for r in resps:
        if not r.akey.startswith("name:"):
            continue
        keys = owners.get(r.akey[5:], set())
        if len(keys) == 1:
            r.akey = next(iter(keys))
        elif len(keys) > 1:
            r.flag("ambiguous_name", f"{len(keys)} different attendees named {r.attendee} - "
                                     "counted as a separate person.")


def _flag_relationships(resps: list[Resp], cfg: dict) -> None:
    """Pattern recognition: gửi lặp, gửi gần như y hệt, và cùng lỗi nhưng diễn đạt khác."""
    ordered = sorted(resps, key=Resp.order_key)
    seen_by_person: dict[str, list[Resp]] = defaultdict(list)
    for r in ordered:
        mine = seen_by_person[r.akey]
        for prev in mine:
            if jaccard(prev.text, r.text) >= cfg["near_duplicate_threshold"]:
                r.flag("near_duplicate", f"Almost the same text as {prev.id}.")
                break
        same_issue = [p for p in mine if set(p.categories) & set(r.categories)]
        if same_issue:
            shared = sorted(set(same_issue[0].categories) & set(r.categories))
            labels = ", ".join(category_info(c).label for c in shared)
            r.flag("duplicate_sender",
                   f"{r.attendee} already reported {labels} in {same_issue[0].id}; counted once.")
        mine.append(r)

    for cat in {c for r in resps for c in r.categories}:
        earlier: list[Resp] = []
        for r in (x for x in ordered if cat in x.categories):
            others = [p for p in earlier if p.akey != r.akey]
            if others and not r.has("duplicate_sender"):
                best = max(others, key=lambda p: jaccard(p.text, r.text))
                sim = jaccard(best.text, r.text)
                if sim < cfg["similar_wording_threshold"]:
                    r.flag("different_wording",
                           f"Worded differently from {best.id} ({round(sim * 100)}% word overlap) "
                           f"but classified as the same problem: {category_info(cat).label}.")
            earlier.append(r)


# ---------------------------------------------------------------- bước 3

def _issue_summary(resps: list[Resp]) -> list[dict]:
    order = {c.key: i for i, c in enumerate(CATEGORIES)}
    buckets: dict[str, list[Resp]] = defaultdict(list)
    for r in sorted(resps, key=Resp.order_key):
        if r.has("no_problem"):
            continue  # NONE: không tính vào tóm tắt cho ban tổ chức
        for c in (r.categories or [UNCLASSIFIED.key]):
            buckets[c].append(r)
    issues = []
    for key, rs in buckets.items():
        people: "OrderedDict[str, dict]" = OrderedDict()
        for r in rs:
            p = people.setdefault(r.akey, {"name": r.attendee, "mentions": 0, "response_ids": [],
                                          "anonymous": r.anonymous})
            p["mentions"] += 1
            p["response_ids"].append(r.id)
        repeats = [p for p in people.values() if p["mentions"] > 1]
        cat = category_info(key)
        issues.append({
            "key": key, "label": cat.label, "icon": cat.icon,
            "unique_attendees": len(people),
            "identified_attendees": sum(1 for p in people.values() if not p["anonymous"]),
            "anonymous_attendees": sum(1 for p in people.values() if p["anonymous"]),  # cận trên
            "total_mentions": len(rs),
            "attendees": list(people.values()),
            "repeat_note": "; ".join(f"{p['name']} counted once ({p['mentions']} submissions)"
                                     for p in repeats),
            "response_ids": [r.id for r in rs],
            "incident_ids": [],
            "needs_review": key == UNCLASSIFIED.key,
        })
    issues.sort(key=lambda x: (x["needs_review"], -x["unique_attendees"], -x["total_mentions"],
                               order.get(x["key"], 99)))
    return issues


# ---------------------------------------------------------------- bước 4–5

class _DSU:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def _same_day(a: Resp, b: Resp) -> bool:
    return a.day is None or b.day is None or a.day == b.day


def _group_placed(rs: list[Resp], cfg: dict) -> list[list[Resp]]:
    """Gom các phản hồi cùng Problem_Type + cùng Room: cùng slot HOẶC cùng session."""
    rs = sorted(rs, key=Resp.order_key)
    dsu = _DSU(len(rs))
    gap = cfg["max_gap_minutes"]
    off_window = gap or cfg["tentative_window_minutes"] or 60
    timed = [i for i, r in enumerate(rs) if r.time]
    for a, b in zip(timed, timed[1:]):
        ra, rb = rs[a], rs[b]
        if not _same_day(ra, rb):
            continue
        diff = rb.time.minutes - ra.time.minutes
        if ra.slot is not None and ra.slot is rb.slot:
            if not gap or diff <= gap:
                dsu.union(a, b)
        elif ra.slot is None and rb.slot is None and diff <= off_window:
            dsu.union(a, b)
    by_session: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(rs):
        if r.session_key:
            by_session[r.session_key].append(i)
    for idxs in by_session.values():
        for a, b in zip(idxs, idxs[1:]):
            if _same_day(rs[a], rs[b]):
                dsu.union(a, b)
    groups: "OrderedDict[int, list[Resp]]" = OrderedDict()
    for i, r in enumerate(rs):
        groups.setdefault(dsu.find(i), []).append(r)
    return list(groups.values())


class _Inc:
    def __init__(self, cat, room, members, confidence):
        self.cat, self.room, self.confidence = cat, room, confidence
        self.members: list[Resp] = list(members)
        self.tentative: list[Resp] = []
        self.candidates: list["_Inc"] = []
        self.manual: list[Resp] = []  # phản hồi được người xác minh gắn vào
        self.id = ""
        self.note = ""

    @property
    def all(self):
        return sorted(self.members + self.tentative, key=Resp.order_key)

    @property
    def times(self):
        return [r.time for r in self.all if r.time]

    @property
    def sessions(self):
        return {r.session_key for r in self.members if r.session_key}

    @property
    def slots(self):
        return {(r.day, r.slot.index) for r in self.members if r.time and r.slot}

    def near(self, r: Resp, window: int) -> bool:
        """Phản hồi r có 'gần' về thời gian/phiên với sự cố này không?"""
        if r.session_key and r.session_key in self.sessions:
            return True
        if r.time is None:
            return False
        if r.slot is not None and (r.day, r.slot.index) in self.slots:
            return True
        if r.slot is not None and r.day is None and any(s == r.slot.index for _, s in self.slots):
            return True
        return any((r.day is None or t.day is None or t.day == r.day)
                   and abs(t.minutes - r.time.minutes) <= window
                   for t in (m.time for m in self.members if m.time))


def _cluster(resps: list[Resp], issue_order: list[str], cfg: dict) -> list[dict]:
    rank = {k: i for i, k in enumerate(issue_order)}
    placed: dict[tuple, list[Resp]] = defaultdict(list)
    unplaced: list[tuple[Resp, str]] = []
    for r in sorted(resps, key=Resp.order_key):
        for c in r.categories:
            # "Đã biết vị trí" = có phòng + có (giờ hoặc session)
            if r.link_to and r.link_to != r.id:
                unplaced.append((r, c))
            elif r.room is not None and (r.time is not None or r.session_key):
                placed[(c, r.room)].append(r)
            else:
                unplaced.append((r, c))

    incs: list[_Inc] = []
    for (cat, room), rs in placed.items():
        for g in _group_placed(rs, cfg):
            incs.append(_Inc(cat, room, g, "confirmed"))
            for r in g:
                r.status[cat] = "confirmed"

    # Bước 5: xếp chỗ cho phản hồi thiếu phòng / thiếu giờ
    window = cfg["tentative_window_minutes"]
    known = list(incs)
    pending: list[tuple[Resp, str, list[_Inc]]] = []
    for r, cat in unplaced:
        same = [i for i in known if i.cat == cat]
        if r.link_to:
            target = next((i for i in same if any(m.id == r.link_to for m in i.members)), None)
            if target is not None:
                target.members.append(r)
                target.manual.append(r)
                r.status[cat] = "confirmed"
                r.suggested_room = target.room
                continue
        if r.room is not None:  # biết phòng nhưng thiếu giờ & session
            cands = [i for i in same if i.room == r.room]
        else:
            cands = [i for i in same if i.near(r, window)]
        if len(cands) == 1 and r.placement != "separate":
            inc = cands[0]
            if r.placement == "confirmed":
                inc.members.append(r)
                r.status[cat] = "confirmed"
            else:
                inc.tentative.append(r)
                r.status[cat] = "tentative"
                why = "Room blank" if r.room is None else "Time unknown"
                r.flag("tentative", f"{why} - tentatively placed in {inc.room} "
                                    f"(only matching {category_info(cat).label} incident nearby).")
            r.suggested_room = r.suggested_room or inc.room
        else:
            pending.append((r, cat, cands))

    # Phản hồi chưa xếp được: gom các phản hồi giống hoàn cảnh lại thành một nhóm "unresolved"
    groups: "OrderedDict[tuple, _Inc]" = OrderedDict()
    for r, cat, cands in pending:
        if r.time is None:
            tkey = ("session", r.session_key) if r.session_key else ("unknown", r.id)
        else:
            tkey = (r.day, r.slot.index if r.slot else f"off{r.time.minutes // 60}")
        key = (cat, r.room, tkey, tuple(id(c) for c in cands), r.placement == "separate")
        g = groups.get(key)
        if g is None:
            g = groups[key] = _Inc(cat, r.room, [], "unresolved")
            g.candidates = cands
        g.members.append(r)
        r.status[cat] = "unresolved"
        detail = ("Could belong to more than one incident - verify." if len(cands) > 1
                  else "Kept separate by reviewer." if r.placement == "separate"
                  else "No matching incident nearby - needs verification.")
        r.flag("awaiting", detail)
    incs.extend(groups.values())

    # Overall_Confidence (theo báo cáo): sự cố "confirmed" nếu có ít nhất 1 link confirmed.
    # Link tentative không hạ mức sự cố, nhưng đánh dấu pending_review để người xác minh xử lý.

    def sort_key(inc: _Inc):
        first = inc.all[0]
        return (rank.get(inc.cat, 99), first.time is None,
                first.time.sort_key() if first.time else (date.min, 0), inc.room is None, inc.room or "")

    incs.sort(key=sort_key)
    for n, inc in enumerate(incs, 1):
        inc.id = f"INC-{n:02d}"
        for r in inc.all:
            r.incident_ids.append(inc.id)
    _explain(incs, window)
    return [_inc_dict(i) for i in incs]


def _explain(incs: list[_Inc], window: int) -> None:
    for inc in incs:
        if inc.tentative:
            parts = [f"{r.id} ({'room blank' if r.room is None else 'time unknown'})"
                     for r in inc.tentative]
            inc.note = (f"{', '.join(parts)} tentatively linked to {inc.id} in {inc.room}: only matching "
                        f"{category_info(inc.cat).label} incident nearby. Verify before closing.")
        elif inc.confidence == "unresolved":
            ids = ", ".join(r.id for r in inc.members)
            if len(inc.candidates) > 1:
                cs = " or ".join(c.id for c in inc.candidates)
                inc.note = f"{inc.id} ({ids}) could belong to {cs} - awaiting placement."
            elif inc.members[0].placement == "separate":
                inc.note = f"{inc.id} ({ids}) was marked by a reviewer as a separate incident."
            else:
                ref = next((o for o in incs if o is not inc and o.cat == inc.cat
                            and o.confidence != "unresolved"), None)
                if ref is None:
                    inc.note = (f"{inc.id} ({ids}) is the only {category_info(inc.cat).label} report "
                                f"and its {'room' if inc.room is None else 'time'} is unknown - awaiting placement.")
                else:
                    diffs = []
                    r0 = inc.members[0]
                    if r0.time is None:
                        diffs.append("an unknown time")
                    elif not ref.near(r0, window):
                        diffs.append("a different time slot")
                    diffs.append("an unconfirmed room" if inc.room is None else "a different room")
                    inc.note = (f"{inc.id} is kept separate from {ref.id}: same issue type, but "
                                + " and ".join(diffs) + ".")


def _inc_dict(inc: _Inc) -> dict:
    rs = inc.all
    timed = [r for r in rs if r.time]
    info = category_info(inc.cat)
    first_slot = next((r.slot for r in timed if r.slot), None)
    if not timed:
        slot_d = {"label": "Unknown", "start": None, "end": None}
    elif first_slot is None:
        slot_d = {"label": "Outside slots", "start": timed[0].time.hhmm, "end": timed[-1].time.hhmm}
    else:
        slot_d = first_slot.to_dict()
    people = OrderedDict()
    for r in rs:
        people.setdefault(r.akey, r.attendee)
    reasons = []
    if inc.room is None:
        reasons.append("Room unknown")
    if not timed and not inc.sessions:
        reasons.append("Time unknown")
    if inc.tentative:
        reasons.append("Contains tentative placement")
    sessions = []
    for r in rs:
        if r.session and r.session not in sessions:
            sessions.append(r.session)
    day = timed[0].time.day if timed else None
    return {
        "id": inc.id, "category": inc.cat, "label": info.label, "icon": info.icon,
        "room": inc.room, "room_known": inc.room is not None,
        "confidence": inc.confidence,
        "date": day.isoformat() if day else None,
        "slot": slot_d,
        "sessions": sessions,
        "first_time": timed[0].time.hhmm if timed else None,
        "last_time": timed[-1].time.hhmm if timed else None,
        "response_ids": [r.id for r in rs],
        "tentative_ids": [r.id for r in inc.tentative],
        "reviewer_linked_ids": [r.id for r in inc.manual],
        "mentions": len(rs),
        "unique_reporters": len(people),
        "reporters": list(people.values()),
        "pending_review": bool(inc.tentative),
        "needs_check": inc.confidence != "confirmed" or bool(inc.tentative),
        "reasons": reasons,
        "possible_matches": [c.id for c in inc.candidates],
        "note": inc.note,
        "verify_steps": VERIFY_STEPS if (inc.confidence != "confirmed" or inc.tentative) else [],
    }


# ---------------------------------------------------------------- bước 6–7

def analyze(records: list[dict], settings: Optional[dict] = None) -> dict:
    cfg = _merge_settings(settings)
    slots = _build_slots(cfg["slots"])
    resps = _prepare(records, slots)
    _flag_relationships(resps, cfg)
    issues = _issue_summary(resps)
    incidents = _cluster(resps, [i["key"] for i in issues], cfg)

    by_issue = defaultdict(list)
    for inc in incidents:
        by_issue[inc["category"]].append(inc["id"])
    for iss in issues:
        iss["incident_ids"] = by_issue.get(iss["key"], [])
        iss["confirmed_incidents"] = sum(1 for i in incidents
                                         if i["category"] == iss["key"] and i["confidence"] != "unresolved")

    placed = [i for i in incidents if i["confidence"] != "unresolved"]
    awaiting = {rid for i in incidents if i["confidence"] == "unresolved" for rid in i["response_ids"]}
    return {
        "summary": {
            "responses": len(resps),
            "attendees": len({r.akey for r in resps}),
            "affected_attendees": len({r.akey for r in resps if r.categories}),
            "issue_types": sum(1 for i in issues if not i["needs_review"]),
            "incidents": len(placed),
            "confirmed_incidents": sum(1 for i in placed if i["confidence"] == "confirmed"),
            "tentative_incidents": sum(1 for i in placed if i["pending_review"]),  # có link tentative chờ xác minh
            "unresolved_groups": len(incidents) - len(placed),
            "awaiting_placement": len(awaiting),
            "tentative_responses": len({rid for i in incidents for rid in i["tentative_ids"]}),
            "unclassified": sum(1 for r in resps if not r.categories and not r.has("no_problem")),
            "no_problem": sum(1 for r in resps if r.has("no_problem")),
            "duplicates": sum(1 for r in resps if r.has("duplicate_sender")),
        },
        "issues": issues,
        "incidents": incidents,
        "responses": [_resp_dict(r) for r in resps],
        "notes": [i["note"] for i in incidents if i["note"]],
        "categories": [{"key": c.key, "label": c.label, "icon": c.icon} for c in CATEGORIES],
        "settings": cfg,
    }


def _resp_dict(r: Resp) -> dict:
    return {
        "id": r.id, "respondent_id": r.respondent_id, "attendee": r.attendee, "email": r.email,
        "anonymous": r.anonymous, "attendee_key": r.akey, "text": r.text, "session": r.session,
        "time_raw": r.time_raw, "time": r.time.hhmm if r.time else None,
        "date": r.day.isoformat() if r.day else None,
        "slot": r.slot.label if r.slot else None,
        "room_raw": r.room_raw, "room": r.room, "suggested_room": r.suggested_room,
        "placement": r.placement,
        "link_to": r.link_to,
        "status": r.status,
        "categories": [{"key": c, "label": category_info(c).label, "icon": category_info(c).icon}
                       for c in r.categories],
        "manual_category": r.overridden,
        "evidence": {category_info(k).label: v for k, v in r.evidence.items()},
        "ignored_clauses": r.ignored,
        "flags": r.flags,
        "incident_ids": r.incident_ids,
    }
