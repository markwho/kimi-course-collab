# kimi-course-collab

一个面向 **Antigravity + 本地官方 Kimi Code CLI + 零依赖 Python 脚本** 的全自动、低 Token 课程协同生产流水线（**v3.1 · 跨领域通用版**），深度融合 [MyTeach](https://github.com/markwho/MyTeach) 教学法与 [MyStyle](https://github.com/markwho/MyStyle) 卡片式手绘风格页面渲染。

---

## 核心设计理念

- **职责分离与写权限隔离**：
  - **Kimi（阶段 1）**：仅负责一手权威资料查证与纯 Markdown 讲义撰稿；受写权限白名单限制，且通过目录隔离物理屏蔽 `SKILL.md`，杜绝递归编排与误改全局资产。
  - **确定性 Python 脚本（零第三方依赖）**：接管全部可确定性化的机械工作——上下文切片打包、官方文档清洗与行号索引、流式日志调度、草稿规则与跨课承诺漏登校验、1:1 MyStyle HTML 渲染、阶段 3 幂等账本同步、以及成品链接与 SVG 静态几何越界体检。
  - **Antigravity（总控 · 阶段 0 / 2 / 3）**：专注高价值决策——范围锁与去重锁、深度协议/技术语义审读、色板联动内联 SVG 精绘，以及课程大纲收尾把关。
- **规则单一真相源与双向降耗**：`stage1-guide.md` 为 Kimi 唯一规范源，`prepare_lesson.py` 打包单文件 `<lesson>-context.md`（含智能阈值裁剪、锚点公因式提取、已闭环 Open Loops 单行折叠与 `--remake` 旧稿归档）。
- **100% 跨领域复用**：不绑定具体学科，自动识别任意课程的 `大纲.html / syllabus.html / index.html / outline.html` 与 `reference/*glossary*.html`，换新专题零修改直接复用。

---

## 安装位置（重要）

**务必安装到 Antigravity 专属全局 Skill 目录**（而非 Kimi CLI 也会扫描的 `~/.agents/skills/`），以保持 `SKILL.md` 对 Kimi 物理隔离：

```bash
git clone https://github.com/markwho/kimi-course-collab.git ~/.gemini/config/skills/kimi-course-collab
```

Windows PowerShell 示例：

```powershell
git clone https://github.com/markwho/kimi-course-collab.git "$HOME\.gemini\config\skills\kimi-course-collab"
```

### 运行前提
- **Antigravity CLI / IDE**
- 本机已安装并登录官方 **`kimi` CLI**（`kimi doctor` 正常）
- **Python 3.10+**（纯标准库，无需 `pip install` 任何第三方依赖）
- 配套教学与样式 Skill（可选但推荐）：[MyTeach](https://github.com/markwho/MyTeach)、[MyStyle](https://github.com/markwho/MyStyle)

---

## 目录结构

```text
kimi-course-collab/
├── SKILL.md                          # Antigravity 总控入口：冷启动指南、4 步执行卡片、极简派单/回炉模板
├── README.md                         # 项目说明与安装文档
├── .gitignore
├── references/
│   └── stage1-guide.md               # Kimi 阶段 1 唯一指南：MyTeach 准则、防空转骨架纪律、写白名单与模板
└── scripts/
    ├── prepare_lesson.py             # 第 0 步打包器：索引刷新、context.md 切片打包、智能阈值、--remake 归档
    ├── fetch_source.py               # 一手源预抓取器：洗净 HTML 官方文档并生成顶部精确 1-based 行号目录存 .sources/
    ├── export_course_index.py        # 全课索引导出器：扫描大纲、课件锚点、参考页、ZPD 学习记录、术语与缓存
    ├── run_kimi.py                   # Kimi 流式调度器：隔离 SKILL.md、实时流式写日志、session 捕获与回炉降级
    ├── validate_draft.py             # 草稿校验器：YAML/纯 Markdown/测验平衡/本地锚点/Open Loops 区间与漏登检测
    ├── render_lesson.py              # MyStyle 渲染器：确定性生成 HTML、自动发现参考页与大纲、裸课链自动转 <a>
    ├── sync_stage3.py                # 阶段 3 账本助手：Open Loops 逾期巡检、--dry-run 预览与 --apply-all 幂等落账
    └── validate_lesson.py            # 成品验收器：MyStyle 属性/CSS 顺序/本地链接/测验 JSON/残留 Markdown 与 SVG 几何体检
```

---

## 四步协同流水线

```mermaid
flowchart LR
  S0["第 0 步 · prepare_lesson.py<br/>切片打包 context.md + 范围锁 brief.md"] --> S1["第 1 步 · run_kimi.py<br/>Kimi 流式备课与 Markdown 出稿"]
  S1 --> S2["第 2 步 · validate_draft.py<br/>脚本校验 + Antigravity 语义质检"]
  S2 -. "阻塞缺陷（≤1 次）" .-> S1
  S2 --> S3["第 3 步 · render_lesson.py + SVG<br/>sync_stage3.py 落账 + validate_lesson.py 验收"]
```

---

## 日常使用方式

在 Antigravity 对话中直接用自然语言触发：
- **首次开新专题**：先用 MyTeach 建好 5 个课程底座文件（`MISSION.md`、`RESOURCES.md`、`大纲.html` / `syllabus.html`、`NOTES.md`、`AGENTS.md`）。
- **制作新课**：说 **“用协同流程制作 `<课程名>` 第 X 课”** 或 **“用协同流程制作下一课”**。
- **全新重制已有旧课**：说 **“用协同流程重新制作第 X 课”**（底层自动启用 `--remake` 归档旧草稿并清空旧日志）。
