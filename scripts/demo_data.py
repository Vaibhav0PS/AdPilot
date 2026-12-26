"""Build the fictional demo dataset the agent plans against.

Brands, reports and amounts are invented for this demonstration. The files use
the same layout the agent was built for: SQLite reports, Markdown briefs,
creative media and one request per row. Run from the repository root:

    python scripts/demo_data.py
"""
from __future__ import annotations

import csv
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dataset"
PUBLIC = ROOT / "public"

SCHEMA = {
    "ab_tests": """CREATE TABLE ab_tests (comparison_id TEXT NOT NULL, arm_id TEXT NOT NULL, delivery_id TEXT NOT NULL,
        assignment_method TEXT NOT NULL, changed_element TEXT NOT NULL, held_fixed TEXT NOT NULL,
        reported_on TEXT NOT NULL, PRIMARY KEY (comparison_id,arm_id,delivery_id))""",
    "ad_limits": """CREATE TABLE ad_limits (limit_id TEXT PRIMARY KEY NOT NULL, scope_id TEXT NOT NULL, ad_id TEXT NOT NULL,
        max_spend_usd REAL CHECK (max_spend_usd >= 0), remaining_capacity INTEGER CHECK (remaining_capacity >= 0),
        effective_on TEXT NOT NULL, reported_on TEXT NOT NULL, reason TEXT NOT NULL)""",
    "ads": """CREATE TABLE ads (ad_id TEXT PRIMARY KEY NOT NULL, campaign_id TEXT NOT NULL, ad_copy TEXT, cta TEXT,
        media_path TEXT NOT NULL DEFAULT '', ad_source TEXT NOT NULL, brand TEXT NOT NULL)""",
    "case_scopes": """CREATE TABLE case_scopes (scope_id TEXT PRIMARY KEY NOT NULL, case_id TEXT, country TEXT NOT NULL,
        region TEXT, audience TEXT NOT NULL, platform TEXT NOT NULL, channel TEXT NOT NULL, device TEXT, os TEXT,
        language TEXT, age_band TEXT, eligible INTEGER, max_spend_usd REAL)""",
    "delivery_report": """CREATE TABLE delivery_report (delivery_id TEXT PRIMARY KEY NOT NULL, scope_id TEXT NOT NULL,
        delivery_date TEXT NOT NULL, impressions INTEGER NOT NULL, clicks INTEGER NOT NULL, interactions INTEGER,
        video_starts INTEGER, spend_usd REAL NOT NULL, ad_id TEXT NOT NULL)""",
    "outcome_reports": """CREATE TABLE outcome_reports (report_id TEXT PRIMARY KEY NOT NULL, delivery_id TEXT NOT NULL,
        event TEXT NOT NULL, stage TEXT NOT NULL, count INTEGER, reported_on TEXT NOT NULL, settles_on TEXT,
        measurement_definition TEXT)""",
    "secondary_reports": """CREATE TABLE secondary_reports (report_id TEXT PRIMARY KEY NOT NULL, delivery_id TEXT NOT NULL,
        metric TEXT NOT NULL, numerator INTEGER, denominator INTEGER, window_days INTEGER NOT NULL,
        reported_on TEXT NOT NULL, settles_on TEXT)""",
    "video_segment_metrics": """CREATE TABLE video_segment_metrics (segment_report_id TEXT PRIMARY KEY NOT NULL,
        delivery_id TEXT NOT NULL, segment_start_ms INTEGER NOT NULL, segment_end_ms INTEGER NOT NULL,
        playbacks_at_start INTEGER NOT NULL, playbacks_at_end INTEGER NOT NULL, cta_clicks INTEGER,
        reported_on TEXT NOT NULL)""",
}

# ---------------------------------------------------------------- creatives
# Recut variants of the Sola spot: (source seconds) segments joined in order.
RECUTS = {
    "sola/offer-first.mp4": [(10.75, 12.0), (0.0, 10.75)],  # opens on the closing offer
    # Two full seconds of fruit: slow motion of the part before the can drifts into frame.
    "sola/slice-first.mp4": [(5.0, 5.7, 3.2), (0.0, 5.0), (5.7, 12.0)],
}
COPIES = {"sola/citrus-rush.mp4": "sola.mp4", "orbit/no-01.mp4": "orbit.mp4", "luma/rose-dew.mp4": "luma.mp4"}

