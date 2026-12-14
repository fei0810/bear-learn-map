# 图谱数据结构与学科参考

本规范把**图结构（`nodes` 与 `edges`）**和**页面排版（`view`）**分开：跨路径共用的概念只写一个节点，对照关系可以无方向，没有回扣就留空，并支持多轮合并。

字段名里的 `bfs_ids`（= 相关概念）与 `lanes`（= 深入路径）只是数据字段，对用户一律说“相关概念 / 深入路径”。

---

## 1. 第 1 轮完整 JSON 结构（`graph.json`）

```json
{
  "schema_version": "1.2",
  "graph_id": "unique-graph-id-or-slug",
  "slug": "ascii-kebab-slug",
  "round": 1,
  "mode": "concept",
  "language": "zh",
  "question": "用户原始问题或输入图的主题",
  "root_id": "idx",
  "focus_id": "idx",
  "applied_deltas": [],
  "nodes": [
    {
      "id": "idx",
      "label": "核心概念全称（建议 ≤18 汉字或 32 字符；卡片最多换 3 行）",
      "english": "Canonical English Term",
      "summary": "1–2 句核心原理或节点说明，用于详情面板与悬停提示（必填）",
      "analogy": "仅起点可附带 1 句类比说明（可选）",
      "analogy_limit": "类比不适用的边界条件（可选）",
      "source": "model",
      "unverified_claims": ["仅当本节点包含未检索核实的具体数字、年份或结论时填写"]
    }
  ],
  "edges": [
    {
      "source": "n_left",
      "target": "idx",
      "relation": "简短关系名（≤8 汉字或 14 英文字符，超长会被 --lint 警告并在图上缩写）",
      "relation_type": "prerequisite",
      "directed": true
    }
  ],
  "view": {
    "bfs_ids": ["n_left", "n_right"],
    "lanes": [
      {
        "id": "lane_1",
        "title": "核心机制",
        "anchor_id": "idx",
        "node_ids": ["d1", "d2", "d3"]
      }
    ]
  },
  "closure_edges": [
    {
      "from": "d3",
      "to": "idx",
      "kind": "anchor",
      "label": "回扣起点定义"
    }
  ],
  "next_hops": [
    {
      "node_id": "d2",
      "title": "继续深入核心机制",
      "question": "选中后发起的完整后续问题",
      "recommended": true
    },
    {
      "node_id": "n_right",
      "title": "对照右侧相关概念",
      "question": "展开该相关概念的对比与边界。"
    }
  ]
}
```

### 字段说明
1. **关系类型与自动左右排布（无需手填 `side`）**：
   - `edges[].relation_type` 支持：`prerequisite` | `generalizes` | `causes` | `part_of` | `contrasts` | `specializes` | `applies_to` | `confounds` | `supports` | `other`。
   - 脚本把 `prerequisite`、`generalizes`、`part_of`、`supports` 放左侧，`applies_to`、`specializes`、`confounds`、`causes` 放右侧，其余平衡分配；两侧数量最多差 1。仅需手动调整时才在节点上填 `side: "left" | "right"`。
   - 箭头方向跟 `source → target` 走：`source` 是相关概念、`target` 是核心概念时，箭头指向核心概念。
   - 对称或双向关系（平行对比、互为对照）设 `"directed": false`，图中为无箭头连线。
   - 路径里相邻两步之间的 `edges`（`source` 在前、`target` 在后）会显示为步骤之间的关系标签。
2. **多路径共用节点**：同一个概念同时出现在两条 `lanes[].node_ids` 时，在 `nodes[]` 中**只写一条记录**（共用同一个 `id`），卡片上自动显示“与路径 N 共用”。路径标题不用写“路径 1：”，脚本自动编号并去掉这类前缀。
3. **读图模式（`mode: "figure"`）**：当用户提供原理图、电路图、通路图或流程图时，设置 `"mode": "figure"`；每个节点标注 `"source": "figure" | "model"`（来自原图的元素 vs 补充说明），可在 `source_ref` 注明原图位置（如 `"图 2B"` 或 `"左下角反馈环"`）。
4. **回环连线可选（`closure_edges` 允许 `[]`）**：`kind` 支持 `anchor`（回扣起点）| `cross_branch`（跨路径关联）| `prior_knowledge`（联系已有知识或原问题）。没有天然回环时留空数组，不强行补边。
5. **后续问题仅在 `next_hops` 编写**：非终止轮 `next_hops` 严格保留 **2–4 个**分支，首项推荐可加 `"recommended": true`。`title` 须为单行短标题（中文 ≤12 个汉字、纯英文 ≤5 词，视觉宽度 `<= 22em`、`<= 36` 字符；`> 15em` 会触发提示）。若本轮已全部讲透不再追问，设 `"terminal": true` 并省略或传 `"next_hops": []`。页面右下角“下一步”卡片来自 `next_hops`；点击图上其他节点时，脚本自动生成 `"继续了解「{label}」的原理与适用条件。"`。
6. **精确到具体结论的核验标注**：无未核实内容时省略 `unverified_claims`；若同一节点同时包含可推导公式与未核实的经验判断或数字，仅把后者列入 `unverified_claims`。

---

## 2. 常见学科纵向路径参考（`lanes[].title` 可自由命名）

