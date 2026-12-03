"""Chạy phân tích từ dòng lệnh.

    python cli.py data/sample_feedback.csv
    python cli.py my_feedback.csv --json > result.json
    python cli.py my_feedback.csv --gap 60
"""
from __future__ import annotations

import argparse
import json
import sys

from analyzer import analyze, parse_records


def main():
    ap = argparse.ArgumentParser(description="Summarise event feedback: people per problem + incident log")
    ap.add_argument("file", help="CSV / TSV / JSON feedback export")
    ap.add_argument("--json", action="store_true", help="print the full analysis as JSON")
    ap.add_argument("--gap", type=int, default=None, help="max minutes between reports of one incident")
    ap.add_argument("--window", type=int, default=None, help="minutes for tentative placement of blank-room reports")
    args = ap.parse_args()

    with open(args.file, encoding="utf-8-sig") as f:
        records = parse_records(f.read(), args.file)
    result = analyze(records, {"max_gap_minutes": args.gap, "tentative_window_minutes": args.window})

    if args.json:
        json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
        return
    s = result["summary"]
    print(f"\n{s['responses']} responses from {s['attendees']} attendees\n")
    print("ORGANISER VIEW - people affected per problem")
    print(f"  {'Problem':<22}{'People':>8}{'Mentions':>10}   Attendees")
    for i in result["issues"]:
        names = ", ".join(a["name"] for a in i["attendees"])
        print(f"  {i['label']:<22}{i['unique_attendees']:>8}{i['total_mentions']:>10}   {names}")
        if i["repeat_note"]:
            print(f"  {'':<40}   ({i['repeat_note']})")
    print(f"\nTECHNICAL VIEW - {s['incidents']} incident(s), {s['awaiting_placement']} response(s) awaiting placement")
    print(f"  {'Incident':<9}{'Room':<10}{'Time slot':<24}{'Problem':<20}{'Confidence':<12}Linked")
    for i in result["incidents"]:
        sl = i["slot"]
        slot = sl["label"] + (f" {sl['start']}-{sl['end']}" if sl["start"] else "")
        print(f"  {i['id']:<9}{(i['room'] or 'Unknown'):<10}{slot:<24}{i['label']:<20}"
              f"{i['confidence']:<12}{' '.join(i['response_ids'])}")
    if result["notes"]:
        print("\nNotes")
        for n in result["notes"]:
            print("  - " + n)
    print()


if __name__ == "__main__":
    main()
