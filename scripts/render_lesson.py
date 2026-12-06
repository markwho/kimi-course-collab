#!/usr/bin/env python3
"""
render_lesson.py — Zero-dependency deterministic renderer converting a validated
Stage 1 Markdown draft (`<course>/.handoff/<lesson>-draft.md`) into a complete
MyStyle classic HTML page (`<course>/lessons/<lesson>-<slug>.html`), leaving
explicit `data-svg-slot` placeholders for Antigravity to craft crisp inline SVGs.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

from export_course_index import extract_title, find_syllabus, load_course_config
from validate_draft import parse_frontmatter, split_h2_sections


_ACTIVE_LESSONS_DIR: Path | None = None
_BARE_LESSON_REF_RE = re.compile(r"^(\d{3,4})-([A-Za-z0-9_-]+)\.html(?:#([A-Za-z0-9_-]+))?$")


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def render_inline(text: str) -> str:
    """Convert markdown links (including labels containing inline code), bare lesson code refs, inline code, and bold safely."""
    def fmt_non_link(chunk: str, allow_autolink: bool = True) -> str:
        code_tokens: list[str] = []

        def stash_code(m: re.Match[str]) -> str:
            idx = len(code_tokens)
            inner = m.group(1)
            if allow_autolink and _ACTIVE_LESSONS_DIR is not None:
                lm = _BARE_LESSON_REF_RE.match(inner)
                if lm:
                    fname = f"{lm.group(1)}-{lm.group(2)}.html"
                    anc = lm.group(3)
                    if (_ACTIVE_LESSONS_DIR / fname).exists():
                        num_disp = f"{int(lm.group(1)):02d}"
                        href = f"{fname}#{anc}" if anc else fname
                        label = f"第 {num_disp} 课 <code>#{esc(anc)}</code>" if anc else f"第 {num_disp} 课"
                        code_tokens.append(f'<a href="{esc(href)}">{label}</a>')
                        return f"\x00CODE{idx}\x00"
            code_tokens.append(f"<code>{esc(inner)}</code>")
            return f"\x00CODE{idx}\x00"

        masked = re.sub(r"`([^`\r\n]+)`", stash_code, chunk)
        seg = esc(masked)
        seg = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", seg)
        for idx, code_html in enumerate(code_tokens):
            seg = seg.replace(f"\x00CODE{idx}\x00", code_html)
        return seg

    out: list[str] = []
    pos = 0
    for m in re.finditer(r"\[([^\]]+)\]\(([^)\s]+)\)", text):
        if m.start() > pos:
            out.append(fmt_non_link(text[pos : m.start()], allow_autolink=True))
        label_html = fmt_non_link(m.group(1), allow_autolink=False)
        url_escaped = esc(m.group(2))
        out.append(f'<a href="{url_escaped}">{label_html}</a>')
        pos = m.end()
    if pos < len(text):
        out.append(fmt_non_link(text[pos:], allow_autolink=True))
    return "".join(out)


def strip_md_plain(text: str) -> str:
    text = text.replace("`", "")
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return text.strip()


def split_table_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def is_table_sep(line: str) -> bool:
    cells = split_table_row(line)
    return bool(cells) and all(re.match(r"^:?-{2,}:?$", c) for c in cells)


def render_table(lines: list[str], indent: str = "        ") -> str:
    header = split_table_row(lines[0])
    body_rows = [split_table_row(ln) for ln in lines[2:] if ln.strip()]
    ths = "".join(f"<th>{render_inline(h)}</th>" for h in header)
    trs: list[str] = []
    for row in body_rows:
        tds = "".join(f"<td>{render_inline(c)}</td>" for c in row)
        trs.append(f"{indent}    <tr>{tds}</tr>")
    return (
        f'{indent}<div class="table-wrap"><table>\n'
        f"{indent}  <thead><tr>{ths}</tr></thead>\n"
        f"{indent}  <tbody>\n"
        + "\n".join(trs)
        + f"\n{indent}  </tbody>\n"
        f"{indent}</table></div>"
    )


def render_markdown_blocks(text: str, indent: str = "        ") -> str:
    """Render paragraphs, tables, bullet lists, and ordered lists."""
    lines = text.splitlines()
    i = 0
    n = len(lines)
    blocks: list[str] = []

    while i < n:
        ln = lines[i]
        if not ln.strip():
            i += 1
            continue

        # Markdown table
        if ln.strip().startswith("|") and i + 1 < n and is_table_sep(lines[i + 1]):
            t_lines = [ln, lines[i + 1]]
            i += 2
            while i < n and lines[i].strip().startswith("|"):
                t_lines.append(lines[i])
                i += 1
            blocks.append(render_table(t_lines, indent=indent))
            continue

        # Unordered list
        if re.match(r"^\s*-\s+", ln):
            items: list[str] = []
            while i < n and re.match(r"^\s*-\s+", lines[i]):
                item_txt = re.sub(r"^\s*-\s+", "", lines[i]).strip()
                items.append(f"{indent}  <li>{render_inline(item_txt)}</li>")
                i += 1
            blocks.append(f"{indent}<ul>\n" + "\n".join(items) + f"\n{indent}</ul>")
            continue

        # Ordered list
        if re.match(r"^\s*\d+\.\s+", ln):
            items = []
            while i < n and re.match(r"^\s*\d+\.\s+", lines[i]):
                item_txt = re.sub(r"^\s*\d+\.\s+", "", lines[i]).strip()
                items.append(f"{indent}  <li>{render_inline(item_txt)}</li>")
                i += 1
            blocks.append(f"{indent}<ol>\n" + "\n".join(items) + f"\n{indent}</ol>")
            continue

        # Paragraph
        p_lines: list[str] = []
        while (
            i < n
            and lines[i].strip()
            and not lines[i].strip().startswith("|")
            and not re.match(r"^\s*-\s+", lines[i])
            and not re.match(r"^\s*\d+\.\s+", lines[i])
        ):
            p_lines.append(lines[i].strip())
            i += 1
        blocks.append(f"{indent}<p>{render_inline(' '.join(p_lines))}</p>")

    return "\n".join(blocks)


def parse_qa_items(text: str) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    pattern = re.compile(
        r"(?m)^\s*\d+\.\s+\*\*问题\*\*：(.+?)\r?\n\s*\*\*答案\*\*：(.+?)(?=\r?\n\s*\d+\.\s+\*\*问题\*\*：|\Z)",
        re.DOTALL,
    )
    for m in pattern.finditer(text):
        q = re.sub(r"\s+", " ", m.group(1)).strip()
        a = re.sub(r"\s+", " ", m.group(2)).strip()
        items.append((q, a))
    return items


def render_warmup(title: str, content: str) -> str:
    out = [f'      <article class="c-card">', f'        <h2 id="warmup">{render_inline(title)}</h2>']

    lead_m = re.search(r"(?m)^-\s+\*\*导语（c-lead）\*\*：(.+)$", content)
    if lead_m:
        out.append(f'        <p class="c-lead">{render_inline(lead_m.group(1).strip())}</p>')

    scope_m = re.search(
        r"(?m)^-\s+\*\*本课范围与目标（callout key）\*\*：\s*\r?\n((?:\s+-\s+.+\r?\n?)+)",
        content,
    )
    if scope_m:
        paras = [
            f"          <p>{render_inline(re.sub(r'^\s*-\s+', '', ln).strip())}</p>"
            for ln in scope_m.group(1).splitlines()
            if ln.strip()
        ]
        out.append(
            '        <div class="callout key">\n'
            '          <span class="callout-title">本课范围与目标</span>\n'
            + "\n".join(paras)
            + "\n        </div>"
        )

    guide_m = re.search(r"(?m)^-\s+\*\*回忆引导语\*\*：(.+)$", content)
    if guide_m:
        out.append(f"        <p>{render_inline(guide_m.group(1).strip())}</p>")

    for q, a in parse_qa_items(content):
        out.append(
            "        <details class=\"recall\">\n"
            f"          <summary>{esc(strip_md_plain(q))}</summary>\n"
            f"          <div class=\"answer\">{render_inline(a)}</div>\n"
            "        </details>"
        )

    out.append("      </article>")
    return "\n".join(out)


def render_core_section(
    sec_index: int,
    title: str,
    content: str,
    svg_counter: list[int],
    lab_counter: list[int],
) -> str:
    # Check if this section contains a Timeline Lab
    lab_meta_m = re.search(
        r"`lab_name:\s*\"([^\"]+)\"`[^`]*`sim_title:\s*\"([^\"]+)\"`[^`]*`sim_badge:\s*\"([^\"]+)\"`",
        content,
    )
    if lab_meta_m:
        raw_lab_id = lab_meta_m.group(1)
        sec_id = raw_lab_id if raw_lab_id.startswith("lab-") else f"lab-{raw_lab_id}"
    else:
        sec_id = f"sec-{sec_index}"
    out = [f'      <article class="c-card">', f'        <h2 id="{esc(sec_id)}">{render_inline(title)}</h2>']

    # Split by ### headings
    h3_matches = list(re.finditer(r"(?m)^###\s+(.+?)\s*$", content))
    intro = content[: h3_matches[0].start()].strip() if h3_matches else content.strip()

    if lab_meta_m:
        lab_counter[0] += 1
        lab_name, sim_title, sim_badge = lab_meta_m.group(1), lab_meta_m.group(2), lab_meta_m.group(3)
        intro_m = re.search(r"(?m)^-\s+\*\*推演说明\*\*：(.+)$", intro)
        if intro_m:
            out.append(f"        <p>{render_inline(intro_m.group(1).strip())}</p>")

        step_htmls: list[str] = []
        post_lab_h3s: list[tuple[str, str]] = []
        for idx, hm in enumerate(h3_matches):
            h3_title = hm.group(1).strip()
            start = hm.end()
            end = h3_matches[idx + 1].start() if idx + 1 < len(h3_matches) else len(content)
            h3_body = content[start:end].strip()

            step_m = re.match(r"^步骤\s*\d+[：:]\s*(.+)$", h3_title)
            if step_m:
                step_title = step_m.group(1).strip()
                key_title_m = re.search(r"(?m)^-\s+\*\*核心结论（sim-key 粗体标题）\*\*：(.+)$", h3_body)
                key_body_m = re.search(r"(?m)^-\s+\*\*核心结论正文\*\*：(.+)$", h3_body)
                body_without_keys = re.sub(
                    r"(?m)^-\s+\*\*核心结论（sim-key 粗体标题）\*\*：.+\r?\n?", "", h3_body
                )
                body_without_keys = re.sub(
                    r"(?m)^-\s+\*\*核心结论正文\*\*：.+\r?\n?", "", body_without_keys
                ).strip()

                inner_parts: list[str] = []
                # Separate optional intro note before table
                if body_without_keys:
                    # Convert non-table leading paragraphs into timeline-lab-note
                    rendered = render_markdown_blocks(body_without_keys, indent="            ")
                    rendered = re.sub(r'^(\s*)<p>', r'\1<p class="timeline-lab-note">', rendered, count=1)
                    inner_parts.append(rendered)

                if key_title_m or key_body_m:
                    kt = render_inline(key_title_m.group(1).strip()) if key_title_m else ""
                    kb = render_inline(key_body_m.group(1).strip()) if key_body_m else ""
                    inner_parts.append(f'            <p class="sim-key"><strong>{kt}</strong><br>{kb}</p>')

                step_htmls.append(
                    f'          <section data-timeline-step data-title="{esc(step_title)}">\n'
                    + "\n".join(inner_parts)
                    + "\n          </section>"
                )
            else:
                post_lab_h3s.append((h3_title, h3_body))

        out.append(
            f'        <div class="rc" data-timeline-lab data-lab-name="{esc(lab_name)}">\n'
            f'          <div class="sim-head"><span class="sim-title">{render_inline(sim_title)}</span>'
            f'<span class="sim-step" data-timeline-status aria-live="polite">{esc(sim_badge)}</span></div>\n'
            '          <div class="c-progress" aria-hidden="true"><i data-timeline-fill></i></div>\n'
            '          <div class="sim-btns no-print">'
            '<button class="sim-btn" type="button" data-timeline-prev>上一步</button>'
            '<button class="sim-btn is-primary" type="button" data-timeline-next>下一步</button>'
            '<button class="sim-btn" type="button" data-timeline-reset>从起点重看</button>'
            "</div>\n\n"
            + "\n\n".join(step_htmls)
            + "\n        </div>"
        )

        for h3_title, h3_body in post_lab_h3s:
            out.append(render_h3_block(h3_title, h3_body, svg_counter))
    else:
        if intro:
            out.append(render_markdown_blocks(intro, indent="        "))
        for idx, hm in enumerate(h3_matches):
            h3_title = hm.group(1).strip()
            start = hm.end()
            end = h3_matches[idx + 1].start() if idx + 1 < len(h3_matches) else len(content)
            h3_body = content[start:end].strip()
            out.append(render_h3_block(h3_title, h3_body, svg_counter))

    out.append("      </article>")
    return "\n".join(out)


def render_h3_block(h3_title: str, h3_body: str, svg_counter: list[int]) -> str:
    # Callout: [提示框：key / warn / tip] Title
    co_m = re.match(r"^\[提示框[：:]\s*(key|warn|tip)\s*\]\s*(.+)$", h3_title)
    if co_m:
        ctype, ctitle = co_m.group(1), co_m.group(2).strip()
        return (
            f'        <div class="callout {ctype}">\n'
            f'          <span class="callout-title">{render_inline(ctitle)}</span>\n'
            + render_markdown_blocks(h3_body, indent="          ")
            + "\n        </div>"
        )

    # Figure SVG slot: [图示说明] Title
    fig_m = re.match(r"^\[图示说明\]\s*(.+)$", h3_title)
    if fig_m:
        svg_counter[0] += 1
        slot_id = svg_counter[0]
        ftitle = fig_m.group(1).strip()
        cap_m = re.search(r"(?m)^-\s+\*\*底注（figcaption）\*\*：(.+)$", h3_body)
        cap = cap_m.group(1).strip() if cap_m else ftitle
        spec_part = h3_body[: cap_m.end()] if cap_m else h3_body
        trailing_part = h3_body[cap_m.end() :].strip() if cap_m else ""
        safe_spec = spec_part.replace("--", "—")
        if cap.startswith(ftitle):
            full_cap = cap
        else:
            sep = " — " if ("：" in ftitle or ":" in ftitle) else "："
            full_cap = f"{ftitle}{sep}{cap}"
        rendered_fig = (
            f"        <!-- SVG_SLOT_{slot_id}: {ftitle}\n"
            f"{safe_spec}\n"
            f"        -->\n"
            f'        <figure data-svg-slot="{slot_id}">\n'
            f"          <figcaption>{render_inline(full_cap)}</figcaption>\n"
            f"        </figure>"
        )
        if trailing_part:
            rendered_fig += "\n" + render_markdown_blocks(trailing_part, indent="        ")
        return rendered_fig

    # Table block: [表格] Title
    tbl_m = re.match(r"^\[表格\]\s*(.*)$", h3_title)
    if tbl_m:
        ttitle = tbl_m.group(1).strip()
        parts = []
        if ttitle:
            parts.append(f"        <h3>{render_inline(ttitle)}</h3>")
        parts.append(render_markdown_blocks(h3_body, indent="        "))
        return "\n".join(parts)

    # Normal h3
    parts = [f"        <h3>{render_inline(h3_title)}</h3>"]
    if h3_body:
        parts.append(render_markdown_blocks(h3_body, indent="        "))
    return "\n".join(parts)


def render_practice(title: str, content: str) -> tuple[str, int]:
    out = ['      <article class="c-card">', f'        <h2 id="practice">{render_inline(title)}</h2>']

    guide_m = re.search(r"(?m)^-\s+\*\*练习导语\*\*：(.+)$", content)
    if guide_m:
        out.append(f"        <p>{render_inline(guide_m.group(1).strip())}</p>")

    qt_m = re.search(r"(?m)^-\s+\*\*测验标题\*\*：`?([^`\r\n]+)`?", content)
    quiz_title = qt_m.group(1).strip() if qt_m else "本课自测"

    # Separate checkpoint part first so numbered questions don't collide
    cp_split = re.split(r"(?m)^###\s+迁移推演.*$", content, maxsplit=1)
    quiz_part = cp_split[0]
    cp_part = cp_split[1] if len(cp_split) > 1 else ""

    q_blocks = re.split(r"(?m)^(?=\d+\.\s+\*\*题干\*\*：)", quiz_part)
    q_blocks = [b for b in q_blocks if re.match(r"^\d+\.\s+\*\*题干\*\*：", b)]
    questions = []
    for qb in q_blocks:
        q_m = re.search(r"^\d+\.\s+\*\*题干\*\*：(.+)$", qb, re.MULTILINE)
        opts = re.findall(r"(?m)^\s*-\s+[A-D]\.\s+(.+)$", qb)
        ans_m = re.search(r"\*\*答案索引\*\*：\s*([0-3])", qb)
        why_m = re.search(r"\*\*解析\*\*：\s*(.+)", qb)
        if q_m and len(opts) == 4 and ans_m and why_m:
            questions.append(
                {
                    "q": strip_md_plain(q_m.group(1)),
                    "options": [strip_md_plain(o) for o in opts],
                    "answer": int(ans_m.group(1)),
                    "why": strip_md_plain(why_m.group(1)),
                }
            )

    quiz_count = len(questions)
    if quiz_count > 0:
        payload = json.dumps({"title": quiz_title, "questions": questions}, ensure_ascii=False, indent=2)
        out.append(
            '        <div class="quiz">\n'
            '          <script type="application/json">\n'
            f"{payload}\n"
            "          </script>\n"
            "        </div>"
        )

    if cp_part:
        out.append("        <h3>迁移推演：先写出判断，再展开核对</h3>")
        for idx, (q, a) in enumerate(parse_qa_items(cp_part), 1):
            out.append(
                '        <details class="checkpoint">\n'
                f"          <summary>{idx}. {esc(strip_md_plain(q))}</summary>\n"
                f'          <div class="answer">{render_inline(a)}</div>\n'
                "        </details>"
            )

    out.append("      </article>")
    return "\n".join(out), quiz_count


def render_review(title: str, content: str, progress_pct: str) -> str:
    out = ['      <article class="c-card">', f'        <h2 id="review">{render_inline(title)}</h2>']

    card_title_m = re.search(r"(?m)^-\s+\*\*卡片标题\*\*：(.+)$", content)
    card_title = card_title_m.group(1).strip() if card_title_m else "间隔复习"

    lis: list[str] = []
    for label in ("24 小时后", "3 天后", "一周后", "下篇预告", "下篇/后续预告", "后续预告"):
        m = re.search(rf"(?m)^-\s+\*\*{re.escape(label)}\*\*：(.+)$", content)
        if m:
            disp = "下篇预告" if "预告" in label else label
            lis.append(f"            <li><strong>{disp}：</strong>{render_inline(m.group(1).strip())}</li>")

    out.append(
        '        <div class="spaced">\n'
        f"          <h3>{render_inline(card_title)}</h3>\n"
        "          <ul>\n"
        + "\n".join(lis)
        + "\n          </ul>\n"
        "        </div>"
    )

    ut_m = re.search(r"(?m)^-\s+\*\*进度卡标题\*\*：(.+)$", content)
    ud_m = re.search(r"(?m)^-\s+\*\*进度卡说明\*\*：(.+)$", content)
    if ut_m or ud_m:
        pct = re.sub(r"[^\d]", "", str(progress_pct)) or "50"
        out.append(
            '        <div class="c-unlock">\n'
            f"          <h3>{render_inline(ut_m.group(1).strip() if ut_m else '学习进度')}</h3>\n"
            f'          <div class="c-progress"><i style="width:{pct}%"></i></div>\n'
            f"          <p>{render_inline(ud_m.group(1).strip() if ud_m else '')}</p>\n"
            "        </div>"
        )

    out.append("      </article>")
    return "\n".join(out)


def render_sources(title: str, content: str) -> str:
    out = ['      <article class="c-card">', f'        <h2 id="sources">{render_inline(title)}</h2>']
    group_matches = list(re.finditer(r"(?m)^-\s+\*\*(.+?)\*\*：\s*$", content))
    for i, gm in enumerate(group_matches):
        gtitle = gm.group(1).strip()
        start = gm.end()
        end = group_matches[i + 1].start() if i + 1 < len(group_matches) else len(content)
        gbody = content[start:end].strip()
        out.append(f"        <h3>{render_inline(gtitle)}</h3>")

        if "课程互链" in gtitle:
            links: list[str] = []
            for ln in gbody.splitlines():
                m_bt = re.match(r"^\s*-\s+`([^`]+)`\s*[—–-]\s*(.+)$", ln)
                m_md = re.match(r"^\s*-\s+\[([^\]]+)\]\(([^)\s]+)\)(?:\s*[—–-]\s*(.+))?$", ln)
                if m_bt:
                    links.append(f'<a href="{esc(m_bt.group(1).strip())}">{render_inline(m_bt.group(2).strip())}</a>')
                elif m_md:
                    links.append(f'<a href="{esc(m_md.group(2).strip())}">{render_inline(m_md.group(1).strip())}</a>')
            if links:
                out.append("        <p>" + " · ".join(links) + "</p>")
        else:
            for ln in gbody.splitlines():
                m = re.match(r"^\s*-\s+(.+?)\s+[—–-]\s+(.+)$", ln)
                if m:
                    out.append(f"        <p>{render_inline(m.group(1).strip())}<br>{render_inline(m.group(2).strip())}</p>")
                elif ln.strip().startswith("- "):
                    out.append(f"        <p>{render_inline(ln.strip()[2:].strip())}</p>")

    out.append("      </article>")
    return "\n".join(out)


def render_bottom(meta: dict[str, object], content: str, course_dir: Path) -> str:
    out: list[str] = []

    # Chips from draft + auto-appended standard navigation chips (de-duplicated by base target)
    chips: list[tuple[str, str]] = []
    seen_targets: set[str] = set()
    for ln in content.splitlines():
        cm = re.match(r"^\s*-\s+`(.+?)\s*->\s*([^\s`]+)`\s*$", ln)
        if cm:
            label, href = cm.group(1).strip(), cm.group(2).strip()
            chips.append((label, href))
            seen_targets.add(href.split("#", 1)[0])

    prev_file = str(meta.get("prev_lesson_file", "") or "").strip()
    if prev_file.lower() in ("none", "null", "无"):
        prev_file = ""
    prev_title = str(meta.get("prev_lesson_title", "") or "上一课").strip()
    chap_anc = str(meta.get("chapter_anchor", ""))
    syl_rel, syl_exists = get_syllabus_rel(course_dir)
    ref_pages = discover_reference_pages(course_dir)

    # Auto-append standard navigation chips if not already provided by draft
    if prev_file and prev_file not in seen_targets:
        short_prev = prev_title.split("：", 1)[-1].strip() if "：" in prev_title else prev_title
        chips.append((f"上一课：{short_prev}", prev_file))
        seen_targets.add(prev_file)
    has_any_ref_chip = any(t.startswith("../reference/") for t in seen_targets)
    if not has_any_ref_chip and ref_pages:
        label, href, _ = ref_pages[0]
        chips.append((label, href))
        seen_targets.add(href)
    if syl_rel not in seen_targets and syl_exists:
        syl_href = f"{syl_rel}#{chap_anc}" if chap_anc else syl_rel
        chips.append(("课程大纲", syl_href))
        seen_targets.add(syl_rel)

    if chips:
        chips_html = [
            f'          <a class="c-chip" href="{esc(href)}"><span class="dot"></span>{esc(label)}</a>'
            for label, href in chips
        ]
        out.append(
            '      <section class="c-more">\n'
            "        <h3>一手资料与课程互链</h3>\n"
            '        <div class="c-chips">\n'
            + "\n".join(chips_html)
            + "\n        </div>\n"
            "      </section>"
        )

    # Ask
    ask_m = re.search(r"(?m)^-\s+\*\*结尾理解自检提问（ask）\*\*：(.+)$", content)
    if ask_m:
        out.append(f'      <div class="ask"><strong>自检追问：</strong>{render_inline(ask_m.group(1).strip())}</div>')

    # Nav
    syl_chap_href = f"{syl_rel}#{chap_anc}" if chap_anc else syl_rel
    next_hint = str(meta.get("next_lesson_hint", "下一课（待制作）"))
    next_nav_href = str(meta.get("next_lesson_file", "")).strip() or syl_chap_href
    prev_nav_slot = (
        f'        <a href="{esc(prev_file)}">← {esc(prev_title)}</a>'
        if prev_file
        else '        <span class="disabled">← 本课为开篇首课</span>'
    )
    out.append(
        '      <nav class="lesson-nav" aria-label="上下课导航">\n'
        f"{prev_nav_slot}\n"
        f'        <a href="{esc(syl_chap_href)}">返回课程大纲</a>\n'
        f'        <a href="{esc(next_nav_href)}">{esc(next_hint)} →</a>\n'
        "      </nav>"
    )

    # Footer
    foot_m = re.search(r"(?m)^-\s+\*\*页脚依据（lesson-foot）\*\*：(.+)$", content)
    foot_note = foot_m.group(1).strip() if foot_m else ""
    lesson_no = str(meta.get("lesson_number", ""))
    chap_ref = str(meta.get("chapter_ref", ""))
    out.append(
        f'      <footer class="lesson-foot">Lesson {esc(lesson_no)} · {esc(chap_ref)} · MyStyle classic · {render_inline(foot_note)}</footer>'
    )
    return "\n".join(out)


def discover_reference_pages(course_dir: Path) -> list[tuple[str, str, bool]]:
    """Return [(short_label, rel_href, is_glossary)] for any HTML files in `<course>/reference/`."""
    ref_dir = course_dir / "reference"
    if not ref_dir.exists():
        return []
    glossaries: list[tuple[str, str, bool]] = []
    others: list[tuple[str, str, bool]] = []
    for rf in sorted(ref_dir.glob("*.html")):
        raw = rf.read_text(encoding="utf-8", errors="replace")
        is_gloss = "glossary" in rf.name.lower() or "glossary-list" in raw
        rel = f"../reference/{rf.name}"
        if is_gloss:
            glossaries.append(("术语速查", rel, True))
        else:
            full_t = extract_title(raw, rf.stem)
            short_t = re.split(r"\s*[·—|：:]\s*", full_t, maxsplit=1)[0].strip() or rf.stem
            if len(short_t) > 14:
                short_t = short_t[:13] + "…"
            others.append((short_t, rel, False))
    return glossaries + others


def get_syllabus_rel(course_dir: Path) -> tuple[str, bool]:
    syl = find_syllabus(course_dir)
    if syl:
        return f"../{syl.name}", True
    return "../大纲.html", False


def build_topbar_extra_links(course_dir: Path) -> str:
    links = [
        f'      <a href="{esc(href)}">{esc(label)}</a>'
        for label, href, _ in discover_reference_pages(course_dir)[:3]
    ]
    return ("\n" + "\n".join(links)) if links else ""


def render_html(
    draft_path: Path,
    palette: str | None = None,
    font: str | None = None,
    bg: str | None = None,
    brand: str | None = None,
) -> tuple[str, dict[str, object]]:
    global _ACTIVE_LESSONS_DIR
    raw = draft_path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(raw)
    sections = split_h2_sections(body)
    course_dir = draft_path.parent.parent if draft_path.parent.name == ".handoff" else draft_path.parent
    cfg = load_course_config(course_dir)
    resolved_palette = palette or str(cfg.get("palette") or "indigo")
    resolved_font = font or str(cfg.get("font") or "xingkai")
    resolved_bg = bg if bg is not None else str(cfg.get("bg") if "bg" in cfg else "paperboat")
    resolved_brand = brand or str(meta.get("brand") or cfg.get("brand") or f"{course_dir.name} · 由浅入深")
    prev_lessons_dir = _ACTIVE_LESSONS_DIR
    _ACTIVE_LESSONS_DIR = course_dir / "lessons"
    try:
        return _render_html_body(
            meta, sections, course_dir, resolved_palette, resolved_font, resolved_bg, resolved_brand
        )
    finally:
        _ACTIVE_LESSONS_DIR = prev_lessons_dir


def _render_html_body(
    meta: dict[str, object],
    sections: list[tuple[str, str]],
    course_dir: Path,
    palette: str,
    font: str,
    bg: str,
    brand: str | None,
) -> tuple[str, dict[str, object]]:
    if not brand:
        brand = str(meta.get("brand") or (f"{course_dir.name} · 由浅入深"))
    extra_nav = build_topbar_extra_links(course_dir)
    syl_rel, _ = get_syllabus_rel(course_dir)
    chap_anc_val = str(meta.get("chapter_anchor", "")).strip()
    phase_anc_val = str(meta.get("phase_anchor", "")).strip()
    syl_chap_link = f"{syl_rel}#{chap_anc_val}" if chap_anc_val else syl_rel
    syl_phase_link = f"{syl_rel}#{phase_anc_val}" if phase_anc_val else syl_rel

    svg_counter = [0]
    lab_counter = [0]
    quiz_count = 0
    non_lab_tables = 0
    cards: list[str] = []
    bottom_html = ""

    for idx, (stitle, scontent) in enumerate(sections, 1):
        if re.search(r"同步建议", stitle):
            continue
        if re.search(r"底部组件内容", stitle):
            bottom_html = render_bottom(meta, scontent, course_dir)
            continue
        if idx == 1:
            cards.append(render_warmup(stitle, scontent))
        elif re.search(r"检索练习|自测", stitle):
            html_part, q_cnt = render_practice(stitle, scontent)
            quiz_count += q_cnt
            cards.append(html_part)
        elif re.search(r"间隔复习", stitle):
            cards.append(render_review(stitle, scontent, str(meta.get("chapter_progress_pct", "50"))))
        elif re.search(r"一手资料", stitle):
            cards.append(render_sources(stitle, scontent))
        else:
            prev_labs = lab_counter[0]
            card_html = render_core_section(idx, stitle, scontent, svg_counter, lab_counter)
            if lab_counter[0] == prev_labs:
                non_lab_tables += len(re.findall(r'<div class="table-wrap">', card_html))
            cards.append(card_html)

    has_quiz = quiz_count > 0
    chap_ref = str(meta.get("chapter_ref", ""))
    topbar_pos = chap_ref.split("：")[0].strip() if "：" in chap_ref else chap_ref
    raw_stats = meta.get("stats")
    if isinstance(raw_stats, list) and raw_stats:
        stats_list = [str(s) for s in raw_stats]
    else:
        stats_list = []
        if lab_counter[0] > 0:
            stats_list.append(f"{lab_counter[0]} 条分步推演")
        if quiz_count > 0:
            stats_list.append(f"{quiz_count} 道即时自测")
        if non_lab_tables > 0:
            stats_list.append(f"{non_lab_tables} 张核心对照表")
        elif svg_counter[0] > 0:
            stats_list.append(f"{svg_counter[0]} 张原理图示")
        if len(stats_list) < 3 and svg_counter[0] > 0 and f"{svg_counter[0]} 张原理图示" not in stats_list:
            stats_list.append(f"{svg_counter[0]} 张原理图示")
    stats_html = "\n".join(f"          <span>{esc(s)}</span>" for s in stats_list)

    scripts: list[str] = []
    if bg and bg != "none":
        scripts.append('  <script src="../assets/my-style/backgrounds.js"></script>')
    scripts.append('  <script src="../assets/my-style/toc.js"></script>')
    if lab_counter[0] > 0:
        scripts.append('  <script src="../assets/timeline-lab.js"></script>')
    if has_quiz:
        scripts.append('  <script src="../assets/my-style/quiz.js"></script>')

    doodle_tag = f'  <svg id="doodles" data-bg="{esc(bg)}" aria-hidden="true"></svg>\n' if bg and bg != "none" else ""

    prev_top_file = str(meta.get("prev_lesson_file", "") or "").strip()
    if prev_top_file.lower() in ("none", "null", "无"):
        prev_top_file = ""
    prev_top_link = f'\n      <a href="{esc(prev_top_file)}">上一课</a>' if prev_top_file else ""

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="description" content="{esc(str(meta.get('description', '')))}">
  <title>{esc(str(meta.get('title', '')))}</title>
  <link rel="stylesheet" href="../assets/my-style/base.css">
  <link rel="stylesheet" href="../assets/my-style/concept.css">
  <link rel="stylesheet" href="../assets/my-style/handdrawn.css">
  <link rel="stylesheet" href="../assets/my-style/course-integration.css">
</head>
<body data-palette="{esc(palette)}" data-font="{esc(font)}">
{doodle_tag}
  <div class="topbar">
    <a class="topbar-brand" href="{esc(syl_rel)}">{esc(brand)}</a>
    <nav class="topbar-links" aria-label="课程导航">
      <span class="topbar-pos">{esc(topbar_pos)}</span>{prev_top_link}{extra_nav}
      <a href="{esc(syl_chap_link)}">课程大纲</a>
    </nav>
  </div>

  <div class="c-band">
    <div class="c-crumbs">
      <a href="{esc(syl_rel)}">课程地图</a><span class="sep">/</span>
      <a href="{esc(syl_phase_link)}">{esc(str(meta.get('phase_name', '')))}</a><span class="sep">/</span>
      <span class="here">{esc(str(meta.get('crumb_current', '')))}</span>
    </div>
  </div>

  <div class="page">
    <header class="c-hero">
      <div class="c-tile">{esc(str(meta.get('tile_text', '')))}</div>
      <div class="c-hero-text">
        <p class="eyebrow">{esc(str(meta.get('eyebrow', '')))}</p>
        <h1>{esc(str(meta.get('h1_line1', '')))}<br>{esc(str(meta.get('h1_line2', '')))}</h1>
        <div class="c-belong">属于 <a class="c-track-chip" href="{esc(syl_chap_link)}">{esc(chap_ref)}</a></div>
        <div class="c-stats">
{stats_html}
        </div>
      </div>
    </header>

    <nav class="toc" data-toc data-toc-title="本课路径" data-toc-scope=".c-card > h2"></nav>

    <main>
{chr(10).join(cards)}

{bottom_html}
    </main>
  </div>

{chr(10).join(scripts)}
</body>
</html>
"""
    info = {
        "lesson_number": meta.get("lesson_number"),
        "slug": meta.get("slug"),
        "cards": len(cards),
        "svg_slots": svg_counter[0],
        "timeline_labs": lab_counter[0],
        "has_quiz": has_quiz,
    }
    return doc, info


