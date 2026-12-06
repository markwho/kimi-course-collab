#!/usr/bin/env python3
"""
validate_lesson.py — Fast, zero-dependency post-render verifier for final MyStyle
HTML lesson files (`<course>/lessons/<lesson>-<slug>.html`), v3.0.

Checks:
1. MyStyle `<body>` attributes (`data-palette`, `data-font`) & `#doodles` background.
2. Zero leftover `SVG_SLOT` / `data-svg-slot` placeholders & zero stray Markdown `**`.
3. Figure SVG XML well-formedness, palette semantic classes, and static geometry audit
   (viewBox bounds, text width vs enclosing `<rect>` width, vertical text crowding).
4. All local `href`/`src` links and target `#anchor` existence.
5. MyStyle CSS load order (`base.css -> concept.css -> handdrawn.css`).
6. Quiz JSON validity, option balance, and answer rotation.
7. Timeline Labs structure & `lab-lab-` double-prefix check.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from export_course_index import load_course_config


FONT_SIZE_BY_CLASS = {
    "svg-title": 12.5,
    "svg-text": 11.5,
    "svg-small": 10.5,
}
NARROW_ASCII = set("il1.,:;' ()[]|/-`!tfrI")


def estimate_text_width(text: str, font_size: float) -> float:
    total = 0.0
    for ch in text:
        code = ord(ch)
        if (
            0x4E00 <= code <= 0x9FFF
            or 0x3000 <= code <= 0x303F
            or 0xFF00 <= code <= 0xFFEF
            or 0x2018 <= code <= 0x2026
        ):
            total += 1.0 * font_size
        elif ch in NARROW_ASCII:
            total += 0.38 * font_size
        else:
            total += 0.62 * font_size
    return total


def parse_float(val: str | None, default: float | None = None) -> float | None:
    if val is None:
        return default
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)", str(val))
    return float(m.group(1)) if m else default


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def check_svg_geometry(
    svg_idx: int, svg_full: str, errors: list[str], warnings: list[str]
) -> dict[str, int]:
    """Perform static XML & geometry checks on a single inline `<svg>`."""
    metrics = {"rects": 0, "texts": 0, "geo_warnings": 0}
    try:
        root = ET.fromstring(svg_full)
    except ET.ParseError as exc:
        errors.append(f"Figure SVG #{svg_idx} XML parse error: {exc}")
        return metrics

    vb_str = root.attrib.get("viewBox", "")
    vb_parts = [parse_float(p) for p in re.split(r"[\s,]+", vb_str.strip()) if p]
    if len(vb_parts) != 4 or any(p is None for p in vb_parts):
        errors.append(f"Figure SVG #{svg_idx} has missing or invalid viewBox=`{vb_str}`.")
        return metrics
    vb_x, vb_y, vb_w, vb_h = [float(p) for p in vb_parts]  # type: ignore[arg-type]

    # Collect rects & text elements (ignore <defs> and transformed subtrees where absolute coords differ)
    rects: list[tuple[float, float, float, float, float]] = []  # (x, y, w, h, area)
    texts: list[dict[str, object]] = []

    def walk(elem: ET.Element, dx: float = 0.0, dy: float = 0.0, transformed: bool = False) -> None:
        tag = strip_ns(elem.tag).lower()
        if tag in ("defs", "marker", "clippath", "mask"):
            return
        tr = elem.attrib.get("transform", "")
        cur_dx, cur_dy, cur_tr = dx, dy, transformed
        if tr:
            tm = re.fullmatch(
                r"\s*translate\(\s*(-?\d+(?:\.\d+)?)(?:[\s,]+(-?\d+(?:\.\d+)?))?\s*\)\s*", tr
            )
            if tm:
                cur_dx += float(tm.group(1))
                cur_dy += float(tm.group(2) or 0.0)
            else:
                cur_tr = True

        if not cur_tr:
            if tag == "rect":
                rx = parse_float(elem.attrib.get("x"), 0.0)
                ry = parse_float(elem.attrib.get("y"), 0.0)
                rw = parse_float(elem.attrib.get("width"))
                rh = parse_float(elem.attrib.get("height"))
                if rx is not None and ry is not None and rw and rh and rw > 0 and rh > 0:
                    rects.append((rx + cur_dx, ry + cur_dy, rw, rh, rw * rh))
            elif tag == "text":
                tx = parse_float(elem.attrib.get("x"))
                ty = parse_float(elem.attrib.get("y"))
                raw_txt = "".join(elem.itertext()).strip()
                if tx is not None and ty is not None and raw_txt:
                    cls_list = elem.attrib.get("class", "").split()
                    fsize = parse_float(elem.attrib.get("font-size"))
                    if fsize is None:
                        fsize = next((FONT_SIZE_BY_CLASS[c] for c in cls_list if c in FONT_SIZE_BY_CLASS), 11.5)
                    anchor = elem.attrib.get("text-anchor", "start").strip().lower()
                    est_w = estimate_text_width(raw_txt, fsize)
                    abs_x = tx + cur_dx
                    abs_y = ty + cur_dy
                    if anchor == "middle":
                        x_left, x_right = abs_x - est_w / 2.0, abs_x + est_w / 2.0
                    elif anchor == "end":
                        x_left, x_right = abs_x - est_w, abs_x
                    else:
                        x_left, x_right = abs_x, abs_x + est_w
                    texts.append({
                        "text": raw_txt,
                        "x": abs_x,
                        "y": abs_y,
                        "x_left": x_left,
                        "x_right": x_right,
                        "est_w": est_w,
                        "fsize": fsize,
                    })

        for child in elem:
            walk(child, cur_dx, cur_dy, cur_tr)

    walk(root)
    metrics["rects"] = len(rects)
    metrics["texts"] = len(texts)

    # Map each text to its smallest enclosing rect (if any)
    box_texts: dict[int, list[dict[str, object]]] = {}
    for t in texts:
        tx = float(t["x"])
        ty = float(t["y"])
        xl = float(t["x_left"])
        xr = float(t["x_right"])
        fs = float(t["fsize"])
        label = str(t["text"])[:28]

        # 1. ViewBox overflow
        if xl < vb_x - 3 or xr > vb_x + vb_w + 3 or (ty - fs) < vb_y - 3 or ty > vb_y + vb_h + 4:
            errors.append(
                f"Figure SVG #{svg_idx} text `{label}` exceeds viewBox ({vb_x},{vb_y},{vb_w},{vb_h}): "
                f"x=[{xl:.1f},{xr:.1f}], y={ty:.1f}."
            )

        # 2. Smallest enclosing rect overflow
        best_idx: int | None = None
        best_area = float("inf")
        for ridx, (rx, ry, rw, rh, area) in enumerate(rects):
            # Text baseline y should be inside [ry, ry + rh + 2] and anchor x inside [rx, rx + rw]
            if rx <= tx <= rx + rw and ry <= ty <= ry + rh + 2 and area < best_area:
                best_area = area
                best_idx = ridx

        if best_idx is not None:
            rx, ry, rw, rh, _ = rects[best_idx]
            box_texts.setdefault(best_idx, []).append(t)
            # Flag only meaningful horizontal overflow (>2px past box border)
            if xl < rx - 2 or xr > rx + rw + 2:
                metrics["geo_warnings"] += 1
                warnings.append(
                    f"Figure SVG #{svg_idx} text `{label}` (est. {float(t['est_w']):.0f}px) "
                    f"may overflow enclosing rect width {rw:.0f}px (x=[{xl:.1f},{xr:.1f}] vs [{rx:.0f},{rx+rw:.0f}])."
                )

    # 3. Vertical crowding inside same enclosing rect
    for ridx, group in box_texts.items():
        if len(group) < 2:
            continue
        group_sorted = sorted(group, key=lambda item: float(item["y"]))
        for a, b in zip(group_sorted, group_sorted[1:]):
            # Only compare lines whose horizontal projections overlap
            if float(a["x_right"]) <= float(b["x_left"]) or float(b["x_right"]) <= float(a["x_left"]):
                continue
            dy = float(b["y"]) - float(a["y"])
            min_gap = max(float(a["fsize"]), float(b["fsize"])) * 1.15
            if dy < min_gap:
                metrics["geo_warnings"] += 1
                warnings.append(
                    f"Figure SVG #{svg_idx} cramped vertical lines (dy={dy:.1f}px < {min_gap:.1f}px): "
                    f"`{str(a['text'])[:18]}` vs `{str(b['text'])[:18]}`."
                )

    return metrics


def validate_html(
    html_path: Path,
    palette: str | None = None,
    font: str | None = None,
    bg: str | None = None,
) -> tuple[list[str], list[str], dict[str, object]]:
    errors: list[str] = []
    warnings: list[str] = []
    stats: dict[str, object] = {}

    if not html_path.exists():
        return [f"HTML file does not exist: {html_path}"], [], stats

    course_dir = html_path.parent.parent if html_path.parent.name == "lessons" else html_path.parent
    cfg = load_course_config(course_dir)
    palette = palette or str(cfg.get("palette") or "indigo")
    font = font or str(cfg.get("font") or "xingkai")
    bg = bg if bg is not None else str(cfg.get("bg") if "bg" in cfg else "paperboat")
    stats["preset"] = {"palette": palette, "font": font, "bg": bg}

    raw = html_path.read_text(encoding="utf-8")
    lesson_dir = html_path.parent
    stats["bytes"] = len(raw.encode("utf-8"))

    # 1. MyStyle attributes
    body_m = re.search(r"<body\b([^>]*)>", raw)
    if not body_m:
        errors.append("Missing <body> tag.")
    else:
        attrs = body_m.group(1)
        if f'data-palette="{palette}"' not in attrs:
            errors.append(f'<body> missing expected data-palette="{palette}".')
        if f'data-font="{font}"' not in attrs:
            errors.append(f'<body> missing expected data-font="{font}".')

    if bg and bg != "none":
        if 'id="doodles"' not in raw or f'data-bg="{bg}"' not in raw:
            errors.append(f'Missing <svg id="doodles" data-bg="{bg}">.')

    # 2. Ensure zero leftover SVG placeholders & stray Markdown bold markers
    leftover_slots = re.findall(r"SVG_SLOT_\d+|data-svg-slot=", raw)
    if leftover_slots:
        errors.append(f"Found {len(leftover_slots)} unreplaced SVG slot placeholder(s): {leftover_slots[:4]}")

    no_scripts = re.sub(r"<script\b[\s\S]*?</script>", "", raw, flags=re.IGNORECASE)
    no_scripts = re.sub(r"<!--[\s\S]*?-->", "", no_scripts)
    no_scripts = re.sub(r"<(?:code|pre)\b[\s\S]*?</(?:code|pre)>", "", no_scripts, flags=re.IGNORECASE)
    stray_bold = re.findall(r"\*\*[^*\r\n]{2,80}\*\*", no_scripts)
    if stray_bold:
        errors.append(f"Found {len(stray_bold)} unrendered Markdown `**...**` marker(s), e.g. `{stray_bold[0][:30]}`.")

    if 'id="lab-lab-' in raw:
        warnings.append('Found duplicated `id="lab-lab-..."` anchor prefix.')

    # 3. Verify figure SVGs (presence, semantic classes, static geometry)
    figure_svgs = re.findall(r"<figure[^>]*>\s*(<svg\b([^>]*)>([\s\S]*?)</svg>)", raw)
    stats["figure_svgs"] = len(figure_svgs)
    total_svg_texts = 0
    for idx, (svg_full, svg_attrs, svg_inner) in enumerate(figure_svgs, 1):
        if "viewBox=" not in svg_attrs:
            errors.append(f"Figure SVG #{idx} missing viewBox attribute.")
        if "svg-box" not in svg_inner:
            warnings.append(f"Figure SVG #{idx} does not use `.svg-box*` palette-aware semantic classes.")
        geo = check_svg_geometry(idx, svg_full, errors, warnings)
        total_svg_texts += geo["texts"]
    stats["svg_texts_checked"] = total_svg_texts

    # 4. Verify all local href/src links & anchors
    links = re.findall(r'(?:href|src)="([^"]+)"', raw)
    local_checked = 0
    for url in links:
        if url.startswith(("http://", "https://", "mailto:", "data:")):
            continue
        if url.startswith("#"):
            anc = url[1:]
            if f'id="{anc}"' not in raw:
                errors.append(f"Missing in-page anchor: {url}")
            continue
        local_checked += 1
        parts = url.split("#", 1)
        file_part = parts[0]
        anchor = parts[1] if len(parts) > 1 else None
        resolved = (lesson_dir / file_part).resolve()
        if not resolved.exists():
            errors.append(f"Broken local link: {url} -> {resolved}")
        elif anchor:
            target_text = resolved.read_text(encoding="utf-8", errors="replace")
            if f'id="{anchor}"' not in target_text and f"id='{anchor}'" not in target_text:
                errors.append(f"Missing anchor #{anchor} in target: {url}")
    stats["local_links_checked"] = local_checked

    # 5. Verify MyStyle CSS load order
    css_links = [u for u in links if u.endswith(".css")]
    expected_order = ["base.css", "concept.css", "handdrawn.css"]
    positions = [next((i for i, u in enumerate(css_links) if u.endswith(name)), -1) for name in expected_order]
    if any(p == -1 for p in positions):
        errors.append(f"Missing core MyStyle CSS file(s); found: {css_links}")
    elif positions != sorted(positions):
        errors.append(f"Incorrect MyStyle CSS load order; expected base -> concept -> handdrawn, got: {css_links}")

    # 6. Verify Quiz JSON
    quiz_m = re.search(r'<script\s+type="application/json">\s*([\s\S]*?)\s*</script>', raw)
    if quiz_m:
        try:
            quiz_data = json.loads(quiz_m.group(1))
            qs = quiz_data.get("questions", [])
            stats["quiz_questions"] = len(qs)
            answers = []
            for i, q in enumerate(qs, 1):
                opts = q.get("options", [])
                ans = q.get("answer")
                if len(opts) != 4:
                    errors.append(f"Quiz Q{i}: expected 4 options, got {len(opts)}.")
                if not isinstance(ans, int) or not (0 <= ans < len(opts)):
                    errors.append(f"Quiz Q{i}: invalid answer index {ans}.")
                else:
                    answers.append(ans)
                if opts:
                    lens = [len(str(o)) for o in opts]
                    if max(lens) - min(lens) > 12:
                        warnings.append(f"Quiz Q{i}: uneven option lengths {lens}.")
            stats["quiz_answers"] = answers
            if len(answers) >= 4 and len(set(answers)) < 3:
                errors.append(f"Quiz answer distribution unbalanced: {answers}")
        except json.JSONDecodeError as exc:
            errors.append(f"Invalid Quiz JSON: {exc}")
    else:
        warnings.append("No quiz JSON block found.")

    # 7. Verify Timeline Labs
    labs = re.findall(r"data-timeline-lab\b", raw)
    steps = re.findall(r"data-timeline-step\b", raw)
    stats["timeline_labs"] = len(labs)
    stats["timeline_steps"] = len(steps)
    if labs and len(steps) < len(labs) * 2:
        errors.append(f"Found {len(labs)} timeline lab(s) with only {len(steps)} step(s).")

    return errors, warnings, stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate a rendered MyStyle HTML lesson file (incl. SVG geometry).")
    parser.add_argument("html", help="Path to `<course>/lessons/<lesson>-<slug>.html`")
    parser.add_argument("--palette", default=None, help="Expected MyStyle palette (defaults to course.json or indigo)")
    parser.add_argument("--font", default=None, help="Expected MyStyle font (defaults to course.json or xingkai)")
    parser.add_argument("--bg", default=None, help="Expected MyStyle margin bg (defaults to course.json or paperboat)")
    args = parser.parse_args()

    html_path = Path(args.html).resolve()
    errors, warnings, stats = validate_html(
        html_path=html_path,
        palette=args.palette,
        font=args.font,
        bg=args.bg,
    )

    print(f"Lesson: {html_path}")
    print(f"Stats : {stats}")
    for w in warnings:
        print(f"WARN  : {w}")
    for e in errors:
        print(f"ERROR : {e}")
    if errors:
        print(f"FAIL  : {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1
    print(f"PASS  : 0 errors, {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
