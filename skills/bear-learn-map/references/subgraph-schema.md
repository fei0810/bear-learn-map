# 图谱数据结构与学科参考

本规范把**图结构（节点与边）**和**页面排版（相关概念与深入路径）**分开：跨路径共用的概念只写一个节点，对照关系可以无方向，没有回扣就留空，并支持多轮合并。

**v1.3 起推荐在对话中直接编写结构紧凑格式 `compact-1`**（约省 25%–35% 输出 token，只省去 `nodes/edges/view` 重复连线记账，**不压缩节点本身的科学解释与 `detail` 深度**，且无损归一化为规范 `v1.2` 落盘）；完整 `v1.2` / `v1.1` 与传统 `delta` 格式保持 100% 向后兼容。

字段名里的 `bfs_ids` / `rel`（= 相关概念）与 `lanes`（= 深入路径）只是数据字段，对用户一律说“相关概念 / 深入路径”。

---

## 1. 推荐结构紧凑格式（`compact-1`）

> **重要防呆提示**：① JSON 字符串内写数学公式请直接使用纯文本与 Unicode 符号（`× ÷ ≈ ≤ ≥ ≠ Δ √ → ^ ₀₁₂`），**严禁写单反斜杠 LaTeX**（如 `\frac`、`\times`、`\sum`）；② `compact-1` 只精简连线结构，每张图选 **1–3 个核心定量/公式节点**使用三元槽 `"triad": ["口径与单位（含带数算例、量纲齐次、对数标准态如 c°=1 M、正负号核对与 GiB/GB 进制）", "成立前提（分布/隔离/参照系等非平凡隐含假设）", "失效边界（具体反例或饱和失稳条件）"]` **替代** `detail`，其余 2–3 个关键节点直接写 `detail`（**同一节点二选一，避免双写冗长稀释**）；③ 核心节点总数字须与路径分步算例求和严格一致，`loops` / `next` 引用的节点 ID 必须逐字匹配已声明的 `"id"`；④ `rel` 边关系名 **≤8 汉字 / 14 英文字符**，`next` 追问短标题 **≤12 汉字 / 5 英文词**。

### 1.1 第 1 轮紧凑载荷

检测到 `"format": "compact-1"`（或存在 `"root"` 且无 `"nodes"`）时，脚本自动无损展开为规范 `v1.2`：

```json
{
  "format": "compact-1",
  "slug": "ascii-kebab-slug",
  "mode": "concept",
  "lang": "zh",
  "question": "用户原始问题或输入图的主题",
  "root": {
    "id": "idx",
    "label": "核心概念全称（建议 ≤18 汉字或 32 字符）",
    "en": "Canonical English Term",
    "summary": "1 句核心原理，直接印在卡片正面（必填；汇总数字须与下方路径算例一致）",
    "detail": "核心机制口径、关键适用前提与失效边界（常规节点直接填 detail）",
    "analogy": "仅起点可附带 1 句类比说明（可选）",
    "limit": "类比失效的边界条件（可选）",
    "source": "model"
  },
  "rel": [
    {
      "id": "n_left",
      "label": "前置概念",
      "summary": "1 句说明",
      "rel": "运行前提",
      "type": "prerequisite",
      "dir": "<-"
    },
    {
      "id": "n_right",
      "label": "对照概念",
      "summary": "1 句说明",
      "detail": "对照方案的定量复杂度、精确单位与适用边界对比（使用 Unicode 符号如 O(1)、×、≈，禁单反斜杠 LaTeX）",
      "rel": "方案对照",
      "type": "contrasts",
      "dir": "<->"
    }
  ],
  "lanes": [
    {
      "title": "核心机制",
      "steps": [
        { "id": "d1", "label": "第一步", "summary": "1 句说明", "detail": "机理推导衔接说明", "rel": "触发步骤", "type": "causes" },
        {
          "id": "d2",
          "label": "第二步（核心公式或定量结论）",
          "summary": "1 句核心公式与物理口径（纯文本/Unicode 符号）",
          "triad": [
            "公式各项定义、带数算例与精确单位（核对量纲齐次与正负号，如 ln(Kd/c°) 含 c°=1 M，区分 GiB 与 GB）",
            "显式写出非平凡隐含假设（如 i.i.d.、稀溶液 [S]≫[E]_T、开路零分流、先验代表部署人群）",
            "具体失效反例或饱和/失稳边界条件"
          ],
          "rel": "定量展开",
          "type": "causes",
          "unverified": ["仅填写题目/原图未给出且本次未查证的外部经验数字、年份或基准"]
        }
      ]
    },
    {
      "title": "另一条视角",
      "steps": [
        { "id": "d3", "label": "支路起点", "summary": "1 句说明", "rel": "另一维度", "type": "part_of" },
        { "use": "d2", "rel": "受同上限约束", "type": "causes" }
      ]
    }
  ],
  "loops": [
    ["d2", "idx", "anchor", "回扣起点定义"]
  ],
  "next": [
    ["d2", "深入核心公式推导", "选中后发起的完整后续问题（短标题 ≤12 汉字 / ≤5 词，首项自动标推荐）"],
    ["n_right", "对比右侧方案边界", "展开该对照概念的适用条件与失效边界。"]
  ]
}
```