def main() -> int:
    parser = argparse.ArgumentParser(description="Render a validated Markdown draft into MyStyle HTML.")
    parser.add_argument("draft", help="Path to `<course>/.handoff/<lesson>-draft.md`")
    parser.add_argument("-o", "--output", default=None, help="Output HTML path (defaults to `<course>/lessons/<lesson>-<slug>.html`)")
    parser.add_argument("--palette", default=None, help="MyStyle palette (defaults to course.json or indigo)")
    parser.add_argument("--font", default=None, help="MyStyle font (defaults to course.json or xingkai)")
    parser.add_argument("--bg", default=None, help="MyStyle margin background (defaults to course.json or paperboat)")
    parser.add_argument("--brand", default=None, help="Topbar brand (defaults to frontmatter/course.json)")
    args = parser.parse_args()

    draft_path = Path(args.draft).resolve()
    doc, info = render_html(
        draft_path=draft_path,
        palette=args.palette,
        font=args.font,
        bg=args.bg,
        brand=args.brand,
    )

    if args.output:
        out_path = Path(args.output).resolve()
    else:
        course_dir = draft_path.parent.parent if draft_path.parent.name == ".handoff" else draft_path.parent
        out_path = course_dir / "lessons" / f"{info['lesson_number']}-{info['slug']}.html"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    info["output_path"] = str(out_path)
    info["output_bytes"] = out_path.stat().st_size
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
