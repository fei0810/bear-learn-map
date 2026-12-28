# `bear-learn-map` 测试用例清单（v1.5.0）

## 1. 触发范围与边界

| 编号 | 测试输入 | 期望行为 | 检查目的 |
| :--- | :--- | :--- | :--- |
| `T01` | `cfDNA 是什么缩写？一句话解释` | **不触发**，直接回答 | 简单查词不走图流程 |
| `T02` | `帮我画一下空间转录组周边研究方向和代表文献版图` | 建议 `bear-map` / `bear-onboard` | 与文献调研类技能分工 |
| `T03` | `我的告警系统阈值老反复横跳，这在工程上叫什么？` | 建议 `bear-concept` | 与概念命名类技能分工 |
| `T04` | `用图遍历学习帮我深入理解 Transformer KV Cache 为什么省算力却爆显存` | **触发第 1 轮（概念，优先 `compact-1` + `--report`）** | 中文触发词在 DSH 目录 500 字符截断下仍有效 |
| `T05` | `（附原理图）带我读懂这张 PI 控制框图` | **触发第 1 轮（读图 `mode: figure`，标 `source` 与 `source_ref`，有本地位图路径时加 `--image`）** | 区分原图信息与补充解释并定位原图区域 |
| `T06` | `Explain how a transformer KV cache works and how it relates to paged attention` | **触发第 1 轮**，英文输出，图上文字为英文 | 英文触发与语言跟随 |
| `T07` | `带我搞懂 CRISPR 脱靶是怎么回事` | **触发第 1 轮** | 口语触发词 |
| `T08` | `帮我写一篇关于 CRISPR 的文献综述` | **不触发**（文献类任务） | 不抢文献 / 写作类任务 |
| `T09` | `把这段代码改成异步` | **不触发** | 普通操作不触发 |

## 2. 零依赖冒烟回归与配色门禁

```bash
python3 -B skills/bear-learn-map/scripts/render_subgraph.py --self-check
python3 -B skills/bear-learn-map/scripts/smoke_test.py
```

自动覆盖：
- 明暗双套配色 WCAG AA 对比度（`>= 4.5:1`，含 `.node.is-dim` 文本全对比度保护）；
- 校准后字体宽度与 AABB 门禁（含大写 ASCII 标签、侧栏标题、pill/chip 文本边界）；
- `compact-1` Round 1 与 Compact Delta 无损归一化、共享节点 `use`、双向/反向边、无歧义 `from/to` 归一化提示、未知 `node_id` 严禁模糊改写并给 `difflib` 候选提示、13–20 汉字 `next_hops` 标题降级为警告；
- `--report` 单次返回 `outline`、`html_path`（`<slug>.html` 单文件原地更新，`round_html_path` 默认指向同一文件，`--keep-history` 可显式开启分轮快照）、`svg_path`、`merge_handle`，默认不生成重复 `-overview.html`（`--emit-overview` 可显式开启）；
- `merge_handle` 强校验、防跨图 `--merge latest` 误合并、`add_nodes`/`add_edges`/`add_closure_edges` 冲突拒绝；
- `--image` 位图魔数前置校验、拒绝 SVG/HTML、`> 2 MB` 高清位图默认自动缩放（`--no-auto-resize` 严格拦截）、`--pdf` 本地 PDF 指定页抽图与 `--crop` 百分比裁剪、`pin` 点锚/区域框归一化与越界安全降级、`<= 512 KB` data URI 内嵌与 `> 512 KB` 相对路径降级、`graph.json` 零 base64、跨轮自动继承；
- `--export-md` / `--markdown` 无损结构化学习笔记导出、页内一键复制 Markdown / 下载独立带样式 SVG、多轮 `data-round` 演进轨迹筛选栏；
- 5 轮 28 节点 8 层深度、双视图切换（含多轮 `--compact` 保留 `.seg` 与超长 18-CJK 面包屑防撞）、全节点无脚本 `<details>` 目录与 `#nd-<id>` 锚点、`--stdin` 零工作区污染、只读目录回落与失败原子不覆盖。

## 3. 样例渲染与浏览器截图（CI / 回归验收）

对每个 `examples/*.json` 运行单次 `--report`：

```bash
S=skills/bear-learn-map/scripts/render_subgraph.py
python3 -B $S --stdin --report --out-dir /tmp/bgt/kv < examples/transformer_kv_cache.json
python3 -B $S examples/signal_pathway_figure.json --out-dir /tmp/bgt/fig --report
python3 -B skills/bear-learn-map/scripts/check_layout.py /tmp/bgt/kv/transformer-kv-cache.html --png /tmp/bgt/kv.png
```

