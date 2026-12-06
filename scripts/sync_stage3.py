#!/usr/bin/env python3
"""
sync_stage3.py — Stage 3 ledger helper & safe idempotent applier for `kimi-course-collab` (v3.1).

Default mode (no `--apply-*` flags) is 100% read-only (plus index refresh):
- Extracts structured sync suggestions from `<course>/.handoff/<lesson>-draft.md`.
- Audits `NOTES.md` Open Loops (`total_still_open`, `overdue_still_open`, `unscheduled_open`).
- Detects cached files in `<course>/.sources/` not yet listed in `.sources/README.md`.

Optional safe, idempotent apply flags (all respect `--dry-run` preview):
- `--apply-prev-nav` : Updates previous lesson HTML's bottom "next lesson" nav link.
- `--apply-notes`    : Appends coverage summary to `NOTES.md` (deduped) and flips confirmed
                       resolved `[ ]` Open Loops to `[x]` (refuses partial/deferred mentions).
- `--apply-resources`: Inserts new `[Title](URL)` additions into `RESOURCES.md` (URL-deduped).
- `--apply-glossary` : Inserts new `<dt>/<dd>` terms & lesson nav links into any course's
                       `reference/*glossary*.html` (term- & link-deduped).
- `--apply-all`      : Enables all four `--apply-*` actions together.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

from export_course_index import export_index, find_syllabus, strip_tags
from validate_draft import (
    classify_open_loops,
    parse_all_open_loops,
    parse_frontmatter,
    parse_lesson_sort_key,
    split_h2_sections,
)


def clean_nav_title(raw_title: str) -> str:
    t = raw_title.strip()
    t = re.sub(r"\s*·\s*", "：", t, count=1)
    return t


def parse_sync_section(draft_raw: str) -> dict[str, str]:
    _, body = parse_frontmatter(draft_raw)
    sections = split_h2_sections(body)
    sync_body = ""
    for title, content in sections:
        if re.search(r"同步建议", title):
            sync_body = content
            break
    if not sync_body:
        return {}

    result: dict[str, str] = {}
    matches = list(re.finditer(r"(?m)^-\s+\*\*([^*]+)\*\*[：:]\s*", sync_body))
    for i, m in enumerate(matches):
        key = m.group(1).replace("`", "").strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(sync_body)
        val = sync_body[start:end].strip()
        result[key] = val
    return result


def is_empty_suggestion(val: str) -> bool:
    s = val.strip()
    if not s:
        return True
    return bool(re.match(r"^(?:无|暂无|没有|无新增|none)(?:[。.\s；;，,（(]|$)", s, re.IGNORECASE))


def update_prev_lesson_nav(
    prev_html_path: Path, new_lesson_filename: str, new_lesson_title: str, dry_run: bool = False
) -> dict[str, str]:
    if not prev_html_path.exists():
        return {"status": "skipped_missing_prev_file", "path": str(prev_html_path)}

    raw = prev_html_path.read_text(encoding="utf-8")
    nav_m = re.search(
        r'(<nav\s+class="lesson-nav"[^>]*>)([\s\S]*?)(</nav>)', raw, re.IGNORECASE
    )
    if not nav_m:
        return {"status": "skipped_no_lesson_nav", "path": str(prev_html_path)}

    nav_inner = nav_m.group(2)
    anchors = list(re.finditer(r"<a\b[^>]*>[\s\S]*?</a>", nav_inner, re.IGNORECASE))
    if len(anchors) < 2:
        return {"status": "skipped_unexpected_nav_links", "path": str(prev_html_path)}

    target_a = anchors[-1]
    desired_a = f'<a href="{html.escape(new_lesson_filename, quote=True)}">{html.escape(new_lesson_title)} →</a>'
    if target_a.group(0).strip() == desired_a:
        return {"status": "already_up_to_date", "path": str(prev_html_path), "link": desired_a}

    if not dry_run:
        new_nav_inner = nav_inner[: target_a.start()] + desired_a + nav_inner[target_a.end() :]
        new_raw = raw[: nav_m.start(2)] + new_nav_inner + raw[nav_m.end(2) :]
        prev_html_path.write_text(new_raw, encoding="utf-8")
    return {
        "status": "would_update" if dry_run else "updated",
        "path": str(prev_html_path),
        "old_link": target_a.group(0).strip(),
        "new_link": desired_a,
    }


def extract_confirmed_closed_ols(ol_text: str) -> dict[str, str]:
    """Return {OL-ID: short_note} ONLY for Open Loops explicitly confirmed closed (not partial/deferred)."""
    closed: dict[str, str] = {}
    if not ol_text:
        return closed
    # Inspect only lines describing resolved old loops (ignore "新抛出" line)
    resolved_lines = [
        ln for ln in ol_text.splitlines() if "新抛出" not in ln and "本课不勾选" not in ln
    ]
    joined = "\n".join(resolved_lines)
    # Split into sentence/clause segments to check negation/deferral qualifiers locally
    for seg in re.split(r"[；;。\n]+", joined):
        if re.search(r"不勾选|留待|尚未|待第\s*\d+\s*课|部分已完成|不重复勾选|仅在综合场景中复用", seg):
            continue
        ids = re.findall(r"\b(OL-[A-Za-z0-9_-]+)\b", seg)
        for oid in ids:
            clean_seg = re.sub(r"^[^A-Za-z0-9]*", "", seg.strip())
            closed[oid] = clean_seg[:120]
    return closed


def extract_new_open_loops(ol_text: str) -> list[tuple[str | None, str, str]]:
    """Extract newly proposed `[(optional_ol_id, desc, target)]` from `新抛出的跨课承诺`."""
    if not ol_text:
        return []
    m = re.search(r"新抛出的跨课承诺[^：:\r\n]*[：:]\s*([\s\S]*)$", ol_text)
    if not m:
        return []
    tail = m.group(1).strip()
    if not tail or is_empty_suggestion(tail):
        return []

    raw_items: list[str] = []
    lines = [ln.strip() for ln in tail.splitlines() if ln.strip()]
    for ln in lines:
        ln_clean = re.sub(r"^[-*•]\s*", "", ln).strip()
        if not ln_clean or is_empty_suggestion(ln_clean):
            continue
        # Split semicolon-separated inline proposals when all on one line
        if len(lines) == 1 and re.search(r"[；;]", ln_clean):
            for seg in re.split(r"[；;]+", ln_clean):
                seg = seg.strip()
                if seg and not is_empty_suggestion(seg):
                    raw_items.append(seg)
        else:
            raw_items.append(ln_clean)

    results: list[tuple[str | None, str, str]] = []
    for item in raw_items:
        oid_m = re.match(r"^`?(OL-[A-Za-z0-9_-]+)`?\s*[：:（(\-\s]*(.+)$", item)
        if oid_m:
            oid: str | None = oid_m.group(1).strip()
            body = oid_m.group(2).strip()
        else:
            oid = None
            body = item

        # Try to extract target lesson/chapter phrase (e.g. `计划第 10 课` / `目标第 03 章` / `留待第 05 课`)
        target = "待定"
        tm = re.search(
            r"(?:计划|目标|留待|预计|将于|至|待)\s*(第\s*\d+(?:\s*[–—\-~～、]\s*\d+)*\s*[课章]|chapter-\d+)",
            body,
            re.IGNORECASE,
        )
        if not tm:
            tm = re.search(r"(第\s*\d+(?:\s*[–—\-~～、]\s*\d+)*\s*[课章]|chapter-\d+)", body, re.IGNORECASE)
        if tm:
            target = tm.group(1).strip()

        desc = body.rstrip("。.;；").strip()
        if desc:
            results.append((oid, desc, target))
    return results


def _next_ol_id(existing_ids: set[str]) -> str:
    max_num = 0
    for eid in existing_ids:
        m = re.match(r"^OL-0*(\d+)$", eid, re.IGNORECASE)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"OL-{max_num + 1:02d}"


def apply_notes_update(
    notes_path: Path,
    lesson_no: str,
    summary_text: str,
    ol_text: str,
    explicit_close_ols: list[str],
    dry_run: bool = False,
) -> dict[str, object]:
    if not notes_path.exists():
        return {"status": "skipped_missing_notes", "path": str(notes_path)}

    raw = notes_path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    lk = parse_lesson_sort_key(lesson_no)
    lesson_label = f"第 {lk[0]:02d}{lk[1]} 课" if lk else f"第 {lesson_no} 课"

    # 1. Flip confirmed closed Open Loops `[ ]` -> `[x]`
    to_close = extract_confirmed_closed_ols(ol_text)
    for oid in explicit_close_ols:
        to_close.setdefault(oid.strip(), f"已于{lesson_label}关闭")

    existing_ol_ids: set[str] = set()
    existing_ol_descs: list[str] = []
    ol_table_end_idx = -1
    in_ol_section = False
    flipped_ols: list[str] = []

    for idx, ln in enumerate(lines):
        if re.match(r"^##\s+.*Open Loops", ln, re.IGNORECASE):
            in_ol_section = True
            continue
        if in_ol_section and re.match(r"^##\s+", ln):
            in_ol_section = False
        if not ln.strip().startswith("|"):
            continue
        if in_ol_section or re.search(r"\bOL-\d+\b", ln):
            ol_table_end_idx = idx
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) < 5:
            continue
        oid = cells[0].strip("` ")
        status = cells[1].strip("` ")
        if status in ("[ ]", "[x]", "[X]"):
            existing_ol_ids.add(oid)
            existing_ol_descs.append(cells[3].lower())
        if status == "[ ]" and oid in to_close:
            cells[1] = "`[x]`"
            note_txt = f"已于{lesson_label}关闭（见教学记录）"
            if len(cells) >= 6:
                cells[5] = note_txt
            else:
                cells.append(note_txt)
            lines[idx] = "| " + " | ".join(cells) + " |"
            flipped_ols.append(oid)

    # 1b. Insert newly proposed `[ ]` Open Loops (deduped by ID & description prefix)
    added_ols: list[str] = []
    new_ol_items = extract_new_open_loops(ol_text)
    if new_ol_items and ol_table_end_idx >= 0:
        new_rows: list[str] = []
        for req_oid, desc, target in new_ol_items:
            if req_oid and req_oid in existing_ol_ids:
                continue
            desc_key = desc[:20].lower()
            if any(desc_key in ed for ed in existing_ol_descs):
                continue
            oid = req_oid or _next_ol_id(existing_ol_ids)
            existing_ol_ids.add(oid)
            existing_ol_descs.append(desc.lower())
            safe_desc = desc.replace("|", "\\|")
            safe_target = target.replace("|", "\\|")
            new_rows.append(f"| `{oid}` | `[ ]` | {lesson_label} | {safe_desc} | {safe_target} | — |")
            added_ols.append(oid)
        if new_rows:
            for offset, row in enumerate(new_rows, 1):
                lines.insert(ol_table_end_idx + offset, row)

    # 2. Append lesson summary bullet if not already recorded in `## 历史教学记录`
    appended_bullet: str | None = None
    clean_sum = re.sub(r"\s+", " ", summary_text).strip()
    if clean_sum:
        hist_m = re.search(r"(?m)^##\s+历史教学记录\s*\r?\n([\s\S]*)$", raw)
        hist_body = hist_m.group(1) if hist_m else raw
        already_has = False
        if lk is not None:
            if re.search(rf"(?m)^-\s+.*第\s*0*{lk[0]}{re.escape(lk[1])}\s*课", hist_body, re.IGNORECASE):
                already_has = True
        elif clean_sum[:36] in hist_body:
            already_has = True
        if not already_has:
            appended_bullet = f"- {clean_sum}"
            lines.append(appended_bullet)

    if not flipped_ols and not added_ols and not appended_bullet:
        return {
            "status": "already_up_to_date",
            "path": str(notes_path),
            "flipped_ols": [],
            "added_ols": [],
            "appended": None,
        }

    if not dry_run:
        notes_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    return {
        "status": "would_update" if dry_run else "updated",
        "path": str(notes_path),
        "flipped_ols": flipped_ols,
        "added_ols": added_ols,
        "appended": appended_bullet,
    }


def apply_resources_update(
    resources_path: Path, res_suggestion: str, dry_run: bool = False
) -> dict[str, object]:
    if not resources_path.exists():
        return {"status": "skipped_missing_resources", "path": str(resources_path)}
    if is_empty_suggestion(res_suggestion):
        return {"status": "skipped_no_additions", "path": str(resources_path)}

    raw = resources_path.read_text(encoding="utf-8")
    # Parse `[Title](URL)` items and nearby explanation
    added_blocks: list[str] = []
    seen_urls: set[str] = set()
    for seg in re.split(r"(?:\r?\n)+|[；;]", res_suggestion):
        seg = seg.strip()
        if not seg:
            continue
        for m in re.finditer(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", seg):
            title, url = m.group(1).strip(), m.group(2).strip()
            if url in raw or url in seen_urls:
                continue
            seen_urls.add(url)
            after = seg[m.end() :].strip(" —-，,：:。.")
            desc = after if after else "本课新增核对的高信任一手权威来源。"
            if not desc.endswith(("。", ".")):
                desc += "。"
            added_blocks.append(f"- [{title}]({url})\n  {desc}")

    if not added_blocks:
        return {"status": "already_up_to_date", "path": str(resources_path), "added": []}

    insertion = "\n".join(added_blocks)
    if not dry_run:
        wm = re.search(r"(?m)^##\s+Wisdom\b", raw)
        if wm:
            new_raw = raw[: wm.start()].rstrip() + "\n" + insertion + "\n\n" + raw[wm.start() :]
        else:
            new_raw = raw.rstrip() + "\n" + insertion + "\n"
        resources_path.write_text(new_raw, encoding="utf-8")

    return {
        "status": "would_update" if dry_run else "updated",
        "path": str(resources_path),
        "added": added_blocks,
    }


def parse_glossary_suggestions(gloss_text: str) -> list[tuple[str, str, str]]:
    """Parse `(cn_term, en_term, definition)` tuples from `术语表增量建议`."""
    if is_empty_suggestion(gloss_text):
        return []
    entries: list[tuple[str, str, str]] = []
    # Support both backtick-wrapped segments and newline bullet items
    chunks = re.findall(r"`([^`\r\n]+)`", gloss_text)
    if not chunks:
        chunks = [ln.lstrip("-* ").strip() for ln in gloss_text.splitlines() if ln.strip()]
    for ch in chunks:
        m = re.match(r"^([^/：:]+?)\s*/\s*([^：:]+?)\s*[：:]\s*(.+)$", ch.strip())
        if m:
            cn = m.group(1).strip()
            en = m.group(2).strip()
            defn = m.group(3).strip()
            if cn and defn:
                entries.append((cn, en, defn))
    return entries


def find_glossary_file(course_dir: Path) -> Path | None:
    ref_dir = course_dir / "reference"
    if not ref_dir.exists():
        return None
    candidates = sorted(ref_dir.glob("*glossary*.html"))
    if candidates:
        return candidates[0]
    for rf in sorted(ref_dir.glob("*.html")):
        if "glossary-list" in rf.read_text(encoding="utf-8", errors="replace"):
            return rf
    return None


def apply_glossary_update(
    course_dir: Path,
    lesson_no: str,
    new_lesson_filename: str,
    new_lesson_title: str,
    gloss_suggestion: str,
    dry_run: bool = False,
) -> dict[str, object]:
    gloss_path = find_glossary_file(course_dir)
    if not gloss_path:
        return {"status": "skipped_no_glossary_file"}

    raw = gloss_path.read_text(encoding="utf-8")
    new_raw = raw
    added_terms: list[str] = []
    added_nav = False
    added_bottom = False

    # 1. Insert new <dt>/<dd> terms before </dl>
    existing_dts = {
        strip_tags(m.group(1)).lower()
        for m in re.finditer(r"<dt\b[^>]*>([\s\S]*?)</dt>", raw, re.IGNORECASE)
    }
    parsed = parse_glossary_suggestions(gloss_suggestion)
    term_blocks: list[str] = []
    for cn, en, defn in parsed:
        if any(cn.lower() in dt or (en and en.lower() in dt) for dt in existing_dts):
            continue
        dt_html = f'{html.escape(cn)} <span class="term-en">{html.escape(en)}</span>' if en else html.escape(cn)
        term_blocks.append(f"        <dt>{dt_html}</dt>\n        <dd>{html.escape(defn)}</dd>")
        added_terms.append(f"{cn} / {en}" if en else cn)

    if term_blocks and "</dl>" in new_raw:
        dl_pos = new_raw.find("</dl>")
        insert_str = "\n" + "\n\n".join(term_blocks) + "\n      "
        new_raw = new_raw[:dl_pos].rstrip() + insert_str + new_raw[dl_pos:]

    # 2. Add lesson link to top <nav> and bottom unit list if missing (supports Lesson 01 cold start)
    lesson_rel = f"../lessons/{new_lesson_filename}"
    lk = parse_lesson_sort_key(lesson_no)
    lesson_short = f"第 {lk[0]:02d}{lk[1]} 课" if lk else f"第 {lesson_no} 课"
    if new_lesson_filename:
        nav_m = re.search(r"(<nav\b[^>]*>)([\s\S]*?)(</nav>)", new_raw, re.IGNORECASE)
        if nav_m and lesson_rel not in nav_m.group(2):
            nav_inner = nav_m.group(2)
            new_a = f'<a href="{html.escape(lesson_rel, quote=True)}">{html.escape(lesson_short)}</a>'
            lesson_links = list(re.finditer(r'<a\s+href="\.\./lessons/[^"]+">[\s\S]*?</a>', nav_inner))
            if lesson_links:
                pos = lesson_links[-1].end()
                nav_inner = nav_inner[:pos] + "\n        " + new_a + nav_inner[pos:]
                added_nav = True
            elif "<!-- LESSON_NAV_INSERT -->" in nav_inner:
                nav_inner = nav_inner.replace(
                    "<!-- LESSON_NAV_INSERT -->",
                    new_a + "\n      <!-- LESSON_NAV_INSERT -->",
                    1,
                )
                added_nav = True
            else:
                first_a = re.search(r"<a\b", nav_inner, re.IGNORECASE)
                if first_a:
                    pos = first_a.start()
                    nav_inner = nav_inner[:pos] + new_a + "\n      " + nav_inner[pos:]
                    added_nav = True
            if added_nav:
                new_raw = new_raw[: nav_m.start(2)] + nav_inner + new_raw[nav_m.end(2) :]

        # Bottom unit list
        if new_raw.count(lesson_rel) < 2:
            new_p = f'<p><a href="{html.escape(lesson_rel, quote=True)}">{html.escape(new_lesson_title)}</a></p>'
            bottom_links = list(
                re.finditer(r'<p><a\s+href="\.\./lessons/[^"]+">[\s\S]*?</a></p>', new_raw)
            )
            if bottom_links and not any(lesson_rel in m.group(0) for m in bottom_links):
                pos = bottom_links[-1].end()
                new_raw = new_raw[:pos] + "\n        " + new_p + new_raw[pos:]
                added_bottom = True
            elif "<!-- LESSON_LIST_INSERT -->" in new_raw:
                new_raw = new_raw.replace(
                    "<!-- LESSON_LIST_INSERT -->",
                    new_p + "\n        <!-- LESSON_LIST_INSERT -->",
                    1,
                )
                added_bottom = True
            else:
                units_m = re.search(
                    r'(<section\b[^>]*id=["\']units["\'][^>]*>[\s\S]*?)(</section>)',
                    new_raw,
                    re.IGNORECASE,
                )
                if units_m and lesson_rel not in units_m.group(1):
                    new_raw = new_raw[: units_m.start(2)] + "        " + new_p + "\n      " + new_raw[units_m.start(2) :]
                    added_bottom = True

    if not added_terms and not added_nav and not added_bottom:
        return {"status": "already_up_to_date", "path": str(gloss_path), "added_terms": []}

    if not dry_run:
        gloss_path.write_text(new_raw, encoding="utf-8")

    return {
        "status": "would_update" if dry_run else "updated",
        "path": str(gloss_path),
        "added_terms": added_terms,
        "added_top_nav_link": added_nav,
        "added_bottom_unit_link": added_bottom,
    }


def check_unlisted_sources(course_dir: Path) -> list[str]:
    sources_dir = course_dir / ".sources"
    if not sources_dir.exists():
        return []
    readme = sources_dir / "README.md"
    readme_text = readme.read_text(encoding="utf-8", errors="replace") if readme.exists() else ""
    unlisted: list[str] = []
    for f in sorted(sources_dir.iterdir()):
        if f.is_file() and f.name.lower() != "readme.md":
            if f.name not in readme_text:
                unlisted.append(f.name)
    return unlisted


def check_syllabus_status(
    course_dir: Path, new_lesson_filename: str, chapter_anchor: str
) -> dict[str, object]:
    syl = find_syllabus(course_dir)
    if not syl or not syl.exists():
        return {"syllabus_file": None, "lesson_linked": False, "action_needed": "未找到课程大纲文件"}
    raw = syl.read_text(encoding="utf-8", errors="replace")
    linked = bool(new_lesson_filename and new_lesson_filename in raw)
    chap_status = ""
    if chapter_anchor:
        cm = re.search(
            rf"<(article|section)\b[^>]*\bid=[\"']{re.escape(chapter_anchor)}[\"'][^>]*>([\s\S]*?)</\1>",
            raw,
            re.IGNORECASE,
        )
        if cm:
            sm = re.search(r'class="[^"]*status-pill[^"]*"[^>]*>([\s\S]*?)<', cm.group(2)[:600], re.IGNORECASE)
            if sm:
                chap_status = strip_tags(sm.group(1))
    return {
        "syllabus_file": syl.name,
        "lesson_linked": linked,
        "chapter_anchor": chapter_anchor or None,
        "chapter_status_pill": chap_status or None,
        "action_needed": (
            None
            if linked
            else f"请人工在 `{syl.name}` 的 `#{chapter_anchor or 'chapter'}` 挂入 `lessons/{new_lesson_filename}` 并更新统计数字与章节状态"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage 3 ledger helper: extract sync checklist, audit Open Loops, and optionally apply idempotent ledger updates."
    )
    parser.add_argument("course", help="Course root directory (e.g. Raft, Redis)")
    parser.add_argument("--lesson", required=True, help="4-digit lesson number (e.g. 0024)")
    parser.add_argument("--apply-prev-nav", action="store_true", help="Update previous lesson HTML's 'next lesson' link")
    parser.add_argument("--apply-notes", action="store_true", help="Append summary & close confirmed Open Loops in NOTES.md")
    parser.add_argument("--apply-resources", action="store_true", help="Append deduped new primary sources to RESOURCES.md")
    parser.add_argument("--apply-glossary", action="store_true", help="Append deduped new terms & links to reference/*glossary*.html")
    parser.add_argument("--apply-all", action="store_true", help="Enable prev-nav + notes + resources + glossary updates")
    parser.add_argument("--close-ol", action="append", default=[], help="Explicitly close an Open Loop ID (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="Preview all `--apply-*` edits without modifying any files")
    args = parser.parse_args()

    do_prev = args.apply_prev_nav or args.apply_all
    do_notes = args.apply_notes or args.apply_all
    do_res = args.apply_resources or args.apply_all
    do_gloss = args.apply_glossary or args.apply_all

    course_dir = Path(args.course).resolve()
    handoff_dir = course_dir / ".handoff"
    draft_path = handoff_dir / f"{args.lesson}-draft.md"
    if not draft_path.exists():
        print(json.dumps({"status": "error", "message": f"Draft not found: {draft_path}"}, ensure_ascii=False))
        return 1

    draft_raw = draft_path.read_text(encoding="utf-8")
    meta, _ = parse_frontmatter(draft_raw)
    lesson_no = str(meta.get("lesson_number", args.lesson))
    slug = str(meta.get("slug", ""))
    title = clean_nav_title(str(meta.get("title", "")))
    prev_file = str(meta.get("prev_lesson_file", ""))
    new_lesson_filename = f"{lesson_no}-{slug}.html" if slug else ""
    sync_items = parse_sync_section(draft_raw)

    prev_nav_result: dict[str, object] = {"status": "not_requested"}
    if do_prev and prev_file and new_lesson_filename:
        prev_nav_result = update_prev_lesson_nav(
            course_dir / "lessons" / prev_file,
            new_lesson_filename,
            title,
            dry_run=args.dry_run,
        )

    notes_result: dict[str, object] = {"status": "not_requested"}
    if do_notes:
        notes_result = apply_notes_update(
            course_dir / "NOTES.md",
            lesson_no,
            sync_items.get("本课覆盖摘要", ""),
            sync_items.get("Open Loops 更新清单", ""),
            args.close_ol,
            dry_run=args.dry_run,
        )

    res_result: dict[str, object] = {"status": "not_requested"}
    if do_res:
        res_result = apply_resources_update(
            course_dir / "RESOURCES.md",
            sync_items.get("RESOURCES.md 增量建议", ""),
            dry_run=args.dry_run,
        )

    gloss_result: dict[str, object] = {"status": "not_requested"}
    if do_gloss:
        gloss_result = apply_glossary_update(
            course_dir,
            lesson_no,
            new_lesson_filename,
            title,
            sync_items.get("术语表增量建议", ""),
            dry_run=args.dry_run,
        )

    unlisted_sources = check_unlisted_sources(course_dir)
    syllabus_check = check_syllabus_status(course_dir, new_lesson_filename, str(meta.get("chapter_anchor", "")))
    index_stats = (
        export_index(course_dir, handoff_dir / "course-index.md")
        if not args.dry_run
        else {"skipped": "dry_run"}
    )

    notes_path = course_dir / "NOTES.md"
    ol_class = classify_open_loops(notes_path, lesson_no, chapter_anchor=str(meta.get("chapter_anchor", "")))
    all_open = [r for r in parse_all_open_loops(notes_path) if r["status"] == "[ ]"]

    out = {
        "status": "ok",
        "dry_run": args.dry_run,
        "lesson_file": new_lesson_filename,
        "lesson_title": title,
        "chapter_anchor": meta.get("chapter_anchor"),
        "chapter_progress_pct": meta.get("chapter_progress_pct"),
        "prev_nav_update": prev_nav_result,
        "notes_update": notes_result,
        "resources_update": res_result,
        "glossary_update": gloss_result,
        "syllabus_check": syllabus_check,
        "unlisted_cached_sources": unlisted_sources,
        "open_loops_audit": {
            "total_still_open": len(all_open),
            "overdue_still_open": ol_class["overdue"],
            "unscheduled_open": ol_class["unscheduled"],
        },
        "sync_suggestions": sync_items,
        "index_stats": index_stats,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
