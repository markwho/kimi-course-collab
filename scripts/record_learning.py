#!/usr/bin/env python3
"""
record_learning.py — Lightweight MyTeach ZPD feedback recorder for `kimi-course-collab` (v3.2).

Closes the read-only ZPD loop: after a learner finishes a lesson's quiz, recall, or
transfer checkpoints, records mastered concepts, weak points, and concrete teaching
implications into `<course>/learning-records/<lesson>-<slug>.md` (matching the exact
`## Implications` format consumed by `export_course_index.py` & `prepare_lesson.py`),
and immediately refreshes `<course>/.handoff/course-index.md`.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

from export_course_index import export_index


def slugify_topic(text: str) -> str:
    ascii_part = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return ascii_part[:40] if ascii_part else "checkpoint"


def split_items(values: list[str]) -> list[str]:
    out: list[str] = []
    for v in values:
        for seg in re.split(r"[；;\r\n]+", v):
            s = seg.strip(" -•*")
            if s:
                out.append(s)
    return out


def record_learning(
    course_dir: Path,
    lesson: str,
    topic: str,
    score: str = "",
    mastered: list[str] | None = None,
    weak: list[str] | None = None,
    implications: list[str] | None = None,
    slug: str | None = None,
    record_date: str | None = None,
    overwrite: bool = False,
) -> dict[str, object]:
    course_dir = course_dir.resolve()
    lr_dir = course_dir / "learning-records"
    lr_dir.mkdir(parents=True, exist_ok=True)

    date_str = record_date or datetime.date.today().isoformat()
    file_slug = slug or slugify_topic(topic)
    out_path = lr_dir / f"{lesson}-{file_slug}.md"
    if out_path.exists() and not overwrite:
        # Append date suffix if same lesson+slug exists
        out_path = lr_dir / f"{lesson}-{file_slug}-{date_str}.md"

    m_items = split_items(mastered or [])
    w_items = split_items(weak or [])
    i_items = split_items(implications or [])

    if not i_items and w_items:
        i_items = [f"后续课重点复盘并对比辨析：{'；'.join(w_items)}。"]
    elif not i_items:
        i_items = ["当前概念与推演掌握稳固，可正常进入下一课并保留轻量间隔回顾。"]

    lines: list[str] = [
        f"# Lesson {lesson} 学习记录：{topic}",
        "",
        f"- **Date**: {date_str}",
        f"- **Lesson**: `{lesson}`",
    ]
    if score:
        lines.append(f"- **Assessment / Score**: {score}")
    lines.append("")

    lines.append("## Mastered")
    if m_items:
        lines.extend(f"- {it}" for it in m_items)
    else:
        lines.append("- （待补充）")
    lines.append("")

    lines.append("## Weak Points & Misconceptions")
    if w_items:
        lines.extend(f"- {it}" for it in w_items)
    else:
        lines.append("- 本次未发现明显概念性盲区。")
    lines.append("")

    lines.append("## Implications")
    lines.extend(f"- {it}" for it in i_items)
    lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    index_stats = export_index(course_dir, course_dir / ".handoff" / "course-index.md")

    return {
        "status": "ok",
        "record_path": str(out_path),
        "learning_records_total": index_stats.get("learning_records"),
        "implications": i_items,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Record a learner's post-lesson ZPD feedback into `<course>/learning-records/`."
    )
    parser.add_argument("course", help="Course root directory (e.g. Raft, Redis)")
    parser.add_argument("--lesson", required=True, help="Lesson number (e.g. 0001)")
    parser.add_argument("--topic", required=True, help="Short topic / focus title")
    parser.add_argument("--score", default="", help="Optional quiz/checkpoint score (e.g. '5/6')")
    parser.add_argument("--mastered", action="append", default=[], help="Mastered point(s) (repeatable or `;`-separated)")
    parser.add_argument("--weak", action="append", default=[], help="Weak point / misconception (repeatable or `;`-separated)")
    parser.add_argument(
        "--implications",
        action="append",
        default=[],
        help="Concrete teaching implication for upcoming lessons (repeatable or `;`-separated)",
    )
    parser.add_argument("--slug", default=None, help="Optional English kebab-case filename slug")
    parser.add_argument("--date", default=None, help="Override record date (YYYY-MM-DD)")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite if same filename already exists")
    args = parser.parse_args()

    res = record_learning(
        course_dir=Path(args.course),
        lesson=args.lesson,
        topic=args.topic,
        score=args.score,
        mastered=args.mastered,
        weak=args.weak,
        implications=args.implications,
        slug=args.slug,
        record_date=args.date,
        overwrite=args.overwrite,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
