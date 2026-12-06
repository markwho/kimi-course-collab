# kimi-course-collab

一个面向 **Antigravity + 本地官方 Kimi Code CLI + 零依赖 Python 脚本** 的全自动、低 Token 课程协同生产流水线（**v3.2 · 全周期冷启动闭环版**），深度融合 [MyTeach](https://github.com/markwho/MyTeach) 教学法与 [MyStyle](https://github.com/markwho/MyStyle) 卡片式手绘风格页面渲染。

---

## 核心设计理念

- **职责分离与写权限隔离**：
  - **Kimi（阶段 1）**：仅负责一手权威资料查证与纯 Markdown 讲义撰稿；受写权限白名单限制，且通过目录隔离物理屏蔽 `SKILL.md`，杜绝递归编排与误改全局资产。
  - **确定性 Python 脚本（零第三方依赖）**：接管全部可确定性化的机械工作——上下文切片打包、官方文档清洗与行号索引、流式日志调度、草稿规则与跨课承诺漏登校验、1:1 MyStyle HTML 渲染、阶段 3 幂等账本同步、以及成品链接与 SVG 静态几何越界体检。
  - **Antigravity（总控 · 阶段 0 / 2 / 3）**：专注高价值决策——范围锁与去重锁、深度协议/技术语义审读、色板联动内联 SVG 精绘，以及课程大纲收尾把关。
- **规则单一真相源与双向降耗**：`stage1-guide.md` 为 Kimi 唯一规范源，`prepare_lesson.py` 打包单文件 `<lesson>-context.md`（含智能阈值裁剪、锚点公因式提取、已闭环 Open Loops 单行折叠与 `--remake` 旧稿归档）。
- **100% 跨领域冷启动闭环**：自带 `init_course.py` 一键建课脚手架、`course.json` 课程级视觉预设、内置通用前端组件（`course-integration.css` / `timeline-lab.js`），原生地支持第 `0001` 课零前序冷启动、加餐课号（如 `0012a`）、Open Loops 新建与关闭双闭环，以及 `record_learning.py` ZPD 学习记录反哺。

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
├── assets/                           # 内置通用前端组件（MyStyle 基础 6 文件由 init_course.py 自动复制）
│   ├── my-style/
│   │   └── course-integration.css    # 表格横滚、分步推演显隐与打印展开样式
│   └── timeline-lab.js               # 交互式分步推演前端脚本
├── references/
│   └── stage1-guide.md               # Kimi 阶段 1 唯一指南：MyTeach 准则、防空转骨架纪律、写白名单与模板
└── scripts/
    ├── init_course.py                # 新课冷启动脚手架：一键生成底座文件、course.json 预设与 8 项前端资产
    ├── prepare_lesson.py             # 第 0 步打包器：索引刷新、context.md 切片打包、智能阈值、--remake 归档
    ├── fetch_source.py               # 一手源预抓取器：支持 HTML/远程与本地 PDF/纯文本，带精确 1-based 行号目录存 .sources/
    ├── export_course_index.py        # 全课索引导出器：扫描大纲、课件锚点、细粒度速查库、ZPD、术语与缓存
    ├── run_kimi.py                   # Kimi 流式调度器：隔离 SKILL.md、实时流式写日志、--timeout 熔断与 session 续接
    ├── validate_draft.py             # 草稿校验器：YAML/第 01 课冷启动/纯 Markdown/测验平衡/Open Loops 区间与漏登检测
    ├── render_lesson.py              # MyStyle 渲染器：继承 course.json 预设、第 01 课无冗余导航、裸课链自动转 <a>
    ├── sync_stage3.py                # 阶段 3 账本助手：Open Loops 关旧增新、第 01 课术语表冷启动、大纲漏挂巡检与幂等落账
    ├── validate_lesson.py            # 成品验收器：继承 course.json 预设、本地链接/测验 JSON/残留 Markdown 与 SVG 几何体检
    └── record_learning.py            # MyTeach ZPD 闭环助手：课后一键沉淀学习记录至 learning-records/ 反哺下一课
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
- **首次开新专题**：说 **“用协同流程开一门 `<专题名>` 新课”**（底层通过 `init_course.py` 一键生成 `course.json` 预设、底座文件与前端资产，直接支持从第 `0001` 课冷启动）。
- **制作新课**：说 **“用协同流程制作 `<课程名>` 第 X 课”** 或 **“用协同流程制作下一课”**。
- **全新重制已有旧课**：说 **“用协同流程重新制作第 X 课”**（底层自动启用 `--remake` 归档旧草稿并清空旧日志）。
- **沉淀课后学习记录**：学完一课自测后说 **“记录一下本课的学习反馈”**（调用 `record_learning.py` 写入 `learning-records/`，下节课自动对齐 ZPD）。