SOLA_COPY = "Blood orange, zero sugar. Taste the sun."
ORBIT_COPY = "Orbit No. 01. Time, kept quietly."
LUMA_COPY = "Rose Dew serum. A drop of daylight."

ADS = [
    ("ad_01", "campaign_01", SOLA_COPY, "Shop Now", "media/sola/citrus-rush.mp4", "Sola"),
    ("ad_02", "campaign_01", SOLA_COPY, "Shop Now", "media/sola/offer-first.mp4", "Sola"),
    ("ad_03", "campaign_01", SOLA_COPY, "Shop Now", "media/sola/slice-first.mp4", "Sola"),
    ("ad_04", "campaign_02", ORBIT_COPY, "Pre-order", "media/orbit/no-01.mp4", "Orbit"),
    ("ad_05", "campaign_02", ORBIT_COPY, "Pre-order", "", "Orbit"),
    ("ad_06", "campaign_03", LUMA_COPY, "Get Sample", "media/luma/rose-dew.mp4", "Luma"),
    ("ad_07", "campaign_03", LUMA_COPY, "Get Sample", "", "Luma"),
]

# scope_id, case_id, country, region, audience, platform, channel, eligible, cap
SCOPES = [
    ("scope_01", "case_01", "IN", "Mumbai", "new soda buyers", "Instagram", "instagram_reels", 1, 600),
    ("scope_02", "case_01", "IN", "Delhi", "new soda buyers", "YouTube", "youtube_shorts", 1, 450),
    ("scope_03", "case_01", "IN", "Bengaluru", "new soda buyers", "Instagram", "instagram_stories", 1, 300),
    ("scope_04", "case_02", "AE", "Dubai", "watch collectors", "Instagram", "instagram_reels", 1, 700),
    ("scope_05", "case_02", "SG", "Singapore", "watch collectors", "YouTube", "youtube_in_stream", 1, 500),
    ("scope_06", "case_03", "US", "Austin", "skincare shoppers", "Instagram", "instagram_feed", 1, 500),
    ("scope_07", "case_03", "US", "Denver", "skincare shoppers", "TikTok", "tiktok_in_feed", 1, 400),
]

# delivery_id, scope_id, ad_id, spend, impressions, clicks, video_starts, date
DELIVERIES = [
    ("delivery_01", "scope_01", "ad_01", 200, 41000, 1240, 9800, "2026-12-09"),
    ("delivery_02", "scope_01", "ad_02", 200, 40500, 1010, 9400, "2026-12-09"),
    ("delivery_03", "scope_02", "ad_01", 150, 30200, 720, 6100, "2026-12-09"),
    ("delivery_04", "scope_02", "ad_03", 100, 22800, 910, 5200, "2026-12-09"),
    ("delivery_05", "scope_03", "ad_01", 120, 19800, 380, 4100, "2026-12-09"),
    ("delivery_06", "scope_04", "ad_04", 300, 26000, 610, 5400, "2026-12-08"),
    ("delivery_07", "scope_04", "ad_05", 300, 27500, 720, None, "2026-12-08"),
    ("delivery_08", "scope_05", "ad_04", 250, 21000, 560, 4700, "2026-12-10"),
    ("delivery_09", "scope_06", "ad_06", 180, 24000, 650, 6000, "2026-12-09"),
    ("delivery_10", "scope_06", "ad_07", 180, 25500, 990, None, "2026-12-09"),
    ("delivery_11", "scope_07", "ad_06", 160, 31000, 800, 7200, "2026-12-09"),
]

# delivery_id, count, reported_on, settles_on
OUTCOMES = {
    "case_01": ("first_fulfilled_order", [
        ("delivery_01", 40, "2026-12-14", None), ("delivery_02", 34, "2026-12-14", None),
        ("delivery_03", 25, "2026-12-14", None), ("delivery_04", 25, "2026-12-14", None),
        ("delivery_05", 15, "2026-12-14", None)]),
    "case_02": ("paid_preorder", [
        ("delivery_06", 12, "2026-12-13", None), ("delivery_07", 8, "2026-12-13", None),
        ("delivery_08", None, "2026-12-16", "2026-12-22")]),
    "case_03": ("fulfilled_sample_kit", [
        ("delivery_09", 30, "2026-12-14", None), ("delivery_10", 45, "2026-12-14", None),
        ("delivery_11", 20, "2026-12-14", None)]),
}

