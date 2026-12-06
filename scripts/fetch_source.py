#!/usr/bin/env python3
"""
fetch_source.py — Zero-dependency primary-source fetcher & cleaner for `kimi-course-collab`.

Solves two recurring Stage 1 bottlenecks across ANY course domain:
1. `FetchURL` truncating long official single-page docs (losing trailing `#anchor` sections).
2. Multiple lessons re-fetching the same official docs over and over without caching.

Behavior:
- Plain text / `.md` / `.tex` / `.txt` / `.rst`: stores verbatim with a provenance header
  and a line-number section index.
- HTML official docs: strips `<nav>`, `<script>`, `<style>`, `<footer>`, `<aside>`, `<svg>`,
  preserves `<h1>`–`<h4>` (with original `#id` anchors), paragraphs, lists, tables, and
  code blocks as clean Markdown, and prepends a line-number Table of Contents so Kimi can
  slice-read exact line ranges in 1 call.
- Never overwrites an existing `.sources/` file unless `--overwrite` is explicitly passed.
- Automatically registers the cached file in `<course>/.sources/README.md` and refreshes
  `<course>/.handoff/course-index.md`.
- Strictly respects access/anti-bot boundaries: fails transparently on HTTP 401/403/429
  or CAPTCHA/challenge pages without any bypass attempts.
"""

from __future__ import annotations

import argparse
import datetime
import html
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from export_course_index import export_index


SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "aside", "form", "button", "iframe"}
CHALLENGE_PATTERNS = (
    "cf-browser-verification",
    "cf_chl_opt",
    "g-recaptcha",
    "h-captcha",
    "verify you are human",
    "attention required! | cloudflare",
)


