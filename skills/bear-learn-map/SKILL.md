---
name: bear-learn-map
description: >-
  把一个概念、机制或原理图讲成可点击的知识地图：核心概念、相关概念、几条深入路径，并给出下一步选项，可多轮追问。适用于“带我搞懂X”“X和Y什么关系”“看懂这张图”“图遍历学习”，或 explain how X works / walk me through this diagram。一句话查词、文献版图（bear-map/bear-onboard）、给问题起名（bear-concept）不适用。
license: MIT
metadata:
  author: "熊言熊语"
  version: "1.2.1"
---

# 图遍历学习（知识地图）

把一个陌生概念、复杂机制或原理图，讲成一张可以点开的知识地图：**核心概念 → 相关概念 → 几条深入路径 → 回扣结论**，用户每次选一个节点继续往下学。

## 先判断要不要用

- 一句话能答完的查词、翻译、明确操作：直接答，不画图。
- 要系统文献调研、研究版图、入门阅读清单：建议用 `bear-map` / `bear-onboard`。
- 说不出名字的现象、要给问题起名或改提示词：建议用 `bear-concept`。
- 其余“想搞懂一个东西 / 看懂一张图”的请求：用本 Skill。

## 语言与用词

- 回答、图上文字与用户语言一致；中文回答里关键术语首次出现时括号注明英文。
- 对用户说话不要出现内部字段名（`bfs`、`lanes`、`delta` 等）。他们只看到：核心概念、相关概念、深入路径、第 N 步、回扣。

## 第 1 轮

1. **判断输入类型**
   - 概念 / 机制（`mode: "concept"`）：术语、原理、“X 与 Y 的关系”。
   - 读图（`mode: "figure"`）：用户附了通路图、框图、流程图。先说清图例、坐标、单位、箭头方向和用户关注区域；每个节点必标 `source: "figure"`（图上有的）或 `"model"`（补充解释），看不清的图元先如实说明。
2. **选规模**（一张图最多 20 个节点）：精简 ≤10（相关 3 + 路径 2 条）；**标准 ≤16（默认：相关 4 + 路径 3 条各 3 步）**；深入 ≤20（仅复杂机制或用户明确要求）。
3. **写内容**（字段见 [references/subgraph-schema.md](references/subgraph-schema.md)）：
   - 核心概念：规范名称、准确定义、适用条件，必要时 1 句类比并写明类比失效的边界。
   - 相关概念 3–6 个：写清关系（前提、上位、特例、对照、应用、干扰…）。对照类关系设 `directed: false`。
   - 深入路径 2–4 条，每条逐步展开到能直接回答原问题的依据（公式变量与单位、激励与约束、实验对照与偏倚等）。
   - 回扣：路径能自然回到核心概念或在分支间交汇时才写，没有就留空，不凑。
   - 用户带着具体问题来时，在正文给出有前提边界的直接回答。
4. **核验标注与查证配额**：已有材料优先；联网查证单轮最多 **2 次**检索、总耗时不超过 **25 秒**，超时或未查到一手出处即停搜并继续出图。没在本次会话查证的具体数字、年份、临床指标、经验判断，正文行内标 `[模型知识·待核验]`（英文 `[Model knowledge, unverified]`），并写入该节点 `unverified_claims`；可推导的公式不用标。
5. **生成（禁止在当前工作目录创建 `./graph.json` 或 `./delta.json`）**：优先用标准输入 `--stdin`（或临时文件 `/tmp/bgt-<slug>-r1.json` 配 `--clean-input`）：
   ```bash
   python3 "<skill_dir>/scripts/render_subgraph.py" --stdin --lint <<'JSON'
   ...
   JSON
   python3 "<skill_dir>/scripts/render_subgraph.py" --stdin [--out-dir DIR] --outline <<'JSON'
   ...
   JSON
   ```
   脚本写出 `<slug>-traverse.html`（地图 + 详情 + 下一步卡片，可离线打开）和 `.svg`，并打印文字大纲。`--lint` 报错先改载荷再继续。
6. **交付**：正文 600–900 字讲清主线并直接回答原问题（不要逐节点复述卡片），附 `--outline` 大纲和文件链接；不要输出与主题无关的固定流程图或生图提示词。先交付结果，再给选项（见 [references/hosts.md](references/hosts.md)，读当前宿主那一节即可）。

## 第 2 轮及以后（用户选了某个节点）

用户通过选项、编号 `[1]..[4]` 或直接说出节点继续时：

1. 不重复开场定义。先用 1 句话说明这个节点在整张图中的位置，再只围绕它补 ≤6 个新节点（局部相关概念 + 往下 2–3 步）。
2. 自由提问对不上已有节点：挂到最相近的节点；实在没有，作为当前焦点的新增相关概念。
3. 写增量 JSON（不写进工作区），先做合并预演 `--lint --merge`，再合并并渲染：
   ```bash
   python3 "<skill_dir>/scripts/render_subgraph.py" --stdin --lint --merge latest <<'JSON'
   ...
   JSON
   python3 "<skill_dir>/scripts/render_subgraph.py" --stdin --merge latest --outline <<'JSON'
   ...
   JSON
   ```
   `latest` 指向当前工作区最近一次生成的图；也可传 `<slug>` 或上一轮 `graph.json` 路径。同一 `delta_id` 重跑安全（内容冲突会报错）；`base_round` 不一致会被拒绝。若已全部展开完毕不想继续追问，设 `"terminal": true` 并省略或置空 `next_hops`。
4. 默认输出**聚焦视图**（顶部显示学习路径，当前节点居中，新增卡片带“新增”标记），页面右上角有“聚焦视图 / 完整图谱”切换按钮（纯 CSS，不依赖脚本，也不跳转页面，沙箱预览里同样可用）。只需交付 `<slug>-traverse.html` 一个链接；`<slug>-overview.html` 内容相同，只是默认打开完整图谱。
5. 最后的 JSON 里 `next_hops`、`new_node_ids`、`path` 可直接用来写下一步选项和路径提示。

## 交付前自检

- 实际打开 HTML/SVG 截图查看：文字不截断、不重叠，深色模式可读。可用 `python3 "<skill_dir>/scripts/check_layout.py" <html> --png out.png` 自动检查（需本机 Chrome/Edge，无浏览器时跳过并依赖脚本内建几何门禁）。
- 图里的解释与正文不互相矛盾；非终止轮 `next_hops` 严格 2–4 个，中文标题 ≤12 个汉字、英文 ≤5 词。
- 无终端或只读环境：跳过脚本，直接给正文、缩进大纲、`--mermaid` 图和 `[1]..[N]` 编号选项。
