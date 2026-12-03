import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analyzer import analyze, classify, parse_records  # noqa: E402
from analyzer.normalize import jaccard, normalize_name, normalize_room, parse_time  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_sample():
    with open(os.path.join(ROOT, "data", "sample_feedback.csv"), encoding="utf-8") as f:
        return parse_records(f.read(), "sample.csv")


def rec(id, name, time, room, text, **kw):
    return {"id": id, "attendee": name, "time": time, "room": room, "text": text, **kw}


class TestNormalize(unittest.TestCase):
    def test_room(self):
        for raw in ["Room A", "room a", "Rm A", "rm. a", "A", "ROOM-A", "Phòng A", " room  a "]:
            self.assertEqual(normalize_room(raw), "Room A", raw)
        self.assertEqual(normalize_room("101"), "Room 101")
        self.assertEqual(normalize_room("main hall"), "Main Hall")
        for blank in [None, "", "  ", "-", "N/A", "unknown", "?", "TBC"]:
            self.assertIsNone(normalize_room(blank), blank)

    def test_time(self):
        self.assertEqual(parse_time("09:10").minutes, 9 * 60 + 10)
        self.assertEqual(parse_time("9:10").minutes, 9 * 60 + 10)
        self.assertEqual(parse_time("2:20 PM").minutes, 14 * 60 + 20)
        self.assertEqual(parse_time("12:05am").minutes, 5)
        self.assertEqual(parse_time("14h20").minutes, 14 * 60 + 20)
        self.assertEqual(parse_time("3pm").minutes, 15 * 60)
        t = parse_time("2025-06-12T14:20:00")
        self.assertEqual((t.day.isoformat(), t.minutes), ("2025-06-12", 14 * 60 + 20))
        self.assertEqual(parse_time("12/06/2025 09:00").day.isoformat(), "2025-06-12")
        for bad in [None, "", "lunch", "25:00", "13:00 pm", "2025-06-12"]:
            self.assertIsNone(parse_time(bad), bad)

    def test_name(self):
        self.assertEqual(normalize_name("  ALICE   tran "), "alice tran")
        self.assertEqual(normalize_name("Chloé Nguyễn"), "chloe nguyen")

    def test_jaccard(self):
        self.assertEqual(jaccard("Wi-Fi dropped", "wi-fi DROPPED!"), 1.0)
        self.assertLess(jaccard("Speaker was crackling", "The audio keeps cutting out"), 0.2)


class TestClassifier(unittest.TestCase):
    def cats(self, text):
        return classify(text).categories

    def test_sample_sentences(self):
        self.assertEqual(self.cats("The audio keeps cutting out during the keynote."), ["audio"])
        self.assertEqual(self.cats("Sound cut out again, couldnʼt hear the speaker."), ["audio"])
        self.assertEqual(self.cats("Speaker was crackling the whole time."), ["audio"])
        self.assertEqual(self.cats("Mic kept buzzing and distorting during the workshop."), ["audio"])
        self.assertEqual(self.cats("Projector was too dim to read the slides."), ["visual"])
        self.assertEqual(self.cats("Wi-Fi dropped constantly."), ["connectivity"])

    def test_ambiguous_speaker_word_alone_is_not_audio(self):
        self.assertEqual(self.cats("The speaker was boring."), [])

    def test_positive_clause_ignored(self):
        self.assertEqual(self.cats("Audio was crystal clear but the wifi kept dropping."), ["connectivity"])
        self.assertEqual(self.cats("Audio was great and the wifi dropped."), ["connectivity"])
        self.assertEqual(self.cats("No issues with the sound at all."), [])
        self.assertEqual(self.cats("The sound was not good."), ["audio"])

    def test_multi_label(self):
        self.assertEqual(sorted(self.cats("Mic was crackling and the room was way too hot.")),
                         ["audio", "climate"])

    def test_evidence(self):
        c = classify("Speaker was crackling")
        self.assertIn("crackling", c.evidence["audio"])


