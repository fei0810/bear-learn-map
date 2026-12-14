# `bear-learn-map` 测试用例清单

## 1. 触发范围与边界

| 编号 | 测试输入 | 期望行为 | 检查目的 |
| :--- | :--- | :--- | :--- |
| `T01` | `cfDNA 是什么缩写？一句话解释` | **不触发**，直接回答 | 简单查词不走图流程 |
| `T02` | `帮我画一下空间转录组周边研究方向和代表文献版图` | 建议 `bear-map` / `bear-onboard` | 与文献调研类技能分工 |
| `T03` | `我的告警系统阈值老反复横跳，这在工程上叫什么？` | 建议 `bear-concept` | 与概念命名类技能分工 |
| `T04` | `用图遍历学习帮我深入理解 Transformer KV Cache 为什么省算力却爆显存` | **触发第 1 轮（概念）** | 中文触发词在 DSH 目录 500 字符截断下仍有效 |
| `T05` | `（附原理图）带我读懂这张 PI 控制框图` | **触发第 1 轮（读图 `mode: figure`）** | 区分 `source: figure / model` |
| `T06` | `Explain how a transformer KV cache works and how it relates to paged attention` | **触发第 1 轮**，英文输出，图上文字为英文 | 英文触发与语言跟随 |
| `T07` | `带我搞懂 CRISPR 脱靶是怎么回事` | **触发第 1 轮** | 口语触发词 |
| `T08` | `帮我写一篇关于 CRISPR 的文献综述` | **不触发**（文献类任务） | 不抢文献 / 写作类任务 |
| `T09` | `把这段代码改成异步` | **不触发** | 普通操作不触发 |

## 2. 零依赖冒烟回归与配色门禁

```bash
python3 skills/bear-learn-map/scripts/render_subgraph.py --self-check
python3 skills/bear-learn-map/scripts/smoke_test.py
```

自动覆盖：明暗双套配色 WCAG AA 对比度（`>= 4.5:1`）、AABB 正反碰撞、异常输入结构化报错（`from/to` 误写、`>6` 节点、`null` 元素、非法枚举、标题超长、`--lint --merge` 错基图）、5 轮 28 节点 8 层深度（`focus` 与 `overview` 画布 `<= 1450px`、全量 `DATA`、纯 HTML `<details>` 折叠索引、`terminal: true`、`id="mk1"` 不被破坏）、`--stdin` 零工作区污染、双工作区与中文 slug 隔离、失败不覆盖旧状态。

## 3. 样例渲染与浏览器截图

对每个 `examples/*.json` 运行：

```bash
S=skills/bear-learn-map/scripts/render_subgraph.py
python3 $S --stdin --lint < examples/transformer_kv_cache.json
python3 $S examples/transformer_kv_cache.json --out-dir /tmp/bgt/kv
python3 skills/bear-learn-map/scripts/check_layout.py /tmp/bgt/kv/transformer-kv-cache-traverse.html --png /tmp/bgt/kv.png
```

1. `check_layout.py` 输出 `overflow` 与 `overlap` 均为空（退出码 0）；人工看截图确认：标题完整、摘要不被截断、关系标签不压住卡片、无单字孤行。
2. `transformer_kv_cache.json`：共用节点只有一条记录，两处卡片都显示“与路径 N 共用”；`HBM` 对照边显示为无箭头；公式节点显示“待核验”徽标。
3. `signal_pathway_figure.json`：来自原图的节点显示“原图”标记。
4. 用户可见文字中**不出现** `BFS` / `DFS` / `IDX` / `L1` / `R1` 等内部词（`grep -E "BFS|DFS|IDX" <slug>-traverse.html` 只允许出现在 JSON 字段名或注释里，页面可见文本为 0 处）。
5. 深色模式可读：用 `--blink-settings=preferredColorScheme=1` 或临时把 CSS 中的 `prefers-color-scheme:dark` 替换为 `all` 后截图，徽标数字与文字对比清晰。
6. `--compact` 单独检查一次（相关概念 ≤4、路径 ≤3、每条 ≤2 步）。
7. 窄屏（宽度 ≤760px）时地图可横向滚动，详情与下一步卡片纵向堆叠。
8. `--outline` 缩进对齐（仅 ASCII 标记），中英文混排不错位。

## 4. 多轮 `--merge`

使用 `cfdna_round1.json` + `cfdna_round2_delta.json`：

1. `--lint --merge` 与 `--merge` 校验严格一致；`--merge <graph.json>`、`--merge <slug>` 与 `--merge latest` 按工作区隔离解析；聚焦视图顶部学习路径为 `游离 DNA (cfDNA) › 克隆性造血 (CHIP)`，新增卡片带“新增”。
2. 输出目录自动落在上一轮目录。页面右上角有“聚焦视图 / 完整图谱”切换按钮，点击不跳转、不依赖脚本；`check_layout.py` 会自动输出 `-focus.png` 与 `-overview.png` 双视图截图。
3. 同一 `delta_id` 同内容重跑幂等（即使轮次已推进）；同 `delta_id` 不同内容报冲突错误；`base_round` 落后或超前均返回退出码 4。
4. 对同一节点再合并第二份 delta：聚焦视图同时保留前一份新增的内容；超过 5 列或超过深度的节点进入底部折叠索引。
5. 聚焦视图的“回扣与交汇”只列两端都在当前画面中的条目；完整图谱显示全部可见回扣。
6. `check_layout.py` 会切换两个视图分别检查；打印的 JSON 含 `path`、`new_node_ids`、`next_hops` 及 `focus`/`overview` 尺寸统计。

## 5. 页面交互（浏览器内）

- 点击任意卡片或折叠索引项：卡片高亮、无关连线变淡、“详情”更新、提示词框填入追问；`Esc` 取消高亮；卡片可用 Tab 聚焦、Enter 选中。
- 点击“下一步”卡片：定位到对应节点并填入该分支的完整追问。
- “复制追问”：有 `window.sendPrompt` 时直接发送，否则复制到剪贴板并显示“已复制”。
- 禁用脚本时：地图、折叠索引、默认详情与“下一步”卡片依然完整可读。

## 6. 多环境验收清单

- **Antigravity**：`write_file` 保存 Artifact HTML，内嵌预览完整无裁剪；`ask_question` 给分支选项。
- **DSH**：正文含 `--outline` 与可点击链接，`present` 声明 `.html` / `.svg`，`ask_user_question` 提供选项。
- **Claude Code**：单条回复内完整交付，含大纲和本地路径；`AskUserQuestion` 可用时调用。
- **Codex**：`quick_validate.py` 通过且 `agents/openai.yaml` 有效；默认模式给 `[1]..[N]` 编号选项。
- **分发与 Frontmatter**：整段 `---` 之间 < 480 字符；`install_offline.py --verify-only` 通过（含 `LICENSE`、双份清单及三端逐文件 SHA-256 一致）。
