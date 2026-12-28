# bear-learn-map · 图遍历学习

[![Bear Learn Map 把一个问题展开成一张地图](https://kaopubear.top/bear-learn-map/assets/cover.jpg)](https://kaopubear.top/bear-learn-map/)

**[访问官网](https://kaopubear.top/bear-learn-map/) · [试读知识地图](https://kaopubear.top/bear-learn-map/#explore) · [观看三支实录](https://kaopubear.top/bear-learn-map/#films) · [安装技能](#install-guide)**

把一个概念、机制或原理图交给 AI，得到一张可点击的知识地图。先看核心概念和它与其他概念的关系，再挑一个分支继续问。每次追问都会在原图上补充节点，生成的单文件 HTML 可以离线阅读，也兼容无脚本沙箱。

![License](https://img.shields.io/badge/license-MIT-blue?style=flat-square)
![Agent Skills](https://img.shields.io/badge/Agent%20Skills-4%20Hosts-222222?style=flat-square)

## 先看三个例子

不需要安装就能打开下面的地图。试着点一个节点，在图下方查看详情，点击「复制追问」后回到已安装技能的 AI 对话中继续提问。

| 从哪个问题开始 | 看 DSH 实录 | 直接打开 |
| :--- | :--- | :--- |
| 为什么 KV Cache 能加快生成，却更占显存？ | [从问题到知识地图 · 约 21 秒](https://kaopubear.top/bear-learn-map/#film-cache) | [第一轮地图](https://kaopubear.top/bear-learn-map/maps/cache.html) |
| 选中「算清显存账单」后，怎样沿用前一轮的地图？ | [沿着一个节点追问 · 约 19 秒](https://kaopubear.top/bear-learn-map/#film-memory) | [在聚焦视图和完整图谱间切换](https://kaopubear.top/bear-learn-map/maps/memory.html) |
| A 和 B 附近，哪边的山坡更陡？ | [读懂一张等高线图 · 约 19 秒](https://kaopubear.top/bear-learn-map/#film-slope) | [查看原图](https://kaopubear.top/bear-learn-map/maps/contours.png) · [打开读图结果](https://kaopubear.top/bear-learn-map/maps/slope.html) |

三支短片取自 DeepSeek Harness 实测，已剪去生成时的等待过程。公开地图经文字和计算校订，保留原有节点关系。显存示例采用假设配置，给出的是键和值的理论存储量。可对照 [Hugging Face 缓存说明](https://huggingface.co/docs/transformers/en/cache_explanation) 理解计算原理。

---

## 一、功能特点

普通文字解释或放射状思维导图，很难同时看清“周围有哪些相关概念”和“原理如何一步步展开”。本 Skill 把它们放进同一张图：

- **核心概念**（顶部深色大卡片）：准确定义、适用条件，必要时 1 句类比并标明类比失效的边界；
- **相关概念**（核心两侧）：前提、对照、应用、干扰因素，连线上写清关系，精确表达有向、反向与双向对照；
- **深入路径**（下方彩色分栏）：按“第 1、2、3 步”往下讲，直接回答你的问题；多条路径共用的概念会标“与路径 N 共用”；
- **渐进详情与智能追问**：卡片正面保留精炼要点，点击展开可查看关键节点的推导、算例或边界（`detail`），并自动基于相邻边关系生成有针对性的追问；
- **读图原图对照、坐标热区与 PDF 单页抽图**：传入通路图、框图、流程图时标明每个节点对应的原图位置（`source_ref`），支持可选 `0–100` 百分比坐标锚点/区域框（`pin`）实现“原图编号热区 ↔ 图谱节点”双向点击高亮；支持 `--image` 嵌入本地位图（`> 2 MB` Retina 高清截图自动缩放到 `<= 1600px`）、`--pdf <file.pdf> [--page N] [--crop x1,y1,x2,y2]` 直接从本地论文/课件 PDF 抽图嵌入，以及可选 `--grid-preview` 生成零外边距 `0–100%` 刻度参考图辅助多栏/密集原理图精准落点；
- **单文件持续迭代、伴随详情栏、轮次轨迹与一键笔记/SVG 导出**：每个主题默认维护唯一 `<slug>.html` 原地迭代（不产生多份 `-r1..-rN.html` 碎片；需分轮快照时可显式加 `--keep-history`），宽屏自带右侧吸顶详情栏、窄屏点击即弹底部悬浮详情抽屉；第 2 轮起内嵌纯 CSS“聚焦视图 / 完整图谱”切换与历史轮次子图（点顶部「轮次轨迹」一键回看任意轮次，完结轮支持零节点 `{"terminal": true}` 收尾并默认展示完整图谱），自带一键「复制笔记」（结构化 Markdown）与「下载 SVG」（CLI 亦支持 `--export-md`），禁用脚本也可通过卡片锚点直达底部全节点 `<details>` 折叠卡片；
- **单次生成与深浅色自适应**：`--report` 一次完成校验、防重叠门禁、渲染与大纲输出，支持结构紧凑格式 `compact-1`（实测省约 25%–35% 模型输出 token），全程仅依赖 Python 3.9+ 标准库。

---

## 二、快速开始：怎么调用

安装完成后，**不需要手动运行任何 Python 命令**（图谱生成脚本会由 AI 在后台自动调用）。直接在对应工具的对话框中输入指令即可：

### 1. 显式命令调用（明确指定使用本技能）

| 运行环境 | 输入命令示例 |
| :--- | :--- |
| **DeepSeek Harness (DSH)** | 输入框输入 `/` 从下拉菜单选择，或直接发送：<br>`/bear-learn-map 解释一下 Transformer KV Cache` |
| **Claude Code** | `/bear-learn-map 解释一下 Transformer KV Cache` |
| **Codex** | `$bear-learn-map 解释一下 Transformer KV Cache` |
| **Antigravity** | CLI 中输入 `/bear-learn-map ...`；桌面端对话框输入：<br>`用 bear-learn-map 讲一下 Transformer KV Cache` |

### 2. 自然语言或贴图直接触发（无需记英文名）

- **学概念 / 机制**：`用图遍历学习帮我深入理解 Transformer 的 KV Cache 为什么省算力却占显存`
- **看图学原理**：（附上图片）`带我看懂这张图，理清各个模块的关系`

### 3. 多轮继续往下学

AI 输出第 1 轮图文结果后，会在末尾弹出 2–4 个分支选项卡片（或 `[1]..[4]` 编号列表）：
- 直接**点击选项卡片**（或回复数字如 `1`），AI 会使用上轮返回的 `merge_handle` 自动合并历史图谱并围绕你选的节点展开下一轮；
- 也可以点击交互式 HTML 图表里的任意节点，复制上下文追问，粘贴到原对话中继续提问。

---

## 三、与 `bear-*` 系列其他技能的分工

| 技能 | 适用任务 | 信息来源与核验方式 |
| :--- | :--- | :--- |
| **`bear-learn-map`** *(本仓库)* | **概念理解、机制拆解与读图学习** | 地图渲染不需要额外的检索 API Key，AI 对话使用宿主已有的模型配置。公式/机制节点要求写清口径单位、成立前提与失效边界；未检索核实的具体数字或经验判断按条标注 `[模型知识·待核验]` |
| `bear-map` / `bear-onboard` | **文献调研版图与领域入门阅读清单** | 检索英文学术数据库，每个节点绑定真实文献 `DOI` 与 `references.bib` |
| `bear-concept` | **从具体问题提炼专业概念与优化提示词** | 提炼跨学科中观概念，并将规则保存至个人记录文件 |

> **开源协议说明**  
> 本仓库与 `bear-concept` 均不依赖特定文献检索服务，采用 **MIT** 协议，方便自由集成至各类开源工具链；`bear-research-skills` 包含专用学术检索脚本与科研报告模板，继续采用 `CC-BY-NC-SA-4.0`。两者同属 **熊言熊语** 开源工具集，定位互补。

---

## 四、多环境兼容与交互方式

脚本 [render_subgraph.py](skills/bear-learn-map/scripts/render_subgraph.py) 仅使用 Python 3.9+ 标准库（无需额外安装依赖包，无需外网 CDN），单次 `--report` 生成静态 `<svg>` 与单文件交互 `.html`：

| 运行环境 | 图表输出方式 | 后续问题选择方式 | 兼容说明 |
| :--- | :--- | :--- | :--- |
| **Antigravity** | 通过 `--out-dir "<artifact_dir>" --report` 直接写盘（避免模型复写整份 HTML），轻量图谱可内嵌展示 | 使用原生 **`ask_question`** 单选卡片（第 2 轮起含固定收尾出口） | 自动跟随系统深浅色，单 `<slug>.html` 多轮原地更新 |
| **DeepSeek Harness (DSH)** | 优先落盘 `./learn-maps/<slug>`，精炼结论 + 唯一 `<slug>.html` 链接，并通过 `present` 交付该 HTML | 先呈现结果与链接，再通过 **`ask_user_question`** 提供选项 | 兼容 `PTC run_code` 分步调用与无脚本锚点跳转 |
| **Claude Code** | 单轮完整输出文本导读、结构大纲与本地 `<slug>.html` 路径 | 可用时通过 **`AskUserQuestion`** 提供键盘选择 | 非交互或受限环境自动转为 `[1]..[4]` 编号列表 |
| **Codex** | 桌面端精炼导读 + 唯一 `<slug>.html` 链接（纯 CLI 附完整 `outline`）；内置 `agents/openai.yaml` | 桌面端优先调用 **`request_user_input_async`** / `request_user_input` 异步弹窗，无弹窗工具时列 `[1]..[4]` | 安装脚本自动软链消除 `$` 菜单双影，通过 `quick_validate.py` 校验 |

---

<a id="install-guide"></a>

## 五、安装方法

### 方式 1：本地脚本一键安装（自动同步至 DSH / Antigravity / Claude Code / Codex）

```bash
git clone --depth 1 --single-branch https://github.com/fei0810/bear-learn-map.git
cd bear-learn-map
python3 -B install_offline.py
```

常用参数：
- 仅安装到指定项目工作区（不修改全局配置）：`python3 -B install_offline.py --workspace "/path/to/your_project"`
- 仅检查安装状态与版本一致性：`python3 -B install_offline.py --verify-only`
- 卸载：`python3 -B install_offline.py --uninstall`

### 方式 2：Skills CLI

```bash
npx skills add fei0810/bear-learn-map
```

---

## 六、开发者本地测试脚本（仅供调试渲染器，日常使用无需手动运行）

官网源码、示例网页与视频保存在本项目的 [gh-pages 分支](https://github.com/fei0810/bear-learn-map/tree/gh-pages)，不参与技能安装。

仓库 `examples/` 目录提供了精简格式 `compact-1` 系统工程（`transformer_kv_cache.json`）、规范 `v1.2` 生物医学多轮扩图（`cfdna_round1.json` + `cfdna_round2_delta.json`）与读图模式（`signal_pathway_figure.json`）示例：

```bash
# 1. 单次 --report 校验并生成 SVG、单文件 HTML 与大纲（无需先跑独立 --lint）
python3 -B skills/bear-learn-map/scripts/render_subgraph.py --stdin --report --out-dir /tmp/bgt_preview < examples/transformer_kv_cache.json

# 2. 演示第 2 轮增量合并更新（使用 merge_handle 或 graph.json 路径）
python3 -B skills/bear-learn-map/scripts/render_subgraph.py examples/cfdna_round1.json --out-dir /tmp/bgt_cfdna --report
python3 -B skills/bear-learn-map/scripts/render_subgraph.py examples/cfdna_round2_delta.json --merge /tmp/bgt_cfdna/graph.json --report

# 3. 读图模式附带原图嵌入示例（可选）
python3 -B skills/bear-learn-map/scripts/render_subgraph.py examples/signal_pathway_figure.json --out-dir /tmp/bgt_fig --report

# 4. 浏览器回归截图与溢出检查（CI / 布局存疑时运行，需本机 Chrome 或 Edge）
python3 -B skills/bear-learn-map/scripts/check_layout.py /tmp/bgt_cfdna/cfdna-early-screening.html --png /tmp/bgt_cfdna/shot.png

# 5. 运行零依赖独立冒烟测试（自动隔离临时目录）
python3 -B skills/bear-learn-map/scripts/smoke_test.py
```