#### `compact-1` 字段要点
1. **顶层字段**：`slug`（必填），`graph_id`（缺省为 `safe_slug(slug)`），`mode`（`"concept" | "figure"`，默认 `"concept"`），`lang`/`language`（默认 `"zh"`），`question`，`terminal`（可选布尔）。
2. **`root` 与普通节点通用字段**：`id`（`root` 缺省取 `idx` 或 `<slug>_root`，其余节点必填），`label`，`en`/`english`（可选），`summary`（必填），`detail`（可选深入段落），`triad`（**推荐用于定量/公式/核心机制节点**：`["口径与单位", "成立前提", "失效边界"]` 三元字符串数组，或 `{"spec", "premise", "bound"}` 对象，归一化时无损合入 `detail`），`analogy`（可选），`limit`/`analogy_limit`（可选），`source`（`"figure" | "model"`），`source_ref`（`mode: "figure"` 且 `source: "figure"` 时应填原图具体位置，如 `"右上角比例尺 500 m"`），`pin`（可选百分比坐标：`[x, y]` 点锚或 `[x1, y1, x2, y2]` 区域框，范围 `0–100`，兼容别名 `source_pin` / `bbox`），`unverified`/`unverified_claims`（可选字符串列表）。
3. **`rel` 相关概念数组**：每项同时包含节点字段与连向 `root` 的边字段：
   - `rel`/`relation`：简短关系名（≤8 汉字或 14 英文字符）；
   - `type`/`relation_type`：10 个规范枚举为 `prerequisite` | `generalizes` | `part_of` | `supports`（自动放左侧），`specializes` | `applies_to` | `confounds` | `causes`（自动放右侧），`contrasts` | `other`（平衡分配）；默认 `"other"`（常见无歧义英文动词同义词如 `requires`/`prevents`/`controls` 会带警告归一化，未知枚举仍报错）；
   - `dir`：`"<-"` 表示 `item -> root`，`"->"` 表示 `root -> item`，`"<->"` 或 `"--"` 表示无箭头双向对照（`directed: false`）。省略时自动推导：`contrasts` 默认 `"<->"`，左侧关系默认 `"<-"`，其余默认 `"->"`。
4. **`lanes` 深入路径数组**：每条路径支持 `id`（可选）、`title`（自动编号并去掉“路径 1：”前缀）、`anchor`（默认 `root.id`）、`flat`（可选布尔）、`steps`：
   - **新节点步骤**：写节点字段 + 与前一步的边字段（`rel`/`relation`、`type` 默认 `"causes"`、`dir` 默认 `"->"` 即 `prev -> step`，支持 `"<-"` 反向边与 `"--"`/`"<->"` 无向边、`via` 可覆写来源节点 ID）；
   - **跨路径共用节点**：写 `{"use": "<existing_node_id>", "rel"?, "type"?, "dir"?, "via"?}`，复用已有节点并为本路径建立独立入边，卡片自动标注“与路径 N 共用”。
5. **`extra_edges`（可选）**：补充跨节点连线（支持标准 `source`/`target`，也兼容无歧义的 `from`/`to` 并产生归一化提示；同时写且冲突会报错）。
6. **`loops` / `closure_edges`（可选）**：回环与交汇，支持 `[from, to, kind, label]` 四元数组、`[from, to, label]` 三元简写（自动按 `to` 是否为起点推导 `anchor` 或 `cross_branch`）或 `{from, to, kind?, label}` 对象，`kind` 为 `anchor` | `cross_branch` | `prior_knowledge`。没有天然回环时留空 `[]`。
7. **`next` / `next_hops`（可选）**：非终止轮须保留 **2–4 项**，支持 `[node_id, title, question]` 或 `{id/node_id, title, q/question, rec/recommended?}`；若全未标 `recommended`，首项自动推荐。`title` 建议 ≤12 汉字 / ≤5 英文词（`<=22em`）；13–20 汉字（`<=34em` / `<=48` 字符）降级为警告而非报错；超长仍报错。终止轮设 `"terminal": true` 并置空/省略 `next`。

### 1.2 第 2 轮及以后精简增量（Compact Delta）

检测到存在 `"focus"` 且无 `"add_nodes"` 时，脚本自动从上一轮 `graph.json` 推导 `graph_id`、`base_round`，并按规范化内容哈希生成幂等 `delta_id`（`auto-<sha256[:12]>`）：