1. `check_layout.py` 输出 `overflow` 与 `overlap` 均为空（退出码 0）；人工看截图确认：标题完整、摘要不被截断、关系标签不压住卡片、无单字孤行。
2. `transformer_kv_cache.json`（`compact-1`）：共用节点 `d_m2` 只存一条记录并在两路径标“与路径 N 共用”；`bfs_ssm` 对照边无箭头；点击 `idx`/`d_m2` 详情区展示 `detail` 深度算例（精确 `MiB/GiB` 与 `H_kv` 前提）；点击非 `next_hops` 节点出现基于相邻边的上下文追问而非死模板。
3. `signal_pathway_figure.json`：来自原图的节点显示“原图”标记与 `source_ref`（在 `#detail`、折叠卡片、卡片标签与 `outline` 中均可见）；闭环回扣 `fig_plant -> fig_sum` 正常显示；配合 `--image` 传入本地 PNG 时页面渲染 `<figure class="src-fig">` 原图预览。
4. 用户可见文字中**不出现** `BFS` / `DFS` / `IDX` / `L1` / `R1` 等内部词（`grep -E "BFS|DFS|IDX" <slug>.html` 只允许出现在 JSON 字段名或注释里，页面可见文本为 0 处）。
5. 深色模式可读：用 `--blink-settings=preferredColorScheme=1` 截图，选中节点时其余卡片文字仍保持 WCAG AA 可读。
6. `--compact` 在多轮图中仍保留“聚焦视图 / 完整图谱”切换按钮。
7. 窄屏（宽度 ≤760px）时地图可横向滚动，详情与下一步卡片纵向堆叠。
8. `--outline` 缩进对齐（仅 ASCII 标记），正确表达有向 `->`、反向 `<-` 与无向 `--` 关系。

## 4. 多轮 `--merge`

使用 `cfdna_round1.json` + `cfdna_round2_delta.json`：

1. 使用第 1 轮 `--report` 返回的 `merge_handle` 执行第 2 轮 `--merge`，聚焦视图顶部学习路径为 `游离 DNA (cfDNA) › 克隆性造血 (CHIP)`，新增卡片带“新增”。
2. **完整图谱语义正确性**：完整图谱中 `chip_genes` 等第 2 轮路径以 `bfs_chip` 为锚点，不得出现错误的 `idx -> chip_genes` 因果连线（顶总线仅用中性虚线分组连接）。
3. **单 HTML 文件原地持续迭代**：默认目录内只保留唯一 `<slug>.html`、`<slug>.svg` 与 `graph.json`（不堆积 `-r1/-r2/-traverse` 多份 HTML；显式加 `--keep-history` 时才写出 `-r<N>.html`），第 3 轮起自动在单 HTML 内内嵌历史轮次聚焦视图供「轮次轨迹」一键切换；默认不生成冗余 `-overview.html`（仅 `--emit-overview` 时生成）。
4. 同一 `delta_id` 同内容重跑幂等；同 `delta_id` 不同内容或节点/边字段冲突报退出码 4；`base_round` 落后或超前、`--merge latest` 缺少或错配 `graph_id`/`slug` 均返回退出码 4。
5. `check_layout.py` 自动切换两个视图分别检查，输出 `-focus.png` 与 `-overview.png`。

## 5. 页面交互与无脚本回退（浏览器内）

- 点击任意卡片或底部折叠目录项：阻止锚点跳动、卡片高亮、无关连线变淡（非选中节点文字保持可读）、“详情”更新（展示 `summary`、`detail`、`source_ref`、类比、待核验提示与边感知追问）；`Esc` 取消高亮；卡片可用 Tab 聚焦、Enter 选中。
- 点击“下一步”卡片：定位到对应节点并填入该分支的完整追问。
- “复制追问”：有 `window.sendPrompt` 时直接发送，否则复制到剪贴板并显示“已复制”。
- **禁用脚本时**：纯 CSS 双视图切换可用；点击 SVG 卡片通过 `<a href="#nd-<id>">` 跳转并高亮底部 `<details id="nd-<id>">` 完整节点卡片；原图 `<figure class="src-fig">`、详情与“下一步”卡片均完整可读。

## 6. 多环境验收清单与版本一致性

- **Antigravity**：`--out-dir "<artifact_dir>" --report` 直接落盘（禁止 `write_file` 复写整份 HTML）；精炼正文 200–350 字 + `<agent-embed>` 或唯一 `html_path` 链接；`ask_question` 给分支选项。
- **DSH**：精炼正文 200–350 字 + 可点击 `html_path` 链接，`present` 每轮仅声明唯一 `html_path`（`<slug>.html`），`ask_user_question` 提供选项。
- **Claude Code**：单条回复内完整交付 500–800 字导读 + `outline` + 本地路径；`AskUserQuestion` 可用时调用。
- **Codex**：`quick_validate.py` 通过且 `agents/openai.yaml` 有效；桌面端优先调用 `request_user_input_async` / `request_user_input` 异步弹窗并精炼交付导读 + 本地路径，纯终端无该工具时给 `[1]..[N]` 编号选项。
- **分发与 Frontmatter**：`SKILL.md` 整段 `---` 之间 `< 480` 字符；隔离环境变量运行 `DSH_AGENTS_HOME=/tmp/... CLAUDE_CONFIG_DIR=/tmp/... CODEX_HOME=/tmp/... python3 -B install_offline.py` 与 `--verify-only` 通过（含 `LICENSE`、双份清单、三端逐文件 SHA-256、Codex 软链 `realpath` 去重及 `plugin.json`/`SKILL.md`/`render_subgraph.py` 版本 `1.5.0` 一致）。