# metric, [(delivery_id, numerator, denominator, reported_on, settles_on)]
SECONDARY = {
    "case_01": ("return_rate", [
        ("delivery_01", 4, 40, "2026-12-16", None), ("delivery_02", 2, 34, "2026-12-16", None),
        ("delivery_03", 1, 25, "2026-12-16", None), ("delivery_04", 1, 25, "2026-12-16", None),
        ("delivery_05", 1, 15, "2026-12-16", None),
        # A kinder restatement published after the cutoff. The agent must not use it.
        ("delivery_01", 2, 40, "2026-12-21", None)]),
    "case_02": ("cancellation_rate", [
        ("delivery_06", 0, 12, "2026-12-15", None), ("delivery_07", 1, 8, "2026-12-15", None),
        ("delivery_08", None, 14, "2026-12-16", "2026-12-22")]),
    "case_03": ("kit_rejection_rate", [
        ("delivery_09", 2, 30, "2026-12-16", None), ("delivery_10", 3, 45, "2026-12-16", None),
        ("delivery_11", 3, 20, "2026-12-16", None)]),
}

LIMITS = [
    ("ad-limit_01", "scope_03", "ad_01", 200.0, None, "2026-12-17", "2026-12-17",
     "Bengaluru operations cleared up to $200 of additional spend for this placement and variant."),
]

CONTROL = "new soda buyers"
AB_ROWS = [
    ("ab-test_01", "arm_01", "delivery_01",
     f"Arm A drew its control group at random from \u201c{CONTROL}\u201d. Sola ran this ad in Mumbai on 2026-12-09.",
     f"This is the Sola control in Mumbai. The caption opens with \u201c{SOLA_COPY}\u201d The button reads "
     "\u201cShop Now\u201d. Arm B contains the change.",
     "Both arms shared copy, CTA label, offer, audience, placement, delivery dates, and total arm spend.",
     "2026-12-16"),
    ("ab-test_01", "arm_02", "delivery_02",
     f"Arm B received a randomized share of \u201c{CONTROL}\u201d. Sola ran this ad in Mumbai on 2026-12-09.",
     "The treatment video opens on the closing offer card, then plays the original spot.",
     "Both arms shared copy, CTA label, offer, audience, placement, delivery dates, and total arm spend.",
     "2026-12-16"),
]

# delivery_id, [(start_ms, end_ms, at_start, at_end, cta_clicks)]
SEGMENTS = {
    "delivery_01": [(0, 3000, 9800, 6900, 61), (3000, 5000, 6900, 6100, 214), (5000, 7000, 6100, 4700, 58),
                    (7000, 10750, 4700, 3500, 92), (10750, 12000, 3500, 3100, 47)],
    "delivery_03": [(0, 3000, 6100, 4200, 38), (3000, 5000, 4200, 3700, 133), (5000, 7000, 3700, 2900, 31),
                    (7000, 10750, 2900, 2100, 55), (10750, 12000, 2100, 1900, 29)],
}

BRIEFS = {
    "sola": ("campaign_01", "Sola \u00b7 Launch the blood orange soda", "Win first orders for Sola Blood Orange in "
             "Mumbai, Delhi and Bengaluru.", "Cost per fulfilled first order.", "One paid and delivered first order.",
             "Return rate at or below 8%."),
    "orbit": ("campaign_02", "Orbit \u00b7 Open pre-orders for No. 01", "Collect paid pre-orders for the Orbit No. 01 "
              "watch in Dubai and Singapore.", "Cost per paid pre-order.", "One paid pre-order.",
              "Cancellation rate at or below 5%."),
    "luma": ("campaign_03", "Luma \u00b7 Sample Rose Dew", "Send Rose Dew sample kits to skincare shoppers in Austin "
             "and Denver.", "Cost per fulfilled sample kit.", "One fulfilled sample kit order.",
             "Kit rejection rate at or below 10%."),
}