```json
{
  "focus": "d2",
  "rel": [
    { "id": "d2_a", "label": "新增对照概念", "summary": "1 句说明", "rel": "对比方案", "type": "contrasts", "dir": "<->" }
  ],
  "lanes": [
    {
      "title": "深入机制",
      "steps": [
        { "id": "d2_b", "label": "新增纵向节点", "summary": "1 句说明", "detail": "具体例子或推导边界", "rel": "进一步拆解", "type": "causes" }
      ]
    }
  ],
  "loops": [],
  "next": [
    ["d2_b", "继续了解新节点", "进一步展开 d2_b 的实现方式与适用条件。"],
    ["d2_a", "对比新方案边界", "对比 d2_a 与当前焦点的适用条件差异。"]
  ]
}
```

运行单次合并并输出完整报告（优先传入上轮 `--report` 返回的 `merge_handle`，格式为 `<graph_path>@<graph_id>#r<round>`）：
```bash
python3 -B "$SKILL_DIR/scripts/render_subgraph.py" --stdin --merge "<merge_handle>" --report <<'JSON'
...
JSON
```

当用户表示“就先到这吧 / 停在这里”或选中收尾选项时，支持**零新增节点完结载荷**（无需硬凑新节点，脚本保持当前轮次号、置 `terminal: true`、清空 `next_hops`、将 HTML 默认视图切至「完整图谱」并可配合 `--export-md` 一次性导出完整学习笔记）：
```bash
python3 -B "$SKILL_DIR/scripts/render_subgraph.py" --stdin --merge "<merge_handle>" --export-md "<out_dir>/<slug>-notes.md" --report <<'JSON'
{"terminal": true}
JSON
```

---

## 2. 渐进披露、读图与合并安全规则

1. **卡片 `summary` vs 详情 `detail`**：
   - `summary` 保持 1 句精炼要点，确保卡片正面不拥挤；
   - `detail` 专用于关键节点（`root`、公式/定量节点、`next_hops` 节点）的深度内容：具体算例、反例、隐含假设或推导链。点击卡片时显示在 `#detail` 面板，禁用脚本时显示在底部全节点 `<details>` 卡片中。
   - 不在 `next_hops` 里的其他节点，页面会自动基于其相邻边关系合成有针对性的追问，不再千篇一律套用模板句。
2. **读图模式（`mode: "figure"`、`pin` 双向锚点、`--image` 与 `--pdf`）**：
   - 每个节点必标 `source: "figure" | "model"`；来自原图的节点应填 `source_ref`（如 `"图 2B"`、`"右上角图例"`），渲染器会在详情面板、静态折叠卡片、卡片标签及大纲中直接展示 `source_ref`。
   - 原图节点可附可选 `"pin": [x, y]`（点锚）或 `"pin": [x1, y1, x2, y2]`（区域框，左上角 `(0, 0)` 至右下角 `(100, 100)` 的百分比坐标，别名 `source_pin`/`bbox`；**全图总括型 `root` 节点勿填包住整张图的大外框 `pin`**）。嵌入原图后，页面会在原图上叠加等比编号热区（矩形角标内置于框角并自动四角防碰撞错位，不遮挡框外标题），支持“点击原图热区 ↔ 右侧吸顶/底部抽屉伴随详情面板同屏高亮”双向联动（无脚本下亦可通过 `#nd-<id>` 跳转折叠卡片；越界或格式异常的 `pin` 自动给警告并安全降级为文字胶囊，不阻塞出图）。
   - 传入 `--image <本地图片路径>`（支持 `PNG`/`JPEG`/`WebP`/`GIF`，先按文件头魔数校验并严格拒绝 SVG/HTML/脚本；`> 2 MB` 的合法高清截图自动无损/保真缩放到 `<= 1600px` 且 `<= 2 MB`，加 `--no-auto-resize` 可恢复硬性拒绝）或 `--pdf <本地PDF路径> [--page N] [--crop x1,y1,x2,y2]`（单页光栅化并支持 `0–100` 百分比 `[左X1, 上Y1, 右X2, 下Y2]` 裁剪）时，脚本将处理后的位图保存为 `<out_dir>/source_figure.<ext>`，在 `graph.json` 仅记录 `figure_file` 与 `figure_mime`（**严禁把 base64 写进 `graph.json`**），后续 `--merge` 轮次自动继承。对多栏论文页或密集子图，可先单独运行 `render_subgraph.py --pdf/--image ... --grid-preview /tmp/grid.png` 生成零外边距等尺寸 `0–100%` 刻度参考图辅助读取 `--crop` 与 `pin`，正式 `--report` 仍嵌入无网格干净原图。渲染 HTML 时：`<= 512 KB` 自动以 `data:` URI 内嵌实现单文件离线可读，`> 512 KB` 采用相对路径引用并给出提示。
