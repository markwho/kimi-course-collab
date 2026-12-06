#!/usr/bin/env python3
"""
prepare_lesson.py — Stage 0 all-in-one context packer for `kimi-course-collab` v3.0.

In <0.1s, this script:
1. Refreshes `<course>/.handoff/course-index.md` via `export_course_index.py`.
2. In `--remake` mode, archives any existing `<lesson>-draft.md` to `<lesson>-draft.prev.md`
   (eliminating Kimi's `Write`-before-`Read` conflict) and rotates stale `kimi.log`.
3. Builds a single high-density, zero-duplication `<course>/.handoff/<lesson>-context.md`
   containing: MISSION, target syllabus chapter text, NOTES Open Loops + recent 5 bullets,
   previous lesson handoff snippet, ZPD learning records, RESOURCES, smart-thresholded
   lesson anchors & canonical glossary terms, and local `.sources/` cache inventory.
4. Prints a compact JSON metadata summary for Antigravity to write a ~20-line pure-scope
   `<lesson>-brief.md` without opening 6 separate files.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sys
from pathlib import Path

from export_course_index import (
    export_index,
    extract_anchor_summaries,
    extract_glossary_terms,
    extract_learning_records,
    extract_primary_anchors,
    extract_title,
    find_syllabus,
    load_course_config,
    parse_syllabus_structure,
    strip_tags,
)
from validate_draft import classify_open_loops, parse_all_open_loops, parse_lesson_sort_key


def lesson_sort_key(token: str) -> tuple[int, str] | None:
    return parse_lesson_sort_key(token)


def lesson_num_int(filename: str) -> int | None:
    k = parse_lesson_sort_key(filename)
    return k[0] if k else None


def clean_lesson_title(raw_title: str) -> str:
    """Normalize `<title>` into a clean Chinese nav title (e.g. replace ` · ` with `：`)."""
    t = raw_title.strip()
    t = re.sub(r"\s*·\s*", "：", t, count=1)
    return t


def extract_syllabus_overview(syl_raw: str) -> str:
    """Build a compact ~1 KB Phase -> Chapter -> Lesson-range overview table from the syllabus HTML."""
    phase_matches = list(
        re.finditer(
            r"<section\b[^>]*\bid=[\"']((?:phase|stage|part)-[^\"']+)[\"'][^>]*>",
            syl_raw,
            re.IGNORECASE,
        )
    )
    rows: list[str] = [
        "| 所属阶段 | 章节锚点 | 章节标题 | 已发布单元 | 当前状态 |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    found = 0
    if phase_matches:
        for i, pm in enumerate(phase_matches):
            pid = pm.group(1).strip()
            p_start = pm.end()
            p_end = phase_matches[i + 1].start() if i + 1 < len(phase_matches) else len(syl_raw)
            p_chunk = syl_raw[p_start:p_end]
            ph_m = re.search(r"<h[23][^>]*>([\s\S]*?)</h[23]>", p_chunk[:400], re.IGNORECASE)
            p_label = f"`#{pid}` " + (strip_tags(ph_m.group(1)) if ph_m else "")

            for cm in re.finditer(
                r"<(article|section)\b[^>]*\bid=[\"'](chapter-[^\"']+|unit-[^\"']+|module-[^\"']+)[\"'][^>]*>([\s\S]*?)</\1>",
                p_chunk,
                re.IGNORECASE,
            ):
                cid = cm.group(2).strip()
                c_html = cm.group(3)
                ch_m = re.search(r"<h[23][^>]*>([\s\S]*?)</h[23]>", c_html[:500], re.IGNORECASE)
                ctitle = strip_tags(ch_m.group(1)) if ch_m else cid
                sm = re.search(r'class="[^"]*status-pill[^"]*"[^>]*>([\s\S]*?)<', c_html[:500], re.IGNORECASE)
                cstatus = strip_tags(sm.group(1)) if sm else "—"
                lnums = sorted({
                    int(m.group(1))
                    for m in re.finditer(r'href="lessons/0*(\d+)-[^"#]+\.html"', c_html)
                })
                if not lnums:
                    unit_str = "待制作"
                elif len(lnums) == 1:
                    unit_str = f"第 {lnums[0]:02d} 课"
                elif lnums == list(range(lnums[0], lnums[-1] + 1)):
                    unit_str = f"第 {lnums[0]:02d}–{lnums[-1]:02d} 课"
                else:
                    unit_str = "、".join(f"第 {n:02d} 课" for n in lnums)
                rows.append(
                    f"| {p_label.replace('|', '\\|')} | `#{cid}` | {ctitle.replace('|', '\\|')} | {unit_str} | {cstatus.replace('|', '\\|')} |"
                )
                found += 1

    if found == 0:
        phases, chapters = parse_syllabus_structure(syl_raw)
        if not chapters:
            return ""
        for cid, ctitle, cstatus in chapters:
            rows.append(f"| — | `#{cid}` | {ctitle.replace('|', '\\|')} | — | {cstatus or '—'} |")
    return "\n".join(rows)


def extract_agents_stage1_rules(course_dir: Path) -> str:
    """Extract course-specific Stage 1 rules from AGENTS.md (excluding Stage 3 visual/CSS sections)."""
    agents_path = course_dir / "AGENTS.md"
    if not agents_path.exists():
        return ""
    raw = agents_path.read_text(encoding="utf-8", errors="replace")
    parts = re.split(r"(?m)(?=^##\s+)", raw)
    kept: list[str] = []
    for p in parts:
        hdr = p.splitlines()[0] if p.splitlines() else ""
        if re.search(r"阶段\s*3|视觉与工程|MyStyle|命名与导航", hdr):
            continue
        if hdr.startswith("# "):
            continue
        cleaned = p.strip()
        if cleaned:
            kept.append(cleaned)
    return "\n\n".join(kept)


def extract_syllabus_chapter_and_phase(
    syl_raw: str, chapter_anchor: str
) -> tuple[str, str, str, list[str]]:
    """Return (phase_anchor, phase_name, chapter_markdown, prereq_chapter_ids)."""
    phases, _ = parse_syllabus_structure(syl_raw)

    # Locate target chapter block
    chap_pat = re.compile(
        rf"<(article|section)\b[^>]*\bid=[\"']{re.escape(chapter_anchor)}[\"'][^>]*>([\s\S]*?)</\1>",
        re.IGNORECASE,
    )
    cm = chap_pat.search(syl_raw)
    if not cm:
        return "", "", f"*(未在大纲中找到 `#{chapter_anchor}` 区块)*", []

    chap_start = cm.start()
    chap_html = cm.group(2)

    # Determine enclosing phase by finding the last <section id="phase-*"> before chap_start
    phase_anchor, phase_name = "", ""
    for pm in re.finditer(
        r"<section\b[^>]*\bid=[\"']((?:phase|stage|part)-[^\"']+)[\"'][^>]*>",
        syl_raw[:chap_start],
        re.IGNORECASE,
    ):
        phase_anchor = pm.group(1).strip()
    if phase_anchor:
        for pid, ptitle in phases:
            if pid == phase_anchor:
                # Strip prefix like "阶段 4 · " if present for cleaner breadcrumb phase_name
                phase_name = re.sub(r"^阶段\s*\d+\s*[·：:]\s*", "", ptitle).strip() or ptitle
                break

    # Extract readable fields from chapter HTML
    md_lines: list[str] = []
    hm = re.search(r"<h[23][^>]*>([\s\S]*?)</h[23]>", chap_html, re.IGNORECASE)
    if hm:
        md_lines.append(f"### {strip_tags(hm.group(1))}")
    sm = re.search(r'class="[^"]*status-pill[^"]*"[^>]*>([\s\S]*?)<', chap_html, re.IGNORECASE)
    if sm:
        md_lines.append(f"- **当前大纲状态**：{strip_tags(sm.group(1))}")

    prereq_ids: list[str] = []
    for fm in re.finditer(
        r"<dt[^>]*>([\s\S]*?)</dt>\s*<dd[^>]*>([\s\S]*?)</dd>", chap_html, re.IGNORECASE
    ):
        k = strip_tags(fm.group(1))
        v_raw = fm.group(2)
        v = strip_tags(v_raw)
        md_lines.append(f"- **{k}**：{v}")
        if "先修" in k or "prereq" in k.lower():
            prereq_ids.extend(re.findall(r'href="#(chapter-\d+)"', v_raw))

    # Existing chapter units (if any)
    units = re.findall(r'<a[^>]*class="lesson-link"[^>]*>([\s\S]*?)</a>', chap_html, re.IGNORECASE)
    if units:
        md_lines.append("- **本章已有单元**：" + "；".join(strip_tags(u).rstrip("→ ") for u in units))

    return phase_anchor, phase_name, "\n".join(md_lines), prereq_ids


def extract_notes_slice(
    notes_path: Path, lesson_token: str, tail_count: int = 5, remake: bool = False
) -> str:
    if not notes_path.exists():
        return "*(未找到 NOTES.md)*"
    raw = notes_path.read_text(encoding="utf-8", errors="replace")

    parts: list[str] = []
    # 1. Open Loops section: keep all `[ ]` rows verbatim, fold `[x]` closed rows into a 1-line ID summary
    all_ols = parse_all_open_loops(notes_path)
    if all_ols:
        open_ols = [r for r in all_ols if r["status"] == "[ ]"]
        closed_ols = [r for r in all_ols if r["status"] == "[x]"]
        ol_lines: list[str] = ["### 跨课遗留与承诺清单（Open Loops）"]
        if open_ols:
            ol_lines.extend([
                "| ID | 状态 | 来源 | 遗留问题 / 跨课承诺 | 计划解决课 |",
                "| :--- | :---: | :--- | :--- | :--- |",
            ])
            for r in open_ols:
                ol_lines.append(
                    f"| `{r['id']}` | `[ ]` | {str(r['source']).replace('|', '\\|')} | "
                    f"{str(r['desc']).replace('|', '\\|')} | {str(r['target']).replace('|', '\\|')} |"
                )
        else:
            ol_lines.append("*(当前无未关闭 `[ ]` Open Loops)*")
        if closed_ols:
            closed_summary = "、".join(f"`{r['id']}`（{r['target']}）" for r in closed_ols)
            ol_lines.append(f"> 已关闭历史 Open Loops（勿重复编号）：{closed_summary}")
        parts.append("\n".join(ol_lines))
    else:
        ol_m = re.search(
            r"(?m)^(##\s+跨课遗留与承诺清单[\s\S]*?)(?=\r?\n---\r?\n|\r?\n##\s+|\Z)", raw
        )
        if ol_m:
            parts.append(ol_m.group(1).strip())

    # 2. Recent history bullets (kept complete, never truncated)
    hist_m = re.search(r"(?m)^##\s+历史教学记录\s*\r?\n([\s\S]*)$", raw)
    if hist_m:
        bullets = [
            ln.strip()
            for ln in hist_m.group(1).splitlines()
            if ln.strip().startswith("- ")
        ]
        if remake:
            lk = lesson_sort_key(lesson_token)
            if lk:
                same_pat = re.compile(rf"第\s*0*{lk[0]}{re.escape(lk[1])}\s*课", re.IGNORECASE)
                filtered = [b for b in bullets if not same_pat.search(b)]
                if len(filtered) < len(bullets):
                    bullets = filtered
        recent = bullets[-tail_count:] if tail_count > 0 else bullets
        parts.append(f"### 最近 {len(recent)} 条历史教学记录" + ("（重制模式已自动屏蔽本课旧版摘要）" if remake else ""))
        parts.extend(recent)

    return "\n\n".join(parts) if parts else raw[:2000]


def extract_prev_handoff(course_dir: Path, prev_file: str) -> str:
    """Extract a compact ~500-char handoff summary from the previous lesson."""
    if not prev_file:
        return "*(无前序课程，本课为第 1 课)*"
    m = re.match(r"^(\d{3,4}[A-Za-z]?)-", prev_file)
    prev_num = m.group(1) if m else ""
    prev_draft = course_dir / ".handoff" / f"{prev_num}-draft.md" if prev_num else None

    if prev_draft and prev_draft.exists():
        raw = prev_draft.read_text(encoding="utf-8", errors="replace")
        snippets: list[str] = []
        for pat in (
            r"(?m)^-\s+\*\*后续预告\*\*：(.+)$",
            r"(?m)^-\s+\*\*进度卡说明\*\*：(.+)$",
            r"(?m)^-\s+\*\*本课覆盖摘要\*\*：(.+)$",
        ):
            mm = re.search(pat, raw)
            if mm:
                snippets.append(f"- {mm.group(0).lstrip('- ')}")
        if snippets:
            return f"前序课件：`{prev_file}`\n" + "\n".join(snippets)

    prev_html = course_dir / "lessons" / prev_file
    if prev_html.exists():
        raw = prev_html.read_text(encoding="utf-8", errors="replace")
        snippets = []
        for cls in ("c-unlock", "ask"):
            mm = re.search(
                rf'<div\s+class="{cls}"[^>]*>([\s\S]*?)</div>', raw, re.IGNORECASE
            )
            if mm:
                snippets.append(f"- {strip_tags(mm.group(1))}")
        if snippets:
            return f"前序课件：`{prev_file}`\n" + "\n".join(snippets)

    return f"前序课件：`{prev_file}`"


def read_sources_notes(course_dir: Path) -> str:
    sources_dir = course_dir / ".sources"
    if not sources_dir.exists():
        return "*(暂无本地一手缓存)*"
    cached = sorted(
        p for p in sources_dir.iterdir() if p.is_file() and p.name.lower() != "readme.md"
    )
    if not cached:
        return "*(当前暂无本地缓存；若在线查证可复用的权威长原文，鼓励直接新建归档至此目录)*"
    lines = []
    for cf in cached:
        kb = round(cf.stat().st_size / 1024, 1)
        lines.append(f"- `{course_dir.name}/.sources/{cf.name}`（{kb} KB，优先本地切片检索，勿重复下载或覆盖）")
    readme = sources_dir / "README.md"
    if readme.exists():
        lines.append(f"- 索引说明见 `{course_dir.name}/.sources/README.md`")
    return "\n".join(lines)


def prepare_lesson(
    course_dir: Path,
    lesson: str,
    chapter_anchor: str,
    progress_pct: int = 100,
    prev_override: str | None = None,
    next_override: str | None = None,
    remake: bool = False,
    notes_tail: int = 5,
    lesson_threshold: int = 30,
    term_threshold: int = 150,
    recent_lessons: int = 8,
    extra_slice: str | None = None,
) -> dict[str, object]:
    handoff_dir = course_dir / ".handoff"
    handoff_dir.mkdir(parents=True, exist_ok=True)
    (course_dir / ".sources").mkdir(parents=True, exist_ok=True)

    lesson_key = lesson_sort_key(lesson)

    # 1. Refresh full course index
    index_stats = export_index(course_dir, handoff_dir / "course-index.md")

    # 2. Remake archival & stale log rotation
    archived_prev_draft: str | None = None
    draft_path = handoff_dir / f"{lesson}-draft.md"
    log_path = handoff_dir / f"{lesson}-kimi.log"
    if remake:
        if draft_path.exists():
            backup_path = handoff_dir / f"{lesson}-draft.prev.md"
            shutil.move(str(draft_path), str(backup_path))
            archived_prev_draft = str(backup_path)
        if log_path.exists():
            log_path.write_text("", encoding="utf-8")

    # 3. Discover prev / current / next published lessons (supports numeric & suffix IDs like `0012a`)
    lessons_dir = course_dir / "lessons"
    lesson_files = sorted(lessons_dir.glob("*.html")) if lessons_dir.exists() else []

    existing_slug = ""
    prev_file = prev_override or ""
    next_file = next_override or ""
    prev_title = ""
    next_title = ""

    by_key: list[tuple[tuple[int, str], Path]] = []
    for lf in lesson_files:
        k = lesson_sort_key(lf.name)
        if k is not None:
            by_key.append((k, lf))
            if lesson_key is not None and k == lesson_key:
                existing_slug = lf.stem.split("-", 1)[1] if "-" in lf.stem else ""
    by_key.sort(key=lambda pair: pair[0])

    if not prev_file and lesson_key is not None:
        earlier = [lf for k, lf in by_key if k < lesson_key]
        if earlier:
            prev_file = earlier[-1].name
    if prev_file and (lessons_dir / prev_file).exists():
        raw_t = extract_title((lessons_dir / prev_file).read_text(encoding="utf-8", errors="replace"), prev_file)
        prev_title = clean_lesson_title(raw_t)

    if not next_file and lesson_key is not None:
        later = [lf for k, lf in by_key if k > lesson_key]
        if later:
            next_file = later[0].name
    if next_file and (lessons_dir / next_file).exists():
        raw_t = extract_title((lessons_dir / next_file).read_text(encoding="utf-8", errors="replace"), next_file)
        next_title = clean_lesson_title(raw_t)

    # 4. Syllabus overview + target chapter + enclosing phase
    syllabus = find_syllabus(course_dir)
    phase_anchor, phase_name, chap_md, prereq_ids, syl_overview = "", "", "*(未找到大纲文件)*", [], ""
    if syllabus:
        syl_raw = syllabus.read_text(encoding="utf-8", errors="replace")
        syl_overview = extract_syllabus_overview(syl_raw)
        phase_anchor, phase_name, chap_md, prereq_ids = extract_syllabus_chapter_and_phase(
            syl_raw, chapter_anchor
        )

    # 5. Open Loops targeted / overdue / unscheduled (range & chapter aware)
    ol_info = classify_open_loops(course_dir / "NOTES.md", lesson, chapter_anchor=chapter_anchor)
    targeted_ols = ol_info["targeted"]
    overdue_ols = ol_info["overdue"]
    unscheduled_ols = ol_info["unscheduled"]

    # 6. Build smart-thresholded lesson anchor table
    eligible_lessons = [
        lf for lf in lesson_files if not (remake and lesson_key is not None and lesson_sort_key(lf.name) == lesson_key)
    ]
    lessons_trimmed = False
    if len(eligible_lessons) > lesson_threshold:
        lessons_trimmed = True
        # Keep lessons mentioned in prerequisite chapters + recent N lessons
        keep_names: set[str] = {lf.name for lf in eligible_lessons[-recent_lessons:]}
        if syllabus and prereq_ids:
            syl_raw = syllabus.read_text(encoding="utf-8", errors="replace")
            for pid in prereq_ids:
                pm = re.search(
                    rf"<(article|section)\b[^>]*\bid=[\"']{re.escape(pid)}[\"'][^>]*>([\s\S]*?)</\1>",
                    syl_raw,
                    re.IGNORECASE,
                )
                if pm:
                    for href in re.findall(r'href="lessons/([^"#]+\.html)"', pm.group(2)):
                        keep_names.add(href)
        shown_lessons = [lf for lf in eligible_lessons if lf.name in keep_names]
    else:
        shown_lessons = eligible_lessons

    lesson_meta: list[tuple[str, str, list[tuple[str, str]]]] = []
    for lf in shown_lessons:
        raw = lf.read_text(encoding="utf-8", errors="replace")
        title = extract_title(raw, lf.stem).replace("|", "\\|")
        anc_pairs = extract_anchor_summaries(raw)
        lesson_meta.append((lf.name, title, anc_pairs))

    # Losslessly factor out universal tail anchors present in >=85% of lessons (listing exact exceptions)
    factored_anchors: set[str] = set()
    factored_notes: list[str] = []
    if len(lesson_meta) >= 4:
        for cand in ("practice", "review", "sources"):
            present_cnt = sum(1 for _, _, pairs in lesson_meta if any(a == cand for a, _ in pairs))
            if present_cnt / len(lesson_meta) >= 0.85:
                factored_anchors.add(cand)
                missing = [name[:4] for name, _, pairs in lesson_meta if not any(a == cand for a, _ in pairs)]
                if missing:
                    factored_notes.append(f"`#{cand}`（除 `{','.join(missing)}` 外均有）")
                else:
                    factored_notes.append(f"`#{cand}`（全部课件均有）")

    anchor_rows: list[str] = []
    if not lesson_meta:
        anchor_rows.append("*(当前尚未发布前序课件，本课为开篇第 1 课；`prev_lesson_file` 留空即可，无需硬凑旧课互链。)*")
    else:
        if factored_notes:
            anchor_rows.append("> 通用尾锚点（已提取公因式，下表仅列各课独有内容锚点）：" + "、".join(factored_notes))
            anchor_rows.append(
                "> 细小知识点查重：仅当疑似与早期旧课存在细节点重叠时，严禁整篇 Read，可与查源同轮合并 `Grep` 1 次 `.handoff/course-index.md` 的「细粒度知识点速查库」。"
            )
            anchor_rows.append("")
        anchor_rows.extend([
            "| 文件名 | 标题 | 核心内容锚点（含中文短标题） |",
            "| :--- | :--- | :--- |",
        ])
        for fname, title, anc_pairs in lesson_meta:
            core_pairs = [(a, lbl) for a, lbl in anc_pairs if a not in factored_anchors]
            anc_str = (
                ", ".join(f"`#{a}`({lbl.replace('|', '/')})" if lbl else f"`#{a}`" for a, lbl in core_pairs)
                if core_pairs
                else "*(仅通用锚点)*"
            )
            anchor_rows.append(f"| `{fname}` | {title} | {anc_str} |")

    # Reference pages
    ref_dir = course_dir / "reference"
    ref_lines: list[str] = []
    if ref_dir.exists():
        for rf in sorted(ref_dir.glob("*.html")):
            raw = rf.read_text(encoding="utf-8", errors="replace")
            title = extract_title(raw, rf.stem)
            anchors = extract_primary_anchors(raw)
            anc_str = "、".join(f"`#{a}`" for a in anchors) if anchors else "无特定锚点"
            ref_lines.append(f"- `../reference/{rf.name}`（{title}）：{anc_str}")

    # 7. Smart-thresholded glossary terms
    gloss_file, gloss_terms = extract_glossary_terms(course_dir)
    terms_trimmed = False
    if len(gloss_terms) > term_threshold:
        terms_trimmed = True
        shown_terms = gloss_terms[-term_threshold:]
    else:
        shown_terms = gloss_terms

    # 8. Learning records ZPD
    lrs = extract_learning_records(course_dir)

    # 9. MISSION & RESOURCES
    mission_path = course_dir / "MISSION.md"
    mission_text = (
        mission_path.read_text(encoding="utf-8", errors="replace").strip()
        if mission_path.exists()
        else "*(未找到 MISSION.md)*"
    )
    resources_path = course_dir / "RESOURCES.md"
    resources_text = (
        resources_path.read_text(encoding="utf-8", errors="replace").strip()
        if resources_path.exists()
        else "*(未找到 RESOURCES.md)*"
    )

    # 10. Optional external problem slice (e.g. `../问题.txt:121-160`)
    extra_block = ""
    if extra_slice:
        em = re.match(r"^(.+?):(\d+)-(\d+)$", extra_slice.strip())
        if em:
            epath = (course_dir / em.group(1)).resolve()
            s_ln, e_ln = int(em.group(2)), int(em.group(3))
            if epath.exists():
                elns = epath.read_text(encoding="utf-8", errors="replace").splitlines()
                sliced = "\n".join(elns[max(0, s_ln - 1) : e_ln])
                extra_block = f"## 外部问题切片（`{em.group(1)}#L{s_ln}-L{e_ln}`）\n\n{sliced}\n"

    # Assemble `<lesson>-context.md`
    agents_rules = extract_agents_stage1_rules(course_dir)
    ctx_sections: list[str] = [
        f"# {course_dir.name} Lesson {lesson} 精准上下文包（自动切片生成）",
        "",
        "> 本文件由 `prepare_lesson.py` 自动打包，已包含全课阶段与章节总览、目标章大纲、AGENTS 专属红线、Open Loops 与近期笔记、上一课衔接、ZPD 学习记录、一手资料索引、合法锚点与既有术语；**无需再去散读 AGENTS/大纲/NOTES/MISSION/RESOURCES/历史 HTML**。",
        "",
        "## 1. 全课阶段与章节总览 + 目标章切片（`#" + chapter_anchor + "`）",
    ]
    if syl_overview:
        ctx_sections.append("### 全课阶段与章节总览")
        ctx_sections.append(syl_overview)
        ctx_sections.append("")
    ctx_sections.extend([
        "### 本课目标章节详情",
        chap_md,
        "",
        "## 2. Open Loops 与近期教学笔记",
        extract_notes_slice(course_dir / "NOTES.md", lesson, tail_count=notes_tail, remake=remake),
        "",
        "## 3. 上一课衔接",
        extract_prev_handoff(course_dir, prev_file),
        "",
        "## 4. 学习记录与最近发展区（ZPD）",
    ])
    if lrs:
        ctx_sections.append("| 记录文件 | 标题 | 教学启示（Implications） |")
        ctx_sections.append("| :--- | :--- | :--- |")
        for fname, ltitle, lsum in lrs:
            ctx_sections.append(f"| `{fname}` | {ltitle.replace('|', '\\|')} | {lsum.replace('|', '\\|')} |")
    else:
        ctx_sections.append("*(暂无 learning-records 记录)*")

    ctx_sections.extend([
        "",
        "## 5. 课程使命与专属红线（MISSION + AGENTS）",
        mission_text,
    ])
    if agents_rules:
        ctx_sections.extend(["", agents_rules])
    ctx_sections.extend([
        "",
        "## 6. 权威一手资料索引（RESOURCES）与本地缓存（.sources/）",
        "### 本地已缓存一手原文",
        read_sources_notes(course_dir),
        "",
        "### 权威资料清单",
        resources_text,
        "",
        "## 7. 已发布课件合法锚点与参考页",
    ])
    if lessons_trimmed:
        ctx_sections.append(
            f"> 全课共 {len(eligible_lessons)} 课（超过阈值 {lesson_threshold}），此处仅列出先修章与最近 {recent_lessons} 课；如需互链更早课件请按需查阅 `.handoff/course-index.md`。"
        )
    ctx_sections.extend(anchor_rows)
    if ref_lines:
        ctx_sections.append("")
        ctx_sections.append("### 参考页（课内路径 `../reference/<文件名>`）")
        ctx_sections.extend(ref_lines)

    if gloss_file and shown_terms:
        ctx_sections.append("")
        hdr = f"## 8. 既有术语词条（取自 `reference/{gloss_file}`，共 {len(gloss_terms)} 条；请保持统一命名）"
        ctx_sections.append(hdr)
        if terms_trimmed:
            ctx_sections.append(
                f"> 术语总数超过阈值 {term_threshold}，此处展示最近 {len(shown_terms)} 条；全表见 `.handoff/course-index.md`。"
            )
        ctx_sections.append(" · ".join(shown_terms))

    if extra_block:
        ctx_sections.append("")
        ctx_sections.append(extra_block)

    ctx_path = handoff_dir / f"{lesson}-context.md"
    ctx_content = "\n".join(ctx_sections).rstrip() + "\n"
    ctx_path.write_text(ctx_content, encoding="utf-8")

    return {
        "status": "ok",
        "course": str(course_dir),
        "course_config": load_course_config(course_dir) or None,
        "lesson_number": lesson,
        "existing_slug": existing_slug or None,
        "chapter_anchor": chapter_anchor,
        "phase_anchor": phase_anchor,
        "phase_name": phase_name,
        "prev_lesson_file": prev_file or None,
        "prev_lesson_title": prev_title or None,
        "next_lesson_file": next_file or None,
        "next_lesson_title": next_title or None,
        "chapter_progress_pct": progress_pct,
        "targeted_open_loops": targeted_ols,
        "overdue_open_loops": overdue_ols,
        "unscheduled_open_loops": unscheduled_ols,
        "remake": remake,
        "archived_prev_draft": archived_prev_draft,
        "context_path": str(ctx_path),
        "context_bytes": ctx_path.stat().st_size,
        "lessons_in_context": len(shown_lessons),
        "lessons_trimmed": lessons_trimmed,
        "terms_in_context": len(shown_terms),
        "terms_trimmed": terms_trimmed,
        "index_stats": index_stats,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Prepare Stage 0 single-file context pack & prefilled metadata for a lesson."
    )
    parser.add_argument("course", help="Course root directory (e.g. Raft)")
    parser.add_argument("--lesson", required=True, help="4-digit lesson number (e.g. 0024)")
    parser.add_argument("--chapter", required=True, help="Target chapter anchor in syllabus (e.g. chapter-12)")
    parser.add_argument("--progress", type=int, default=100, help="Chapter progress pct (50 or 100)")
    parser.add_argument("--prev", default=None, help="Explicit previous lesson HTML filename")
    parser.add_argument("--next", default=None, help="Explicit next lesson HTML filename (if published)")
    parser.add_argument("--remake", action="store_true", help="Archive existing draft to .prev.md and clear stale log")
    parser.add_argument("--notes-tail", type=int, default=5, help="Number of recent NOTES bullets to include")
    parser.add_argument("--lesson-threshold", type=int, default=30, help="Smart threshold for full lesson anchor inclusion")
    parser.add_argument("--term-threshold", type=int, default=150, help="Smart threshold for full glossary term inclusion")
    parser.add_argument("--recent-lessons", type=int, default=8, help="Recent lessons kept when above threshold")
    parser.add_argument("--extra-slice", default=None, help="Optional external file slice like `../问题.txt:121-160`")
    args = parser.parse_args()

    result = prepare_lesson(
        course_dir=Path(args.course).resolve(),
        lesson=args.lesson,
        chapter_anchor=args.chapter,
        progress_pct=args.progress,
        prev_override=args.prev,
        next_override=args.next,
        remake=args.remake,
        notes_tail=args.notes_tail,
        lesson_threshold=args.lesson_threshold,
        term_threshold=args.term_threshold,
        recent_lessons=args.recent_lessons,
        extra_slice=args.extra_slice,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
