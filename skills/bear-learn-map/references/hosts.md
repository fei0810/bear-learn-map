# 各环境输出与交互说明

只在准备向用户交付结果前读本文件的当前宿主一节。`$SKILL_DIR` 指本 Skill 目录。

## 通用约定

- **语言硬约束（防多模态/检索后英文漂移）**：输出给用户的每一条聊天正文（包括读图确认、本轮结论、进度提示与收尾小结）**必须严格使用用户提问语言（与 `lang` 一致）**，严禁因读取图片元数据、检索英文文献或内部英文 `reasoning` 而切换成英文回复。
- **单次执行 `--report` 与单文件持续迭代**：直接用 `python3 -B "$SKILL_DIR/scripts/render_subgraph.py" --stdin --report` 一次完成校验、防重叠几何门禁、渲染与落盘，**无需先跑 `--lint`，也禁止在常规对话中每轮手写 Playwright / 无头浏览器脚本或为此申请沙箱提权**。返回的单个 JSON 含唯一持续迭代的 `html_path`（`<slug>.html`，`round_html_path` 默认指向同一文件，每轮原地原子更新，不生成 `-r1/-r2` 多文件碎片）、`svg_path`、`merge_handle`（`<graph_path>@<graph_id>#r<N>`）、`outline`、`next_hops` 与 `warnings`。
- **多轮防误合并与零节点完结**：第 2 轮及以后优先传 `--merge "<merge_handle>"`。当用户选择收尾项或回复“就先到这吧 / 停在这里”时，执行一次零新增节点完结调用：`python3 -B "$SKILL_DIR/scripts/render_subgraph.py" --stdin --merge "<merge_handle>" --export-md "<out_dir>/<slug>-notes.md" --report <<< '{"terminal": true}'`，脚本自动将图谱标为已完结、默认激活「完整图谱」全景视图并导出完整 Markdown 学习笔记。
- **落盘隔离**：显式传入 `--out-dir` 时直接落盘至目标目录且零回退警告；未传 `--out-dir` 时默认按工作目录哈希隔离在 `~/.agents/user-data/bear-learn-map/<cwd_hash>/<slug>/`（沙箱只读时回退至系统临时目录）。禁止在工作区根目录裸写 `./graph.json` 或 `./delta.json`。
- **单 HTML 伴随详情、内嵌历史轮次与无脚本兜底**：唯一 `<slug>.html` 宽屏自带右侧吸顶伴随详情栏、窄屏/侧栏点击热区或卡片即弹出底部悬浮详情抽屉，第 2 轮起内嵌纯 CSS“聚焦视图 / 完整图谱”切换及各历史轮次子图（点顶部「轮次轨迹」即可回看任意历史轮次子图，完结轮默认显示完整图谱），无需生成 `-r1..-rN.html` 或 `-overview.html`。禁用脚本的沙箱内亦可通过 `#nd-<id>` 锚点直达底部全节点 `<details>` 卡片。
- **跨主线防偏航、进度里程碑与固定收尾出口**：非完结轮给 2–4 个选项（首项为推荐项；若第 1 轮有未展开的并列核心主线，选项中至少保留 1 项回跳未展开主线，同一细枝连钻满 2 轮后优先推荐切回主线或收尾）。一旦原问题核心主线已走通（通常第 2–3 轮），正文首段显式提示“核心主线已走通，现在即可停下消化或导出笔记”；**从第 2 轮起，交互选项最后一项固定提供收尾出口**（如 `"先学到这里，收尾导出完整笔记"`）。**不要向用户提当前环境不存在的工具名。**
- **只读或无终端环境**：跳过脚本，直接给正文、缩进大纲、Mermaid 流程图（双引号转义）和 `[1]..[N]` 编号选项。

## Antigravity

1. **禁止通过 `write_file` 复写整份 HTML**：运行脚本时直接指定 `--out-dir "<artifact_dir>"`（需要内嵌小图时加 `--compact`），一步落盘唯一 `<slug>.html`、`<slug>.svg` 与 `graph.json`（多轮原地更新同一个 `<slug>.html`）。仅当需要登记 Artifact 卡片时，用 `write_file` 写极短（<150 词）导读 Markdown 指向该 HTML。
2. 多轮时传 `--merge "<merge_handle>"`（不使用裸 `latest`），收尾时传 `{"terminal": true}` + `--export-md "<artifact_dir>/<slug>-notes.md"`。
3. 正文保持精炼（**200–350 字**直接结论 + 主线进度提示 + 1 句看图导引，不必重复贴 `outline`）：≤10 节点可用 `<agent-embed src="file:///<html_path>"></agent-embed>`；更大的图给可点击 `html_path` 链接。
4. 非完结轮调用 `ask_question` 出单选卡片，首项前缀 `(Recommended)`，保留未覆盖主线回跳项，第 2 轮起末项固定放 `"先学到这里，收尾导出完整笔记"`。

## DeepSeek Harness（DSH）

