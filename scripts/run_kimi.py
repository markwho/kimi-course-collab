#!/usr/bin/env python3
"""
run_kimi.py — Streaming, low-noise wrapper around the official local `kimi` CLI (v3.0).

Features:
- Physically isolates `SKILL.md`: exposes ONLY `references/` and `scripts/` via
  `--add-dir` so Kimi cannot accidentally read or recursively trigger Stage 2/3.
- Real-time streaming log output: immediately truncates/initializes `<lesson>-kimi.log`
  at startup and flushes every line as Kimi runs, preventing stale-log misreads.
- `--remake` safety net: archives any lingering `<lesson>-draft.md` to `<lesson>-draft.prev.md`
  before spawning Kimi so `Write` creates a fresh file with zero read-before-overwrite conflict.
- Zero-duplication Chinese prompt pointing strictly to `stage1-guide.md`, `<lesson>-brief.md`,
  and `<lesson>-context.md` (with graceful fallback to `AGENTS.md` + `course-index.md`).
- Captures `session_...` into `<lesson>-session.txt` and auto-falls back to a fresh session
  if `-S <sessionId>` fails during review mode.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path


def find_kimi() -> str:
    exe = shutil.which("kimi")
    if not exe:
        raise FileNotFoundError(
            "Could not find `kimi` CLI on PATH. Ensure Kimi Code CLI is installed and accessible."
        )
    return exe


def extract_session_id(text: str) -> str | None:
    m = re.search(r"To resume this session:\s*kimi\s+-\w+\s+(session_[A-Za-z0-9_-]+)", text)
    if m:
        return m.group(1)
    matches = re.findall(r"\bsession_[A-Za-z0-9_-]{8,}\b", text)
    return matches[-1] if matches else None


def build_prompt(
    mode: str,
    course: str,
    lesson: str,
    has_context_pack: bool,
    has_course_index: bool,
    guide_path: str | None,
    validator_path: str | None,
    draft_is_empty: bool = True,
) -> str:
    course_norm = course.replace("\\", "/").rstrip("/")
    brief = f"{course_norm}/.handoff/{lesson}-brief.md"
    context_pack = f"{course_norm}/.handoff/{lesson}-context.md"
    draft = f"{course_norm}/.handoff/{lesson}-draft.md"
    review = f"{course_norm}/.handoff/{lesson}-review.md"
    course_index = f"{course_norm}/.handoff/course-index.md"
    agents = f"{course_norm}/AGENTS.md"

    guide = guide_path.replace("\\", "/") if guide_path else "stage1-guide.md"
    val = validator_path.replace("\\", "/") if validator_path else "validate_draft.py"

    if mode == "draft":
        if has_context_pack:
            inputs = f"{guide}、{brief}、{context_pack}"
        else:
            idx = f"、{course_index}" if has_course_index else ""
            inputs = f"{guide}、{agents}、{brief}{idx}"
        write_hint = (
            f"目标草稿 {draft} 当前不存在，请直接 Write 新建（勿先 Glob/Read 探测）。"
            if draft_is_empty
            else f"写入目标草稿 {draft}。"
        )
        return (
            "你仅负责阶段 1 纯 Markdown 讲义出稿，禁止调用任何编排类 Skill。"
            f"请一轮并行读取 {inputs}（已含全部必要上下文，勿散读其他项目文件），严格以 {guide} 为唯一规范执行；"
            f"{write_hint}"
            f"完成后按指南直接运行 python \"{val}\" \"{draft}\" 校验并按需局部修净，最后用 3-4 行中文汇报结束。"
        )

    return (
        "你仅负责阶段 1 讲义局部返修，禁止调用任何编排类 Skill。"
        f"请读取 {review}，对照 {guide} 对 {draft} 逐条局部修改（禁改其他文件），"
        f"完成后直接运行 python \"{val}\" \"{draft}\" 修净至 0 errors、0 warnings 并用 3-4 行中文汇报。"
    )


def run_once_streaming(
    kimi_exe: str,
    prompt: str,
    add_dirs: list[str],
    log_path: Path,
    header_note: str,
    append_log: bool = False,
    session_id: str | None = None,
    model: str | None = None,
    cwd: str | None = None,
    timeout: int | None = None,
) -> tuple[int, str, float, bool]:
    cmd = [kimi_exe, "--output-format", "text"]
    if session_id:
        cmd.extend(["-S", session_id])
    if model:
        cmd.extend(["-m", model])
    for d in add_dirs:
        cmd.extend(["--add-dir", d])
    cmd.extend(["-p", prompt])

    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")

    chunks: list[str] = []
    file_mode = "a" if append_log else "w"
    t0 = time.monotonic()
    timed_out = False

    with log_path.open(file_mode, encoding="utf-8", errors="replace") as log_fp:
        log_fp.write(header_note + "\n")
        log_fp.flush()

        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
        timer: threading.Timer | None = None
        if timeout and timeout > 0:
            def _on_timeout() -> None:
                nonlocal timed_out
                timed_out = True
                if os.name == "nt":
                    try:
                        subprocess.run(
                            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=5,
                        )
                    except Exception:
                        pass
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except OSError:
                        pass

            timer = threading.Timer(timeout, _on_timeout)
            timer.daemon = True
            timer.start()

        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                chunks.append(line)
                log_fp.write(line)
                log_fp.flush()
            proc.wait()
        finally:
            if timer is not None:
                timer.cancel()

        if timed_out:
            note = f"\n# [run_kimi v3.2] TIMED OUT after {timeout}s and terminated process.\n"
            chunks.append(note)
            log_fp.write(note)
            log_fp.flush()

    elapsed = round(time.monotonic() - t0, 1)
    exit_code = 124 if timed_out else proc.returncode
    return exit_code, "".join(chunks), elapsed, timed_out


def tail_lines(text: str, count: int = 8) -> list[str]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[-count:]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Kimi CLI with real-time streaming log, SKILL.md isolation, remake archival, and session capture."
    )
    parser.add_argument("--course", required=True, help="Course directory path (e.g. Raft)")
    parser.add_argument("--lesson", required=True, help="4-digit lesson number (e.g. 0024)")
    parser.add_argument("--mode", choices=["draft", "review"], default="draft")
    parser.add_argument("--remake", action="store_true", help="Archive existing draft to .prev.md before running draft mode")
    parser.add_argument("--session", default=None, help="Explicit Kimi session ID (optional)")
    parser.add_argument("--model", default=None, help="Optional Kimi model alias")
    parser.add_argument(
        "--skill-dir",
        default=str(Path(__file__).resolve().parent.parent),
        help="Path to kimi-course-collab skill directory (only references/ and scripts/ are exposed)",
    )
    parser.add_argument("--cwd", default=None, help="Working directory for running kimi")
    parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="Optional hard timeout in seconds (terminates stuck CLI process with exit code 124)",
    )
    args = parser.parse_args()

    course_path = Path(args.course)
    handoff_dir = course_path / ".handoff"
    handoff_dir.mkdir(parents=True, exist_ok=True)
    (course_path / ".sources").mkdir(parents=True, exist_ok=True)

    draft_path = handoff_dir / f"{args.lesson}-draft.md"
    context_pack_path = handoff_dir / f"{args.lesson}-context.md"
    session_file = handoff_dir / f"{args.lesson}-session.txt"
    course_index_path = handoff_dir / "course-index.md"
    log_path = handoff_dir / (
        f"{args.lesson}-kimi.log" if args.mode == "draft" else f"{args.lesson}-kimi-review.log"
    )

    archived_prev_draft: str | None = None
    if args.mode == "draft" and args.remake and draft_path.exists():
        backup_path = handoff_dir / f"{args.lesson}-draft.prev.md"
        shutil.move(str(draft_path), str(backup_path))
        archived_prev_draft = str(backup_path)

    skill_dir = Path(args.skill_dir).resolve()
    refs_dir = skill_dir / "references"
    scripts_dir = skill_dir / "scripts"
    guide_file = refs_dir / "stage1-guide.md"
    if not guide_file.exists():
        guide_file = refs_dir / "draft-template.md"
    validator_file = scripts_dir / "validate_draft.py"

    # Expose ONLY references/ and scripts/ — physically hide SKILL.md from Kimi!
    add_dirs: list[str] = []
    if refs_dir.exists():
        add_dirs.append(str(refs_dir))
    if scripts_dir.exists():
        add_dirs.append(str(scripts_dir))

    session_to_use: str | None = None
    if args.mode == "review":
        if args.session:
            session_to_use = args.session.strip()
        elif session_file.exists():
            saved = session_file.read_text(encoding="utf-8").strip()
            if saved:
                session_to_use = saved

    prompt = build_prompt(
        mode=args.mode,
        course=args.course,
        lesson=args.lesson,
        has_context_pack=context_pack_path.exists(),
        has_course_index=course_index_path.exists(),
        guide_path=str(guide_file) if guide_file.exists() else None,
        validator_path=str(validator_file) if validator_file.exists() else None,
        draft_is_empty=not draft_path.exists(),
    )

    kimi_exe = find_kimi()
    started_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    header = (
        f"# [run_kimi v3.2] mode={args.mode} lesson={args.lesson} "
        f"started={started_at} session={session_to_use or 'fresh'}"
        + (f" timeout={args.timeout}s" if args.timeout else "")
    )

    used_fallback = False
    code, raw_output, elapsed, timed_out = run_once_streaming(
        kimi_exe=kimi_exe,
        prompt=prompt,
        add_dirs=add_dirs,
        log_path=log_path,
        header_note=header,
        append_log=False,
        session_id=session_to_use,
        model=args.model,
        cwd=args.cwd,
        timeout=args.timeout,
    )

    # Fallback if `-S <session_id>` failed in review mode (skip fallback on timeout)
    if args.mode == "review" and session_to_use and code != 0 and not timed_out:
        used_fallback = True
        fb_header = f"\n=== RESUME (-S {session_to_use}) FAILED (exit={code}); FALLBACK FRESH SESSION ==="
        code2, raw_output2, elapsed2, timed_out2 = run_once_streaming(
            kimi_exe=kimi_exe,
            prompt=prompt,
            add_dirs=add_dirs,
            log_path=log_path,
            header_note=fb_header,
            append_log=True,
            session_id=None,
            model=args.model,
            cwd=args.cwd,
            timeout=args.timeout,
        )
        raw_output = raw_output + "\n" + raw_output2
        code = code2
        elapsed = round(elapsed + elapsed2, 1)
        timed_out = timed_out or timed_out2

    new_session = extract_session_id(raw_output) or session_to_use
    if new_session:
        session_file.write_text(new_session + "\n", encoding="utf-8")

    summary = {
        "status": "ok" if (code == 0 and draft_path.exists() and not timed_out) else "error",
        "mode": args.mode,
        "exit_code": code,
        "timed_out": timed_out,
        "elapsed_seconds": elapsed,
        "session_id": new_session,
        "resumed_session": bool(session_to_use and not used_fallback),
        "used_fallback_fresh_session": used_fallback,
        "used_context_pack": context_pack_path.exists(),
        "archived_prev_draft": archived_prev_draft,
        "draft_path": str(draft_path),
        "draft_exists": draft_path.exists(),
        "draft_bytes": draft_path.stat().st_size if draft_path.exists() else 0,
        "log_path": str(log_path),
        "log_bytes": log_path.stat().st_size if log_path.exists() else 0,
        "summary_tail": tail_lines(raw_output, 8),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["status"] == "ok" else (code or 1)


if __name__ == "__main__":
    sys.exit(main())
