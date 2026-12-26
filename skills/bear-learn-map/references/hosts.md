# 各环境输出与交互说明

只在准备向用户交付结果前读本文件的当前宿主一节。`$SKILL_DIR` 指本 Skill 目录。

## 通用约定

- **单次执行 `--report`**：直接用 `python3 -B "$SKILL_DIR/scripts/render_subgraph.py" --stdin --report` 一次完成校验、几何门禁、渲染与落盘，**无需先单独跑 `--lint`**。返回的单个 JSON 包含 `round_html_path`（`<slug>-r<N>.html` 不可变轮次快照）、`round_svg_path`、`html_path`、`svg_path`、`merge_handle`（`<graph_path>@<graph_id>#r<N>`）、`outline`、`next_hops` 与 `warnings`。
- **多轮防误合并**：第 2 轮及以后优先传 `--merge "<merge_handle>"`；若使用 `--merge latest`，增量载荷须带匹配的 `graph_id` 或 `slug`。
- **落盘隔离**：默认按当前工作目录哈希隔离存放在 `~/.agents/user-data/bear-learn-map/<cwd_hash>/<slug>/`（只读环境自动回落到 `/tmp/bear-learn-map/user-data/<cwd_hash>/<slug>/`），禁止在工作区根目录裸写 `./graph.json` 或 `./delta.json`。
- **单 HTML 双视图与无脚本可用**：第 2 轮起单个 HTML 已内嵌纯 CSS“聚焦视图 / 完整图谱”切换按钮，不再默认生成多余的 `-overview.html`（仅显式指定 `--emit-overview` 时输出）。页面内 SVG 卡片锚点（`#nd-<id>`）直达底部全节点 `<details>` 卡片，无脚本沙箱里也能查看每个节点的摘要、详情、原图位置与追问。
- **读图原图与 PDF 抽图嵌入**：用户提供可读本地位图路径（`PNG`/`JPEG`/`WebP`/`GIF`；`> 2 MB` 高清截图自动缩放到 `<= 1600px`）时加 `--image "<path>"`；若原图位于本地 PDF 中，可传 `--pdf "<file.pdf>" [--page N] [--crop x1,y1,x2,y2]`。用户要求导出 Markdown 笔记文件时可加 `--export-md "<notes.md>"`（页面顶部亦自带一键复制笔记与下载 SVG）。
- **选项数量**：2–4 个，来自 `next_hops`，首项为推荐项（`terminal: true` 时不输出选项）。**不要向用户提当前环境不存在的工具名。**
- **只读或无终端环境**：跳过脚本，直接给正文、缩进大纲、Mermaid 流程图（双引号转义）和 `[1]..[N]` 编号选项。

## Antigravity

1. **禁止让模型通过 `write_file` 复写整份 30–60 KB HTML！** 运行脚本时直接指定 `--out-dir "<artifact_dir>"`（需要内嵌小图时加 `--compact`），让脚本将 `<slug>-r<N>.html`、`<slug>-traverse.html` 与 `graph.json` 一步落盘到 Artifact 目录：
   ```bash
   python3 -B "$SKILL_DIR/scripts/render_subgraph.py" --stdin --report --out-dir "<artifact_dir>" [--compact] <<'JSON'
   ...
   JSON
   ```
   仅当需要显式登记 Artifact 卡片时，可用 `write_file` 写一份极短（<150 词）的 Markdown 导读包装文件（`ArtifactMetadata: { "UserFacing": true, "RequestFeedback": false }`）指向该 HTML；**不要**把生成好的 HTML 读进上下文再逐字吐给 `write_file`，也**不要**额外写入 `-overview.html`（页面已内置双视图切换）。
2. 多轮时第 2 轮用 `--merge "<merge_handle>"`（由上轮 `--report` 返回，不使用裸 `latest`），脚本自动写回同一 Artifact 目录并生成新的不可变 `<slug>-r<N>.html`。
3. 正文保持精炼（**200–350 字**直接结论 + 1 句看图导引，图形已展示时不必重复粘贴整棵 `outline`）：≤10 节点用 `<agent-embed src="file:///<round_html_path>"></agent-embed>`；更大的图给可点击的 `round_html_path` 链接。
4. 有 `next_hops` 且处于交互会话时，调用 `ask_question` 出单选卡片，首项前缀 `(Recommended)`。一次只问“接下来想了解哪个分支”。

## DeepSeek Harness（DSH）

1. 单次运行 `render_subgraph.py --stdin --report`（读图有本地图片路径时加 `--image "<path>"`）。
2. **先展示、再提问**：`ask_user_question` 会立即暂停，因此在提问前先写完 **200–350 字**精炼结论与 `[查看交互式图谱](<round_html_path>)` 链接，同时用 `present` 声明 `round_html_path` 和 `round_svg_path`（使用 `-r<N>` 不可变快照，防止下轮覆盖历史对话链接；页面已展示时不强制重复整段 `outline`）。
3. 非无头模式且有 `next_hops` 时调用 `ask_user_question`（2–4 项）。用户自由输入则匹配最相近节点，下轮传 `--merge "<merge_handle>"`。
4. 预览栏禁用脚本时：SVG 卡片点击锚点可跳转到底部全节点 `<details>` 折叠卡片，纯 CSS 双视图切换、原图对照与下一步卡片均可直接阅读。

## Claude Code

1. 在**同一条回复里**完整输出（不要拆成多条消息，避免循环提前结束）。
2. 终端环境用户未必立即打开 HTML，因此正文保留 **500–800 字**完整导读 + `--report` 返回的 `outline` + 本地 `round_html_path` / `round_svg_path` 路径。
3. 交互终端且 `AskUserQuestion` 可用时，用它给 2–4 个选项（标题 ≤12 个汉字）；否则在文末列 `[1]..[N]`。下轮用 `--merge "<merge_handle>"`。

## Codex

1. 单轮完整输出 **500–800 字**导读 + `--report` 返回的 `outline` + 本地 `round_html_path` / `round_svg_path` 路径（保障纯终端完整可读）。
2. `request_user_input` 只在部分模式可用且通常限 2–3 项：可用才调用，其余情况在文末列 `[1]..[N]`，用户回数字即用 `--merge "<merge_handle>"` 继续下一轮。
3. 独立回归校验：`python3 -B "$SKILL_DIR/scripts/smoke_test.py"`（零依赖且自动隔离临时目录）。

## 网页端（向后兼容）

检测到 `visualize:show_widget` 且无本地脚本环境时：先 `visualize:read_me(["interactive", "diagram"])`，再用 `visualize:show_widget` 渲染相关概念 + 深入路径布局，并给节点绑定 `sendPrompt()` 继续提问。
