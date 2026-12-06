#!/usr/bin/env python3
"""
init_course.py — Cold-start bootstrapper for a brand-new `kimi-course-collab` course (v3.2).

Creates a clean, MyStyle-ready course workspace without overwriting existing files
(unless `--force` is passed):
- Copies bundled `course-integration.css` & `timeline-lab.js` from this skill's `assets/`.
- Copies the 6 core MyStyle assets (`base.css`, `concept.css`, `handdrawn.css`,
  `backgrounds.js`, `toc.js`, `quiz.js`) from the locally installed MyStyle skill
  (auto-discovered across standard skill locations, or via `--mystyle-dir`).
- Writes `course.json`, `MISSION.md`, `RESOURCES.md`, `NOTES.md`, `AGENTS.md`,
  `大纲.html`, `reference/glossary.html`, and `.sources/README.md`.
- Runs `export_course_index.py` so `.handoff/course-index.md` is immediately ready.
"""

from __future__ import annotations

import argparse
import html
import json
import shutil
import sys
from pathlib import Path

from export_course_index import export_index


MYSTYLE_CORE_FILES = (
    "base.css",
    "concept.css",
    "handdrawn.css",
    "backgrounds.js",
    "toc.js",
    "quiz.js",
)


def discover_mystyle_resources(explicit: str | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        p = Path(explicit).expanduser().resolve()
        candidates.extend([p, p / "resources"])
    home = Path.home()
    for rel in (
        ".agents/skills/MyStyle/resources",
        ".agents/skills/my-style/resources",
        ".gemini/config/skills/MyStyle/resources",
        ".gemini/config/skills/my-style/resources",
        ".claude/skills/MyStyle/resources",
        ".claude/skills/my-style/resources",
    ):
        candidates.append(home / rel)

    for cand in candidates:
        if cand.is_dir() and all((cand / fn).is_file() for fn in MYSTYLE_CORE_FILES):
            return cand
    return None


def write_if_needed(path: Path, content: str, force: bool, created: list[str], skipped: list[str]) -> None:
    if path.exists() and not force:
        skipped.append(str(path.name))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    created.append(str(path.name))


def build_syllabus_html(name: str, brand: str, palette: str, font: str, bg: str) -> str:
    esc = html.escape
    doodle = f'  <svg id="doodles" data-bg="{esc(bg)}" aria-hidden="true"></svg>\n' if bg and bg != "none" else ""
    bg_script = '  <script src="assets/my-style/backgrounds.js"></script>\n' if bg and bg != "none" else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="description" content="{esc(name)} 课程大纲：分阶段章节路线、先修依赖、学习结果与完成标准。">
  <title>{esc(name)} 课程大纲</title>
  <link rel="stylesheet" href="assets/my-style/base.css">
  <link rel="stylesheet" href="assets/my-style/concept.css">
  <link rel="stylesheet" href="assets/my-style/handdrawn.css">
  <link rel="stylesheet" href="assets/my-style/course-integration.css">
  <style>
    .syllabus-stats {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 18px 0 24px; }}
    .syllabus-stats > div {{ background: var(--paper-2, #fff); border: 1px solid var(--c-line); border-radius: 12px; padding: 12px 14px; text-align: center; }}
    .syllabus-stats strong {{ display: block; font-size: 1.45rem; color: var(--c-primary); }}
    .syllabus-stats span {{ font-size: 0.85rem; color: var(--ink-soft); }}
    .chapter-card {{ border: 1px solid var(--c-line); border-radius: 14px; padding: 16px 18px; margin: 14px 0; background: var(--paper-2, #fff); }}
    .chapter-heading {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }}
    .chapter-kicker {{ font-size: 0.82rem; color: var(--c-primary); font-weight: 700; }}
    .status-pill {{ font-size: 0.8rem; padding: 2px 10px; border-radius: 999px; border: 1px solid var(--c-line); color: var(--ink-soft); }}
    .status-pill.ready {{ background: var(--c-tint, rgba(99,102,241,.08)); color: var(--c-primary); border-color: var(--c-primary); }}
    .chapter-fields {{ display: grid; gap: 8px; margin: 12px 0; }}
    .chapter-field {{ display: grid; grid-template-columns: 88px 1fr; gap: 10px; }}
    .chapter-field dt {{ font-weight: 700; color: var(--ink-soft); }}
    .chapter-field dd {{ margin: 0; }}
    .chapter-actions {{ margin-top: 12px; display: flex; flex-wrap: wrap; gap: 10px; }}
  </style>
</head>
<body data-palette="{esc(palette)}" data-font="{esc(font)}">
{doodle}  <div class="topbar">
    <a class="topbar-brand" href="大纲.html">{esc(brand)}</a>
    <nav class="topbar-links" aria-label="课程导航">
      <a href="reference/glossary.html">术语速查</a>
      <a href="RESOURCES.md">权威资料</a>
    </nav>
  </div>

  <div class="page">
    <header class="c-hero">
      <div class="c-tile">{esc(name[:2])}</div>
      <div class="c-hero-text">
        <p class="eyebrow">Course Map · Syllabus</p>
        <h1>{esc(name)}<br>课程大纲</h1>
        <p class="c-lead">请在开课前按 MyTeach 原则补全各阶段与章节的学习结果、核心内容与完成标准。</p>
      </div>
    </header>

    <main>
      <div class="syllabus-stats" aria-label="课程概况">
        <div><strong>1</strong><span>渐进阶段</span></div>
        <div><strong>1</strong><span>相互衔接的章节</span></div>
        <div><strong>0</strong><span>已发布学习单元</span></div>
      </div>

      <section class="c-card" id="scope">
        <h2>范围与先修要求</h2>
        <dl class="chapter-fields">
          <div class="chapter-field"><dt>适用环境</dt><dd>待填写（明确基准版本、权威论文或官方文档）。</dd></div>
          <div class="chapter-field"><dt>先修知识</dt><dd>待填写（明确学习者已有基础与不预设的前提）。</dd></div>
          <div class="chapter-field"><dt>不包含</dt><dd>待填写（明确 Out of scope 边界）。</dd></div>
        </dl>
      </section>

      <section class="c-card phase-section" id="phase-1">
        <h2>阶段 1 · 建立基础心智模型</h2>
        <article class="chapter-card" id="chapter-01">
          <div class="chapter-heading">
            <div><span class="chapter-kicker">第 01 章</span><h3>待填写：第一章主题</h3></div>
            <span class="status-pill">待制作</span>
          </div>
          <dl class="chapter-fields">
            <div class="chapter-field"><dt>学习结果</dt><dd>待填写：学完本章后学习者能独立推演或解释什么。</dd></div>
            <div class="chapter-field"><dt>核心内容</dt><dd>待填写：本章必讲的机制与概念清单。</dd></div>
            <div class="chapter-field"><dt>先修章节</dt><dd>无</dd></div>
            <div class="chapter-field"><dt>完成标准</dt><dd>待填写：脱离课件可检验的推演或判断标准。</dd></div>
            <div class="chapter-field"><dt>资料依据</dt><dd>待填写：首选一手官方资料与章节锚点。</dd></div>
          </dl>
          <div class="chapter-actions no-print">
            <!-- UNIT_LINKS_START -->
          </div>
        </article>
      </section>
    </main>
  </div>
{bg_script}</body>
</html>
"""


def build_glossary_html(name: str, brand: str, palette: str, font: str, bg: str) -> str:
    esc = html.escape
    doodle = f'  <svg id="doodles" data-bg="{esc(bg)}" aria-hidden="true"></svg>\n' if bg and bg != "none" else ""
    bg_script = '  <script src="../assets/my-style/backgrounds.js"></script>\n' if bg and bg != "none" else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="description" content="{esc(name)} 课程术语速查表：跨课统一中英文译名与精准定义。">
  <title>{esc(name)} 术语速查</title>
  <link rel="stylesheet" href="../assets/my-style/base.css">
  <link rel="stylesheet" href="../assets/my-style/concept.css">
  <link rel="stylesheet" href="../assets/my-style/handdrawn.css">
  <link rel="stylesheet" href="../assets/my-style/course-integration.css">
  <style>
    .glossary-list {{ display: grid; gap: 10px; margin: 16px 0; }}
    .glossary-list dt {{ font-weight: 700; color: var(--c-primary); margin-top: 8px; }}
    .glossary-list .term-en {{ font-weight: 500; color: var(--ink-soft); font-size: 0.92em; margin-left: 6px; }}
    .glossary-list dd {{ margin: 2px 0 0 0; padding-left: 14px; border-left: 2px solid var(--c-line); }}
  </style>
</head>
<body data-palette="{esc(palette)}" data-font="{esc(font)}">
{doodle}  <div class="topbar">
    <a class="topbar-brand" href="../大纲.html">{esc(brand)}</a>
    <nav class="topbar-links" aria-label="参考文档导航">
      <!-- LESSON_NAV_INSERT -->
      <a href="../大纲.html">课程大纲</a>
      <a href="../RESOURCES.md">权威资料</a>
    </nav>
  </div>

  <div class="page">
    <header class="c-hero">
      <div class="c-tile">术语</div>
      <div class="c-hero-text">
        <p class="eyebrow">Reference · Glossary</p>
        <h1>{esc(name)}<br>术语速查</h1>
        <p class="c-lead">跨课统一中英文译名与精确定义，随每课发布由 <code>sync_stage3.py --apply-glossary</code> 自动追加。</p>
      </div>
    </header>

    <main>
      <section class="c-card" id="glossary">
        <h2>核心术语表</h2>
        <dl class="glossary-list">
        </dl>
      </section>

      <section class="c-card" id="units">
        <h2>回到学习单元</h2>
        <!-- LESSON_LIST_INSERT -->
      </section>
    </main>
  </div>
{bg_script}</body>
</html>
"""


def init_course(
    course_dir: Path,
    name: str | None = None,
    brand: str | None = None,
    palette: str = "indigo",
    font: str = "xingkai",
    bg: str = "paperboat",
    mystyle_dir: str | None = None,
    force: bool = False,
) -> dict[str, object]:
    course_dir = course_dir.resolve()
    course_name = name or course_dir.name
    course_brand = brand or f"{course_name} · 由浅入深"

    for sub in ("lessons", "reference", "learning-records", ".handoff", ".sources", "assets/my-style"):
        (course_dir / sub).mkdir(parents=True, exist_ok=True)

    skill_dir = Path(__file__).resolve().parent.parent
    bundled_copied: list[str] = []
    bundled_missing: list[str] = []
    for src_rel, dst_rel in (
        ("assets/my-style/course-integration.css", "assets/my-style/course-integration.css"),
        ("assets/timeline-lab.js", "assets/timeline-lab.js"),
    ):
        src = skill_dir / src_rel
        dst = course_dir / dst_rel
        if src.is_file():
            if not dst.exists() or force:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                bundled_copied.append(dst_rel)
        else:
            bundled_missing.append(src_rel)

    mystyle_src = discover_mystyle_resources(mystyle_dir)
    mystyle_copied: list[str] = []
    mystyle_missing: list[str] = []
    if mystyle_src:
        for fn in MYSTYLE_CORE_FILES:
            src = mystyle_src / fn
            dst = course_dir / "assets" / "my-style" / fn
            if not dst.exists() or force:
                shutil.copy2(src, dst)
                mystyle_copied.append(f"assets/my-style/{fn}")
    else:
        mystyle_missing = [f"assets/my-style/{fn}" for fn in MYSTYLE_CORE_FILES]

    created: list[str] = []
    skipped: list[str] = []

    course_cfg = {
        "name": course_name,
        "brand": course_brand,
        "palette": palette,
        "font": font,
        "bg": bg,
        "syllabus": "大纲.html",
        "glossary": "reference/glossary.html",
    }
    write_if_needed(
        course_dir / "course.json",
        json.dumps(course_cfg, ensure_ascii=False, indent=2) + "\n",
        force,
        created,
        skipped,
    )

    write_if_needed(
        course_dir / "MISSION.md",
        f"# {course_name} 学习使命\n\n"
        "## Learning Goal\n"
        f"- 帮助学习者由浅入深建立 {course_name} 的核心心智模型，并能脱离课件独立推演关键机制与边界条件。\n\n"
        "## Target Learner\n"
        "- 待补充：学习者现有背景、熟悉的技术栈与希望攻克的薄弱环节。\n\n"
        "## Constraints\n"
        "- 一手权威论文、RFC 或官方文档优先；版本相关特性必须标明版本边界。\n\n"
        "## Out of Scope\n"
        "- 待补充：本课程明确不展开的主题边界。\n",
        force,
        created,
        skipped,
    )

    write_if_needed(
        course_dir / "RESOURCES.md",
        f"# {course_name} 权威一手资料索引\n\n"
        "## Primary Sources\n"
        "- 待补充：`[资料标题](https://...)` — 一句话说明适用章节与版本边界。\n\n"
        "## Wisdom\n"
        "- 遇到关键细节分歧时，以一手规范原文与源码文档为准，不轻信二手博客转述。\n",
        force,
        created,
        skipped,
    )

    write_if_needed(
        course_dir / "NOTES.md",
        f"# {course_name} 教学笔记与跨课 Open Loops\n\n"
        "## 跨课遗留与承诺清单（Open Loops）\n\n"
        "| ID | 状态 | 来源 | 遗留问题 / 跨课承诺 | 计划解决课 | 闭环记录 |\n"
        "| :--- | :---: | :--- | :--- | :--- | :--- |\n"
        "\n"
        "## 历史教学记录\n\n",
        force,
        created,
        skipped,
    )

    write_if_needed(
        course_dir / "AGENTS.md",
        f"# {course_name} 课程专属规则（AGENTS）\n\n"
        "## MyStyle 视觉预设\n"
        f"- 本课默认预设保存在 `course.json`：`palette={palette}`、`font={font}`、`bg={bg}`。\n\n"
        "## 阶段 1 备课红线\n"
        "- 严守 `MISSION.md` 中的 Out of Scope 与本课 `brief.md` 范围锁。\n"
        "- 术语严格对齐 `reference/glossary.html` 既有中英文译名。\n"
        "- 优先使用 `.sources/` 本地已缓存一手原文切片检索。\n",
        force,
        created,
        skipped,
    )

    write_if_needed(
        course_dir / "大纲.html",
        build_syllabus_html(course_name, course_brand, palette, font, bg),
        force,
        created,
        skipped,
    )

    write_if_needed(
        course_dir / "reference" / "glossary.html",
        build_glossary_html(course_name, course_brand, palette, font, bg),
        force,
        created,
        skipped,
    )

    write_if_needed(
        course_dir / ".sources" / "README.md",
        f"# {course_name} 本地一手资料缓存（`.sources/`）\n\n"
        "本目录持久缓存可复用的权威一手资料原文，供跨课本地切片读取，避免重复在线抓取与长页截断。\n\n"
        "## 当前已缓存文件\n\n"
        "| 文件名 | 一手来源 | 适用范围 |\n"
        "| :--- | :--- | :--- |\n",
        force,
        created,
        skipped,
    )

    index_stats = export_index(course_dir, course_dir / ".handoff" / "course-index.md")

    warnings: list[str] = []
    if mystyle_missing:
        warnings.append(
            "MyStyle skill resources not auto-discovered; copy base.css, concept.css, handdrawn.css, "
            "backgrounds.js, toc.js, quiz.js into `<course>/assets/my-style/` or re-run with `--mystyle-dir <path>`."
        )
    if bundled_missing:
        warnings.append(f"Bundled skill assets missing: {bundled_missing}")

    return {
        "status": "ok",
        "course_dir": str(course_dir),
        "course_config": course_cfg,
        "bundled_assets_copied": bundled_copied,
        "mystyle_source": str(mystyle_src) if mystyle_src else None,
        "mystyle_assets_copied": mystyle_copied,
        "files_created": created,
        "files_skipped_existing": skipped,
        "warnings": warnings,
        "index_stats": index_stats,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Initialize a brand-new course workspace for `kimi-course-collab`."
    )
    parser.add_argument("course", help="Target course directory path (created if absent)")
    parser.add_argument("--name", default=None, help="Course display name (defaults to directory name)")
    parser.add_argument("--brand", default=None, help="Topbar brand string (defaults to `<name> · 由浅入深`)")
    parser.add_argument("--palette", default="indigo", help="MyStyle palette (default: indigo)")
    parser.add_argument("--font", default="xingkai", help="MyStyle font (default: xingkai)")
    parser.add_argument("--bg", default="paperboat", help="MyStyle margin background (default: paperboat)")
    parser.add_argument("--mystyle-dir", default=None, help="Explicit path to MyStyle skill or its `resources/` dir")
    parser.add_argument("--force", action="store_true", help="Overwrite existing skeleton files & assets")
    args = parser.parse_args()

    res = init_course(
        course_dir=Path(args.course),
        name=args.name,
        brand=args.brand,
        palette=args.palette,
        font=args.font,
        bg=args.bg,
        mystyle_dir=args.mystyle_dir,
        force=args.force,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