class CleanDocExtractor(HTMLParser):
    """Lightweight HTML -> clean Markdown extractor preserving heading `#id` anchors."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_title = False
        self.page_title = ""
        self.in_pre = False
        self.in_code = False
        self.heading_level: int | None = None
        self.heading_id: str = ""
        self.heading_buf: list[str] = []
        self.buf: list[str] = []
        self.lines: list[str] = []
        self.list_depth = 0
        self.in_table_row = False
        self.table_cells: list[str] = []
        self.cell_buf: list[str] = []
        self.in_cell = False
        self.table_header_done = False

    def _flush_buf(self, prefix: str = "") -> None:
        raw = "".join(self.buf)
        self.buf.clear()
        text = re.sub(r"[ \t\r\n]+", " ", raw).strip()
        if text:
            self.lines.append(f"{prefix}{text}")
            self.lines.append("")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "title" and self.skip_depth == 0:
            self.in_title = True
            return
        if t in SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return

        if t in ("h1", "h2", "h3", "h4"):
            self._flush_buf()
            self.heading_level = int(t[1])
            self.heading_id = attr_map.get("id", "").strip()
            self.heading_buf.clear()
        elif t == "a" and self.heading_level is not None and not self.heading_id:
            aid = (attr_map.get("id") or attr_map.get("name") or "").strip()
            if aid:
                self.heading_id = aid
        elif t == "pre":
            self._flush_buf()
            self.in_pre = True
            self.buf.clear()
        elif t == "code" and not self.in_pre:
            self.in_code = True
            if self.in_cell:
                self.cell_buf.append("`")
            elif self.heading_level is not None:
                self.heading_buf.append("`")
            else:
                self.buf.append("`")
        elif t in ("p", "div", "section", "article", "blockquote"):
            if not self.in_cell and not self.in_pre and self.heading_level is None:
                self._flush_buf()
        elif t == "br":
            if self.in_pre:
                self.buf.append("\n")
            elif self.in_cell:
                self.cell_buf.append(" ")
            else:
                self.buf.append(" ")
        elif t in ("ul", "ol"):
            self._flush_buf()
            self.list_depth += 1
        elif t == "li":
            self._flush_buf()
            indent = "  " * max(0, self.list_depth - 1)
            self.buf.append(f"{indent}- ")
        elif t == "table":
            self._flush_buf()
            self.table_header_done = False
        elif t == "tr":
            self.in_table_row = True
            self.table_cells.clear()
        elif t in ("th", "td"):
            self.in_cell = True
            self.cell_buf.clear()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self.in_title = False
            return
        if t in SKIP_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth > 0:
            return

        if t in ("h1", "h2", "h3", "h4") and self.heading_level is not None:
            htxt = re.sub(r"\s+", " ", "".join(self.heading_buf)).strip()
            if htxt:
                hashes = "#" * self.heading_level
                anc = f" {{#{self.heading_id}}}" if self.heading_id else ""
                self.lines.append(f"{hashes} {htxt}{anc}")
                self.lines.append("")
            self.heading_level = None
            self.heading_id = ""
            self.heading_buf.clear()
        elif t == "pre" and self.in_pre:
            code_txt = "".join(self.buf).strip("\r\n")
            self.buf.clear()
            self.in_pre = False
            if code_txt:
                self.lines.append("```")
                self.lines.extend(code_txt.splitlines())
                self.lines.append("```")
                self.lines.append("")
        elif t == "code" and self.in_code and not self.in_pre:
            self.in_code = False
            if self.in_cell:
                self.cell_buf.append("`")
            elif self.heading_level is not None:
                self.heading_buf.append("`")
            else:
                self.buf.append("`")
        elif t in ("p", "blockquote"):
            if not self.in_cell and not self.in_pre:
                self._flush_buf()
        elif t == "li":
            raw = "".join(self.buf)
            self.buf.clear()
            # Keep leading indent + `- `
            m = re.match(r"^(\s*-\s+)(.*)$", raw, re.DOTALL)
            if m:
                body = re.sub(r"[ \t\r\n]+", " ", m.group(2)).strip()
                if body:
                    self.lines.append(f"{m.group(1)}{body}")
        elif t in ("ul", "ol"):
            self.list_depth = max(0, self.list_depth - 1)
            if self.list_depth == 0:
                self.lines.append("")
        elif t in ("th", "td") and self.in_cell:
            cell = re.sub(r"\s+", " ", "".join(self.cell_buf)).strip().replace("|", "\\|")
            self.table_cells.append(cell)
            self.cell_buf.clear()
            self.in_cell = False
        elif t == "tr" and self.in_table_row:
            self.in_table_row = False
            if self.table_cells:
                self.lines.append("| " + " | ".join(self.table_cells) + " |")
                if not self.table_header_done:
                    self.lines.append("| " + " | ".join(":---" for _ in self.table_cells) + " |")
                    self.table_header_done = True
            self.table_cells.clear()
        elif t == "table":
            self.lines.append("")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.page_title += data
            return
        if self.skip_depth > 0:
            return
        if self.heading_level is not None:
            self.heading_buf.append(data)
        elif self.in_cell:
            self.cell_buf.append(data)
        else:
            self.buf.append(data)

    def finalize(self) -> tuple[str, list[str]]:
        self._flush_buf()
        # Collapse consecutive blank lines
        cleaned: list[str] = []
        prev_blank = False
        for ln in self.lines:
            is_blank = not ln.strip()
            if is_blank and prev_blank:
                continue
            cleaned.append(ln.rstrip())
            prev_blank = is_blank
        return re.sub(r"\s+", " ", self.page_title).strip(), cleaned


def slugify_filename(url: str, ext: str) -> str:
    parsed = urllib.parse.urlparse(url)
    host = re.sub(r"^www\.", "", parsed.netloc).split(":")[0]
    path = parsed.path.strip("/")
    parts = [p for p in [host] + path.split("/") if p]
    raw = "-".join(parts[-3:]) if len(parts) >= 3 else "-".join(parts)
    raw = re.sub(r"\.(?:html?|php|aspx?)$", "", raw, flags=re.IGNORECASE)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-._").lower() or "source"
    if not safe.endswith(ext):
        safe = f"{safe}{ext}"
    return safe


def extract_plain_headings(lines: list[str]) -> list[tuple[int, str]]:
    """Extract (0-based line index, label) for Markdown or LaTeX headings."""
    hits: list[tuple[int, str]] = []
    for idx, ln in enumerate(lines):
        m_md = re.match(r"^(#{1,4})\s+(.+)$", ln)
        if m_md:
            hits.append((idx, f"{m_md.group(1)} {m_md.group(2).strip()}"))
            continue
        m_tex = re.match(r"^\\(chapter|section|subsection)\*?\{([^}]+)\}", ln)
        if m_tex:
            hits.append((idx, f"{m_tex.group(1)}: {m_tex.group(2).strip()}"))
    return hits


def build_indexed_document(title: str, url: str, body_lines: list[str]) -> tuple[str, int]:
    fetched_date = datetime.date.today().isoformat()
    header_prefix = [
        f"# {title or 'Cached Primary Source'}",
        "",
        f"- **Source URL**: {url}",
        f"- **Fetched Date**: {fetched_date}",
        "",
    ]

    raw_headings = extract_plain_headings(body_lines)
    if not raw_headings:
        full = "\n".join(header_prefix + body_lines).rstrip() + "\n"
        return full, 0

    toc_header = [
        "## 目录与行号索引（供精准切片 Read）",
        "",
    ]
    # Exact 1-based line number of body_lines[0] after header_prefix + toc_header + toc_lines + ["", "---", ""]
    body_start_line = len(header_prefix) + len(toc_header) + len(raw_headings) + 4
    toc_lines = [
        f"- `L{body_start_line + rel_idx}` {label}" for rel_idx, label in raw_headings
    ]
    all_lines = header_prefix + toc_header + toc_lines + ["", "---", ""] + body_lines
    return "\n".join(all_lines).rstrip() + "\n", len(raw_headings)


def register_in_sources_readme(
    course_dir: Path, filename: str, title: str, url: str, note: str, size_kb: float
) -> bool:
    sources_dir = course_dir / ".sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    readme = sources_dir / "README.md"
    row = f"| `{filename}` | [{title or filename}]({url})（{size_kb} KB） | {note or '按需本地切片核对'} |"
    if not readme.exists():
        readme.write_text(
            f"# {course_dir.name} 本地一手资料缓存（`.sources/`）\n\n"
            "本目录持久缓存可复用的权威一手资料原文，供跨课本地切片读取，避免重复在线抓取与长页截断。\n\n"
            "## 当前已缓存文件\n\n"
            "| 文件名 | 一手来源 | 适用范围 |\n"
            "| :--- | :--- | :--- |\n"
            + row + "\n",
            encoding="utf-8",
        )
        return True

    raw = readme.read_text(encoding="utf-8", errors="replace")
    if filename in raw:
        return False

    # Insert right after the last Markdown table row if a table exists
    lines = raw.splitlines()
    last_tbl_idx = -1
    for i, ln in enumerate(lines):
        if ln.strip().startswith("|"):
            last_tbl_idx = i
    if last_tbl_idx >= 0:
        lines.insert(last_tbl_idx + 1, row)
    else:
        lines.extend(["", row])
    readme.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return True


def extract_pdf_to_markdown(raw_bytes: bytes) -> tuple[str | None, list[str], str]:
    """Extract PDF bytes into clean Markdown lines with `## Page N` markers.

    Tries (in order): PyMuPDF (`fitz`), `pypdf` / `PyPDF2`, then `pdftotext -raw`.
    Returns `(backend_used, body_lines, error_message)`.
    """
    # 1. PyMuPDF (best reading-order layout for 2-column academic papers)
    try:
        import fitz  # type: ignore

        doc = fitz.open(stream=raw_bytes, filetype="pdf")
        lines: list[str] = []
        for idx, page in enumerate(doc, 1):
            lines.append(f"## Page {idx}")
            lines.append("")
            txt = (page.get_text("text") or "").strip()
            if txt:
                lines.extend(ln.rstrip() for ln in txt.splitlines())
                lines.append("")
        doc.close()
        return "pymupdf", lines, ""
    except ImportError:
        pass
    except Exception as exc:
        return None, [], f"PyMuPDF failed to parse PDF: {exc}"

    # 2. pypdf / PyPDF2
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(io.BytesIO(raw_bytes))
            lines = []
            for idx, page in enumerate(reader.pages, 1):
                lines.append(f"## Page {idx}")
                lines.append("")
                txt = (page.extract_text() or "").strip()
                if txt:
                    lines.extend(ln.rstrip() for ln in txt.splitlines())
                    lines.append("")
            return mod_name, lines, ""
        except ImportError:
            continue
        except Exception as exc:
            return None, [], f"{mod_name} failed to parse PDF: {exc}"

    # 3. CLI `pdftotext -raw`
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                tf.write(raw_bytes)
                tmp_path = Path(tf.name)
            proc = subprocess.run(
                [pdftotext, "-raw", str(tmp_path), "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                pages = proc.stdout.split("\x0c")
                lines = []
                for idx, pg in enumerate(pages, 1):
                    pg_s = pg.strip()
                    if not pg_s:
                        continue
                    lines.append(f"## Page {idx}")
                    lines.append("")
                    lines.extend(ln.rstrip() for ln in pg_s.splitlines())
                    lines.append("")
                return "pdftotext", lines, ""
        except Exception as exc:
            return None, [], f"pdftotext failed: {exc}"
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    return (
        None,
        [],
        "No PDF extractor available (`pymupdf`, `pypdf`, `PyPDF2`, or `pdftotext`). "
        "Install one (e.g. `pip install pypdf` or `pip install pymupdf`) and retry.",
    )


def fetch_and_save(
    course_dir: Path,
    url: str,
    name: str | None = None,
    note: str = "",
    overwrite: bool = False,
    timeout: int = 30,
) -> dict[str, object]:
    sources_dir = course_dir / ".sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    is_local_file = not re.match(r"^https?://", url.strip(), re.IGNORECASE)
    ctype = ""
    if is_local_file:
        local_path = Path(url).expanduser().resolve()
        if not local_path.is_file():
            return {"status": "error", "error": f"Local source file not found: {local_path}", "url": url}
        raw_bytes = local_path.read_bytes()
        url_path_lower = local_path.name.lower()
        display_source = local_path.name
    else:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; CourseCollabSourceFetcher/1.0)",
                "Accept": "text/html,application/pdf,text/plain,text/markdown;q=0.9,*/*;q=0.5",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ctype = resp.headers.get("Content-Type", "").lower()
                raw_bytes = resp.read()
        except urllib.error.HTTPError as exc:
            return {"status": "error", "error": f"HTTP {exc.code}: {exc.reason}", "url": url}
        except Exception as exc:
            return {"status": "error", "error": str(exc), "url": url}
        url_path_lower = urllib.parse.urlparse(url).path.lower()
        display_source = url

    is_pdf = (
        "application/pdf" in ctype
        or url_path_lower.endswith(".pdf")
        or raw_bytes[:5] == b"%PDF-"
    )

    pdf_backend: str | None = None
    if is_pdf:
        default_stem = Path(url_path_lower).stem if is_local_file else slugify_filename(url, ".md")[:-3]
        filename = name or f"{default_stem}.md"
        out_path = sources_dir / filename
        if out_path.exists() and not overwrite:
            return {"status": "exists", "output_path": str(out_path), "message": "File already cached; pass --overwrite to replace."}
        pdf_backend, body_lines, pdf_err = extract_pdf_to_markdown(raw_bytes)
        if not pdf_backend:
            return {"status": "error", "error": pdf_err, "url": display_source}
        title = Path(filename).stem
        final_text, h_cnt = build_indexed_document(title, display_source, body_lines)
    else:
        # Decode cleanly
        charset_m = re.search(r"charset=([A-Za-z0-9_-]+)", ctype)
        enc = charset_m.group(1) if charset_m else "utf-8"
        try:
            text = raw_bytes.decode(enc, errors="replace")
        except LookupError:
            text = raw_bytes.decode("utf-8", errors="replace")

        lower_head = text[:8000].lower()
        if not is_local_file and any(pat in lower_head for pat in CHALLENGE_PATTERNS):
            return {
                "status": "blocked",
                "error": "Target returned an anti-bot or CAPTCHA challenge page; stopped per compliance rules.",
                "url": url,
            }

        is_plain = (
            "text/plain" in ctype
            or "text/markdown" in ctype
            or url_path_lower.endswith((".txt", ".md", ".tex", ".rst"))
        )

        if is_plain:
            ext = Path(url_path_lower).suffix or ".txt"
            filename = name or (Path(url_path_lower).name if is_local_file else slugify_filename(url, ext))
            out_path = sources_dir / filename
            if out_path.exists() and not overwrite:
                return {"status": "exists", "output_path": str(out_path), "message": "File already cached; pass --overwrite to replace."}
            title = Path(filename).stem
            body_lines = text.splitlines()
            if ext in (".md", ".txt"):
                final_text, h_cnt = build_indexed_document(title, display_source, body_lines)
            else:
                final_text = text
                h_cnt = len(extract_plain_headings(body_lines))
        else:
            filename = name or (f"{Path(url_path_lower).stem}.md" if is_local_file else slugify_filename(url, ".md"))
            out_path = sources_dir / filename
            if out_path.exists() and not overwrite:
                return {"status": "exists", "output_path": str(out_path), "message": "File already cached; pass --overwrite to replace."}
            extractor = CleanDocExtractor()
            extractor.feed(text)
            title, body_lines = extractor.finalize()
            final_text, h_cnt = build_indexed_document(title or Path(filename).stem, display_source, body_lines)

    out_path.write_text(final_text, encoding="utf-8")
    size_bytes = out_path.stat().st_size
    size_kb = round(size_bytes / 1024, 1)
    readme_updated = register_in_sources_readme(course_dir, filename, title, display_source, note, size_kb)
    index_stats = export_index(course_dir, course_dir / ".handoff" / "course-index.md")

    res_obj: dict[str, object] = {
        "status": "ok",
        "url": display_source,
        "output_path": str(out_path),
        "bytes": size_bytes,
        "kb": size_kb,
        "lines": len(final_text.splitlines()),
        "headings_indexed": h_cnt,
        "readme_updated": readme_updated,
        "cached_sources_total": index_stats.get("cached_sources"),
    }
    if pdf_backend:
        res_obj["pdf_backend"] = pdf_backend
    return res_obj


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fetch an official primary source URL, clean HTML to indexed Markdown, and cache it into `<course>/.sources/`."
    )
    parser.add_argument("course", help="Course root directory (e.g. Raft, Redis)")
    parser.add_argument("url", help="Official primary source URL or local file path (HTML, PDF, Markdown, .tex, or text)")
    parser.add_argument("--name", default=None, help="Output filename inside `.sources/` (auto-derived if omitted)")
    parser.add_argument("--note", default="", help="Short usage note written to `.sources/README.md`")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite if target filename already exists")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout in seconds")
    args = parser.parse_args()

    res = fetch_and_save(
        course_dir=Path(args.course).resolve(),
        url=args.url,
        name=args.name,
        note=args.note,
        overwrite=args.overwrite,
        timeout=args.timeout,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["status"] in ("ok", "exists") else 1


if __name__ == "__main__":
    sys.exit(main())
