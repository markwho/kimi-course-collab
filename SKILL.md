---
name: kimi-course-collab
description: >-
  Orchestrate an automated, low-token 3-stage course lesson generation pipeline
  (v3.2) combining local Kimi Code CLI (single-guide MyTeach drafting over a
  pre-sliced context pack) with deterministic Python scripts (init_course cold-start
  scaffolder with course.json presets & bundled assets, prepare_lesson context packer
  with smart thresholding & remake archiving, HTML/PDF fetch_source, streaming run_kimi
  with SKILL.md isolation & timeout watchdog, Lesson-01-safe draft/HTML validators
  with SVG geometry checks, MyStyle HTML renderer, sync_stage3 ledger applier, and
  record_learning ZPD loop recorder) and Antigravity (scope lock, semantic QA, inline
  SVG crafting, and ledger sync). Use when the user asks to bootstrap a new course or
  produce/remake a lesson with Kimi collaboration, says "用协同流程制作第X课",
  "重新制作第X课", "让Kimi配合写一课", "用协同流程开新课", or "Kimi协同出课".
---

# Kimi + Antigravity 课程协同流水线（v3.2 · 全周期冷启动闭环版）

本 Skill 位于 Antigravity 专属全局目录 `$HOME/.gemini/config/skills/kimi-course-collab/`（`run_kimi.py` 仅向 Kimi 暴露 `references/` 与 `scripts/`，物理隔离 `SKILL.md`）。

> 配套文件（均在当前 Skill 目录下）：
> - Kimi 阶段 1 唯一指南：[references/stage1-guide.md](./references/stage1-guide.md)（融合 MyTeach 准则、防空转骨架纪律、标准模板与校验口径）
> - 内置通用前端组件：[assets/my-style/course-integration.css](./assets/my-style/course-integration.css)、[assets/timeline-lab.js](./assets/timeline-lab.js)
> - 新课冷启动脚手架：[scripts/init_course.py](./scripts/init_course.py)（一键建底座、`course.json` 预设与 8 项前端资产）
> - 一键上下文打包器：[scripts/prepare_lesson.py](./scripts/prepare_lesson.py)（含索引刷新、切片打包、重制归档与预填 JSON）
> - 一手文档预抓取器：[scripts/fetch_source.py](./scripts/fetch_source.py)（可选：预抓 HTML / 远程或本地 PDF / 纯文本生成带行号目录的 `.sources/` 缓存）
> - Kimi 流式调度器：[scripts/run_kimi.py](./scripts/run_kimi.py)（实时写日志、清空旧日志、`--remake` 兜底、`--timeout` 熔断与 session 续接）
> - 草稿校验 / 渲染 / 账本同步 / 成品验收 / ZPD 记录：[scripts/validate_draft.py](./scripts/validate_draft.py)、[scripts/render_lesson.py](./scripts/render_lesson.py)、[scripts/sync_stage3.py](./scripts/sync_stage3.py)、[scripts/validate_lesson.py](./scripts/validate_lesson.py)、[scripts/record_learning.py](./scripts/record_learning.py)

---

## 0. 新课冷启动衔接（从零开新专题时）

1. 在沙箱内运行一键建课脚手架（自动复制本 Skill 内置的 2 个通用组件 + 本机 MyStyle 的 6 个核心资产，生成 `course.json`、`MISSION.md`、`RESOURCES.md`、`NOTES.md`、`AGENTS.md`、`大纲.html`、`reference/glossary.html` 与初始索引；已存在文件默认跳过不覆盖）：
   ```powershell
   python "$HOME/.gemini/config/skills/kimi-course-collab/scripts/init_course.py" "<course>" --name "<课程名>" --palette indigo --font xingkai --bg paperboat
   ```
   > 若 MyStyle 安装在非默认位置，追加 `--mystyle-dir "<path-to-MyStyle/resources>"`。
2. 按 MyTeach 与学习者共同补全 `MISSION.md`、`RESOURCES.md` 与 `大纲.html`（含 `#phase-*` / `#chapter-*` 锚点）后，直接切入下方 4 步闭环从第 `0001` 课开始生产（第 `0001` 课自动免填 `prev_lesson_file` 与旧课互链）。

---

## 1. 四步全自动执行清单

> 提示：命令中的 `$HOME/.gemini/config/skills/kimi-course-collab` 在 Windows PowerShell 5.1 及 macOS/Linux bash/zsh 双引号内均可原生展开。

