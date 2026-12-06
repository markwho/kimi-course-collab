#!/usr/bin/env python3
"""
validate_draft.py — Fast, zero-dependency validator for Stage 1 lesson drafts
(`<course>/.handoff/<lesson>-draft.md`).

Used by BOTH Kimi (at end of Stage 1) and Antigravity (during Stage 2 QA).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from export_course_index import find_syllabus


REQUIRED_META = [
    "lesson_number",
    "slug",
    "title",
    "h1_line1",
    "h1_line2",
    "tile_text",
    "eyebrow",
    "chapter_ref",
    "chapter_anchor",
    "phase_name",
    "phase_anchor",
    "crumb_current",
    "description",
    "next_lesson_hint",
    "chapter_progress_pct",
]


def parse_lesson_sort_key(token: str) -> tuple[int, str] | None:
    """Parse lesson identifiers like `0001`, `0012a`, or `0012a-bonus.html` into `(12, 'a')`."""
    m = re.match(r"^0*(\d{1,4})([A-Za-z]?)(?:-|$)", token.strip())
    if not m:
        return None
    return int(m.group(1)), m.group(2).lower()


def _normalize_optional_scalar(val: object) -> str:
    s = str(val or "").strip()
    return "" if s.lower() in ("none", "null", "无", "-") else s

FORBIDDEN_HTML_RE = re.compile(
    r"<\s*/?\s*(?:div|section|article|table|thead|tbody|tr|th|td|style|script|svg|figure|figcaption|details|summary|nav|header|footer|main|h[1-6]|p|ul|ol|li|span|a)\b",
    re.IGNORECASE,
)


def parse_frontmatter(text: str) -> tuple[dict[str, object], str]:
    m = re.match(r"^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$", text)
    if not m:
        return {}, text
    raw_yaml, body = m.group(1), m.group(2)
    meta: dict[str, object] = {}
    current_list_key: str | None = None
    for raw_line in raw_yaml.splitlines():
        line = raw_line.rstrip()
        if not line.strip() or line.strip().startswith("#"):
            continue
        list_m = re.match(r"^\s*-\s+(.*)$", line)
        if list_m and current_list_key:
            val = strip_yaml_scalar(list_m.group(1))
            meta.setdefault(current_list_key, [])
            assert isinstance(meta[current_list_key], list)
            meta[current_list_key].append(val)
            continue
        kv_m = re.match(r"^([A-Za-z0-9_]+)\s*:\s*(.*)$", line)
        if kv_m:
            k, v = kv_m.group(1), kv_m.group(2).strip()
            if not v:
                meta[k] = []
                current_list_key = k
            else:
                meta[k] = strip_yaml_scalar(v)
                current_list_key = None
    return meta, body


def strip_yaml_scalar(v: str) -> str:
    v = v.strip()
    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
        return v[1:-1]
    # Remove trailing inline comment outside quotes
    v = re.sub(r"\s+#.*$", "", v).strip()
    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
        return v[1:-1]
    return v


def strip_code_regions(md: str) -> str:
    md = re.sub(r"```[\s\S]*?```", "", md)
    md = re.sub(r"`[^`\r\n]+`", "", md)
    return md


def split_h2_sections(body: str) -> list[tuple[str, str]]:
    matches = list(re.finditer(r"(?m)^##\s+(.+?)\s*$", body))
    sections: list[tuple[str, str]] = []
    for i, m in enumerate(matches):
        title = m.group(1).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        sections.append((title, body[start:end].strip()))
    return sections


def check_local_anchor(course_dir: Path, rel_url: str, base_subdir: str = "lessons") -> str | None:
    if rel_url.startswith(("http://", "https://", "#")):
        return None
    parts = rel_url.split("#", 1)
    file_part = parts[0]
    anchor = parts[1] if len(parts) > 1 else None
    target = (course_dir / base_subdir / file_part).resolve()
    if not target.exists():
        return f"Missing local target: {rel_url}"
    if anchor:
        content = target.read_text(encoding="utf-8", errors="replace")
        if f'id="{anchor}"' not in content and f"id='{anchor}'" not in content:
            return f"Missing anchor #{anchor} in {rel_url}"
    return None


def _parse_number_targets(target_text: str) -> tuple[set[int], set[int]]:
    """Extract (lesson_numbers, chapter_numbers) from a target cell, expanding ranges like 10-12."""
    lessons: set[int] = set()
    chapters: set[int] = set()

    # 1. Explicit chapter references: 第 12 章 / 第 10-12 章 / chapter-12
    for m in re.finditer(r"第\s*0*(\d+)\s*[–—\-~至到]\s*0*(\d+)\s*章", target_text):
        a, b = int(m.group(1)), int(m.group(2))
        if 0 <= b - a <= 30:
            chapters.update(range(a, b + 1))
    for m in re.finditer(r"(?:第\s*0*(\d+)\s*章|chapter-0*(\d+))", target_text, re.IGNORECASE):
        chapters.add(int(m.group(1) or m.group(2)))

    # Remove chapter fragments before parsing lesson numbers so "第 12 章" isn't confused with lesson 12
    no_chap = re.sub(r"第\s*0*\d+(?:\s*[–—\-~至到]\s*0*\d+)?\s*章|chapter-0*\d+", " ", target_text, flags=re.IGNORECASE)

    # 2. Lesson ranges: 第 10–12 课 / 20-21 / 23～24
    for m in re.finditer(r"(?:第\s*)?0*(\d+)\s*[–—\-~～至到]\s*0*(\d+)\s*课?", no_chap):
        a, b = int(m.group(1)), int(m.group(2))
        if 0 <= b - a <= 30:
            lessons.update(range(a, b + 1))

    # 3. Single/enumerated lesson numbers: 第 23、24 课 / 第 24 课 / bare 24
    for m in re.finditer(r"\b0*(\d{1,4})\b", no_chap):
        lessons.add(int(m.group(1)))

    return lessons, chapters


def parse_all_open_loops(notes_path: Path) -> list[dict[str, object]]:
    """Parse all Open Loop table rows (`[ ]` and `[x]`) from NOTES.md."""
    if not notes_path.exists():
        return []
    text = notes_path.read_text(encoding="utf-8", errors="replace")
    rows: list[dict[str, object]] = []
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5:
            continue
        ol_id = cells[0].strip("` ")
        status = cells[1].strip("` ")
        if status not in ("[ ]", "[x]", "[X]"):
            continue
        desc = cells[3]
        target = cells[4]
        t_lessons, t_chapters = _parse_number_targets(target)
        rows.append({
            "id": ol_id,
            "status": "[x]" if status.lower() == "[x]" else "[ ]",
            "source": cells[2],
            "desc": desc,
            "target": target,
            "target_lessons": sorted(t_lessons),
            "target_chapters": sorted(t_chapters),
        })
    return rows


def classify_open_loops(
    notes_path: Path, lesson_num: str, chapter_anchor: str = ""
) -> dict[str, list[dict[str, str]]]:
    """Classify all `[ ]` Open Loops into targeted / overdue / unscheduled for a given lesson."""
    lk = parse_lesson_sort_key(lesson_num or "")
    lesson_int = lk[0] if lk else None
    chap_m = re.search(r"(\d+)", chapter_anchor or "")
    chap_int = int(chap_m.group(1)) if chap_m else None

    targeted: list[dict[str, str]] = []
    overdue: list[dict[str, str]] = []
    unscheduled: list[dict[str, str]] = []

    for row in parse_all_open_loops(notes_path):
        if row["status"] != "[ ]":
            continue
        t_lessons = row["target_lessons"]
        t_chapters = row["target_chapters"]
        item = {"id": str(row["id"]), "target": str(row["target"]), "desc": str(row["desc"])}

        if not t_lessons and not t_chapters:
            unscheduled.append(item)
            continue

        is_targeted = False
        if lesson_int is not None and lesson_int in t_lessons:
            is_targeted = True
        elif not t_lessons and chap_int is not None and chap_int in t_chapters:
            is_targeted = True

        if is_targeted:
            targeted.append(item)

        if lesson_int is not None and t_lessons and max(t_lessons) <= lesson_int:
            overdue.append(item)

    return {"targeted": targeted, "overdue": overdue, "unscheduled": unscheduled}


def parse_open_loops(
    notes_path: Path, lesson_num: str, chapter_anchor: str = ""
) -> list[tuple[str, str]]:
    classified = classify_open_loops(notes_path, lesson_num, chapter_anchor)
    return [(item["id"], item["desc"]) for item in classified["targeted"]]


DEFERRED_PROMISE_RE = re.compile(
    r"(?:(?:留待|留给|留到|交由|交给|拆入|推迟到)(?:后续|下[一]?[课篇]|第\s*\d+\s*[课章])[^。；;，,\r\n]{0,28}"
    r"|(?:第\s*\d+\s*[课章]|下[一]?[课篇]|后续(?:专题|课程|章节))(?:再|将)(?:专门)?(?:展开|详解|解决|讨论|补完|闭合|回答)[^。；;，,\r\n]{0,24})"
)


def detect_untracked_deferrals(
    sections: list[tuple[str, str]], sync_content: str
) -> list[str]:
    """Return body deferral phrases if Open Loops sync list declares no new promise and cites no OL-ID."""
    scan_chunks: list[str] = []
    for stitle, scontent in sections:
        if re.search(r"间隔复习|一手资料|底部组件内容|同步建议", stitle):
            continue
        scan_chunks.append(scontent)
    scan_text = "\n".join(scan_chunks)
    hits = [m.group(0).strip() for m in DEFERRED_PROMISE_RE.finditer(scan_text)]
    if not hits:
        return []

    # Check if Open Loops section cites any existing OL-ID or declares a substantive new promise
    ol_sec_m = re.search(
        r"(?m)^-\s+\*\*Open Loops 更新清单\*\*[：:]([\s\S]*?)(?=\r?\n-\s+\*\*|\Z)",
        sync_content,
    )
    if not ol_sec_m:
        return hits[:3]

    ol_block = ol_sec_m.group(1)
    # If existing OL-IDs are explicitly referenced as covering the handoff, assume accounted for
    if re.search(r"\bOL-[A-Za-z0-9_-]+\b", ol_block):
        return []

    # Check the "新抛出的跨课承诺" line
    new_m = re.search(r"新抛出的跨课承诺[^：:]*[：:]\s*(.+)", ol_block)
    if new_m:
        val = new_m.group(1).strip()
        if not re.match(r"^(?:无|暂无|没有|none)[。.\s；;]*$", val, re.IGNORECASE):
            return []
    return hits[:3]


def validate(draft_path: Path, course_dir: Path, strict: bool = False) -> tuple[list[str], list[str], dict[str, object]]:
    errors: list[str] = []
    warnings: list[str] = []
    stats: dict[str, object] = {}

    if not draft_path.exists():
        return [f"Draft file does not exist: {draft_path}"], [], stats

    raw = draft_path.read_text(encoding="utf-8")
    stats["bytes"] = len(raw.encode("utf-8"))
    stats["chars"] = len(raw)
    stats["cn_chars"] = len(re.findall(r"[\u4e00-\u9fff]", raw))

    # 1. Frontmatter
    meta, body = parse_frontmatter(raw)
    if not meta:
        errors.append("Missing or malformed YAML frontmatter (`--- ... ---`).")
    for k in REQUIRED_META:
        val = meta.get(k)
        if val is None or val == "" or val == []:
            errors.append(f"Frontmatter missing required field: `{k}`")

    # Determine whether earlier published lessons exist (supports Lesson 01 cold start cleanly)
    cur_lesson_str = str(meta.get("lesson_number", "")).strip()
    cur_key = parse_lesson_sort_key(cur_lesson_str)
    lessons_dir = course_dir / "lessons"
    earlier_lessons: list[Path] = []
    if lessons_dir.exists():
        for lf in sorted(lessons_dir.glob("*.html")):
            fk = parse_lesson_sort_key(lf.name)
            if fk is None:
                continue
            if cur_key is None or fk < cur_key:
                earlier_lessons.append(lf)
    is_cold_start = (not earlier_lessons) or (cur_key is not None and cur_key == (1, ""))
    stats["is_cold_start"] = is_cold_start

    prev_file_norm = _normalize_optional_scalar(meta.get("prev_lesson_file"))
    prev_title_norm = _normalize_optional_scalar(meta.get("prev_lesson_title"))
    if prev_file_norm:
        if not prev_title_norm:
            errors.append("Frontmatter has `prev_lesson_file` but is missing `prev_lesson_title`.")
    elif not is_cold_start:
        errors.append(
            "Frontmatter missing required field: `prev_lesson_file` "
            "(earlier lesson(s) exist in `lessons/`; omit only for Lesson 01)."
        )

    # 2. Pure Markdown check (no HTML tags)
    clean_body = strip_code_regions(body)
    html_hits = FORBIDDEN_HTML_RE.findall(clean_body)
    if html_hits:
        errors.append(f"Found raw HTML tags in Markdown draft ({len(html_hits)} hits, e.g. `{html_hits[0]}`).")

    # 3. Sections
    sections = split_h2_sections(body)
    stats["h2_count"] = len(sections)
    if len(sections) < 5:
        errors.append(f"Too few `## ` sections ({len(sections)}); expected warmup, core, practice, review, sources, bottom, sync.")

    def find_section(pattern: str) -> tuple[str, str] | None:
        for t, c in sections:
            if re.search(pattern, t):
                return t, c
        return None

    # Warmup
    warmup = sections[0] if sections else None
    if warmup:
        _, wc = warmup
        if "导语（c-lead）" not in wc:
            errors.append("Section 1 missing `- **导语（c-lead）**：`")
        if "本课范围与目标（callout key）" not in wc:
            errors.append("Section 1 missing `- **本课范围与目标（callout key）**：`")
        recalls = re.findall(r"(?m)^\s*\d+\.\s+\*\*问题\*\*：", wc)
        stats["recall_count"] = len(recalls)
        if len(recalls) < 2:
            errors.append(f"Section 1 has only {len(recalls)} recall question(s); expected at least 2.")

    # Labs
    lab_metas = re.findall(r"`lab_name:\s*\"([^\"]+)\"`", body)
    stats["lab_count"] = len(lab_metas)
    step_headers = re.findall(r"(?m)^###\s+步骤\s*\d+[：:]", body)
    stats["total_lab_steps"] = len(step_headers)
    if lab_metas and len(step_headers) < len(lab_metas) * 2:
        errors.append(f"Declared {len(lab_metas)} lab(s) but found only {len(step_headers)} `### 步骤` blocks.")
    if step_headers:
        sim_keys = re.findall(r"核心结论（sim-key 粗体标题）", body)
        if len(sim_keys) < len(step_headers):
            errors.append(
                f"Found {len(step_headers)} lab steps but only {len(sim_keys)} `核心结论（sim-key 粗体标题）` entries."
            )
    # Warn if any non-step `###` block is sandwiched between timeline lab steps
    for stitle, scontent in sections:
        if re.search(r"`lab_name:\s*\"[^\"]+\"`", scontent):
            h3s = re.findall(r"(?m)^###\s+(.+?)\s*$", scontent)
            step_indices = [i for i, h in enumerate(h3s) if re.match(r"^步骤\s*\d+[：:]", h)]
            if step_indices:
                last_step_idx = step_indices[-1]
                for i, h in enumerate(h3s):
                    if i < last_step_idx and not re.match(r"^步骤\s*\d+[：:]", h):
                        warnings.append(
                            f"Lab section `{stitle}` has non-step heading `### {h}` placed between steps; "
                            "move it after the final step so Markdown order matches rendered HTML."
                        )

    # Figures
    figs = re.findall(r"(?m)^###\s+\[图示说明\]", body)
    stats["figure_count"] = len(figs)

    # Practice / Quiz
    practice = find_section(r"检索练习|自测")
    if not practice:
        errors.append("Missing `## N. 检索练习` section.")
    else:
        _, pc = practice
        q_blocks = re.split(r"(?m)^(?=\d+\.\s+\*\*题干\*\*：)", pc)
        q_blocks = [b for b in q_blocks if re.match(r"^\d+\.\s+\*\*题干\*\*：", b)]
        stats["quiz_count"] = len(q_blocks)
        if len(q_blocks) != 6:
            warnings.append(f"Expected 6 quiz questions, found {len(q_blocks)}.")
        answers: list[int] = []
        longest_is_correct = 0
        for idx, qb in enumerate(q_blocks, 1):
            opts = re.findall(r"(?m)^\s*-\s+[A-D]\.\s+(.+)$", qb)
            ans_m = re.search(r"\*\*答案索引\*\*：\s*([0-3])", qb)
            why_m = re.search(r"\*\*解析\*\*：\s*(.+)", qb)
            if len(opts) != 4:
                errors.append(f"Quiz Q{idx}: expected 4 options (A-D), found {len(opts)}.")
                continue
            if not ans_m:
                errors.append(f"Quiz Q{idx}: missing `**答案索引**：0..3`.")
                continue
            if not why_m:
                errors.append(f"Quiz Q{idx}: missing `**解析**：`.")
            ans = int(ans_m.group(1))
            answers.append(ans)
            plain_opts = [o.replace("`", "").strip() for o in opts]
            lens = [len(o) for o in plain_opts]
            spread = max(lens) - min(lens)
            if spread > 12:
                errors.append(f"Quiz Q{idx}: option length spread too large ({lens}, diff={spread}).")
            elif spread > 7:
                warnings.append(f"Quiz Q{idx}: option lengths slightly uneven ({lens}, diff={spread}).")
            if lens[ans] == max(lens) and lens.count(max(lens)) == 1:
                longest_is_correct += 1
        stats["quiz_answers"] = answers
        if len(answers) >= 4:
            distinct = len(set(answers))
            if distinct < 3:
                errors.append(f"Quiz answers not rotated evenly: {answers} (only {distinct} distinct indices).")
            if any(answers.count(a) > 3 for a in set(answers)):
                errors.append(f"Quiz answer index repeated >3 times: {answers}.")
            if longest_is_correct >= 4:
                warnings.append(f"Longest option is correct in {longest_is_correct}/{len(answers)} questions.")

        cp_part_m = re.search(r"(?m)^###\s+迁移推演[\s\S]*$", pc)
        if not cp_part_m:
            errors.append("Missing `### 迁移推演` subsection.")
        else:
            cps = re.findall(r"(?m)^\s*\d+\.\s+\*\*问题\*\*：", cp_part_m.group(0))
            stats["checkpoint_count"] = len(cps)
            if len(cps) < 3:
                warnings.append(f"Found only {len(cps)} checkpoint question(s); recommended 3-4.")

    # Review
    review = find_section(r"间隔复习")
    if not review:
        errors.append("Missing `## N+1. 间隔复习` section.")
    else:
        _, rc = review
        for marker in ["24 小时后", "3 天后", "一周后", "进度卡标题", "进度卡说明"]:
            if marker not in rc:
                errors.append(f"Spaced review section missing `{marker}`.")

    # Sources & Cross-links
    sources = find_section(r"一手资料")
    if not sources:
        errors.append("Missing `## N+2. 本课一手资料与延伸阅读` section.")
    else:
        _, sc = sources
        if "首选一手阅读" not in sc:
            errors.append("Sources section missing `首选一手阅读`.")
        if "课程互链" not in sc and not is_cold_start:
            errors.append("Sources section missing `课程互链`.")
        # Check cross-link files & anchors (supports both `file.html#id` and [label](file.html#id))
        cross_links = re.findall(r"(?m)^\s*-\s+`([^`]+\.html(?:#[^`]+)?)`", sc)
        cross_links += re.findall(r"(?m)^\s*-\s+\[[^\]]+\]\(([^)\s]+\.html(?:#[^)\s]+)?)\)", sc)
        stats["cross_link_count"] = len(cross_links)
        for cl in cross_links:
            err = check_local_anchor(course_dir, cl)
            if err:
                errors.append(f"Cross-link error: {err}")

    # Bottom components
    bottom = find_section(r"底部组件内容")
    if not bottom:
        errors.append("Missing `## 底部组件内容` section.")
    else:
        _, bc = bottom
        for marker in ["了解更多芯片", "结尾理解自检提问", "页脚依据"]:
            if marker not in bc:
                errors.append(f"Bottom section missing `{marker}`.")
        chip_links = re.findall(r"->\s*([^\s`]+)`", bc)
        stats["chip_count"] = len(chip_links)
        if len(chip_links) < 2:
            warnings.append(f"Found only {len(chip_links)} c-chip(s); recommended 2-4 primary source chips (standard nav chips are auto-appended by renderer).")
        for link in chip_links:
            err = check_local_anchor(course_dir, link)
            if err:
                errors.append(f"Chip link error: {err}")

    # Sync advice
    sync = find_section(r"同步建议")
    sync_text = ""
    if not sync:
        errors.append("Missing `## 同步建议` section.")
    else:
        _, syc = sync
        sync_text = syc
        for marker in ["本课覆盖摘要", "本课一手来源核对说明", "大纲更新要点"]:
            if marker not in syc:
                errors.append(f"Sync advice missing `{marker}`.")
        for rec_marker in ["Open Loops 更新清单", "RESOURCES.md", "术语表增量建议"]:
            if rec_marker not in syc:
                warnings.append(f"Sync advice missing recommended MyTeach field `{rec_marker}`.")
        untracked = detect_untracked_deferrals(sections, syc)
        if untracked:
            warnings.append(
                f"Body defers topic(s) to a future lesson ({untracked[:2]}), but `Open Loops 更新清单` "
                "records no new promise and cites no existing `OL-XX` ID; add a new Open Loop or cite the existing ID."
            )

    # Check prev_lesson_file, optional next_lesson_file & chapter/phase anchors in syllabus
    if prev_file_norm:
        err = check_local_anchor(course_dir, prev_file_norm)
        if err:
            errors.append(f"Frontmatter prev_lesson_file error: {err}")
    next_file = _normalize_optional_scalar(meta.get("next_lesson_file"))
    if next_file:
        err = check_local_anchor(course_dir, next_file)
        if err:
            errors.append(f"Frontmatter next_lesson_file error: {err}")
    syllabus = find_syllabus(course_dir)
    if syllabus and syllabus.exists():
        syl_text = syllabus.read_text(encoding="utf-8", errors="replace")
        for key in ("chapter_anchor", "phase_anchor"):
            anc = str(meta.get(key, ""))
            if anc and f'id="{anc}"' not in syl_text:
                errors.append(f"Frontmatter {key}=`{anc}` not found in {syllabus.name}.")

    # Open Loops coverage check (supports ranges like 10-12 & chapter targets)
    lesson_num = str(meta.get("lesson_number", ""))
    chap_anc = str(meta.get("chapter_anchor", ""))
    if lesson_num:
        targeted_ols = parse_open_loops(course_dir / "NOTES.md", lesson_num, chapter_anchor=chap_anc)
        stats["targeted_open_loops"] = [ol[0] for ol in targeted_ols]
        for ol_id, ol_desc in targeted_ols:
            if ol_id not in raw:
                warnings.append(
                    f"Targeted Open Loop `{ol_id}` ({ol_desc[:40]}...) not explicitly referenced by ID in draft; "
                    "ensure it is addressed in body and listed in `Open Loops 更新清单`."
                )

    if strict and warnings:
        errors.extend([f"[strict] {w}" for w in warnings])
        warnings = []

    return errors, warnings, stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate a Kimi Stage 1 Markdown lesson draft.")
    parser.add_argument("draft", help="Path to `<course>/.handoff/<lesson>-draft.md`")
    parser.add_argument("--course", default=None, help="Course root directory (auto-inferred if omitted)")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as errors")
    args = parser.parse_args()

    draft_path = Path(args.draft).resolve()
    if args.course:
        course_dir = Path(args.course).resolve()
    else:
        course_dir = draft_path.parent.parent if draft_path.parent.name == ".handoff" else draft_path.parent

    errors, warnings, stats = validate(draft_path, course_dir, strict=args.strict)

    print(f"Draft: {draft_path}")
    print(f"Stats: {stats}")
    cn_chars = stats.get("cn_chars", 0)
    chars = stats.get("chars", 0)
    if isinstance(cn_chars, int) and cn_chars > 9500:
        print(
            f"INFO : Draft has {cn_chars} Chinese chars ({chars} total chars; "
            "recommended concise sweet spot: 5000-8500 Chinese chars, up to ~9500 for integrated review lessons — avoid repeating identical conclusions or cramming >7 new concepts into one lesson)."
        )
    for w in warnings:
        print(f"WARN : {w}")
    for e in errors:
        print(f"ERROR: {e}")
    if errors:
        print(f"FAIL : {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1
    print(f"PASS : 0 errors, {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