| 学科领域 | 推荐纵向路径切分（按需选 2–4 列，每列 2–4 层） | 具体依据形式 |
| :--- | :--- | :--- |
| **理工 / 数学** | `核心机理` / `数学原理或推导` / `适用范围` / `特例与反例` | 公理、前提、引理、量纲、边界条件 |
| **生物 / 医学** | `分子或生理机制` / `证据与对照设计` / `混杂与偏倚` / `临床应用限制` | 通路因果、队列设计、混杂因素、检出限 |
| **工程 / 系统** | `架构与数据流` / `资源约束与权衡` / `常见故障模式` / `部署与演进` | 延迟/内存/吞吐量、并发冲突、回退机制 |
| **经济 / 社科** | `行动者与激励` / `制度与约束条件` / `因果识别与替代解释` / `政策争议` | 均衡条件、自然实验、结构约束、反例 |
| **人文 / 历史** | `思想源流` / `核心概念演变` / `学派分歧` / `现代影响与批评` | 一手文本语境、历史节点、学派对照 |

---

## 3. 第 2 轮及以后增量格式（`delta.json`）

当用户选择上一轮某个节点继续学习时，优先通过 `--stdin` 传入增量 JSON，先预演 `--lint --merge` 再合并：
```bash
python3 "$SKILL_DIR/scripts/render_subgraph.py" --stdin --lint --merge latest <<'JSON'
...
JSON
python3 "$SKILL_DIR/scripts/render_subgraph.py" --stdin --merge latest   # 或 --merge "<slug>" / "<prev_graph.json>"
```

```json
{
  "schema_version": "1.2",
  "graph_id": "必须与 prev_graph.json 一致",
  "delta_id": "r2-focus_node_id-01",
  "base_round": 1,
  "focus_id": "d2",
  "add_nodes": [
    {
      "id": "d2_a",
      "parent_id": "d2",
      "axis": "bfs",
      "label": "新增横向对比概念",
      "summary": "1–2 句说明",
      "source": "model"
    },
    {
      "id": "d2_b",
      "parent_id": "d2",
      "axis": "dfs",
      "lane_title": "深入机制",
      "label": "新增纵向节点",
      "summary": "1–2 句说明",
      "source": "model"
    }
  ],
  "add_edges": [
    {
      "source": "d2",
      "target": "d2_a",
      "relation": "对比方案",
      "relation_type": "contrasts",
      "directed": false
    },
    {
      "source": "d2",
      "target": "d2_b",
      "relation": "进一步拆解",
      "relation_type": "causes",
      "directed": true
    }
  ],
  "add_closure_edges": [],
  "next_hops": [
    {
      "node_id": "d2_b",
      "title": "继续了解新节点",
      "question": "进一步展开 d2_b 的实现方式与适用条件。",
      "recommended": true
    },
    {
      "node_id": "d2_a",
      "title": "对比新方案的边界",
      "question": "对比 d2_a 与当前焦点的适用条件差异。"
    }
  ]
}
```

### 合并更新规则
- **字段要求**：`delta_id`、`focus_id`、`add_nodes` 必填；`base_round` 建议填（缺省按当前轮，并给出警告）。`add_nodes` 每轮 ≤6 个（超限直接报错）；`add_edges` 必填 `source`/`target`（误写 `from`/`to` 会明确报错）；`add_closure_edges` 必填 `from`/`to`/`kind`。`axis: "bfs"` 为相关概念，`axis: "dfs"`（默认）按 `lane_title` 分组成深入路径，同组节点按顺序成链。
- **`next_hops` 继承与终止**：增量省略 `next_hops` 时自动继承上一轮；显式传入时必须为 `2–4` 项（传 `[]` 报错）；设 `"terminal": true` 并置空或省略 `next_hops` 则进入终止态，不再主动追问。
- **模式继承**：增量省略 `mode` 时自动继承上一轮；不得显式修改基图 `mode`。基图为 `"figure"` 时，新增节点仍须带 `"source": "figure" | "model"`。
- **同一节点可多次展开**：对同一 `focus_id` 再次合并，新的相关概念和路径会累加到它的聚焦视图，不会覆盖之前的内容。
- **输出位置**：按当前工作目录哈希隔离存放在 `~/.agents/user-data/bear-learn-map/<cwd_hash>/<slug>/`，不写入项目目录；合并时不指定 `--out-dir` 则写回上一轮 `graph.json` 所在目录。
- **重复运行安全**：先匹配已提交的 `delta_id`（内容一致直接幂等返回；同 `delta_id` 携带不同内容会报冲突错误），再检查 `base_round` 必须等于当前轮次（落后或超前均拒绝）。
- **聚焦视图与完整图谱**：第 2 轮起默认以 `focus_id` 为中心渲染（顶部是学习路径，新增卡片带“新增”标记），页面内带“聚焦视图 / 完整图谱”切换按钮（同一个 HTML 内含两张图，不跳转页面）；也可加 `--overview` 把完整图谱作为主输出。两种视图横向最多 5 列（`<= 1450px`），深层或超列节点自动收进页面底部折叠索引（禁用脚本也可阅读）。合并成功后打印的 JSON 含 `path`、`new_node_ids`、`next_hops` 及双视图尺寸统计，可直接用来写回复。