class TestSampleScenario(unittest.TestCase):
    """Kịch bản đúng như đề bài."""

    @classmethod
    def setUpClass(cls):
        cls.r = analyze(load_sample())
        cls.resp = {x["id"]: x for x in cls.r["responses"]}

    def flags(self, rid):
        return {f["code"] for f in self.resp[rid]["flags"]}

    def test_organiser_counts(self):
        issues = {i["key"]: i for i in self.r["issues"]}
        self.assertEqual((issues["audio"]["unique_attendees"], issues["audio"]["total_mentions"]), (3, 4))
        self.assertEqual([a["name"] for a in issues["audio"]["attendees"]],
                         ["Alice Tran", "Ben Carter", "Chloe Nguyen"])
        self.assertIn("Alice Tran counted once", issues["audio"]["repeat_note"])
        self.assertEqual((issues["visual"]["unique_attendees"], issues["visual"]["total_mentions"]), (1, 1))
        self.assertEqual((issues["connectivity"]["unique_attendees"],
                          issues["connectivity"]["total_mentions"]), (1, 1))
        self.assertEqual(self.r["issues"][0]["key"], "audio")

    def test_incidents(self):
        inc = self.r["incidents"]
        self.assertEqual(len(inc), 4)
        got = [(i["id"], i["room"], i["slot"]["label"], i["category"], sorted(i["response_ids"]))
               for i in inc]
        self.assertEqual(got, [
            ("INC-01", "Room A", "Morning", "audio", ["F-101", "F-102", "F-103"]),
            ("INC-02", None, "Afternoon", "audio", ["F-104"]),
            ("INC-03", "Room B", "Morning", "visual", ["F-105"]),
            ("INC-04", "Room C", "Afternoon", "connectivity", ["F-106"]),
        ])
        self.assertTrue(inc[1]["needs_check"])
        self.assertEqual([i["confidence"] for i in inc], ["confirmed", "unresolved", "confirmed", "confirmed"])
        self.assertEqual(self.r["summary"]["awaiting_placement"], 1)
        self.assertEqual(inc[0]["unique_reporters"], 2)
        self.assertEqual(inc[0]["mentions"], 3)
        self.assertIn("kept separate from INC-01", inc[1]["note"])
        self.assertEqual(self.r["summary"]["incidents"], 3)  # + 1 awaiting placement

    def test_flags(self):
        self.assertEqual(self.flags("F-101"), set())
        self.assertIn("duplicate_sender", self.flags("F-102"))
        self.assertNotIn("different_wording", self.flags("F-102"))
        self.assertIn("different_wording", self.flags("F-103"))
        self.assertEqual(self.flags("F-104"), {"different_wording", "missing_room", "awaiting"})
        self.assertEqual(self.resp["F-104"]["incident_ids"], ["INC-02"])


class TestReportExample(unittest.TestCase):
    """Ví dụ trong báo cáo: R1, R2 (người A), R3 (người B), R4 (người C, trống phòng, buổi chiều)."""

    def test_expected_output(self):
        r = analyze([
            rec("R1", "", "09:10", "Room A", "The audio keeps cutting out.", respondent_id="A", session="S1"),
            rec("R2", "", "09:40", "room a", "Audio problem again.", respondent_id="A", session="S1"),
            rec("R3", "", "09:25", "A", "Crackling speaker.", respondent_id="B", session="S1"),
            rec("R4", "", "14:20", "", "Similar sound issue, mic distorted.", respondent_id="C"),
        ])
        self.assertEqual(r["summary"]["responses"], 4)
        self.assertEqual(r["issues"][0]["unique_attendees"], 3)
        self.assertEqual(r["summary"]["confirmed_incidents"], 1)
        inc = r["incidents"][0]
        self.assertEqual((inc["room"], sorted(inc["response_ids"]), inc["unique_reporters"]),
                         ("Room A", ["R1", "R2", "R3"], 2))
        self.assertEqual(r["summary"]["awaiting_placement"], 1)
        self.assertEqual(r["incidents"][1]["response_ids"], ["R4"])


