#!/usr/bin/env python3
"""
export_course_index.py — Fast (<0.1s) generator that scans a course workspace
and writes `<course>/.handoff/course-index.md` containing:
- Syllabus stages/phases and chapters WITH their live titles & status pills
  (auto-detects `大纲.html`, `syllabus.html`, `index.html`, `outline.html`)
- All published lessons with titles and ALL primary `#anchor` IDs (`h2` and
  `section`/`article` ids prioritized, never truncating `h2` anchors)
- Reference pages with titles and primary `#anchor` IDs
- Cached local primary sources in `<course>/.sources/`

Purpose: Eliminates Kimi having to open/grep 8-20 historical HTML files just to
verify filenames, chapter titles, and `#anchor` links.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path


SYLLABUS_CANDIDATES = ("大纲.html", "syllabus.html", "index.html", "outline.html")
NAV_ONLY_IDS = {"chapter-index", "scope", "toc", "doodles"}


def load_course_config(course_dir: Path) -> dict[str, object]:
    """Load optional `<course>/course.json` defaults (returns `{}` if absent or invalid)."""
    cfg_path = course_dir / "course.json"
    if not cfg_path.exists():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def strip_tags(s: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s)).strip())


def extract_title(raw: str, fallback: str) -> str:
    m = re.search(r"<title>(.*?)</title>", raw, re.IGNORECASE | re.DOTALL)
    if m:
        return strip_tags(m.group(1))
    return fallback


BOILERPLATE_SUBTOPICS = re.compile(
    r"^(?:一手资料与课程互链|首选一手阅读|延伸\s*/\s*完整讨论|实现视角选读|课程互链|回到学习单元|本课范围与目标|本课核心目标|本课完成目标|本课路径|参考文档导航|大纲路径|间隔复习.*|检索练习.*|迁移推演.*|迁移题.*|本课一手资料.*)$"
)


def short_heading_label(raw_text: str, max_len: int = 8) -> str:
    """Turn a verbose `<h2>` heading into a crisp <=8-char label for compact anchor tables."""
    s = strip_tags(raw_text)
    s = re.sub(r"^\d+(?:\.\d+)?\s*[.、:：]\s*", "", s).strip()
    s = s.rstrip("？?。！!：:")
    for sep in ("：", ":"):
        if sep in s:
            prefix = s.split(sep, 1)[0].strip()
            if 2 <= len(prefix) <= max_len + 2:
                return prefix
    if len(s) <= max_len:
        return s
    return s[:max_len].rstrip("，、；： ") + "…"


def extract_anchor_summaries(raw: str) -> list[tuple[str, str]]:
    """Extract [(anchor_id, short_label)] for `h2` and `section`/`article` anchors in document order."""
    seen: set[str] = set()
    items: list[tuple[str, str]] = []
    for m in re.finditer(r"<(h2|section|article)\b[^>]*\bid=[\"']([^\"']+)[\"'][^>]*>", raw, re.IGNORECASE):
        tag, aid = m.group(1).lower(), m.group(2).strip()
        if not aid or aid in NAV_ONLY_IDS or aid in seen:
            continue
        seen.add(aid)
        label = ""
        if tag == "h2":
            close_m = re.search(r"([\s\S]*?)</h2>", raw[m.end() : m.end() + 400], re.IGNORECASE)
            if close_m:
                label = short_heading_label(close_m.group(1))
        else:
            hm = re.search(r"<h[23]\b[^>]*>([\s\S]*?)</h[23]>", raw[m.end() : m.end() + 400], re.IGNORECASE)
            if hm:
                label = short_heading_label(hm.group(1))
        items.append((aid, label))

    if len(items) < 3:
        for m in re.finditer(r"<(h3|figure)\b[^>]*\bid=[\"']([^\"']+)[\"'][^>]*>", raw, re.IGNORECASE):
            tag, aid = m.group(1).lower(), m.group(2).strip()
            if not aid or aid in NAV_ONLY_IDS or aid in seen:
                continue
            seen.add(aid)
            label = ""
            if tag == "h3":
                close_m = re.search(r"([\s\S]*?)</h3>", raw[m.end() : m.end() + 300], re.IGNORECASE)
                if close_m:
                    label = short_heading_label(close_m.group(1))
            items.append((aid, label))
    return items


def extract_primary_anchors(raw: str) -> list[str]:
    """Extract primary content anchors (`h2` and `section`/`article`) in document order without truncating `h2`."""
    return [aid for aid, _ in extract_anchor_summaries(raw)]


def extract_lesson_subtopics(raw: str) -> tuple[str, list[str]]:
    """Extract (meta_description, [h3/callout/sim subtopic titles]) for fine-grained Grep lookup."""
    dm = re.search(r'<meta\s+name=["\']description["\']\s+content=["\']([^"\']+)["\']', raw, re.IGNORECASE)
    desc = html.unescape(dm.group(1)).strip() if dm else ""

    seen: set[str] = set()
    subs: list[str] = []
    # Collect h2 titles, h3 titles, callout titles, and timeline lab titles in order
    pat = re.compile(
        r"<h[23]\b[^>]*>([\s\S]*?)</h[23]>"
        r'|<span\s+class="(?:callout-title|sim-title|label)"[^>]*>([\s\S]*?)</span>',
        re.IGNORECASE,
    )
    for m in pat.finditer(raw):
        txt = strip_tags(m.group(1) or m.group(2) or "")
        txt = re.sub(r"^\d+(?:\.\d+)?\s*[.、]\s*", "", txt).strip()
        if not txt or len(txt) < 2 or BOILERPLATE_SUBTOPICS.match(txt):
            continue
        if re.match(r"^(?:第\s*\d+\s*章|本章|全课).*(?:完成|进度|完结)", txt):
            continue
        key = txt.lower()
        if key not in seen:
            seen.add(key)
            subs.append(txt)
    return desc, subs


def find_syllabus(course_dir: Path, explicit: str | None = None) -> Path | None:
    if explicit:
        p = course_dir / explicit
        return p if p.exists() else None
    cfg = load_course_config(course_dir)
    cfg_syl = cfg.get("syllabus")
    if isinstance(cfg_syl, str) and cfg_syl.strip():
        p = course_dir / cfg_syl.strip()
        if p.exists():
            return p
    for name in SYLLABUS_CANDIDATES:
        p = course_dir / name
        if p.exists():
            return p
    return None


def parse_syllabus_structure(syl_raw: str) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    """Return (phases[(id, title)], chapters[(id, title, status)])."""
    phases: list[tuple[str, str]] = []
    seen_phases: set[str] = set()
    for m in re.finditer(
        r"<section\b[^>]*\bid=[\"']((?:phase|stage|part)-[^\"']+)[\"'][^>]*>",
        syl_raw,
        re.IGNORECASE,
    ):
        pid = m.group(1).strip()
        if pid in seen_phases or pid in NAV_ONLY_IDS:
            continue
        seen_phases.add(pid)
        snippet = syl_raw[m.end() : m.end() + 400]
        hm = re.search(r"<h[23][^>]*>([\s\S]*?)</h[23]>", snippet, re.IGNORECASE)
        ptitle = strip_tags(hm.group(1)) if hm else ""
        phases.append((pid, ptitle))

    chapters: list[tuple[str, str, str]] = []
    seen_chaps: set[str] = set()
    # Match opening tag only (zero overlap with nested <article> inside <section>)
    for m in re.finditer(
        r"<(article|section)\b[^>]*\bid=[\"']([^\"']+)[\"'][^>]*>",
        syl_raw,
        re.IGNORECASE,
    ):
        tag, cid = m.group(1).lower(), m.group(2).strip()
        if cid in seen_chaps or cid in seen_phases or cid in NAV_ONLY_IDS:
            continue
        if tag == "section" and not re.match(r"^(?:chapter|unit|module|lesson|sec)-", cid, re.IGNORECASE):
            continue
        seen_chaps.add(cid)
        snippet = syl_raw[m.end() : m.end() + 600]
        hm = re.search(r"<h[23][^>]*>([\s\S]*?)</h[23]>", snippet, re.IGNORECASE)
        ctitle = strip_tags(hm.group(1)) if hm else ""
        sm = re.search(r'class="[^"]*status-pill[^"]*"[^>]*>([\s\S]*?)<', snippet, re.IGNORECASE)
        cstatus = strip_tags(sm.group(1)) if sm else ""
        chapters.append((cid, ctitle, cstatus))

    return phases, chapters


def extract_learning_records(course_dir: Path) -> list[tuple[str, str, str]]:
    """Return [(filename, title, implication_snippet)] from learning-records/*.md."""
    lr_dir = course_dir / "learning-records"
    if not lr_dir.exists():
        return []
    records: list[tuple[str, str, str]] = []
    for f in sorted(lr_dir.glob("*.md")):
        raw = f.read_text(encoding="utf-8", errors="replace")
        tm = re.search(r"(?m)^#\s+(.+?)\s*$", raw)
        title = tm.group(1).strip() if tm else f.stem
        imp_m = re.search(r"(?m)^##\s+Implications\s*\r?\n+([\s\S]+?)(?=\r?\n##\s+|\Z)", raw)
        if imp_m:
            summary = re.sub(r"\s+", " ", imp_m.group(1)).strip()
        else:
            # Fallback to first non-heading paragraph
            paras = [p.strip() for p in re.split(r"\r?\n\s*\r?\n", raw) if p.strip() and not p.strip().startswith("#")]
            summary = re.sub(r"\s+", " ", paras[0]).strip() if paras else ""
        if len(summary) > 130:
            summary = summary[:127].rstrip("，、； ") + "…"
        records.append((f.name, title, summary))
    return records


def extract_glossary_terms(course_dir: Path) -> tuple[str | None, list[str]]:
    """Extract canonical <dt> terms from reference/*glossary*.html or any reference file with glossary-list."""
    ref_dir = course_dir / "reference"
    if not ref_dir.exists():
        return None, []
    candidates = sorted(ref_dir.glob("*glossary*.html"))
    if not candidates:
        for rf in sorted(ref_dir.glob("*.html")):
            if "glossary-list" in rf.read_text(encoding="utf-8", errors="replace"):
                candidates.append(rf)
    if not candidates:
        return None, []
    target = candidates[0]
    raw = target.read_text(encoding="utf-8", errors="replace")
    terms: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r"<dt\b[^>]*>([\s\S]*?)</dt>", raw, re.IGNORECASE):
        t = strip_tags(m.group(1))
        if t and t not in seen:
            seen.add(t)
            terms.append(t)
    return target.name, terms


def export_index(course_dir: Path, out_path: Path, syllabus_name: str | None = None) -> dict[str, int]:
    lines: list[str] = [
        f"# {course_dir.name} 已发布课程与合法锚点索引（自动生成）",
        "",
        "> 本文件由 `export_course_index.py` 自动扫描生成（每课前第 0 步与每课发布后阶段 3 均会重建）。编写「课程互链」和「芯片链接」时请直接取用下列文件名与 `#anchor`，**无需逐个打开历史 HTML 文件查锚点**。",
        "",
    ]

    # 1. Syllabus structure (auto-detected)
    syllabus = find_syllabus(course_dir, syllabus_name)
    phase_count = 0
    chapter_count = 0
    if syllabus:
        syl_raw = syllabus.read_text(encoding="utf-8", errors="replace")
        phases, chapters = parse_syllabus_structure(syl_raw)
        phase_count = len(phases)
        chapter_count = len(chapters)
        lines.append(f"## 课程大纲结构（`../{syllabus.name}`）")
        if phases:
            lines.append("- 阶段锚点：" + "、".join(f"`#{pid}`（{pt}）" if pt else f"`#{pid}`" for pid, pt in phases))
        if chapters:
            lines.append("")
            lines.append("| 章节锚点 | 章节标题 | 当前状态 |")
            lines.append("| :--- | :--- | :--- |")
            for cid, ctitle, cstatus in chapters:
                lines.append(f"| `#{cid}` | {ctitle.replace('|', '\\|')} | {cstatus or '—'} |")
        lines.append("")

    # 2. Published lessons
    lessons_dir = course_dir / "lessons"
    lesson_files = sorted(lessons_dir.glob("*.html")) if lessons_dir.exists() else []
    lines.append("## 已发布课件（位于 `lessons/`，课内互链直接写文件名）")
    lines.append("| 文件名 | 标题 | 可用核心锚点（含中文短标题） |")
    lines.append("| :--- | :--- | :--- |")
    subtopic_lines: list[str] = []
    for lf in lesson_files:
        raw = lf.read_text(encoding="utf-8", errors="replace")
        title = extract_title(raw, lf.stem).replace("|", "\\|")
        anc_pairs = extract_anchor_summaries(raw)
        anc_str = (
            ", ".join(f"`#{a}`({lbl.replace('|', '/')})" if lbl else f"`#{a}`" for a, lbl in anc_pairs)
            if anc_pairs
            else "*(无)*"
        )
        lines.append(f"| `{lf.name}` | {title} | {anc_str} |")
        desc, subs = extract_lesson_subtopics(raw)
        parts: list[str] = []
        if desc:
            parts.append(f"摘要：{desc}")
        if subs:
            parts.append("要点：" + " · ".join(subs))
        if parts:
            subtopic_lines.append(f"- `{lf.name}` | " + " | ".join(parts))
    lines.append("")

    if subtopic_lines:
        lines.append("## 细粒度知识点速查库（供疑似细节重叠时单次 Grep，严禁整篇 Read）")
        lines.extend(subtopic_lines)
        lines.append("")

    # 3. Reference pages
    ref_dir = course_dir / "reference"
    ref_files = sorted(ref_dir.glob("*.html")) if ref_dir.exists() else []
    if ref_files:
        lines.append("## 参考页（课内引用路径为 `../reference/<文件名>`）")
        for rf in ref_files:
            raw = rf.read_text(encoding="utf-8", errors="replace")
            title = extract_title(raw, rf.stem)
            anchors = extract_primary_anchors(raw)
            anc_str = "、".join(f"`#{a}`" for a in anchors) if anchors else "无特定锚点"
            lines.append(f"- `../reference/{rf.name}`（{title}）：{anc_str}")
        lines.append("")

    # 4. Learning records (ZPD)
    lrs = extract_learning_records(course_dir)
    if lrs:
        lines.append("## 学习记录与最近发展区（`learning-records/`，备课对齐 ZPD 用）")
        lines.append("| 记录文件 | 标题 | 教学启示（Implications） |")
        lines.append("| :--- | :--- | :--- |")
        for fname, ltitle, lsum in lrs:
            lines.append(f"| `{fname}` | {ltitle.replace('|', '\\|')} | {lsum.replace('|', '\\|')} |")
        lines.append("")

    # 5. Canonical glossary terms (wrapped 10 per line so Grep never returns a giant single line)
    gloss_file, gloss_terms = extract_glossary_terms(course_dir)
    if gloss_file and gloss_terms:
        lines.append(f"## 既有术语词条（取自 `reference/{gloss_file}`，共 {len(gloss_terms)} 条；请保持统一命名）")
        for i in range(0, len(gloss_terms), 10):
            lines.append(" · ".join(gloss_terms[i : i + 10]))
        lines.append("")

    # 6. Cached primary sources in .sources/
    sources_dir = course_dir / ".sources"
    cached_files = (
        sorted(p for p in sources_dir.iterdir() if p.is_file() and p.name.lower() != "readme.md")
        if sources_dir.exists()
        else []
    )
    lines.append("## 本地已缓存一手资料（`.sources/`）")
    if cached_files:
        for cf in cached_files:
            kb = round(cf.stat().st_size / 1024, 1)
            lines.append(f"- `{course_dir.name}/.sources/{cf.name}`（{kb} KB）")
    else:
        lines.append("- *(当前暂无已缓存原文；新提取的可复用一手资料可直接新增归档至此目录)*")
    lines.append("")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")

    return {
        "syllabus": syllabus.name if syllabus else None,
        "phases": phase_count,
        "chapters": chapter_count,
        "lessons": len(lesson_files),
        "references": len(ref_files),
        "learning_records": len(lrs),
        "glossary_terms": len(gloss_terms),
        "cached_sources": len(cached_files),
        "index_bytes": out_path.stat().st_size,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export compact course lesson/anchor index for Stage 1 drafting.")
    parser.add_argument("course", help="Path to course root directory (e.g. Raft)")
    parser.add_argument("-o", "--output", default=None, help="Output path (defaults to `<course>/.handoff/course-index.md`)")
    parser.add_argument("--syllabus", default=None, help="Optional syllabus filename override (auto-detects by default)")
    args = parser.parse_args()

    course_dir = Path(args.course).resolve()
    out_path = Path(args.output).resolve() if args.output else (course_dir / ".handoff" / "course-index.md")
    stats = export_index(course_dir, out_path, syllabus_name=args.syllabus)
    print(f"Exported: {out_path}")
    print(f"Stats   : {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