1. **推荐工作区子目录落盘**：在 DSH `workspace-write` 沙箱中，首轮优先传 `--out-dir "./learn-maps/<slug>"`（使唯一 `<slug>.html` 与笔记持久保存在当前工作区 `learn-maps/` 下，避免落入易失的 `/var/folders/.../T` 临时目录；后续 `--merge "<merge_handle>"` 会自动沿用该目录原地更新同一个 `<slug>.html`）。读图有本地图片时加 `--image "<path>"`。
2. **单文件 `present`，先交付再提问**：正文严格保持与用户一致的语言，控制在 **200–350 字**（直接结论 + 第 2 轮起的主线覆盖进度提醒 + `[查看交互式图谱](<html_path>)` 链接，不重复粘贴整段 `outline`）。**每轮 `present` 仅声明唯一的 `html_path`（`<slug>.html`）1 个文件**（不要再每轮同时 `present` `.svg` 导致交付物栏卡片翻倍叠加；页面内已自带一键下载 SVG，完结轮额外 `present` `--export-md` 导出的笔记文件即可）。
3. **原生模式与 `PTC run_code` 超时防坑**：非无头模式且非完结轮时调用 `ask_user_question`（2–4 项，首项后缀 `(Recommended)`，保留未展开主线回跳项，第 2 轮起末项固定为 `"先学到这里，收尾导出完整笔记"`）。若当前会话处于 `run_code`（TypeScript 编排）模式，**务必先在独立一步执行完 `present` 与正文输出，再在下一步单独调用 `ask_user_question`**；若因等待较久触发超时（`ASK_ABORTED` / `CODE_RUN_FAILED`），切勿重跑渲染，简短补一句编号选项让用户直接回复即可。

## Codex

1. **落盘目录与沙箱免试错铁律**：若会话环境提供可视化可写目录（如 `~/.codex/visualizations/<date>/<session_id>`），首轮传 `--out-dir "<vis_dir>/<slug>"`（后续多轮原地更新同一个 `<slug>.html`，用户在内置浏览器刷新或点同一链接即可看到最新一轮）；否则使用默认隔离目录（若当前目录是某个 Git 代码仓，勿往代码仓内写未跟踪的 `learn-maps/`）。`render_subgraph.py` 已内建像素级排版防重叠门禁——**在 Codex `workspace-write` 沙箱内，`check_layout.py`（无头 Chrome）会触发 `SIGABRT (-6)`、`cua` 禁止打开 `file://` 本地协议、`sips` 不支持 `.svg`，严禁逐个调用它们试错或申请沙箱提权！**（仅当用户全局规范强制要求光栅化看图自检时，可单步用 Codex 运行时自带 Node `sharp` 将 `<slug>.svg` 转 `/tmp/<slug>.png` 查看，否则直接依据 `ok: true` 交付）。
2. **桌面端 vs 纯 CLI 正文篇幅**：
   - **Codex 桌面端**（用户可直接点击打开本地 HTML）：在 `final` 最终回复中一次性交付 **250–400 字**（核心结论 + 第 2 轮起的主线进度里程碑提示 + 1 句看图导引 + `[打开交互知识地图](<html_path>)` 唯一链接；**不要在 `commentary` 先发一遍链接又在 `final` 重复写 800 字长文，也不要堆砌 `地图导读` 大表格或完整 `outline`**）。
   - **纯终端 CLI**（不便直接点开 HTML）：保留 **500–800 字**导读 + `--report` 返回的 `outline` + 本地 `html_path` 路径。
3. **优先调用交互弹窗（`request_user_input_async` / `request_user_input`）**：
   - 检查当前可用工具表：在 Codex 桌面端通常名为 **`functions.request_user_input_async`**（部分模式名为 `request_user_input`）。**只要其中任一工具可用，非完结轮交付完正文与链接后必须调用它弹出单选卡片**，不要退化成纯文本 `[1]..[N]`！
   - 参数规范：`questions: [{ title: "接下来想沿哪条路径继续？（若主线已够用也可直接收尾）", options: ["推荐分支标题：一句话说明", "备选分支标题：一句话说明", "先学到这里，收尾导出完整笔记"] }]`——把推荐项放在 `options[0]`（默认预选），第 2 轮起末尾固定放收尾项，**不要手写 `Other` 或自由输入占位项**（UI 自带自由输入框）。
   - **异步非阻塞铁律**：`request_user_input_async` 调用后会**立即返回**而不会挂起等待；**调用完该工具后必须立刻结束当前轮次（yield final message）静候用户点击回复**，严禁调用 `clock.sleep` 轮询，也严禁在几十秒后自行假设用户意图往下跑下一轮！
   - 仅当工具表中确实既无 `request_user_input_async` 也无 `request_user_input` 时，才在文末列 `[1]..[N]`。
4. 独立回归校验：`python3 -B "$SKILL_DIR/scripts/smoke_test.py"`（零依赖且自动隔离临时目录）。

## Claude Code

1. 在**同一条回复里**完整输出（不要拆成多条消息，避免循环提前结束）。
2. 终端环境保留 **500–800 字**导读（第 2 轮起含主线进度里程碑提醒）+ `--report` 返回的 `outline` + 本地 `html_path`（`<slug>.html`）路径。
3. 交互终端且 `AskUserQuestion` 可用时，用它给 2–4 个选项（标题 ≤12 个汉字，第 2 轮起末项固定放 `"先学到这里，收尾导出笔记"`）；否则在文末列 `[1]..[N]`。下轮用 `--merge "<merge_handle>"`，收尾用零节点 `{"terminal": true}` + `--export-md`。

## 网页端（向后兼容）

检测到 `visualize:show_widget` 且无本地脚本环境时：先 `visualize:read_me(["interactive", "diagram"])`，再用 `visualize:show_widget` 渲染相关概念 + 深入路径布局，并给节点绑定 `sendPrompt()` 继续提问。