class TestEdgeCases(unittest.TestCase):
    def test_same_person_identified_by_case_and_accents(self):
        r = analyze([
            rec("1", "Chloé Nguyễn", "09:00", "A", "Mic buzzing"),
            rec("2", "chloe nguyen", "09:30", "room a", "Audio crackling again"),
        ])
        audio = r["issues"][0]
        self.assertEqual((audio["unique_attendees"], audio["total_mentions"]), (1, 2))
        self.assertEqual(len(r["incidents"]), 1)

    def test_email_preferred_over_name(self):
        r = analyze([
            rec("1", "A. Tran", "09:00", "A", "Mic buzzing", email="a@x.com"),
            rec("2", "Alice Tran", "09:30", "A", "Audio crackling", email="A@X.com"),
        ])
        self.assertEqual(r["issues"][0]["unique_attendees"], 1)

    def test_name_only_merges_with_unique_known_person(self):
        r = analyze([rec("1", "Minh Le", "09:00", "A", "Mic buzzing", email="minh@x.com"),
                     rec("2", "MINH LE", "09:30", "A", "Mic buzzing again")])
        self.assertEqual(r["issues"][0]["unique_attendees"], 1)
        self.assertIn("duplicate_sender", {f["code"] for f in r["responses"][1]["flags"]})

    def test_name_only_ambiguous_stays_separate(self):
        r = analyze([rec("1", "Minh Le", "09:00", "A", "Mic buzzing", email="a@x.com"),
                     rec("2", "Minh Le", "09:10", "A", "Mic buzzing", email="b@x.com"),
                     rec("3", "Minh Le", "09:20", "A", "Mic buzzing")])
        self.assertEqual(r["issues"][0]["unique_attendees"], 3)
        self.assertIn("ambiguous_name", {f["code"] for f in r["responses"][2]["flags"]})

    def test_anonymous_counted_separately(self):
        r = analyze([rec("1", "", "09:00", "A", "Mic buzzing"),
                     rec("2", "", "09:10", "A", "Mic buzzing")])
        self.assertEqual(r["issues"][0]["unique_attendees"], 2)
        self.assertEqual(r["issues"][0]["anonymous_attendees"], 2)  # cận trên
        self.assertEqual(r["issues"][0]["identified_attendees"], 0)
        self.assertEqual(len(r["incidents"]), 1)

    def test_different_rooms_same_slot_are_separate_incidents(self):
        r = analyze([rec("1", "A", "09:00", "A", "Wifi down"), rec("2", "B", "09:05", "B", "Wifi down")])
        self.assertEqual(len(r["incidents"]), 2)

    def test_blank_room_single_candidate_is_tentative(self):
        r = analyze([rec("1", "A", "14:00", "A", "Mic buzzing"), rec("2", "B", "14:10", "", "Audio crackling")])
        self.assertEqual(len(r["incidents"]), 1)
        inc = r["incidents"][0]
        # Overall_Confidence: confirmed vì có >= 1 link confirmed; link của "2" là tentative
        self.assertEqual(inc["confidence"], "confirmed")
        self.assertTrue(inc["pending_review"])
        self.assertEqual(inc["tentative_ids"], ["2"])
        resp = {x["id"]: x for x in r["responses"]}
        self.assertEqual(resp["2"]["suggested_room"], "Room A")
        self.assertIn("tentative", {f["code"] for f in resp["2"]["flags"]})

    def test_blank_room_two_candidates_is_unresolved(self):
        r = analyze([rec("1", "A", "14:00", "A", "Mic buzzing"), rec("2", "B", "14:05", "B", "Mic buzzing"),
                     rec("3", "C", "14:10", "", "Audio crackling")])
        un = [i for i in r["incidents"] if i["confidence"] == "unresolved"]
        self.assertEqual(len(un), 1)
        self.assertEqual(sorted(un[0]["possible_matches"]), ["INC-01", "INC-02"])
        self.assertEqual(r["summary"]["awaiting_placement"], 1)

    def test_reviewer_confirm_and_separate(self):
        base = [rec("1", "A", "14:00", "A", "Mic buzzing")]
        r = analyze(base + [rec("2", "B", "14:10", "", "Audio crackling", placement="confirmed")])
        self.assertEqual(r["incidents"][0]["confidence"], "confirmed")
        self.assertEqual(r["incidents"][0]["response_ids"], ["1", "2"])
        r = analyze(base + [rec("2", "B", "14:10", "", "Audio crackling", placement="separate")])
        self.assertEqual([i["confidence"] for i in r["incidents"]], ["confirmed", "unresolved"])

    def test_reviewer_link_to_specific_incident(self):
        r = analyze([rec("1", "A", "14:00", "A", "Mic buzzing"), rec("2", "B", "14:05", "B", "Mic buzzing"),
                     rec("3", "C", "14:10", "", "Audio crackling", link_to="2")])
        self.assertEqual(len(r["incidents"]), 2)
        inc_b = next(i for i in r["incidents"] if i["room"] == "Room B")
        self.assertEqual(inc_b["response_ids"], ["2", "3"])
        self.assertEqual(inc_b["confidence"], "confirmed")
        self.assertEqual(inc_b["reviewer_linked_ids"], ["3"])

    def test_same_session_links_across_slots(self):
        r = analyze([rec("1", "A", "11:50", "A", "Mic buzzing", session="Keynote"),
                     rec("2", "B", "12:20", "A", "Mic buzzing", session="Keynote")])
        self.assertEqual(len(r["incidents"]), 1)

    def test_blank_room_matched_by_session(self):
        r = analyze([rec("1", "A", "09:10", "A", "Mic buzzing", session="Keynote"),
                     rec("2", "B", "", "", "Audio crackling", session="keynote")])
        self.assertEqual(r["incidents"][0]["tentative_ids"], ["2"])

    def test_respondent_id_identifies_person(self):
        r = analyze([rec("1", "Alice", "09:00", "A", "Mic buzzing", respondent_id="P1"),
                     rec("2", "A. Tran", "09:30", "A", "Audio crackling", respondent_id="p1")])
        self.assertEqual(r["issues"][0]["unique_attendees"], 1)

    def test_gap_splitting(self):
        recs = [rec("1", "A", "09:00", "A", "Mic buzzing"), rec("2", "B", "11:30", "A", "Mic buzzing")]
        self.assertEqual(len(analyze(recs)["incidents"]), 1)
        self.assertEqual(len(analyze(recs, {"max_gap_minutes": 60})["incidents"]), 2)

    def test_different_dates_separate(self):
        r = analyze([rec("1", "A", "2025-06-12 09:00", "A", "Mic buzzing"),
                     rec("2", "B", "2025-06-13 09:00", "A", "Mic buzzing")])
        self.assertEqual(len(r["incidents"]), 2)

    def test_missing_time_and_unclassified(self):
        r = analyze([rec("1", "A", "", "A", "Mic buzzing"), rec("2", "B", "10:00", "A", "Lovely event, thanks!")])
        resp = {x["id"]: x for x in r["responses"]}
        self.assertIn("missing_time", {f["code"] for f in resp["1"]["flags"]})
        self.assertIn("unclassified", {f["code"] for f in resp["2"]["flags"]})
        self.assertEqual(r["incidents"][0]["confidence"], "unresolved")
        self.assertEqual(r["summary"]["unclassified"], 1)
        self.assertEqual(r["issues"][-1]["key"], "other")

    def test_praise_only_is_none_and_excluded(self):
        r = analyze([rec("1", "A", "09:10", "A", "Mic buzzing"),
                     rec("2", "B", "10:00", "A", "Great event! Loved the talks.")])
        resp = {x["id"]: x for x in r["responses"]}
        codes = {f["code"] for f in resp["2"]["flags"]}
        self.assertIn("no_problem", codes)
        self.assertNotIn("unclassified", codes)
        self.assertEqual(r["summary"]["unclassified"], 0)
        self.assertEqual(r["summary"]["no_problem"], 1)
        self.assertEqual([i["key"] for i in r["issues"]], ["audio"])
        self.assertEqual(resp["2"]["incident_ids"], [])

    def test_manual_override(self):
        r = analyze([rec("1", "A", "10:00", "A", "Something odd happened", categories=["lighting"])])
        self.assertEqual(r["incidents"][0]["category"], "lighting")

    def test_multi_issue_response_in_two_incidents(self):
        r = analyze([rec("1", "A", "10:00", "A", "Mic crackling and the wifi dropped constantly")])
        self.assertEqual(len(r["incidents"]), 2)
        self.assertEqual(len(r["responses"][0]["incident_ids"]), 2)

    def test_missing_and_duplicate_ids(self):
        r = analyze([rec("", "A", "10:00", "A", "Wifi down"), rec("X", "B", "10:00", "A", "Wifi down"),
                     rec("X", "C", "10:00", "A", "Wifi down")])
        ids = [x["id"] for x in r["responses"]]
        self.assertEqual(len(set(ids)), 3)

    def test_near_duplicate(self):
        r = analyze([rec("1", "A", "10:00", "A", "Wi-Fi dropped constantly."),
                     rec("2", "A", "10:01", "A", "wifi dropped constantly")])
        codes = {f["code"] for f in r["responses"][1]["flags"]}
        self.assertTrue({"near_duplicate", "duplicate_sender"} <= codes)


class TestImport(unittest.TestCase):
    def test_csv_aliases_and_semicolon(self):
        recs = parse_records("Name;Room;Timestamp;Comment\nAlice;A;09:10;Mic buzzing\n")
        self.assertEqual(recs, [{"attendee": "Alice", "room": "A", "time": "09:10", "text": "Mic buzzing"}])

    def test_json(self):
        recs = parse_records('[{"name": "Bob", "feedback": "wifi down"}]')
        self.assertEqual(recs, [{"attendee": "Bob", "text": "wifi down"}])

    def test_missing_text_column(self):
        with self.assertRaises(ValueError):
            parse_records("name,room\nA,B\n")


if __name__ == "__main__":
    unittest.main()