3. **学习笔记与矢量导出、多轮演进轨迹（`--export-md` / `--markdown`）**：
   - HTML 页面顶部自带一键 **「复制笔记」**（复制包含核心概念、相关概念、深入路径、三件套详情、待核验标注与下一步追问的完整 Markdown 笔记）和 **「下载 SVG」**（自动补齐独立 `<style>` 导出当前聚焦或完整图谱矢量文件）。
   - 第 2 轮起页面自动展示 **「轮次轨迹」** 筛选胶囊（`全部 / 第 1 轮 / 第 2 轮新增…`），方便回看每轮追问新增的分支与连接。
   - CLI 支持 `--export-md <notes.md>`（原子写出 Markdown 并在 `--report` 返回 `markdown_path`）与 `--markdown`（向标准输出打印完整 Markdown 笔记）。
4. **严格错误边界与防误合并**：
   - **绝不模糊改写未知节点 ID**：任何不存在的 `node_id` 都会以退出码 4 报错，并在错误消息中列出相近候选 ID 与全部合法 ID。
   - **防跨图误合并**：`--merge "<merge_handle>"` 会同时核验文件路径、`graph_id` 与轮次 `#rN`；使用 `--merge latest` 时，载荷必须带有匹配的 `graph_id`（或 `slug`），缺失或不匹配直接拒绝并列出可用图谱。
   - **冲突检测**：`add_nodes` 若命中已存在节点 ID 且任何非空字段（`label`/`summary`/`detail`/`english`/`source`/`source_ref`）不一致，直接报错拒绝静默覆盖；`add_edges` 与 `add_closure_edges` 存在结构冲突同样报错。
   - **单文件原地迭代与内嵌全轮次视图**：默认在目标目录只维护唯一 `<slug>.html`、`<slug>.svg` 与 `graph.json`（每轮 `--merge` 原子原地更新同一个 `<slug>.html`，不堆积 `-r1..-rN.html` 或 `-traverse.html`；仅显式传 `--keep-history` 时额外输出 `-r<round>.html`/`.svg`，显式传 `--emit-overview` 时额外输出 `<slug>-overview.html`）。第 2 轮起单个 `<slug>.html` 内同时集成“聚焦视图 / 完整图谱”纯 CSS 切换与各历史轮次聚焦子图（通过顶部「轮次轨迹」一键回看任意轮次）。

---

## 3. 常见学科纵向路径参考（`lanes[].title` 可自由命名）

| 学科领域 | 推荐纵向路径切分（按需选 2–4 列，每列 2–4 层） | 具体依据形式 |
| :--- | :--- | :--- |
| **理工 / 数学** | `核心机理` / `数学原理或推导` / `适用范围` / `特例与反例` | 公理、前提、口径、量纲/单位、边界条件 |
| **生物 / 医学** | `分子或生理机制` / `证据与对照设计` / `混杂与偏倚` / `临床应用限制` | 通路因果、队列设计、混杂因素、检出限 |
| **工程 / 系统** | `架构与数据流` / `资源约束与权衡` / `常见故障模式` / `部署与演进` | 延迟/显存(MiB/GiB)/带宽、并发冲突、回退机制 |
| **经济 / 社科** | `行动者与激励` / `制度与约束条件` / `因果识别与替代解释` / `政策争议` | 均衡条件、自然实验、结构约束、反例 |
| **人文 / 历史** | `思想源流` / `核心概念演变` / `学派分歧` / `现代影响与批评` | 一手文本语境、历史节点、学派对照 |

---

## 4. 规范完整格式（`v1.2`，落盘与向后兼容参考）

脚本最终持久化为规范 `graph.json`（`schema_version: "1.2"`），也继续完整支持直接输入 `v1.2` / `v1.1` 全量图谱或增量 `delta.json`：

- **全量图谱必填**：`root_id`、`nodes[]`（每项含 `id`、`label`、`summary`，可选 `english`、`detail`、`analogy`、`analogy_limit`、`source`、`source_ref`、`pin`、`unverified_claims`）、`edges[]`（`source`、`target`、`relation`、`relation_type`、`directed`）、`view`（`bfs_ids[]`、`lanes[{id, title, anchor_id, node_ids[]}]`），可选 `closure_edges[{from, to, kind, label}]`、`next_hops[{node_id, title, question, recommended?}]`、`terminal`、`figure_file`、`figure_mime`。
- **传统增量必填**：`delta_id`、`focus_id`、`add_nodes[]`（每轮 ≤6 个，`axis: "bfs" | "dfs"`，`lane_title`），建议填 `graph_id` 与 `base_round`，可选 `add_edges[]`、`add_closure_edges[]`、`next_hops[]`、`terminal`。完整示例见仓库 `examples/cfdna_round1.json` 与 `examples/cfdna_round2_delta.json`。