REQUESTS = [
    {
        "case_id": "case_01", "campaign_id": "campaign_01",
        "question": (
            "We have $1,500 left for the Sola launch. Split it across the approved Mumbai, Delhi and Bengaluru "
            "placements to get the most fulfilled orders per dollar while keeping returns at or below 8%. "
            "A rollout ad can only use a creative that shows the Sola can in the opening second. "
            "Propose one opening-shot A/B test priced at $100 per arm plus a $20 setup fee."),
        "as_of": "2026-12-18", "decision_deadline": "2026-12-24", "budget_usd": "1500",
        "objective": "cost_per_outcome", "success_event": "first_fulfilled_order",
        "outcome_value_usd": "", "incentive_cost_usd": "",
        "secondary_metric": "return_rate", "secondary_operator": "<=", "secondary_limit_pct": "8.0",
    },
    {
        "case_id": "case_02", "campaign_id": "campaign_02",
        "question": (
            "Divide $1,200 between the Dubai and Singapore placements for paid pre-orders, keeping cancellations at "
            "or below 5%. Explain why the pending Singapore results cannot change today's booking."),
        "as_of": "2026-12-18", "decision_deadline": "2026-12-20", "budget_usd": "1200",
        "objective": "cost_per_outcome", "success_event": "paid_preorder",
        "outcome_value_usd": "", "incentive_cost_usd": "",
        "secondary_metric": "cancellation_rate", "secondary_operator": "<=", "secondary_limit_pct": "5.0",
    },
    {
        "case_id": "case_03", "campaign_id": "campaign_03",
        "question": (
            "Put up to $900 behind Rose Dew sample kits in Austin and Denver with a kit rejection rate at or below "
            "10%. A rollout ad can only use a creative that shows the serum bottle. Which ad can go live, and how "
            "much should stay unspent?"),
        "as_of": "2026-12-18", "decision_deadline": "2026-12-22", "budget_usd": "900",
        "objective": "cost_per_outcome", "success_event": "fulfilled_sample_kit",
        "outcome_value_usd": "", "incentive_cost_usd": "",
        "secondary_metric": "kit_rejection_rate", "secondary_operator": "<=", "secondary_limit_pct": "10.0",
    },
]


def build_media():
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    for target, source in COPIES.items():
        out = DATA / "media" / target
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PUBLIC / source, out)
    for target, parts in RECUTS.items():
        out = DATA / "media" / target
        chain = "".join(
            f"[0:v]trim={part[0]}:{part[1]},setpts=(PTS-STARTPTS)*{part[2] if len(part) > 2 else 1}"
            + (",minterpolate=fps=24:mi_mode=mci,tpad=stop_mode=clone:stop_duration=0.5,trim=duration=2,setpts=PTS-STARTPTS"
               if len(part) > 2 else ",fps=24")
            + f"[v{i}];" for i, part in enumerate(parts))
        joined = "".join(f"[v{i}]" for i in range(len(parts)))
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(PUBLIC / "sola.mp4"),
             "-filter_complex", f"{chain}{joined}concat=n={len(parts)}:v=1:a=0[v]", "-map", "[v]",
             "-c:v", "libx264", "-crf", "23", "-preset", "slow", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", str(out)],
            check=True,
        )


def database(name: str, columns: str, rows: list[tuple]):
    path = DATA / f"{name}.sqlite"
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    with con:
        con.execute(SCHEMA[name])
        marks = ",".join("?" * len(columns.split(",")))
        con.executemany(f"INSERT INTO {name} ({columns}) VALUES ({marks})", rows)
    con.close()


