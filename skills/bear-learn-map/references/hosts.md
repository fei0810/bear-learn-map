# 各环境输出与交互说明

只在准备向用户交付结果前读本文件的当前宿主一节。`$SKILL_DIR` 指本 Skill 目录。

## 通用约定

- 默认按当前工作目录哈希隔离存放在 `~/.agents/user-data/bear-learn-map/<cwd_hash>/<slug>/`（若该目录只读或被沙箱拦截，脚本会自动回落到系统临时目录 `/tmp/bear-learn-map/user-data/<cwd_hash>/<slug>/`，仅当用户要求保存到当前目录时用 `--out-dir ./`）。每次生成会更新当前工作区目录下的 `latest.json`，第 2 轮可直接用 `--merge latest` 或 `--merge <slug>`。
- 优先通过 `--stdin` 传入 JSON 载荷，禁止在工作区根目录裸写 `./graph.json` 或 `./delta.json`。
- HTML 页面自带“详情 + 复制追问 + 下一步卡片 + 折叠节点索引”，没有任何提问工具或禁用脚本的宿主里用户也能阅读并复制追问。
- 选项最多 2–4 个，来自 `next_hops`，首项为推荐项（`terminal: true` 时不输出选项）。**不要向用户提当前环境不存在的工具名。**
- 只读或无终端环境：跳过脚本，直接给正文、缩进大纲、`--mermaid` 图（双引号转义）和 `[1]..[N]` 编号选项。

## Antigravity

1. 运行脚本时加 `--out-dir <临时目录>`；需要内嵌小图时加 `--compact`。
2. 用原生 `write_file` 把 HTML 写进 Artifact 目录，`ArtifactMetadata: { "UserFacing": true, "RequestFeedback": false }`。多轮时第 2 轮的 `--merge` 要指向上一轮的 `graph.json`（不是 `latest`），并把 `overview` 页一并写入。
3. 先在正文里完整给出解答、大纲和总结，再放图：≤10 个节点用 `<agent-embed src="file:///<artifact_html_path>"></agent-embed>`；更大的图或完整图谱给可点击的 Artifact 链接。
4. 有 `next_hops` 且处于交互会话时，调用 `ask_question` 出单选卡片，首项前缀 `(Recommended)`。一次只问“接下来想了解哪个分支”。

## DeepSeek Harness（DSH）

1. 运行脚本生成 `.html` 与 `.svg`。
2. **先展示、再提问**：`ask_user_question` 会立即暂停，所以在提问前的正文里写完解答、大纲和 `[查看交互式图谱](</abs/path/<slug>-traverse.html>)` 链接，同时用 `present` 声明 `.html` 和 `.svg`。
3. 非无头模式且有 `next_hops` 时调用 `ask_user_question`（2–4 项）。用户自由输入则匹配最相近节点，下一轮 `--merge`。
4. 预览栏可能禁用脚本：页面里的 SVG、详情和下一步卡片都是静态渲染的，不依赖脚本即可阅读。

## Claude Code

1. 在**同一条回复里**完整输出（不要拆成多条消息，避免循环提前结束）。
2. 正文含导读、缩进大纲、本地 `.html` / `.svg` 路径。
3. 交互终端且 `AskUserQuestion` 可用时，用它给 2–4 个选项（标题 ≤12 个汉字）；否则在文末列 `[1]..[N]`。

## Codex

1. 单轮完整输出导读、缩进大纲和本地 `.html` / `.svg` 路径。
2. `request_user_input` 只在部分模式可用且通常限 2–3 项：可用才调用，其余情况在文末列 `[1]..[N]`，用户回数字即继续下一轮 `--merge latest`。
3. 独立回归校验：`python3 "$SKILL_DIR/scripts/smoke_test.py"`（零依赖且自动隔离临时目录）。

## 网页端（向后兼容）

检测到 `visualize:show_widget` 且无本地脚本环境时：先 `visualize:read_me(["interactive", "diagram"])`，再用 `visualize:show_widget` 渲染相关概念 + 深入路径布局，并给节点绑定 `sendPrompt()` 继续提问。