### 第 0 步：一键打包上下文 + 写 ~20 行纯范围锁任务单（沙箱内）
1. *(可选：若本课及后续课共用某份超长官方文档或 PDF 论文且尚未缓存，可运行 `fetch_source.py "<course>" "<url-or-local-pdf>" --name <file>.md --note "..."` 生成带行号目录的 `.sources/` 洁净缓存；抓取外网 URL 时使用 `BypassSandbox: true`，转换本地 PDF 在沙箱内即可。)*
2. 运行 0.1 秒上下文打包器（自动刷新 `course-index.md`、生成单文件 `<lesson>-context.md`、输出预填元数据 JSON；支持 `0001` 或加餐课号 `0012a`；重制已有课务必加 `--remake`）：
   ```powershell
   python "$HOME/.gemini/config/skills/kimi-course-collab/scripts/prepare_lesson.py" "<course>" --lesson <lesson> --chapter <chapter-XX> [--progress 50] [--remake] [--prev 00YY-xxx.html] [--next 00ZZ-xxx.html]
   ```
3. 依据脚本输出的预填 JSON 与目标章要求，按下方**极简派单模板**写入 `<course>/.handoff/<lesson>-brief.md`（只填预填元数据、范围锁、去重锁、目标 Open Loops 与补充要求；**不要重复粘贴规章、白名单或模板**）。

### 第 1 步：流式启动 Kimi 出稿（`BypassSandbox: true`，`WaitMsBeforeAsync: 5000`，`NotificationTimeoutSeconds: 300`）
```powershell
python "$HOME/.gemini/config/skills/kimi-course-collab/scripts/run_kimi.py" --course "<course>" --lesson <lesson> --mode draft [--remake] [--timeout 600]
```
> 日志实时流式写入 `<course>/.handoff/<lesson>-kimi.log`（启动即截断旧日志）；若超时唤醒，直接看该文件末尾即可实时掌握进度。

### 第 2 步：脚本校验 + 深度语义质检（最多回炉 1 次）
1. 沙箱内运行草稿校验器并核查写权限白名单（除 `<lesson>-draft.md` 与可能新增到 `.sources/` 的原始文件外未改动其他文件）：
   ```powershell
   python "$HOME/.gemini/config/skills/kimi-course-collab/scripts/validate_draft.py" "<course>/.handoff/<lesson>-draft.md"
   ```
2. 聚焦**高价值 AI 语义审读**（机械格式已交给脚本）：
   - 协议/技术严谨性与状态转移前后自洽（数值、索引、任期、节点角色无笔误跳步）；
   - MyTeach ZPD 贴合度与术语一致性；
   - **防重复审查**（未换字母重讲旧课经典反例）与目标 Open Loops 全覆盖；
   - 图示说明清晰可绘。
3. **若有阻塞性缺陷** → 按下方回炉模板写 `<course>/.handoff/<lesson>-review.md`，执行自动回炉（最多 1 次，`BypassSandbox: true`）：
   ```powershell
   python "$HOME/.gemini/config/skills/kimi-course-collab/scripts/run_kimi.py" --course "<course>" --lesson <lesson> --mode review [--timeout 450]
   ```
   若仅有极少量笔误或措辞微调，直接局部 `edit_file` 修净即可，无需回炉。

### 第 3 步：确定性渲染 + 精绘 SVG + 辅助同步 + 几何验收（全部沙箱内）
1. **1 秒渲染主体 HTML**（自动继承 `<course>/course.json` 预设，无 `course.json` 时默认 `indigo / xingkai / paperboat`，亦可显式传参覆盖）：
   ```powershell
   python "$HOME/.gemini/config/skills/kimi-course-collab/scripts/render_lesson.py" "<course>/.handoff/<lesson>-draft.md"
   ```