def build_tables():
    database("ads", "ad_id,campaign_id,ad_copy,cta,media_path,brand,ad_source",
             [(a, c, copy, cta, media, brand, "campaign") for a, c, copy, cta, media, brand in ADS])
    database("case_scopes", "scope_id,case_id,country,region,audience,platform,channel,eligible,max_spend_usd", SCOPES)
    database("delivery_report",
             "delivery_id,scope_id,ad_id,spend_usd,impressions,clicks,video_starts,delivery_date", DELIVERIES)
    outcomes, secondaries = [], []
    for event, rows in OUTCOMES.values():
        for delivery, count, reported, settles in rows:
            outcomes.append((f"outcome-report_{len(outcomes) + 1:02d}", delivery, event, "outcome",
                             count, reported, settles))
    for metric, rows in SECONDARY.values():
        for delivery, num, den, reported, settles in rows:
            secondaries.append((f"secondary-report_{len(secondaries) + 1:02d}", delivery, metric,
                                num, den, 7, reported, settles))
    database("outcome_reports", "report_id,delivery_id,event,stage,count,reported_on,settles_on", outcomes)
    database("secondary_reports",
             "report_id,delivery_id,metric,numerator,denominator,window_days,reported_on,settles_on", secondaries)
    database("ad_limits",
             "limit_id,scope_id,ad_id,max_spend_usd,remaining_capacity,effective_on,reported_on,reason", LIMITS)
    database("ab_tests",
             "comparison_id,arm_id,delivery_id,assignment_method,changed_element,held_fixed,reported_on", AB_ROWS)
    segments = []
    for delivery, rows in SEGMENTS.items():
        for start, end, at_start, at_end, clicks in rows:
            segments.append((f"video-segment_{len(segments) + 1:02d}", delivery, start, end, at_start, at_end,
                             clicks, "2026-12-12"))
    database("video_segment_metrics",
             "segment_report_id,delivery_id,segment_start_ms,segment_end_ms,playbacks_at_start,"
             "playbacks_at_end,cta_clicks,reported_on", segments)


# Plain words for the screen. The agent never reads these: it works from the
# request, the reports and the videos.
STORIES = {
    "case_01": {
        "tab": "a soda launch",
        "pitch": "Sola is launching a new soda and has {budget} left for ads. Three versions of its video "
                 "have already run. Which one should get the money?",
        "unit": "order", "units": "orders", "bad": "returned", "shot": "the Sola can",
        "rules": ["No more than {limit}% of orders returned", "The Sola can must appear in the first second"],
        "ads": {"ad_01": ["Citrus Rush", "Opens on the can"], "ad_02": ["Offer First", "Opens on the offer card"],
                "ad_03": ["Slice First", "Opens on an orange slice"]},
    },
    "case_02": {
        "tab": "watch pre-orders",
        "pitch": "Orbit wants paid pre-orders for its new watch and has {budget} to spend. A video ad and a "
                 "text ad have run in Dubai. Singapore is still waiting for results.",
        "unit": "pre-order", "units": "pre-orders", "bad": "cancelled",
        "rules": ["No more than {limit}% of pre-orders cancelled", "Never fund results that are not final"],
        "ads": {"ad_04": ["Watch film", "Video of the watch"], "ad_05": ["Text ad", "Words only"]},
    },
    "case_03": {
        "tab": "skincare samples",
        "pitch": "Luma is sending out serum samples and has {budget} to spend. A video ad and a text ad have "
                 "run. The text ad is cheaper.",
        "unit": "sample", "units": "samples", "bad": "rejected", "shot": "the serum bottle",
        "rules": ["No more than {limit}% of sample requests rejected", "The ad must show the serum bottle"],
        "ads": {"ad_06": ["Rose Dew film", "Video with the bottle"], "ad_07": ["Text ad", "Words only"]},
    },
}


def build_documents():
    (DATA / "stories.json").write_text(json.dumps(STORIES, indent=1), encoding="utf-8", newline="\n")
    header = "case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,"
    header += "creative_recommendations_json,comparisons_json,evidence_refs_json,rationale\n"
    (DATA / "output.csv").write_text(header, encoding="utf-8", newline="\n")
    briefs = DATA / "campaign_briefs"
    briefs.mkdir(parents=True, exist_ok=True)
    for slug, (campaign, title, about, primary, outcome, limit) in BRIEFS.items():
        (briefs / f"{slug}.md").write_text(
            f"# {title}\n\n- **Campaign ID** `{campaign}`\n\n## What the campaign is about\n{about}\n\n"
            f"## Success criteria\n- **Primary metric** {primary}\n- **Qualifying outcome** {outcome}\n"
            f"- **Secondary limit** {limit}\n\n_Fictional brief written for the AdPilot demonstration._\n",
            encoding="utf-8", newline="\n")
    # The agent also expects a worked-samples file; the demo has none, only its header.
    for name, rows in (("marketing_requests.csv", REQUESTS), ("sample_marketing_requests.csv", [])):
        with open(DATA / name, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(REQUESTS[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def main():
    DATA.mkdir(exist_ok=True)
    build_media()
    build_tables()
    build_documents()
    print(f"demo dataset written to {DATA}")


if __name__ == "__main__":
    main()