2. **局部 `edit_file` 精绘内联 SVG**：替换所有 `SVG_SLOT`，使用色板联动语义类（`.svg-box*` / `.svg-line` / `.svg-dash` / `.svg-title` / `.svg-small`），清除占位标记。
3. **运行阶段 3 账本辅助脚本**（先 `--dry-run` 预览，确认无误再落盘；自动更新上一课导航、闭环旧 `[x]` 并追加新 `[ ]` Open Loops、写入 `NOTES.md` / `RESOURCES.md` / `reference/*glossary*.html`、检查 `大纲.html` 漏挂与 `.sources/README.md` 漏登并刷新索引）：
   ```powershell
   python "$HOME/.gemini/config/skills/kimi-course-collab/scripts/sync_stage3.py" "<course>" --lesson <lesson> --apply-all --dry-run
   python "$HOME/.gemini/config/skills/kimi-course-collab/scripts/sync_stage3.py" "<course>" --lesson <lesson> --apply-all
   ```
   随后按输出中的 `syllabus_check` 人工精准更新大纲（章节状态、单元卡片文案与收官导航）及可能漏登的 `.sources/README.md`，若有改动再跑一次 `export_course_index.py "<course>"`。
4. **成品 HTML + SVG 几何一键验收**（同样自动继承 `course.json` 预设）：
   ```powershell
   python "$HOME/.gemini/config/skills/kimi-course-collab/scripts/validate_lesson.py" "<course>/lessons/<lesson>-<slug>.html"
   ```
   确认 `PASS : 0 errors, 0 warning(s)`（含本地链接/锚点、测验 JSON、残留 Markdown 与 SVG 文本框宽/行距几何体检）。
5. **简洁交付与 ZPD 闭环**：默认不自动打开浏览器；汇报成品路径、Kimi 耗时与新增缓存、账本同步项及验收结果。待学习者完成本课自测或答疑后，可调用以下命令沉淀学习记录反哺下一课 ZPD：
   ```powershell
   python "$HOME/.gemini/config/skills/kimi-course-collab/scripts/record_learning.py" "<course>" --lesson <lesson> --topic "<本课主题>" --score "5/6" --mastered "..." --weak "..." --implications "..."
   ```

---

## 2. 极简派单与回炉模板（不再重复粘贴规章）

### 阶段 1 任务单：`<course>/.handoff/<lesson>-brief.md`（保持 ~20–25 行）
```markdown
# 备课与讲义出稿任务单（Lesson <lesson>）

## 预填元数据（直接照搬进草稿 YAML）
- `lesson_number`: `"<lesson>"`
- `slug`: `"<optional-fixed-slug>"`
- `chapter_anchor`: `"<chapter_anchor>"`
- `phase_name`: `"<phase_name>"`
- `phase_anchor`: `"<phase_anchor>"`
- `prev_lesson_file`: `"<prev_lesson_file 或第 01 课留空>"`
- `prev_lesson_title`: `"<prev_lesson_title 或第 01 课留空>"`
- `next_lesson_file`: `"<optional-if-published>"`
- `chapter_progress_pct`: `<50 或 100>`

## 范围锁与去重锁
- **所属章节与篇幅**：<如：第 12 章上篇，进度 50%>
- **本课必须覆盖**：<核心机制与可检验完成标准>
- **本课明确不覆盖**：<留给下篇或超范围内容，严禁提前抓取其长文档>
- **严禁重讲的旧课（去重锁）**：<仅允许 1–2 句 + `#anchor` 回链的旧课内容>
- **本课 Open Loops**：<目标 ID 或交棒说明>

## 补充要求（如有）
- <无，或具体要求；重制课时标明“全新重制，勿读取旧草稿/旧 HTML”>
```

### 阶段 2 回炉清单：`<course>/.handoff/<lesson>-review.md`
```markdown
# 讲义草稿质检修改清单（Lesson <lesson>）

请基于 `<course>/.handoff/<lesson>-draft.md` 逐条局部修复以下问题并覆盖保存（严禁改其他文件）：

## 必须修复的问题
1. **[区块 / 类别]**：<具体缺陷与修复要求>

## 保持不变的部分
除上述问题外保留原稿其余内容、推演数据与一手出处。修完直接跑 `validate_draft.py` 至 `0 errors, 0 warnings`。
```

---

## 3. 硬约束
- **合规调用**：仅经 `run_kimi.py` 调用本机官方 `kimi` CLI，严禁凭证抽取或反代。
- **单一资产真相源**：HTML/CSS/JS 与全局账本由 Antigravity 独占维护，绝不覆盖项目既有非 MyStyle 样式（如 `assets/course.css`）。
- **范围锁防越界**：已划给下篇的主题，阶段 1 严禁提前抓取其长文档。
- **交互习惯**：默认不自动打开浏览器预览生成页面，除非用户明确要求。
