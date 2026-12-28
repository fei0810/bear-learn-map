#!/usr/bin/env python3
"""Zero-dependency standalone smoke test suite for bear-learn-map v1.5.0.

Runs completely isolated using temporary DSH_AGENTS_HOME, CLAUDE_CONFIG_DIR,
CODEX_HOME, and temporary cwds, with all core test payloads embedded so the
installed skill can be tested anywhere without touching user directories or
leaving __pycache__ bytecode behind.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
RENDERER = SCRIPT_DIR / "render_subgraph.py"
REPO_ROOT = SCRIPT_DIR.parents[2] if len(SCRIPT_DIR.parents) >= 3 else SCRIPT_DIR

sys.path.insert(0, str(SCRIPT_DIR))
import render_subgraph as rs  # noqa: E402


def _isolated_env(home: Path) -> Dict[str, str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["DSH_AGENTS_HOME"] = str(home / "dsh_agents")
    env["CLAUDE_CONFIG_DIR"] = str(home / "claude_cfg")
    env["CODEX_HOME"] = str(home / "codex_home")
    return env


def _run_cli(args: List[str], cwd: Path, home: Path, stdin_data: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(RENDERER)] + args,
        cwd=str(cwd),
        env=_isolated_env(home),
        input=stdin_data,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _assert_structured_error(
    proc: subprocess.CompletedProcess,
    expected_rc: int | Tuple[int, ...] = 4,
    substr: str = "",
) -> Dict[str, Any]:
    allowed = (expected_rc,) if isinstance(expected_rc, int) else expected_rc
    assert proc.returncode in allowed, (
        f"Expected rc in {allowed}, got {proc.returncode}; stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )
    combined = (proc.stderr or proc.stdout).strip()
    assert "Traceback (most recent call last)" not in combined, f"Uncaught traceback: {combined}"
    data = json.loads(combined)
    assert data.get("ok") is False and data.get("errors"), f"Expected ok=false with errors, got {data}"
    if substr:
        joined = " ".join(str(e) for e in data["errors"])
        assert substr.lower() in joined.lower(), f"Expected {substr!r} in errors {data['errors']}"
    return data


def _make_png_bytes(width: int = 2, height: int = 2, compress_level: int = 6) -> bytes:
    """Build a valid RGB PNG in pure stdlib (adjustable size for <=512KB / >512KB / >2MB tests)."""
    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + (b"\x3b\x5b\xdb" * width)
    raw = row * height
    idat = zlib.compress(raw, compress_level)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _base_concept(slug: str = "smoke-concept", graph_id: str = "smoke-v1") -> Dict[str, Any]:
    return {
        "schema_version": "1.2",
        "graph_id": graph_id,
        "slug": slug,
        "round": 1,
        "mode": "concept",
        "language": "zh",
        "question": "核心概念如何通过两条路径解释问题？",
        "root_id": "idx",
        "focus_id": "idx",
        "applied_deltas": [],
        "nodes": [
            {
                "id": "idx",
                "label": "测试核心概念",
                "english": "Core Idea",
                "summary": "用于验证渲染与合并的核心节点。",
                "detail": "深入说明：包含算例 2×1024 = 2048 B 与安全转义测试 </script><script>alert(1)</script>。",
                "analogy": "像主干网络。",
                "analogy_limit": "忽略极端边界。",
                "source": "model",
            },
            {"id": "b1", "label": "前置条件 A", "summary": "核心概念依赖的前提。", "source": "model"},
            {"id": "b2", "label": "对照方案 B", "summary": "与核心概念平行对比。", "source": "model"},
            {"id": "d1", "label": "机理第一步", "summary": "第一步演化。", "source": "model"},
            {
                "id": "d2",
                "label": "机理第二步",
                "summary": "第二步展开，两条路径共用。",
                "detail": "共用节点详情：验证跨路径汇聚边界。",
                "source": "model",
                "unverified_claims": ["经验阈值未检索核实"],
            },
            {"id": "mk1", "label": "特殊编号节点 mk1", "summary": "验证 SVG 前缀替换不破坏 data-id='mk1'。", "source": "model"},
        ],
        "edges": [
            {"source": "b1", "target": "idx", "relation": "前置依赖", "relation_type": "prerequisite", "directed": True},
            {"source": "b2", "target": "idx", "relation": "平行对照", "relation_type": "contrasts", "directed": False},
            {"source": "idx", "target": "d1", "relation": "启动", "relation_type": "causes", "directed": True},
            {"source": "d1", "target": "d2", "relation": "递进", "relation_type": "supports", "directed": True},
            {"source": "idx", "target": "mk1", "relation": "分支", "relation_type": "applies_to", "directed": True},
            {"source": "mk1", "target": "d2", "relation": "交汇", "relation_type": "supports", "directed": True},
        ],
        "view": {
            "bfs_ids": ["b1", "b2"],
            "lanes": [
                {"id": "l1", "title": "路径 1：核心机理", "anchor_id": "idx", "node_ids": ["d1", "d2"]},
                {"id": "l2", "title": "路径 2：分支对照", "anchor_id": "idx", "node_ids": ["mk1", "d2"]},
            ],
        },
        "closure_edges": [
            {"from": "d2", "to": "idx", "kind": "anchor", "label": "回扣主干定义"}
        ],
        "next_hops": [
            {"node_id": "d2", "title": "深入了解共用节点", "question": "展开 d2 的具体机制。", "recommended": True},
            {"node_id": "mk1", "title": "查看 mk1 分支", "question": "展开 mk1 的适用边界。"},
        ],
    }


def _figure_graph() -> Dict[str, Any]:
    g = _base_concept("smoke-figure", "smoke-fig-v1")
    g["mode"] = "figure"
    g["language"] = "en"
    for n in g["nodes"]:
        if n["id"] in ("idx", "b1"):
            n["source"] = "figure"
            n["source_ref"] = "Fig 2B bottom-left" if n["id"] == "b1" else "Fig 2A center"
        else:
            n["source"] = "model"
    g["next_hops"] = [
        {"node_id": "d2", "title": "Explore shared step", "question": "Explain d2 in detail.", "recommended": True},
        {"node_id": "mk1", "title": "Inspect mk1 branch", "question": "Explain mk1 boundary."},
    ]
    return g


def test_contrast_and_aabb() -> None:
    assert rs.RENDERER_VERSION == "1.5.0", f"Expected RENDERER_VERSION 1.5.0, got {rs.RENDERER_VERSION}"
    assert rs.SCHEMA_VERSION == "1.2", f"Expected SCHEMA_VERSION 1.2, got {rs.SCHEMA_VERSION}"

    ok, failures = rs.check_palette_contrast()
    assert ok, f"WCAG AA contrast failed: {failures}"

    # Backward-compatible 3-tuple _edge_between + 4-tuple _resolve_edge
    sample_edges = [{"source": "b", "target": "a", "relation": "反向", "directed": True}]
    eb = rs._edge_between(sample_edges, "a", "b")
    assert isinstance(eb, tuple) and len(eb) == 3, f"_edge_between must remain a 3-tuple, got {eb}"
    if hasattr(rs, "_resolve_edge"):
        re4 = rs._resolve_edge(sample_edges, "a", "b")
        assert len(re4) == 4 and re4[0] == "反向" and re4[1] is True and re4[2] is False and re4[3] is True, re4

    # Calibrated CJK bold invariance & uppercase width sanity
    w_cjk_norm = rs.measure_text_px("一二三四五六七八九十", 14, bold=False)
    w_cjk_bold = rs.measure_text_px("一二三四五六七八九十", 14, bold=True)
    assert abs(w_cjk_norm - w_cjk_bold) < 1e-6, f"CJK width must not inflate on bold: {w_cjk_norm} vs {w_cjk_bold}"
    w_upper = rs.measure_text_px("UUUUUUUUUU", 14, bold=False)
    assert w_upper >= 10 * 14 * 0.70, f"Standard uppercase width under-calibrated: {w_upper}"

    # Positive & negative AABB test
    g = _base_concept()
    svg, meta = rs.render_svg_and_layout(g)
    assert not meta["geo_errors"], f"Unexpected geometry errors: {meta['geo_errors']}"

    err, _ = rs._check_layout_geometry(
        [("a", (10, 10, 110, 60)), ("b", (50, 20, 150, 70))],
        [], [], [], 200, 200,
    )
    assert err and "Card collision" in err[0], f"Expected collision error, got {err}"

    err_pill, _ = rs._check_layout_geometry(
        [("a", (10, 10, 110, 60))],
        [("p1", (90, 20, 140, 40))],
        [], [], 200, 200,
    )
    assert err_pill and "Pill-card collision" in err_pill[0], f"Expected pill-card error, got {err_pill}"


def test_bad_inputs_autoheal_and_merge_safety(home: Path, cwd: Path) -> None:
    g_path = cwd / "g.json"
    tmp_store = home / "tmp_inputs"
    tmp_store.mkdir(parents=True, exist_ok=True)
    base_file = tmp_store / "base.json"
    base_file.write_text(json.dumps(_base_concept(), ensure_ascii=False), encoding="utf-8")

    # 1. Unambiguous from/to on add_edges auto-heals with warning (rc=0); conflicting from + source fails (rc=4)
    from_to_delta = {
        "schema_version": "1.2", "graph_id": "smoke-v1", "delta_id": "r2-ft", "base_round": 1, "focus_id": "d2",
        "add_nodes": [{"id": "n1", "axis": "dfs", "label": "新节点", "summary": "说明"}],
        "add_edges": [{"from": "d2", "to": "n1", "relation": "触发", "relation_type": "causes"}],
        "next_hops": [
            {"node_id": "n1", "title": "看新节点", "question": "问1"},
            {"node_id": "d2", "title": "看原节点", "question": "问2"},
        ],
    }
    p_ft = _run_cli(["--stdin", "--lint", "--merge", str(base_file)], cwd, home, json.dumps(from_to_delta, ensure_ascii=False))
    assert p_ft.returncode == 0, f"Unambiguous from/to should heal with warning: {p_ft.stdout} {p_ft.stderr}"
    ft_res = json.loads(p_ft.stdout)
    assert ft_res["ok"] is True and ft_res.get("warnings"), f"Expected warning for from/to alias, got {ft_res}"

    conflict_edge_keys = dict(
        from_to_delta,
        delta_id="r2-conflict-keys",
        add_edges=[{"from": "d1", "source": "d2", "to": "n1", "target": "n1", "relation": "触发", "relation_type": "causes"}],
    )
    _assert_structured_error(_run_cli(["--stdin", "--lint", "--merge", str(base_file)], cwd, home, json.dumps(conflict_edge_keys)), 4)

    missing_endpoints = dict(from_to_delta, delta_id="r2-missing-ep", add_edges=[{"relation": "无端点"}])
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(missing_endpoints)), 4)

    # 2. Unknown node_id NEVER fuzzy-rewritten: fails rc=4 with close-match hint ("mk1")
    typo_hop = _base_concept()
    typo_hop["next_hops"] = [
        {"node_id": "mk2", "title": "拼写错误节点", "question": "q1"},
        {"node_id": "d2", "title": "正常节点", "question": "q2"},
    ]
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(typo_hop, ensure_ascii=False)), 4, "mk1")

    # 3. >6 add_nodes, null elements, bad enums, 1-item next_hops
    too_many = dict(from_to_delta, add_edges=[], add_nodes=[{"id": f"x{i}", "label": f"N{i}", "summary": "S"} for i in range(7)])
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(too_many)), 4, "max 6")

    null_node = dict(from_to_delta, add_edges=[], add_nodes=[None])
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(null_node)), 4)

    null_view = dict(_base_concept(), view=None)
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(null_view)), 4, "view must be")

    bad_enum = dict(_base_concept())
    bad_enum["edges"] = [{"source": "b1", "target": "idx", "relation": "x", "relation_type": "bogus"}]
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(bad_enum)), 4, "relation_type")

    bad_hops = dict(_base_concept(), next_hops=[{"node_id": "d2", "title": "只有一项", "question": "q"}])
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(bad_hops)), 4, "2-4")

    # 4. next_hops[].title tiers: 13-20 CJK warns (rc=0); >20 CJK still errors (rc=4)
    med_title = _base_concept()
    med_title["next_hops"] = [
        {"node_id": "d2", "title": "这是一个十六个汉字的中等偏长标题", "question": "q1"},
        {"node_id": "mk1", "title": "正常短标题", "question": "q2"},
    ]
    p_med = _run_cli(["--stdin", "--lint"], cwd, home, json.dumps(med_title, ensure_ascii=False))
    assert p_med.returncode == 0, f"16-CJK title must warn instead of error: {p_med.stdout} {p_med.stderr}"
    assert json.loads(p_med.stdout).get("warnings"), "Expected warning on 16-CJK next_hops title"

    huge_title = _base_concept()
    huge_title["next_hops"] = [
        {"node_id": "d2", "title": "超过二十个汉字的超级无敌冗长啰嗦标题必须直接报错拦截", "question": "q1"},
        {"node_id": "mk1", "title": "正常标题", "question": "q2"},
    ]
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(huge_title, ensure_ascii=False)), 4)

    # 5. Wrong base graph caught equally by --lint --merge and --merge
    other_base = tmp_store / "other.json"
    other_base.write_text(json.dumps(_base_concept("other", "other-v1"), ensure_ascii=False), encoding="utf-8")
    good_delta = dict(from_to_delta, add_edges=[{"source": "d2", "target": "n1", "relation": "触发", "relation_type": "causes", "directed": True}])
    _assert_structured_error(_run_cli(["--stdin", "--lint", "--merge", str(other_base)], cwd, home, json.dumps(good_delta)), 4, "mismatch")
    _assert_structured_error(_run_cli(["--stdin", "--merge", str(other_base)], cwd, home, json.dumps(good_delta)), 4, "mismatch")

    # 6. E5 Fix: --merge latest MUST reject delta with missing or mismatched graph_id/slug
    ws_e5 = home / "ws_e5"
    ws_e5.mkdir(parents=True, exist_ok=True)
    assert _run_cli(["--stdin"], ws_e5, home, json.dumps(_base_concept("kv-map", "kv-id"), ensure_ascii=False)).returncode == 0
    assert _run_cli(["--stdin"], ws_e5, home, json.dumps(_base_concept("cfdna-map", "cfdna-id"), ensure_ascii=False)).returncode == 0
    orphan_delta = {
        "focus": "idx",
        "lanes": [{"title": "幽灵分支", "steps": [{"id": "ghost1", "label": "幽灵节点", "summary": "缺省 graph_id"}]}],
        "next": [["ghost1", "查看幽灵节点", "问1"], ["d2", "查看原节点", "问2"]],
    }
    _assert_structured_error(_run_cli(["--stdin", "--merge", "latest"], ws_e5, home, json.dumps(orphan_delta, ensure_ascii=False)), 4)
    wrong_latest_delta = dict(orphan_delta, graph_id="kv-id")
    _assert_structured_error(_run_cli(["--stdin", "--merge", "latest"], ws_e5, home, json.dumps(wrong_latest_delta, ensure_ascii=False)), 4)

    # 7. merge_delta node/edge/closure field conflict rejections
    node_conflict = {
        "schema_version": "1.2", "graph_id": "smoke-v1", "delta_id": "r2-nc", "base_round": 1, "focus_id": "d2",
        "add_nodes": [{"id": "d1", "axis": "dfs", "label": "篡改已有节点标题", "summary": "第一步演化。"}],
        "add_edges": [],
        "next_hops": [{"node_id": "d2", "title": "看原节点", "question": "q1"}, {"node_id": "mk1", "title": "看分支", "question": "q2"}],
    }
    _assert_structured_error(_run_cli(["--stdin", "--merge", str(base_file)], cwd, home, json.dumps(node_conflict, ensure_ascii=False)), 4)

    edge_conflict = {
        "schema_version": "1.2", "graph_id": "smoke-v1", "delta_id": "r2-ec", "base_round": 1, "focus_id": "d2",
        "add_nodes": [{"id": "n_ok", "axis": "dfs", "label": "合规新增", "summary": "说明"}],
        "add_edges": [
            {"source": "d2", "target": "n_ok", "relation": "展开", "relation_type": "causes", "directed": True},
            {"source": "idx", "target": "d1", "relation": "启动", "relation_type": "causes", "directed": False},
        ],
        "next_hops": [{"node_id": "n_ok", "title": "看新节点", "question": "q1"}, {"node_id": "mk1", "title": "看分支", "question": "q2"}],
    }
    _assert_structured_error(_run_cli(["--stdin", "--merge", str(base_file)], cwd, home, json.dumps(edge_conflict, ensure_ascii=False)), 4)

    closure_conflict = {
        "schema_version": "1.2", "graph_id": "smoke-v1", "delta_id": "r2-cc", "base_round": 1, "focus_id": "d2",
        "add_nodes": [{"id": "n_ok2", "axis": "dfs", "label": "合规新增2", "summary": "说明"}],
        "add_edges": [{"source": "d2", "target": "n_ok2", "relation": "展开", "relation_type": "causes", "directed": True}],
        "add_closure_edges": [{"from": "d2", "to": "idx", "kind": "cross_branch", "label": "篡改回环类型"}],
        "next_hops": [{"node_id": "n_ok2", "title": "看新节点", "question": "q1"}, {"node_id": "mk1", "title": "看分支", "question": "q2"}],
    }
    _assert_structured_error(_run_cli(["--stdin", "--merge", str(base_file)], cwd, home, json.dumps(closure_conflict, ensure_ascii=False)), 4)
    assert not g_path.exists()


def test_compact_format_and_report_contract(home: Path, cwd: Path) -> None:
    out_dir = home / "compact_out"
    compact_r1 = {
        "format": "compact-1",
        "slug": "compact-kv",
        "mode": "concept",
        "lang": "zh",
        "question": "KV Cache 如何用显存换延迟？",
        "root": {
            "id": "idx",
            "label": "KV Cache（键值缓存）",
            "en": "Key-Value Cache",
            "summary": "缓存历史 K/V 张量，避免自回归解码重复做前缀线性投影。",
            "detail": "注意：缓存省掉的是历史 token 的 K/V 投影，当前步注意力仍需扫描历史键值。",
            "analogy": "像把算过的中间表留在桌面上。",
            "limit": "序列越长每步读取历史表的带宽开销越大。",
        },
        "rel": [
            {"id": "r_pre", "label": "因果自注意力", "summary": "掩码保证历史键值不随未来 token 改变。", "rel": "数学前提", "type": "prerequisite"},
            {"id": "r_cmp", "label": "状态空间模型", "summary": "固定状态大小 O(1) 递推。", "rel": "常数状态对照", "type": "contrasts"},
            {"id": "r_app", "label": "PagedAttention", "summary": "按页块管理碎片。", "rel": "系统治理", "type": "applies_to", "dir": "->"},
        ],
        "lanes": [
            {
                "title": "机制与公式",
                "steps": [
                    {"id": "s1", "label": "Prefill 与 Decode", "summary": "首轮并行算全量，后续逐词增量。", "rel": "双阶段拆解", "type": "causes"},
                    {
                        "id": "s2",
                        "label": "2·B·L·H_kv·d·S·bytes",
                        "summary": "显存随层数、KV 头数、序列长度线性增长。",
                        "detail": "算例：32 层、8 个 KV 头、128 维、FP16 下单 token 占 128 KiB。",
                        "rel": "定量累积",
                        "type": "causes",
                        "unverified": ["具体型号默认配置待核验"],
                    },
                ],
            },
            {
                "title": "带宽与压缩",
                "steps": [
                    {"id": "s3", "label": "GQA 分组共享", "summary": "将 H_kv 缩小为查询头数的几分之一。", "rel": "压缩头数", "type": "part_of"},
                    {"use": "s2", "rel": "直接削减公式中的 H_kv", "type": "supports"},
                ],
            },
        ],
        "loops": [
            ["s2", "idx", "anchor", "体积决定每步 HBM 读取上限"]
        ],
        "next": [
            ["s2", "核算显存精确账单", "按 32k 上下文核算 GiB 级显存开销。"],
            ["r_app", "了解分页块表调度", "展开 PagedAttention 如何消除外部碎片。"],
        ],
    }

    p1 = _run_cli(["--stdin", "--out-dir", str(out_dir), "--report"], cwd, home, json.dumps(compact_r1, ensure_ascii=False))
    assert p1.returncode == 0, f"Compact R1 --report failed: {p1.stdout} {p1.stderr}"
    rep1 = json.loads(p1.stdout)
    for req_key in (
        "ok", "graph_id", "slug", "round", "mode", "focus_id", "root_id", "path",
        "new_node_ids", "html_path", "svg_path", "round_html_path", "round_svg_path",
        "graph_path", "merge_handle", "outline", "next_hops", "terminal", "warnings",
    ):
        assert req_key in rep1, f"Missing required --report key {req_key!r} in {list(rep1.keys())}"

    assert rep1["ok"] is True and rep1["round"] == 1 and rep1["slug"] == "compact-kv"
    assert "* [" in rep1["outline"] and "KV Cache" in rep1["outline"]
    expected_handle_r1 = f"{rep1['graph_path']}@{rep1['graph_id']}#r1"
    assert rep1["merge_handle"] == expected_handle_r1, f"Bad merge_handle: {rep1['merge_handle']} != {expected_handle_r1}"

    r1_html = Path(rep1["html_path"])
    r1_svg = Path(rep1["svg_path"])
    assert r1_html.name == "compact-kv.html" and r1_html.is_file()
    assert r1_svg.name == "compact-kv.svg" and r1_svg.is_file()
    assert rep1["round_html_path"] == rep1["html_path"], "Default single-file mode must point round_html_path to <slug>.html"
    assert rep1["round_svg_path"] == rep1["svg_path"], "Default single-file mode must point round_svg_path to <slug>.svg"
    assert not (out_dir / "compact-kv-r1.html").exists(), "Default mode must not spawn -r1.html"
    assert not (out_dir / "compact-kv-traverse.html").exists(), "Default mode must not spawn -traverse.html"
    assert not (out_dir / "compact-kv-overview.html").exists(), "R1 must not emit overview.html"
    r1_bytes = r1_html.read_bytes()

    persisted1 = json.loads(Path(rep1["graph_path"]).read_text(encoding="utf-8"))
    assert persisted1["schema_version"] == "1.2"
    assert len(persisted1["nodes"]) == 7, f"Shared node 's2' must not duplicate; got {len(persisted1['nodes'])}"
    assert persisted1["next_hops"][0].get("recommended") is True, "First next_hop should auto-mark recommended"

    # Compact Round-2 Delta via merge_handle
    compact_r2 = {
        "focus": "s2",
        "rel": [
            {"id": "s2_iec", "label": "MiB 与 GiB 二进制口径", "summary": "1 GiB = 1024³ B，与十进制 GB 相差 7.37%。", "rel": "单位口径", "type": "contrasts"}
        ],
        "lanes": [
            {
                "title": "长上下文扩展",
                "steps": [
                    {"id": "s2_long", "label": "128k 上下文显存暴涨", "summary": "批量并发时 KV 体积可超过权重本身。", "detail": "详细推导：batch=8 时显存翻 8 倍。", "rel": "线性放大", "type": "causes"}
                ],
            }
        ],
        "next": [
            ["s2_long", "探讨量化 KV 压缩", "FP8 / INT4 KV 量化如何降低带宽压力？"],
            ["s2_iec", "核对显存容量单位", "显卡标称 GB 与框架分配 GiB 如何换算？"],
        ],
    }
    p2 = _run_cli(
        ["--stdin", "--merge", rep1["merge_handle"], "--report"],
        cwd, home, json.dumps(compact_r2, ensure_ascii=False),
    )
    assert p2.returncode == 0, f"Compact R2 --merge <handle> --report failed: {p2.stdout} {p2.stderr}"
    rep2 = json.loads(p2.stdout)
    assert rep2["round"] == 2 and rep2["focus_id"] == "s2"
    assert rep2["merge_handle"] == f"{rep2['graph_path']}@{rep2['graph_id']}#r2"

    # Single-file in-place iteration: <slug>.html is updated in-place, ZERO -r1/-r2/-traverse HTML proliferation!
    assert Path(rep2["html_path"]) == r1_html and r1_html.is_file()
    assert r1_html.read_bytes() != r1_bytes, "Single <slug>.html must update in-place on Round 2!"
    assert rep2["round_html_path"] == rep2["html_path"] and Path(rep2["svg_path"]).name == "compact-kv.svg"
    html_files_default = sorted(p.name for p in out_dir.glob("*.html"))
    assert html_files_default == ["compact-kv.html"], f"Expected ONLY single compact-kv.html, got {html_files_default}"
    svg_files_default = sorted(p.name for p in out_dir.glob("*.svg"))
    assert svg_files_default == ["compact-kv.svg"], f"Expected ONLY single compact-kv.svg, got {svg_files_default}"
    assert not rep2.get("overview_html_path"), f"overview_html_path must be empty/omitted by default: {rep2.get('overview_html_path')}"

    # Opt-in --keep-history explicitly writes -r<N>.html/.svg when requested
    d3_hist = {
        "focus": "s2_long",
        "lanes": [{"title": "量化压缩", "steps": [{"id": "s3_fp8", "label": "FP8 KV 量化", "summary": "带宽减半。", "rel": "压缩", "type": "supports"}]}],
        "next": [["s3_fp8", "误差分析", "FP8 量化误差边界？"], ["s2_iec", "回到单位", "单位换算？"]],
    }
    p3_hist = _run_cli(
        ["--stdin", "--merge", rep2["merge_handle"], "--keep-history", "--report"],
        cwd, home, json.dumps(d3_hist, ensure_ascii=False),
    )
    assert p3_hist.returncode == 0, f"R3 --keep-history failed: {p3_hist.stdout} {p3_hist.stderr}"
    rep3 = json.loads(p3_hist.stdout)
    assert Path(rep3["html_path"]).name == "compact-kv.html"
    assert Path(rep3["round_html_path"]).name == "compact-kv-r3.html" and Path(rep3["round_html_path"]).is_file()
    html3_txt = Path(rep3["html_path"]).read_text(encoding="utf-8")
    assert 'class="view view-r2"' in html3_txt and '"2": "vr-r2"' in html3_txt, (
        "Single living <slug>.html at Round 3 must embed Round 2's historical focus view (view-r2) for round-history switching!"
    )

    # Stale handle (#r1 when graph is now at r2) and mismatched graph_id handle must fail
    stale_delta = {
        "focus": "s2_long",
        "lanes": [{"title": "过期测试", "steps": [{"id": "s2_x", "label": "过期节点", "summary": "不应写入"}]}],
        "next": [["s2_x", "不应成功", "q1"], ["s2_iec", "回到单位", "q2"]],
    }
    _assert_structured_error(_run_cli(["--stdin", "--merge", rep1["merge_handle"]], cwd, home, json.dumps(stale_delta, ensure_ascii=False)), (2, 4))
    bad_id_handle = f"{rep2['graph_path']}@wrong-graph-id#r2"
    _assert_structured_error(_run_cli(["--stdin", "--merge", bad_id_handle], cwd, home, json.dumps(stale_delta, ensure_ascii=False)), (2, 4))

    # --emit-overview opt-in writes <slug>-overview.html (test via zero-node terminal wrap-up on rep3)
    p3_ov = _run_cli(
        ["--stdin", "--merge", rep3["merge_handle"], "--emit-overview", "--report"],
        cwd, home, json.dumps({"terminal": True}),
    )
    assert p3_ov.returncode == 0, p3_ov.stderr
    rep3_ov = json.loads(p3_ov.stdout)
    assert (out_dir / "compact-kv-overview.html").is_file(), "--emit-overview failed to write -overview.html"
    assert rep3_ov.get("overview_html_path"), "Expected overview_html_path when --emit-overview is passed"


def test_semantics_dom_svg_and_layout_bugs(home: Path, cwd: Path) -> None:
    sem_dir = home / "sem_out"
    # 1. Step-0 relation pill, directed:false, reverse edge, source_ref, </script> escaping, edge-aware prompt
    sem_graph = {
        "schema_version": "1.2",
        "graph_id": "sem-v1",
        "slug": "sem-check",
        "round": 1,
        "mode": "figure",
        "language": "zh",
        "question": "验证零步关系标签、无向边、反向边、图源位置与脚本转义。",
        "root_id": "idx",
        "focus_id": "idx",
        "nodes": [
            {
                "id": "idx",
                "label": "闭环控制中枢",
                "summary": "控制器主节点。",
                "detail": "安全测试载荷：</script><script>window.__xss=1</script> 结束。",
                "source": "figure",
                "source_ref": "图 1A 中央框",
            },
            {
                "id": "b_src",
                "label": "测量传感器",
                "summary": "提供实时反馈读数。",
                "source": "figure",
                "source_ref": "图 1B 右下角",
            },
            {"id": "s_fwd", "label": "正向驱动步", "summary": "正向输出执行。", "source": "figure", "source_ref": "图 1A 右侧"},
            {"id": "s_undir", "label": "无向耦合态", "summary": "双向等势平衡。", "source": "model"},
            {"id": "s_rev", "label": "反向回传源", "summary": "沿路径向上反向指向起点。", "source": "model"},
        ],
        "edges": [
            {"source": "b_src", "target": "idx", "relation": "采样输入", "relation_type": "prerequisite", "directed": True},
            {"source": "idx", "target": "s_fwd", "relation": "零步启动", "relation_type": "causes", "directed": True},
            {"source": "s_fwd", "target": "s_undir", "relation": "等势耦合", "relation_type": "contrasts", "directed": False},
            {"source": "s_rev", "target": "idx", "relation": "反向抑制", "relation_type": "confounds", "directed": True},
        ],
        "view": {
            "bfs_ids": ["b_src"],
            "lanes": [
                {"id": "l1", "title": "正向与无向链", "anchor_id": "idx", "node_ids": ["s_fwd", "s_undir"]},
                {"id": "l2", "title": "反向溯源链", "anchor_id": "idx", "node_ids": ["s_rev"]},
            ],
        },
        "closure_edges": [],
        "next_hops": [
            {"node_id": "s_fwd", "title": "查看正向驱动", "question": "展开正向驱动细节。", "recommended": True},
            {"node_id": "s_undir", "title": "查看无向耦合", "question": "展开无向耦合条件。"},
        ],
    }

    p_rep = _run_cli(["--stdin", "--out-dir", str(sem_dir), "--report"], cwd, home, json.dumps(sem_graph, ensure_ascii=False))
    assert p_rep.returncode == 0, f"sem_graph --report failed: {p_rep.stdout} {p_rep.stderr}"
    rep = json.loads(p_rep.stdout)
    outline = rep["outline"]

    # Step-0 relation ("零步启动") & source_ref ("图 1B 右下角") must appear in ASCII outline
    assert "零步启动" in outline, f"Step-0 relation dropped from outline:\n{outline}"
    assert "图 1B 右下角" in outline or "图 1A" in outline, f"source_ref missing from outline:\n{outline}"
    assert "--" in outline and "<-" in outline, f"Undirected/reverse markers missing in outline:\n{outline}"

    p_mmd = _run_cli(["--stdin", "--out-dir", str(sem_dir), "--mermaid"], cwd, home, json.dumps(sem_graph, ensure_ascii=False))
    assert p_mmd.returncode == 0, p_mmd.stderr
    mmd = p_mmd.stdout
    assert "---" in mmd and "<-->" not in mmd, f"Undirected edge must render as '---' in Mermaid:\n{mmd}"
    assert re.search(r"N_s_rev\s+-->.*N_idx", mmd), f"Reverse edge must preserve true source-->target in Mermaid:\n{mmd}"

    svg_txt = Path(rep["svg_path"]).read_text(encoding="utf-8")
    html_txt = Path(rep["html_path"]).read_text(encoding="utf-8")

    # Standalone SVG must retain its own <style>; SVG must render step-0 relation pill
    assert "<style>" in svg_txt and "零步启动" in svg_txt
    # Each .node wrapped in <a href="#nd-..." class="node-a">
    assert 'href="#nd-idx"' in html_txt and 'class="node-a"' in html_txt
    # Full-node <details> directory for No-JS reading
    assert 'class="all-nodes"' in html_txt
    for nid in ("idx", "b_src", "s_fwd", "s_undir", "s_rev"):
        assert f'id="nd-{nid}"' in html_txt, f"Missing static <details id='nd-{nid}'> card"
    # source_ref visible in HTML (#d-src and static cards)
    assert 'id="d-src"' in html_txt and "图 1B 右下角" in html_txt
    # Inline <script> must escape '<' as \u003c so literal </script> inside JSON never breaks script tag
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html_txt, flags=re.S)
    assert scripts, "Expected inline <script> in HTML"
    for sc in scripts:
        assert "window.__xss=1</script>" not in sc and "\\u003c" in sc, "Inline script JSON failed to escape '<' as \\u003c"
    # WCAG .is-dim: dimmed nodes must not drop text opacity to .22
    assert not re.search(r"\.node\.is-dim\s*\{\s*opacity\s*:\s*0?\.2", html_txt), ".node.is-dim must keep WCAG text contrast"
    # Edge-aware follow-up prompt on non-next_hops node b_src
    blind_prompt = "继续了解「测量传感器」的原理与适用条件。"
    assert blind_prompt not in html_txt, "Non-next_hops node with incident edges still used blind generic prompt template"

    # 2. Round-2 Overview False Root Links Fix + SVG_STYLE hoisting in multi-view HTML (plus v1.2 figure mode source check)
    d_v12_missing_src = {
        "schema_version": "1.2",
        "graph_id": "sem-v1",
        "delta_id": "r2-no-src",
        "base_round": 1,
        "focus_id": "s_fwd",
        "add_nodes": [{"id": "s_child", "axis": "dfs", "lane_title": "子级展开链", "label": "子级步骤", "summary": "v1.2 缺省 source 应报错。"}],
        "add_edges": [{"source": "s_fwd", "target": "s_child", "relation": "展开", "relation_type": "causes", "directed": True}],
        "next_hops": [
            {"node_id": "s_child", "title": "继续深入子级", "question": "展开 s_child"},
            {"node_id": "b_src", "title": "查看传感器", "question": "展开 b_src"},
        ],
    }
    _assert_structured_error(
        _run_cli(["--stdin", "--merge", rep["merge_handle"], "--report"], cwd, home, json.dumps(d_v12_missing_src, ensure_ascii=False)),
        4,
        "source",
    )

    d_sem_r2 = {
        "focus": "s_fwd",
        "lanes": [
            {"title": "子级展开链", "steps": [{"id": "s_child", "label": "子级步骤", "summary": "挂在 s_fwd 下而非根节点 idx。", "source": "model"}]}
        ],
        "next": [["s_child", "继续深入子级", "展开 s_child"], ["b_src", "查看传感器", "展开 b_src"]],
    }
    p_sem2 = _run_cli(["--stdin", "--merge", rep["merge_handle"], "--report"], cwd, home, json.dumps(d_sem_r2, ensure_ascii=False))
    assert p_sem2.returncode == 0, p_sem2.stderr
    rep2 = json.loads(p_sem2.stdout)
    html2 = Path(rep2["html_path"]).read_text(encoding="utf-8")
    # False root link idx -> s_child MUST NOT exist anywhere in HTML/overview SVG!
    assert not re.search(r'data-from="idx"\s+data-to="s_child"', html2), "False root link data-from='idx' data-to='s_child' in overview!"
    assert re.search(r'data-from="s_fwd"\s+data-to="s_child"', html2), "Expected true anchor link data-from='s_fwd' data-to='s_child'"
    # SVG_STYLE hoisted once into HTML <head> rather than duplicated inside both inline <svg>s
    inline_svgs = re.findall(r"<svg\b.*?</svg>", html2, flags=re.S)
    assert len(inline_svgs) == 2, f"Expected 2 inline SVGs (focus + overview), got {len(inline_svgs)}"
    for isvg in inline_svgs:
        assert "<style>" not in isvg, "Inline SVG inside HTML should not duplicate <style> block"
    assert "<style>" in Path(rep2["svg_path"]).read_text(encoding="utf-8"), "Standalone .svg must keep <style>"

    # 3. Layout Bug 1: R2 --compact with two 18-CJK-char labels + visible .seg switcher
    bug1_dir = home / "bug1_compact"
    lbl18_root = "一二三四五六七八九十一二三四五六七八"
    lbl18_step = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未"
    g_bug1 = {
        "format": "compact-1",
        "slug": "compact-18cjk",
        "question": "测试双十八字面包屑紧凑视图不碰撞。",
        "root": {"id": "idx", "label": lbl18_root, "summary": "十八字根节点。"},
        "rel": [
            {"id": "b1", "label": "关联甲", "summary": "摘要甲。", "rel": "前提", "type": "prerequisite"},
            {"id": "b2", "label": "关联乙", "summary": "摘要乙。", "rel": "对照", "type": "contrasts"},
        ],
        "lanes": [
            {"title": "主路径", "steps": [{"id": "d1", "label": lbl18_step, "summary": "十八字子节点。", "rel": "推进", "type": "causes"}]}
        ],
        "next": [["d1", "展开十八字子节点", "q1"], ["b1", "查看关联甲", "q2"]],
    }
    p_b1_r1 = _run_cli(["--stdin", "--out-dir", str(bug1_dir), "--compact", "--report"], cwd, home, json.dumps(g_bug1, ensure_ascii=False))
    assert p_b1_r1.returncode == 0, f"Bug 1 R1 --compact failed: {p_b1_r1.stderr}"
    h_b1 = json.loads(p_b1_r1.stdout)["merge_handle"]
    d_bug1 = {
        "focus": "d1",
        "lanes": [{"title": "二级展开", "steps": [{"id": "d2", "label": "二级子节点", "summary": "验证紧凑多轮视图切换器可见。"}]}],
        "next": [["d2", "继续二级节点", "q1"], ["b2", "查看关联乙", "q2"]],
    }
    p_b1_r2 = _run_cli(["--stdin", "--merge", h_b1, "--compact", "--report"], cwd, home, json.dumps(d_bug1, ensure_ascii=False))
    assert p_b1_r2.returncode == 0, f"Bug 1 R2 --compact 18-CJK crumbs crashed: {p_b1_r2.stdout} {p_b1_r2.stderr}"
    html_b1_r2 = Path(json.loads(p_b1_r2.stdout)["html_path"]).read_text(encoding="utf-8")
    assert 'class="seg"' in html_b1_r2, "Multi-round --compact HTML missing .seg switcher"
    assert ".compact .top{display:none}" not in html_b1_r2, ".compact .top{display:none} hides .seg in multi-round compact mode!"

    # 4. Layout Bug 2 (R1 --compact with 4 16-CJK BFS nodes & lanes=[]) & Bug 3 (all-caps "UUUUUUUUUUUU" pill)
    g_bug23 = {
        "schema_version": "1.2",
        "graph_id": "bug23",
        "slug": "bug23-check",
        "round": 1,
        "mode": "concept",
        "language": "zh",
        "question": "验证无路径侧栏眉题与全大写胶囊宽度。",
        "root_id": "idx",
        "focus_id": "idx",
        "nodes": [
            {"id": "idx", "label": "中心节点", "summary": "中心摘要。"},
            {"id": "c1", "label": "十六字横向关联概念测试节点甲乙丙", "summary": "摘要1。"},
            {"id": "c2", "label": "十六字横向关联概念测试节点丁戊己", "summary": "摘要2。"},
            {"id": "c3", "label": "十六字横向关联概念测试节点庚辛壬", "summary": "摘要3。"},
            {"id": "c4", "label": "十六字横向关联概念测试节点癸子丑", "summary": "摘要4。"},
        ],
        "edges": [
            {"source": "c1", "target": "idx", "relation": "UUUUUUUUUUUU", "relation_type": "prerequisite", "directed": True},
            {"source": "c2", "target": "idx", "relation": "WWWWWWWW", "relation_type": "supports", "directed": True},
            {"source": "idx", "target": "c3", "relation": "UUUUUUUUUUUU", "relation_type": "applies_to", "directed": True},
            {"source": "idx", "target": "c4", "relation": "HHHHHHHHHHHH", "relation_type": "causes", "directed": True},
        ],
        "view": {"bfs_ids": ["c1", "c2", "c3", "c4"], "lanes": []},
        "closure_edges": [],
        "next_hops": [
            {"node_id": "c1", "title": "查看甲节点", "question": "q1"},
            {"node_id": "c3", "title": "查看庚节点", "question": "q2"},
        ],
    }
    p_b23 = _run_cli(["--stdin", "--out-dir", str(home / "bug23"), "--compact"], cwd, home, json.dumps(g_bug23, ensure_ascii=False))
    assert p_b23.returncode == 0, f"Bug 2/3 compact uppercase/eyebrow check failed: {p_b23.stdout} {p_b23.stderr}"


def test_image_flag_and_inheritance(home: Path, cwd: Path) -> None:
    img_store = home / "img_inputs"
    img_store.mkdir(parents=True, exist_ok=True)

    small_png = img_store / "tiny.png"
    small_png.write_bytes(_make_png_bytes(4, 4, compress_level=6))
    assert small_png.stat().st_size < 1024

    # 1. Valid <=512KB PNG embeds data:image/png;base64 in HTML, copies source_figure.png, NEVER puts base64 in graph.json
    fig_dir = home / "fig_embed"
    p1 = _run_cli(
        ["--stdin", "--out-dir", str(fig_dir), "--image", str(small_png), "--report"],
        cwd, home, json.dumps(_figure_graph(), ensure_ascii=False),
    )
    assert p1.returncode == 0, f"--image tiny.png failed: {p1.stdout} {p1.stderr}"
    rep1 = json.loads(p1.stdout)
    assert (fig_dir / "source_figure.png").is_file(), "source_figure.png not copied into out_dir"

    g_raw = Path(rep1["graph_path"]).read_text(encoding="utf-8")
    g_obj = json.loads(g_raw)
    assert g_obj.get("figure_file") == "source_figure.png" and g_obj.get("figure_mime") == "image/png"
    assert "base64" not in g_raw and "data:image" not in g_raw, "graph.json MUST NEVER store base64 image data!"

    html1 = Path(rep1["html_path"]).read_text(encoding="utf-8")
    assert 'class="src-fig"' in html1 and "data:image/png;base64," in html1, "R1 HTML missing embedded base64 src-fig"

    # Round 2 merge WITHOUT --image must inherit figure_file & render src-fig in R2 HTML
    d_fig_r2 = {
        "focus": "d2",
        "lanes": [{"title": "Follow-up", "steps": [{"id": "d3", "label": "Step three", "summary": "Inherited figure check.", "source": "model"}]}],
        "next": [["d3", "Continue step", "Explain step three."], ["mk1", "Check branch", "Explain mk1."]],
    }
    p2 = _run_cli(["--stdin", "--merge", rep1["merge_handle"], "--report"], cwd, home, json.dumps(d_fig_r2, ensure_ascii=False))
    assert p2.returncode == 0, p2.stderr
    html2 = Path(json.loads(p2.stdout)["html_path"]).read_text(encoding="utf-8")
    assert 'class="src-fig"' in html2 and "data:image/png;base64," in html2, "R2 HTML lost inherited source_figure.png!"

    # 2. Valid >512KB and <=2MB PNG uses relative src="source_figure.png" + emits warning
    large_png = img_store / "large_600kb.png"
    large_png.write_bytes(_make_png_bytes(450, 450, compress_level=0))
    assert 520_000 < large_png.stat().st_size < 1_900_000
    large_dir = home / "fig_large"
    p_lg = _run_cli(
        ["--stdin", "--out-dir", str(large_dir), "--image", str(large_png), "--report"],
        cwd, home, json.dumps(_figure_graph(), ensure_ascii=False),
    )
    assert p_lg.returncode == 0, p_lg.stderr
    rep_lg = json.loads(p_lg.stdout)
    html_lg = Path(rep_lg["html_path"]).read_text(encoding="utf-8")
    assert 'src="source_figure.png"' in html_lg and "data:image/png;base64," not in html_lg
    assert rep_lg.get("warnings"), "Expected warning when --image exceeds 512 KB inline threshold"

    # 3. Invalid --image rejections: SVG/script text, missing path, and >2MB raster
    fake_svg = img_store / "evil.svg"
    fake_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', encoding="utf-8")
    _assert_structured_error(
        _run_cli(["--stdin", "--out-dir", str(home / "bad_svg"), "--image", str(fake_svg)], cwd, home, json.dumps(_figure_graph())),
        (2, 4),
    )
    _assert_structured_error(
        _run_cli(["--stdin", "--out-dir", str(home / "bad_miss"), "--image", str(img_store / "missing.png")], cwd, home, json.dumps(_figure_graph())),
        (2, 4),
    )
    huge_png = img_store / "huge_2m.png"
    huge_png.write_bytes(_make_png_bytes(860, 860, compress_level=0))
    assert huge_png.stat().st_size > 2 * 1024 * 1024
    # Strict validator & --no-auto-resize reject > 2 MB
    try:
        rs.validate_raster_image(huge_png)
        raise AssertionError("validate_raster_image must reject > 2 MB raw file")
    except ValueError as exc:
        assert "exceeds 2 MB" in str(exc)
    _assert_structured_error(
        _run_cli(
            ["--stdin", "--out-dir", str(home / "bad_huge_strict"), "--image", str(huge_png), "--no-auto-resize"],
            cwd,
            home,
            json.dumps(_figure_graph()),
        ),
        (2, 4),
        "exceeds 2 mb",
    )
    # Default --image auto-optimizes > 2 MB valid raster with warning and writes <= 2 MB source_figure
    auto_huge_dir = home / "auto_huge_ok"
    p_huge = _run_cli(
        ["--stdin", "--out-dir", str(auto_huge_dir), "--image", str(huge_png), "--report"],
        cwd,
        home,
        json.dumps(_figure_graph()),
    )
    assert p_huge.returncode == 0, f"Default auto-downscale on >2MB valid PNG failed: {p_huge.stdout} {p_huge.stderr}"
    rep_huge = json.loads(p_huge.stdout)
    assert any("Auto-optimized oversized image" in w for w in rep_huge.get("warnings", [])), rep_huge.get("warnings")
    saved_fig = Path(rep_huge["figure_path"])
    assert saved_fig.is_file() and saved_fig.stat().st_size <= rs.MAX_IMAGE_BYTES, saved_fig


def test_multiround_28nodes_and_html(home: Path, cwd: Path) -> None:
    sc = _run_cli(["--self-check"], cwd, home)
    assert sc.returncode == 0 and json.loads(sc.stdout)["ok"] is True

    # Round 1 via stdin (0 files written to cwd)
    r1 = _run_cli(["--stdin"], cwd, home, json.dumps(_base_concept(), ensure_ascii=False))
    assert r1.returncode == 0, r1.stderr
    assert list(cwd.iterdir()) == [], f"Workspace polluted: {list(cwd.iterdir())}"

    # Verify figure mode, outline, mermaid
    fig_out = home / "fig_out"
    p_fig = _run_cli(["--stdin", "--out-dir", str(fig_out)], cwd, home, json.dumps(_figure_graph(), ensure_ascii=False))
    assert p_fig.returncode == 0, p_fig.stderr
    p_out = _run_cli(["--stdin", "--outline", "--out-dir", str(fig_out)], cwd, home, json.dumps(_figure_graph(), ensure_ascii=False))
    assert p_out.returncode == 0 and "[From figure]" not in p_out.stdout and "Core concept" in p_out.stdout
    p_mmd = _run_cli(["--stdin", "--mermaid", "--out-dir", str(fig_out)], cwd, home, json.dumps(_figure_graph(), ensure_ascii=False))
    assert p_mmd.returncode == 0 and "flowchart TD" in p_mmd.stdout

    # Re-render base concept so latest.json points to smoke-concept
    r1 = _run_cli(["--stdin"], cwd, home, json.dumps(_base_concept(), ensure_ascii=False))
    assert r1.returncode == 0

    # Round 2..5: build up to 28 nodes, 8-layer depth, repeated focus expansion, root expansion
    d_r2 = {
        "schema_version": "1.2", "graph_id": "smoke-v1", "delta_id": "d-r2", "base_round": 1, "focus_id": "d2",
        "add_nodes": [
            {"id": "d3", "parent_id": "d2", "axis": "dfs", "lane_title": "深层延续", "label": "第3层节点", "summary": "第3层摘要"},
            {"id": "d4", "parent_id": "d3", "axis": "dfs", "lane_title": "深层延续", "label": "第4层节点", "summary": "第4层摘要"},
            {"id": "d5", "parent_id": "d4", "axis": "dfs", "lane_title": "深层延续", "label": "第5层节点", "summary": "第5层摘要"},
            {"id": "b_r2", "parent_id": "d2", "axis": "bfs", "label": "d2 局部关联", "summary": "局部对比概念"},
        ],
        "add_edges": [
            {"source": "d2", "target": "d3", "relation": "深入", "relation_type": "causes", "directed": True},
            {"source": "d3", "target": "d4", "relation": "深入", "relation_type": "causes", "directed": True},
            {"source": "d4", "target": "d5", "relation": "深入", "relation_type": "causes", "directed": True},
            {"source": "d2", "target": "b_r2", "relation": "对照", "relation_type": "contrasts", "directed": False},
        ],
        "next_hops": [
            {"node_id": "d5", "title": "继续到第8层", "question": "继续展开 d5"},
            {"node_id": "idx", "title": "回到根节点展开", "question": "在根节点补新方向"},
        ],
    }
    r2 = _run_cli(["-", "--merge", "latest"], cwd, home, json.dumps(d_r2, ensure_ascii=False))
    assert r2.returncode == 0, r2.stderr
    assert json.loads(r2.stdout)["round"] == 2

    # Idempotent exact replay (now at round 2, delta has base_round=1 -> must still succeed BEFORE round check!)
    r2_rep = _run_cli(["-", "--merge", "latest"], cwd, home, json.dumps(d_r2, ensure_ascii=False))
    assert r2_rep.returncode == 0 and json.loads(r2_rep.stdout)["round"] == 2

    # Conflicting replay with same delta_id
    d_r2_bad = dict(d_r2, focus_id="d1")
    _assert_structured_error(_run_cli(["-", "--merge", "latest"], cwd, home, json.dumps(d_r2_bad, ensure_ascii=False)), 4, "Conflicting replay")

    # Stale & future base_round
    _assert_structured_error(_run_cli(["-", "--merge", "latest"], cwd, home, json.dumps(dict(d_r2, delta_id="stale", base_round=1), ensure_ascii=False)), 4, "Stale")
    _assert_structured_error(_run_cli(["-", "--merge", "latest"], cwd, home, json.dumps(dict(d_r2, delta_id="fut", base_round=9), ensure_ascii=False)), 4, "Future")

    # Round 3: extend d5 -> d6 -> d7 -> d8 (8 layers deep!) + 3 more nodes
    d_r3 = {
        "schema_version": "1.2", "graph_id": "smoke-v1", "delta_id": "d-r3", "base_round": 2, "focus_id": "d5",
        "add_nodes": [
            {"id": "d6", "parent_id": "d5", "axis": "dfs", "lane_title": "超深层", "label": "第6层节点", "summary": "第6层摘要"},
            {"id": "d7", "parent_id": "d6", "axis": "dfs", "lane_title": "超深层", "label": "第7层节点", "summary": "第7层摘要"},
            {"id": "d8", "parent_id": "d7", "axis": "dfs", "lane_title": "超深层", "label": "第8层溢出节点", "summary": "第8层摘要必须进入折叠区"},
            {"id": "d5_x1", "parent_id": "d5", "axis": "bfs", "label": "第5层关联1", "summary": "关联1"},
            {"id": "d5_x2", "parent_id": "d5", "axis": "bfs", "label": "第5层关联2", "summary": "关联2"},
            {"id": "d5_x3", "parent_id": "d5", "axis": "bfs", "label": "第5层关联3", "summary": "关联3"},
        ],
        "add_edges": [
            {"source": "d5", "target": "d6", "relation": "深入", "relation_type": "causes"},
            {"source": "d6", "target": "d7", "relation": "深入", "relation_type": "causes"},
            {"source": "d7", "target": "d8", "relation": "深入", "relation_type": "causes"},
            {"source": "d5", "target": "d5_x1", "relation": "应用", "relation_type": "applies_to"},
            {"source": "d5", "target": "d5_x2", "relation": "应用", "relation_type": "applies_to"},
            {"source": "d5", "target": "d5_x3", "relation": "应用", "relation_type": "applies_to"},
        ],
        "add_closure_edges": [
            {"from": "d8", "to": "idx", "kind": "anchor", "label": "第8层回扣起点"}
        ],
    }
    r3 = _run_cli(["-", "--merge", "latest"], cwd, home, json.dumps(d_r3, ensure_ascii=False))
    assert r3.returncode == 0, r3.stderr
    res3 = json.loads(r3.stdout)
    assert len(res3["next_hops"]) == 2

    # Round 4: expand root_id idx with 6 nodes (22 total)
    d_r4 = {
        "schema_version": "1.2", "graph_id": "smoke-v1", "delta_id": "d-r4", "base_round": 3, "focus_id": "idx",
        "add_nodes": [
            {"id": f"r4_{i}", "parent_id": "idx", "axis": "dfs", "lane_title": f"根扩展{i // 2}", "label": f"根新节点 {i}", "summary": f"根扩展摘要 {i}"}
            for i in range(6)
        ],
        "add_edges": [
            {"source": "idx", "target": f"r4_{i}", "relation": "新分支", "relation_type": "specializes"} for i in range(6)
        ],
        "next_hops": [
            {"node_id": "r4_0", "title": "继续根扩展", "question": "看根新节点0"},
            {"node_id": "d8", "title": "查看第8层", "question": "看第8层"},
        ],
    }
    r4 = _run_cli(["-", "--merge", "latest"], cwd, home, json.dumps(d_r4, ensure_ascii=False))
    assert r4.returncode == 0, r4.stderr
    res4 = json.loads(r4.stdout)
    html4 = Path(res4["html_path"]).read_text(encoding="utf-8")
    assert "根新节点 0" in html4

    # Round 5: expand d2 again with 6 more nodes across 6 lanes + terminal=true (28 total nodes!)
    d_r5 = {
        "schema_version": "1.2", "graph_id": "smoke-v1", "delta_id": "d-r5", "base_round": 4, "focus_id": "d2",
        "add_nodes": [
            {"id": f"r5_{i}", "parent_id": "d2", "axis": "dfs", "lane_title": f"再分支{i}", "label": f"第5轮节点 {i}", "summary": f"第5轮摘要 {i}"}
            for i in range(6)
        ],
        "add_edges": [
            {"source": "d2", "target": f"r5_{i}", "relation": "再展开", "relation_type": "causes"} for i in range(6)
        ],
        "terminal": True,
        "next_hops": [],
    }
    r5 = _run_cli(["-", "--merge", "latest"], cwd, home, json.dumps(d_r5, ensure_ascii=False))
    assert r5.returncode == 0, r5.stderr
    res5 = json.loads(r5.stdout)
    assert res5["terminal"] is True and res5["next_hops"] == []
    assert res5["focus"]["canvas_w"] <= 1450, f"Focus width too large: {res5['focus']}"
    assert res5["overview"]["canvas_w"] <= 1450, f"Overview width too large: {res5['overview']}"
    assert res5["overview"]["overflow_count"] > 0

    html5 = Path(res5["html_path"]).read_text(encoding="utf-8")
    # 1. All 28 nodes present in static No-JS directory and interactive DATA
    nd_cards = re.findall(r'id="nd-([^"]+)"', html5)
    assert len(set(nd_cards)) == 28, f"Expected 28 static node detail cards, got {len(set(nd_cards))}"
    m = re.search(r"(?:var|const|let)\s+DATA\s*=\s*(\{.*?\});", html5, flags=re.S)
    if m:
        data_obj = json.loads(m.group(1))
        assert len(data_obj) == 28, f"Expected 28 nodes in DATA, got {len(data_obj)}"
    # 2. _prefix_ids did NOT corrupt data-id="mk1"
    assert 'data-id="mk1"' in html5 and 'data-id="f-mk1"' not in html5 and 'data-id="o-mk1"' not in html5
    # 3. Overflow <details> contains depth-8 node summary statically for JS-disabled mode
    assert "第8层摘要必须进入折叠区" in html5
    # 4. Terminal suppresses next_hops card
    assert "接下来想了解哪个" not in html5
    # 5. Compact check on 28-node graph
    r5c = _run_cli(["-", "--merge", "smoke-concept", "--compact"], cwd, home, json.dumps(d_r5, ensure_ascii=False))
    assert r5c.returncode == 0, r5c.stderr
    assert list(cwd.iterdir()) == []


def test_isolation_and_atomic_failure(home: Path) -> None:
    dsh_home = home / "dsh_agents"
    with tempfile.TemporaryDirectory() as td:
        w1 = Path(td) / "ws_one"
        w2 = Path(td) / "ws_two"
        w1.mkdir()
        w2.mkdir()

        # Same Chinese-only slugs in same workspace must not collide into plain "subgraph"
        g_a = _base_concept("概念甲", "g-a")
        g_b = _base_concept("概念乙", "g-b")
        pa = _run_cli(["--stdin"], w1, home, json.dumps(g_a, ensure_ascii=False))
        pb = _run_cli(["--stdin"], w1, home, json.dumps(g_b, ensure_ascii=False))
        assert pa.returncode == 0 and pb.returncode == 0
        ra, rb = json.loads(pa.stdout), json.loads(pb.stdout)
        assert ra["slug"] != rb["slug"] and ra["graph_path"] != rb["graph_path"]

        # Same ASCII slug in two different workspaces must not collide
        g1 = _base_concept("shared-name", "id-1")
        g2 = _base_concept("shared-name", "id-2")
        p1 = _run_cli(["--stdin"], w1, home, json.dumps(g1, ensure_ascii=False))
        p2 = _run_cli(["--stdin"], w2, home, json.dumps(g2, ensure_ascii=False))
        assert p1.returncode == 0 and p2.returncode == 0
        gp1, gp2 = Path(json.loads(p1.stdout)["graph_path"]), Path(json.loads(p2.stdout)["graph_path"])
        assert gp1 != gp2
        assert json.loads(gp1.read_text(encoding="utf-8"))["graph_id"] == "id-1"
        assert json.loads(gp2.read_text(encoding="utf-8"))["graph_id"] == "id-2"

        # Failed merge/render must NOT overwrite existing graph.json or latest.json
        before_g1 = gp1.read_text(encoding="utf-8")
        latest1 = rs.cwd_bucket_dir(dsh_home / "user-data" / "bear-learn-map", w1) / "latest.json"
        before_l1 = latest1.read_text(encoding="utf-8")
        bad_g = _base_concept("shared-name", "id-broken")
        bad_g["nodes"][0]["unverified_claims"] = [None]
        pf = _run_cli(["--stdin"], w1, home, json.dumps(bad_g, ensure_ascii=False))
        _assert_structured_error(pf, 4)
        assert gp1.read_text(encoding="utf-8") == before_g1
        assert latest1.read_text(encoding="utf-8") == before_l1


def test_readonly_home_fallback() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        ro_env_root = root / "ro_env"
        ro_dsh_home = ro_env_root / "dsh_agents"
        ws = root / "ro_ws"
        ro_dsh_home.mkdir(parents=True)
        ws.mkdir()
        fb_bucket = rs.cwd_bucket_dir(rs.fallback_user_data_dir(), ws)
        try:
            ro_dsh_home.chmod(0o555)
            r1 = _run_cli(["--stdin"], ws, ro_env_root, json.dumps(_base_concept("ro-fallback", "ro-v1"), ensure_ascii=False))
            assert r1.returncode == 0, f"Read-only fallback failed: {r1.stderr}"
            res1 = json.loads(r1.stdout)
            gp1 = Path(res1["graph_path"]).resolve()
            assert gp1.is_relative_to(fb_bucket.resolve()), f"Expected fallback dir under {fb_bucket}, got {gp1}"
            assert any("fell back to" in w for w in res1.get("warnings", [])), f"Missing fallback warning: {res1}"

            d_r2 = {
                "schema_version": "1.2", "graph_id": "ro-v1", "delta_id": "ro-r2", "base_round": 1, "focus_id": "d2",
                "add_nodes": [{"id": "d3", "parent_id": "d2", "axis": "dfs", "lane_title": "回落延续", "label": "回落第2轮", "summary": "验证只读目录回落后仍可 merge latest。"}],
                "add_edges": [{"source": "d2", "target": "d3", "relation": "深入", "relation_type": "causes", "directed": True}],
                "next_hops": [
                    {"node_id": "d3", "title": "继续回落节点", "question": "展开 d3"},
                    {"node_id": "idx", "title": "回到核心概念", "question": "回到 idx"},
                ],
            }
            p_lint = _run_cli(["--stdin", "--lint", "--merge", "latest"], ws, ro_env_root, json.dumps(d_r2, ensure_ascii=False))
            assert p_lint.returncode == 0 and json.loads(p_lint.stdout)["ok"] is True, p_lint.stdout

            r2 = _run_cli(["--stdin", "--merge", "latest"], ws, ro_env_root, json.dumps(d_r2, ensure_ascii=False))
            assert r2.returncode == 0, r2.stderr
            res2 = json.loads(r2.stdout)
            assert res2["round"] == 2
            assert Path(res2["graph_path"]).resolve() == gp1
        finally:
            try:
                ro_dsh_home.chmod(0o755)
            except OSError:
                pass
            shutil.rmtree(fb_bucket, ignore_errors=True)


def test_repo_examples_and_installer(home: Path, cwd: Path) -> None:
    """When running inside a repository checkout, validate examples/*.json and isolated install_offline.py."""
    examples_dir = REPO_ROOT / "examples"
    installer = REPO_ROOT / "install_offline.py"
    if examples_dir.is_dir():
        ex_out = home / "examples_out"
        for name in ("transformer_kv_cache.json", "signal_pathway_figure.json"):
            ex_file = examples_dir / name
            if ex_file.is_file():
                p = _run_cli(["--out-dir", str(ex_out / ex_file.stem), "--report", str(ex_file)], cwd, home)
                assert p.returncode == 0, f"Example {name} failed: {p.stdout} {p.stderr}"
                rep = json.loads(p.stdout)
                assert rep["ok"] is True and Path(rep["round_html_path"]).is_file()

        cf1 = examples_dir / "cfdna_round1.json"
        cf2 = examples_dir / "cfdna_round2_delta.json"
        if cf1.is_file() and cf2.is_file():
            p_cf1 = _run_cli(["--out-dir", str(ex_out / "cfdna"), "--report", str(cf1)], cwd, home)
            assert p_cf1.returncode == 0, f"cfdna_round1.json failed: {p_cf1.stdout} {p_cf1.stderr}"
            cf_handle = json.loads(p_cf1.stdout)["merge_handle"]
            p_cf2 = _run_cli(["--merge", cf_handle, "--report", str(cf2)], cwd, home)
            assert p_cf2.returncode == 0, f"cfdna_round2_delta.json failed: {p_cf2.stdout} {p_cf2.stderr}"
            rep_cf2 = json.loads(p_cf2.stdout)
            assert rep_cf2["round"] == 2 and Path(rep_cf2["round_html_path"]).is_file()

    if installer.is_file():
        inst_home = home / "installer_isolated"
        env = _isolated_env(inst_home)
        p_inst = subprocess.run(
            [sys.executable, "-B", str(installer)],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert p_inst.returncode == 0, f"install_offline.py failed: {p_inst.stdout} {p_inst.stderr}"
        for sub in ("dsh_agents", "claude_cfg", "codex_home"):
            assert (inst_home / sub / "skills" / "bear-learn-map" / "SKILL.md").is_file(), (
                f"Isolated install missed {sub} target (check CLAUDE_CONFIG_DIR/CODEX_HOME/DSH_AGENTS_HOME)"
            )

        p_ver = subprocess.run(
            [sys.executable, "-B", str(installer), "--verify-only"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert p_ver.returncode == 0 and "[PASS]" in p_ver.stdout, f"--verify-only failed: {p_ver.stdout} {p_ver.stderr}"

        p_un = subprocess.run(
            [sys.executable, "-B", str(installer), "--uninstall"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert p_un.returncode == 0, f"--uninstall failed: {p_un.stdout} {p_un.stderr}"


def test_v131_wrap_latex_and_fence_guards(home: Path, cwd: Path) -> None:
    """Regression coverage for v1.3.1 empirical A/B findings: double closing punct wrap, LaTeX escapes, and fences."""
    # 1. Double full-width closing punctuation at line boundary (real Q11 B_compact1 failure string)
    q11_sum = "通过构筑精准的氢键网络与静电互补性来最大化放热（ΔH° < 0）。"
    lines_2 = rs.wrap_text(q11_sum, 182.0, 12.0, max_lines=2, bold=False)
    for ln in lines_2:
        assert rs.measure_text_px(ln, 12.0, bold=False) <= 182.0 + 1e-6, f"wrap_text overflowed max_px: {ln!r}"
    fit_lines = rs._fit_lines(q11_sum, 182.0, 12.0, 2, 5)
    assert not fit_lines[-1].endswith("..."), f"_fit_lines truncated prematurely: {fit_lines}"
    for ln in fit_lines:
        assert rs.measure_text_px(ln, 12.0, bold=False) <= 182.0 + 1e-6, f"_fit_lines overflowed max_px: {ln!r}"
        assert ln.strip() not in ("）", "。", "）。"), f"Orphan closing punctuation line: {fit_lines}"

    # 2. Full render pass with double closing punct + unescaped LaTeX (\times, \frac, \sum, \%, \to, \infty) + trailing comma + orphan trailing ``` fence
    raw_messy = (
        '{\n'
        '  "format": "compact-1",\n'
        '  "slug": "v131-latex-wrap-guard",\n'
        '  "question": "Test LaTeX and wrap guards",\n'
        '  "root": {\n'
        '    "id": "r0",\n'
        '    "label": "结合自由能 (ΔG°)",\n'
        '    "summary": "静态账单 $7 \\times 16 = 112$ GB，比例 $\\frac{C}{\\sum C} = 0.1\\%$。",\n'
        '    "detail": "Line 1\\nnext line preserved; $Z_{in} \\to \\infty$ and $\\beta \\neq 0$."\n'
        '  },\n'
        '  "rel": [\n'
        '    {\n'
        '      "id": "enthalpy_driven",\n'
        '      "label": "焓驱动设计策略",\n'
        '      "summary": "通过构筑精准的氢键网络与静电互补性来最大化放热（ΔH° < 0）。",\n'
        '      "rel": "物理基础",\n'
        '      "type": "prerequisite",\n'
        '      "dir": "<-",\n'
        '    },\n'
        '    {\n'
        '      "id": "entropy_driven",\n'
        '      "label": "熵驱动设计策略",\n'
        '      "summary": "通过疏水去溶剂化释放有序水分子来驱动亲和力（ΔS° > 0）。",\n'
        '      "rel": "方案对照",\n'
        '      "type": "contrasts",\n'
        '      "dir": "<->"\n'
        '    }\n'
        '  ],\n'
        '  "lanes": [\n'
        '    {\n'
        '      "title": "热力学推导",\n'
        '      "steps": [\n'
        '        {"id": "s1", "label": "平衡解离常数", "summary": "标准态 ΔG° = R·T·ln(Kd / c°)。", "rel": "定量映射", "type": "causes"}\n'
        '      ]\n'
        '    }\n'
        '  ],\n'
        '  "next": [\n'
        '    ["s1", "深入标准态量纲", "为什么 ln(Kd) 隐含 1 M 标准浓度？"],\n'
        '    ["entropy_driven", "对比疏水熵增益", "疏水基团过大会带来什么溶解度代价？"]\n'
        '  ]\n'
        '}\n'
        '```\n'
    )
    out_d = home / "v131_guard_out"
    proc = _run_cli(["--stdin", "--report", "--out-dir", str(out_d)], cwd, home, stdin_data=raw_messy)
    assert proc.returncode == 0, f"v1.3.1 guard payload failed: {proc.stdout} {proc.stderr}"
    rep = json.loads(proc.stdout)
    assert rep["ok"] is True
    w_joined = " | ".join(rep.get("warnings", []))
    assert "trailing Markdown code fence" in w_joined
    assert "LaTeX backslash" in w_joined
    assert "trailing comma" in w_joined

    saved_g = json.loads((out_d / "graph.json").read_text(encoding="utf-8"))
    r0_node = next(n for n in saved_g["nodes"] if n["id"] == "r0")
    # Verify \times, \frac, \to, \beta, \neq were NOT corrupted into \t, \x0c, \x08, or \n!
    assert "\t" not in r0_node["summary"] and "\\times" in r0_node["summary"], r0_node["summary"]
    assert "\x0c" not in r0_node["summary"] and "\\frac" in r0_node["summary"], r0_node["summary"]
    assert "\x08" not in r0_node["detail"] and "\\beta" in r0_node["detail"] and "\\to" in r0_node["detail"], r0_node["detail"]
    # Verify legitimate \n before 'next' remained a real newline!
    assert "Line 1\nnext line preserved" in r0_node["detail"], r0_node["detail"]

    # Clean canonical JSON must produce zero pre-parse warnings
    clean_text, clean_warns = rs.sanitize_json_text(json.dumps({"a": "Line 1\nnext\ttab \\times ok"}))
    assert clean_warns == [], f"Unexpected warnings on clean JSON: {clean_warns}"


def test_v132_triad_aliases_and_use_dedup(home: Path, cwd: Path) -> None:
    """Regression coverage for v1.3.2: triad 3-slot compilation, relation_type verb aliases, and Round 2 use dedup."""
    # 1. Round 1 compact-1 with triad (list & dict), English relation_type aliases ('prevents', 'controls', 'requires'), and clean canonical graph.json output
    r1_payload = {
        "format": "compact-1",
        "graph_id": "v132-triad-r1",
        "slug": "v132-triad-test",
        "mode": "concept",
        "lang": "zh",
        "question": "测试三件套槽位与关系动词归一化",
        "root": {
            "id": "r0",
            "label": "标准结合自由能 ΔG°",
            "summary": "恒温恒压平衡下 ΔG° = R·T·ln(Kd / c°)。",
            "triad": [
                "口径与单位：c° = 1 M 使对数无量纲，ΔG° 单位为 kJ/mol（Kd = 1 nM 时 ΔG° ≈ -51.4 kJ/mol < 0）",
                "隐含成立前提：恒温恒压封闭体系达化学平衡且理想稀溶液活度系数近似为 1",
                "具体失效边界：体内开放清除非平衡态或紧结合耗竭（[E]_T ≥ Kd）时不再适用",
            ],
        },
        "rel": [
            {
                "id": "n_sat",
                "label": "构象熵惩罚",
                "summary": "刚性结合伴随构象自由度损失。",
                "rel": "抑制增益",
                "type": "prevents",
                "dir": "<-",
            },
            {
                "id": "n_res",
                "label": "药物靶标驻留时间",
                "summary": "体内药效持续性常受 τ = 1/k_off 控制。",
                "triad": {
                    "spec": "τ = 1 / k_off，单位为秒 (s) 或分钟 (min)",
                    "premise": "一级不可逆或准不可逆解离动力学且游离药物被快速清除",
                    "bound": "血药浓度长期维持远高于 Kd 的稳态输注场景下重新由平衡占有率主导",
                },
                "rel": "动力学对照",
                "type": "controls",
                "dir": "<->",
            },
        ],
        "lanes": [
            {
                "title": "热力学拆解",
                "steps": [
                    {
                        "id": "s1",
                        "label": "十倍亲和力增益",
                        "summary": "298.15 K 下 Kd 每降低 10 倍，ΔG° 负移约 5.71 kJ/mol。",
                        "detail": "推导：ΔΔG° = R·T·ln(0.1) ≈ 8.314 × 298.15 × (-2.3026) J/mol",
                        "triad": [
                            "单位 kJ/mol（区别于 kcal/mol，1 kcal ≈ 4.184 kJ）",
                            "温度恒定为 298.15 K 且结合化学计量比 1:1",
                            "多价协同结合或变构体系不满足简单对数线性加和",
                        ],
                        "rel": "定量推演",
                        "type": "requires",
                    }
                ],
            }
        ],
        "next": [
            ["s1", "深入焓熵补偿机制", "为什么强化氢键往往伴随熵损失？"],
            ["n_res", "对比平衡与非平衡药效", "何时应优先优化 k_off 而非 Kd？"],
        ],
        "loops": [
            ["s1", "r0", "十倍亲和力增益直接回扣结合自由能定义"],
            ["s1", "n_res", "feedback_loop", "亲和力与驻留时间脱钩对照"],
        ],
    }
    out_d = home / "v132_out"
    p1 = _run_cli(["--stdin", "--report", "--out-dir", str(out_d)], cwd, home, stdin_data=json.dumps(r1_payload, ensure_ascii=False))
    assert p1.returncode == 0, f"v1.3.2 r1 failed: {p1.stdout} {p1.stderr}"
    rep1 = json.loads(p1.stdout)
    w1 = " | ".join(rep1.get("warnings", []))
    assert "normalized non-canonical relation_type 'prevents' to 'causes'" in w1, w1
    assert "normalized non-canonical relation_type 'controls' to 'applies_to'" in w1, w1
    assert "normalized non-canonical relation_type 'requires' to 'prerequisite'" in w1, w1

    g1 = json.loads((out_d / "graph.json").read_text(encoding="utf-8"))
    for n in g1["nodes"]:
        assert "triad" not in n, f"triad must compile cleanly into canonical v1.2 detail: {n}"
    n_r0 = next(n for n in g1["nodes"] if n["id"] == "r0")
    assert "口径与单位：口径" not in n_r0["detail"], f"Duplicate triad prefix in: {n_r0['detail']}"
    assert "口径与单位：" in n_r0["detail"] and "隐含成立前提：" in n_r0["detail"] and "具体失效边界：" in n_r0["detail"], n_r0["detail"]
    n_s1 = next(n for n in g1["nodes"] if n["id"] == "s1")
    assert n_s1["detail"].startswith("推导：") and "口径与单位：" in n_s1["detail"], n_s1["detail"]

    # 2. Round 2 Compact Delta with cross-lane & intra-lane {"use": id, "rel": ...} sharing the same (focus -> id) pair (real Q17/Q18 failure pattern)
    r2_delta = {
        "focus": "s1",
        "lanes": [
            {
                "title": "焓驱动分支",
                "steps": [
                    {
                        "id": "ddg_pen",
                        "label": "去溶剂化能垒 ΔΔG",
                        "summary": "极性基团去水合带来正向自由能惩罚。",
                        "rel": "定量展开",
                        "type": "causes",
                    },
                    {
                        "id": "hbond_net",
                        "label": "氢键几何互补",
                        "summary": "补偿去溶剂化惩罚。",
                        "rel": "能量补偿",
                        "type": "causes",
                    },
                    {
                        "use": "ddg_pen",
                        "rel": "同栏回指",
                        "type": "causes",
                    },
                ],
            },
            {
                "title": "特异性崩溃分支",
                "steps": [
                    {
                        "use": "ddg_pen",
                        "rel": "能量基础",
                        "type": "causes",
                    },
                    {
                        "id": "off_overload",
                        "label": "高浓度脱靶饱和",
                        "summary": "高浓度长孵育下非特异位点累积。",
                        "rel": "边界溢出",
                        "type": "causes",
                    },
                ],
            },
        ],
        "next": [
            ["ddg_pen", "量化去溶剂化惩罚", "如何估算极性基团去水合能垒？"],
            ["off_overload", "控制高浓度脱靶", "如何确定特异性窗口上限？"],
        ],
    }
    p2 = _run_cli(
        ["--stdin", "--merge", rep1["merge_handle"], "--report"],
        cwd,
        home,
        stdin_data=json.dumps(r2_delta, ensure_ascii=False),
    )
    assert p2.returncode == 0, f"v1.3.2 r2 use-dedup failed: {p2.stdout} {p2.stderr}"
    rep2 = json.loads(p2.stdout)
    w2 = " | ".join(rep2.get("warnings", []))
    assert "reused existing edge" in w2 and "skipped duplicate placement" in w2, w2

    # 3. figure mode missing all source_ref triggers graph-level warning; incomplete triad triggers structural warning
    fig_no_sref = {
        "format": "compact-1",
        "slug": "fig-no-sref",
        "mode": "figure",
        "question": "测试读图漏填 source_ref 提示",
        "root": {"id": "f0", "label": "框图主干", "summary": "来自原图但漏写位置。", "source": "figure", "triad": ["仅写一项"]},
        "rel": [{"id": "f1", "label": "补充节点", "summary": "模型补充。", "rel": "解释", "type": "supports", "source": "model"}],
        "lanes": [{"title": "路径", "steps": [{"id": "f2", "label": "原图模块", "summary": "模块说明。", "rel": "推进", "type": "causes", "source": "figure"}]}],
        "next": [["f2", "查看原图模块", "问1"], ["f1", "查看补充节点", "问2"]],
    }
    pf = _run_cli(["--stdin", "--lint"], cwd, home, stdin_data=json.dumps(fig_no_sref, ensure_ascii=False))
    assert pf.returncode == 0, pf.stdout
    wf = " | ".join(json.loads(pf.stdout).get("warnings", []))
    assert "without 'source_ref'" in wf and "triad expects 3 non-empty strings" in wf, wf


def _make_two_page_pdf_bytes() -> bytes:
    """Construct a standards-compliant 2-page vector PDF in pure Python stdlib (exact xref offsets, zero font deps)."""
    s1 = b"0.97 0.96 0.94 rg 0 0 400 300 re f\n0.12 0.18 0.31 rg 36 60 140 180 re f\n"
    s2 = (
        b"0.98 0.97 0.95 rg 0 0 400 300 re f\n"
        b"0.23 0.36 0.86 rg 40 150 130 100 re f\n"
        b"0.04 0.48 0.43 rg 210 50 150 160 re f\n"
    )
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 4 0 R >>",
        b"<< /Length " + str(len(s1)).encode("ascii") + b" >>\nstream\n" + s1 + b"endstream",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 6 0 R >>",
        b"<< /Length " + str(len(s2)).encode("ascii") + b" >>\nstream\n" + s2 + b"endstream",
    ]
    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for idx, body in enumerate(objs, 1):
        offsets.append(len(buf))
        buf.extend(f"{idx} 0 obj\n".encode("ascii"))
        buf.extend(body)
        buf.extend(b"\nendobj\n")
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(buf)


def test_v140_export_round_filter_pins_and_pdf(home: Path, cwd: Path) -> None:
    """Verify v1.4.0 P0 (Markdown/SVG export + round filter), P1-A (figure coordinate pins/boxes), and P1-B (--pdf/--page/--crop)."""
    pdf_dir = home / "v140_assets"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    sample_pdf = pdf_dir / "two_page_diagram.pdf"
    sample_pdf.write_bytes(_make_two_page_pdf_bytes())

    # 1. PDF error boundaries: --pdf + --image conflict, invalid PDF header, and out-of-range --page
    tiny_png = pdf_dir / "tiny.png"
    tiny_png.write_bytes(_make_png_bytes(8, 8))
    _assert_structured_error(
        _run_cli(
            ["--stdin", "--image", str(tiny_png), "--pdf", str(sample_pdf)],
            cwd,
            home,
            json.dumps(_figure_graph()),
        ),
        4,
        "not both",
    )
    fake_pdf = pdf_dir / "not_a_pdf.pdf"
    fake_pdf.write_text("<html>not a pdf</html>", encoding="utf-8")
    _assert_structured_error(
        _run_cli(["--stdin", "--pdf", str(fake_pdf)], cwd, home, json.dumps(_figure_graph())),
        4,
        "%pdf-",
    )
    _assert_structured_error(
        _run_cli(["--stdin", "--pdf", str(sample_pdf), "--page", "5"], cwd, home, json.dumps(_figure_graph())),
        4,
        "out of range",
    )
    _assert_structured_error(
        _run_cli(["--stdin", "--crop", "10,10,90,90"], cwd, home, json.dumps(_figure_graph())),
        4,
        "requires --image or --pdf",
    )

    # 2. Round 1 figure map with --pdf --page 2 --crop + P1-A point pin, reversed bbox swap, and out-of-range pin drop + P0 --export-md
    r1_fig = {
        "format": "compact-1",
        "slug": "v140-pdf-pin",
        "mode": "figure",
        "lang": "zh",
        "question": "如何从双模块框图定位前馈与反馈回路？",
        "root": {
            "id": "ctrl_core",
            "label": "双回路控制器",
            "en": "Dual-Loop Controller",
            "summary": "结合前馈快速响应与反馈稳态纠偏。",
            "source": "figure",
            "source_ref": "图中央蓝色主模块",
            "pin": [28.5, 34.0],
        },
        "rel": [
            {
                "id": "fb_block",
                "label": "反馈测量支路",
                "summary": "采集输出误差抑制稳态漂移。",
                "source_ref": "右下青色区域框",
                "bbox": [90, 82, 52, 30],  # reversed coords -> should normalize to [52.0, 30.0, 90.0, 82.0] with warning
                "rel": "误差回传",
                "type": "supports",
                "dir": "<-",
            },
            {
                "id": "bad_pin_node",
                "label": "越界坐标容错节点",
                "summary": "测试非法 pin 仅告警不报错崩溃。",
                "source": "figure",
                "source_ref": "图外说明",
                "pin": [160, -25],
                "rel": "边界说明",
                "type": "other",
            },
        ],
        "lanes": [
            {
                "title": "闭环动态响应",
                "steps": [
                    {
                        "id": "phase_lag",
                        "label": "相位裕度约束",
                        "summary": "环路延迟过大时负反馈退化为正反馈振荡。",
                        "triad": [
                            "相位裕度 PM = 180° + ∠L(jω_c)，工程常取 PM ≥ 45°",
                            "线性时不变小信号近似且执行器未进入摆率饱和",
                            "纯延迟 τ 满足 ω_c·τ ≥ PM（弧度）时闭环失稳起振",
                        ],
                        "source": "model",
                        "unverified": ["经验工程裕度 45° 未查原图规范"],
                        "rel": "稳定性判据",
                        "type": "causes",
                    }
                ],
            }
        ],
        "loops": [["phase_lag", "ctrl_core", "延迟上限反过来限制控制器增益"]],
        "next": [
            ["phase_lag", "核算纯延迟失稳阈值", "给定交越频率后如何计算最大允许延迟 τ？"],
            ["fb_block", "拆解传感器噪声混叠", "测量高频噪声如何通过微分项放大？"],
        ],
    }
    out_d = home / "v140_run"
    md_r1 = out_d / "notes_r1.md"
    p1 = _run_cli(
        [
            "--stdin", "--report",
            "--out-dir", str(out_d),
            "--pdf", str(sample_pdf), "--page", "2", "--crop", "5,5,95,95",
            "--export-md", str(md_r1),
        ],
        cwd,
        home,
        stdin_data=json.dumps(r1_fig, ensure_ascii=False),
    )
    assert p1.returncode == 0, f"v1.4.0 R1 --pdf/--export-md failed: {p1.stdout} {p1.stderr}"
    rep1 = json.loads(p1.stdout)
    assert rep1.get("markdown_path") == str(md_r1.resolve()) and md_r1.is_file()
    assert Path(rep1["figure_path"]).is_file()
    w1 = " | ".join(rep1.get("warnings", []))
    assert "swapped reversed pin" in w1 and "ignored out-of-range pin" in w1, w1

    g1 = json.loads(Path(rep1["graph_path"]).read_text(encoding="utf-8"))
    n_core = next(n for n in g1["nodes"] if n["id"] == "ctrl_core")
    n_fb = next(n for n in g1["nodes"] if n["id"] == "fb_block")
    n_bad = next(n for n in g1["nodes"] if n["id"] == "bad_pin_node")
    assert n_core.get("pin") == [28.5, 34.0], n_core
    assert n_fb.get("pin") == [52.0, 30.0, 90.0, 82.0] and n_fb.get("source") == "figure", n_fb
    assert "pin" not in n_bad, f"Out-of-range pin should be dropped cleanly: {n_bad}"

    html1 = Path(rep1["html_path"]).read_text(encoding="utf-8")
    assert 'class="fig-spot"' in html1 and 'style="left:28.50%;top:34.00%"' in html1
    assert 'class="fig-box"' in html1 and 'style="left:52.00%;top:30.00%;width:38.00%;height:52.00%"' in html1
    assert 'class="fig-num"' in html1 and 'id="btn-copy-md"' in html1 and 'id="btn-dl-svg"' in html1
    assert 'class="rnd-bar"' not in html1, "Round 1 must not show multi-round trajectory filter bar"
    assert len(re.findall(r"<svg\b.*?</svg>", html1, flags=re.S)) == 1, "R1 HTML must contain exactly 1 <svg>"

    # Standalone --markdown flag prints identical study notes
    p_md_stdout = _run_cli(["--markdown", str(rep1["graph_path"])], cwd, home)
    assert p_md_stdout.returncode == 0
    md1_txt = md_r1.read_text(encoding="utf-8")
    assert p_md_stdout.stdout == md1_txt
    for expected_piece in ("# 双回路控制器 (Dual-Loop Controller)", "## 核心概念", "## 相关概念", "## 深入路径", "## 回扣与交汇", "## 下一步追问建议", "[待核验]"):
        assert expected_piece in md1_txt, f"Missing {expected_piece!r} in exported Markdown:\n{md1_txt}"

    # 3. Round 2 merge: inherits PDF figure + pins, renders .rnd-bar trajectory pills & data-round="2", keeps 2 input.vr & 2 <svg>
    r2_delta = {
        "focus": "phase_lag",
        "lanes": [
            {
                "title": "纯延迟定量核算",
                "steps": [
                    {
                        "id": "tau_max",
                        "label": "最大允许纯延迟 τ_max",
                        "summary": "τ_max = PM_rad / ω_c，交越频率越高对延迟越敏感。",
                        "source": "model",
                        "rel": "导出阈值",
                        "type": "causes",
                    }
                ],
            }
        ],
        "next": [
            ["tau_max", "代入采样周期核算", "数字控制采样零阶保持器引入多少等效延迟？"],
            ["fb_block", "回到反馈测量支路", "滤波时间常数如何折中噪声与相位滞后？"],
        ],
    }
    md_r2 = out_d / "notes_r2.md"
    p2 = _run_cli(
        ["--stdin", "--merge", rep1["merge_handle"], "--export-md", str(md_r2), "--report"],
        cwd,
        home,
        stdin_data=json.dumps(r2_delta, ensure_ascii=False),
    )
    assert p2.returncode == 0, f"v1.4.0 R2 failed: {p2.stdout} {p2.stderr}"
    rep2 = json.loads(p2.stdout)
    html2 = Path(rep2["html_path"]).read_text(encoding="utf-8")
    assert 'class="rnd-bar"' in html2 and 'data-rnd="2"' in html2 and 'data-round="2"' in html2
    assert 'class="fig-spot"' in html2 and 'class="fig-box"' in html2, "R2 must inherit figure hotspots"
    assert len(re.findall(r'<input class="vr"', html2)) == 2, "R2 must keep exactly 2 input.vr tabs for check_layout.py"
    assert len(re.findall(r"<svg\b.*?</svg>", html2, flags=re.S)) == 2, "R2 must keep exactly 2 <svg> elements"
    md2_txt = md_r2.read_text(encoding="utf-8")
    assert "第 2 轮新增" in md2_txt and "最大允许纯延迟 τ_max" in md2_txt, md2_txt


def test_v141_grid_preview_permille_and_box_badge(home: Path, cwd: Path) -> None:
    """Verify v1.4.1 zero-padding --grid-preview, 0..1000 permille scaling, new relation aliases, and top-edge .fig-box.pin-low."""
    v141_dir = home / "v141_assets"
    v141_dir.mkdir(parents=True, exist_ok=True)
    src_png = v141_dir / "diagram.png"
    src_png.write_bytes(_make_png_bytes(320, 200))
    src_pdf = v141_dir / "doc.pdf"
    src_pdf.write_bytes(_make_two_page_pdf_bytes())

    # 1. --grid-preview error when neither or both --image/--pdf are given
    _assert_structured_error(
        _run_cli(["--grid-preview", str(v141_dir / "bad.png")], cwd, home),
        4,
        "requires either --image or --pdf",
    )
    _assert_structured_error(
        _run_cli(["--image", str(src_png), "--pdf", str(src_pdf), "--grid-preview", str(v141_dir / "bad2.png")], cwd, home),
        4,
        "requires either --image or --pdf",
    )

    # 2. Standalone --image --grid-preview preserves exact (320, 200) pixel dimensions (zero outer padding!)
    gp_img = v141_dir / "grid_img.png"
    p_gp = _run_cli(["--image", str(src_png), "--grid-preview", str(gp_img)], cwd, home)
    if p_gp.returncode == 0:
        rep_gp = json.loads(p_gp.stdout)
        assert rep_gp["ok"] is True and rep_gp["width"] == 320 and rep_gp["height"] == 200, rep_gp
        assert gp_img.is_file() and gp_img.stat().st_size > 200
    else:
        # Only acceptable if Pillow is absent in bare stdlib environment
        assert "pillow" in (p_gp.stderr + p_gp.stdout).lower(), p_gp.stderr

    # 3. Standalone --pdf --page 2 --crop 80,85,488,266 (0..1000 permille auto-rescaled!) --grid-preview
    gp_pdf = v141_dir / "grid_pdf.png"
    p_gpdf = _run_cli(
        ["--pdf", str(src_pdf), "--page", "2", "--crop", "80,85,488,266", "--grid-preview", str(gp_pdf)],
        cwd,
        home,
    )
    if p_gpdf.returncode == 0:
        rep_gpdf = json.loads(p_gpdf.stdout)
        assert rep_gpdf["ok"] is True and gp_pdf.is_file()
        assert any("0..1000 permille" in w for w in rep_gpdf.get("warnings", [])), rep_gpdf

    # 4. 0..1000 permille pin normalization + v1.4.1 relation aliases + top-edge .fig-box.pin-low
    payload = {
        "format": "compact-1",
        "slug": "v141-pin-alias",
        "mode": "figure",
        "lang": "zh",
        "question": "如何验证千分比坐标自动折算与顶部紧贴框角标防遮挡？",
        "root": {
            "id": "core",
            "label": "核心框图机制",
            "summary": "验证千分比坐标与新增无歧义关系别名。",
            "source": "figure",
            "source_ref": "顶部主标题区",
            "pin": [50, 30, 380, 95],  # 0..1000 permille -> [5.0, 3.0, 38.0, 9.5], y1=3.0 < 5.5 -> .fig-box.pin-low
        },
        "rel": [
            {
                "id": "n_in",
                "label": "输入特征流",
                "summary": "作为前置输入。",
                "source": "figure",
                "source_ref": "左侧输入",
                "pin": [120, 480],  # 0..1000 permille -> [12.0, 48.0]
                "rel": "输入依赖",
                "type": "input",
            },
            {
                "id": "n_cmp",
                "label": "对照基线",
                "summary": "与主机制对比。",
                "source": "model",
                "rel": "方案对照",
                "type": "contrasts_with",
            },
            {
                "id": "n_part",
                "label": "内部子模块",
                "summary": "组成部件。",
                "source": "figure",
                "source_ref": "中部模块",
                "pin": [42, 35, 68, 62],  # normal 0..100 y1=35 >= 5.5 -> .fig-box (not pin-low)
                "rel": "子组件",
                "type": "has_part",
            },
        ],
        "lanes": [
            {
                "title": "实例化与证据",
                "steps": [
                    {
                        "id": "s1",
                        "label": "具体特例",
                        "summary": "特化实例。",
                        "source": "model",
                        "rel": "具体实例",
                        "type": "example_of",
                    },
                    {
                        "id": "s2",
                        "label": "观测指标",
                        "summary": "佐证信号。",
                        "source": "model",
                        "rel": "指标印证",
                        "type": "indicates",
                    },
                ],
            }
        ],
        "next": [
            ["s1", "查看特例边界", "该特例在极端尺寸下是否保持成立？"],
            ["n_cmp", "对比基线开销", "对照基线的额外开销来自哪里？"],
        ],
    }
    out_d = home / "v141_out"
    pr = _run_cli(
        ["--stdin", "--image", str(src_png), "--out-dir", str(out_d), "--report"],
        cwd,
        home,
        stdin_data=json.dumps(payload, ensure_ascii=False),
    )
    assert pr.returncode == 0, f"v1.4.1 render failed: {pr.stdout} {pr.stderr}"
    rep = json.loads(pr.stdout)
    w_joined = " | ".join(rep.get("warnings", []))
    assert "0..1000 permille pin" in w_joined, w_joined
    g = json.loads(Path(rep["graph_path"]).read_text(encoding="utf-8"))
    by_id = {n["id"]: n for n in g["nodes"]}
    assert by_id["core"]["pin"] == [5.0, 3.0, 38.0, 9.5], by_id["core"]
    assert by_id["n_in"]["pin"] == [12.0, 48.0], by_id["n_in"]
    html_s = Path(rep["round_html_path"]).read_text(encoding="utf-8")
    assert 'class="fig-box pin-low"' in html_s and 'class="fig-box"' in html_s, "Expected both pin-low and standard fig-box"


def test_v150_zero_node_terminal_inspector_and_pin_anticollision(home: Path, cwd: Path) -> None:
    """Verify v1.5.0 zero-node terminal wrap-up, default overview tab, silent --out-dir, sticky/drawer inspector, and pin anti-collision."""
    src_png = home / "v150_src.png"
    src_png.write_bytes(_make_png_bytes(160, 100))

    # 1. Nested/colliding pin rectangles + thin footer strip -> anti-collision corner classes + workspace inspector markup
    r1_payload = {
        "format": "compact-1",
        "slug": "v150-fig",
        "mode": "figure",
        "lang": "zh",
        "question": "测试热区防碰撞与零节点收尾",
        "root": {
            "id": "root",
            "label": "右两列组合框",
            "summary": "外层两列框与第五列子框共享右上角时自动让位至左上角 pin-tl。",
            "source": "figure",
            "source_ref": "右两列",
            "pin": [60, 25, 98, 67],
        },
        "rel": [
            {
                "id": "col5",
                "label": "第 5 列卡片",
                "summary": "右上角 (97,27) 与外框 (98,25) 距离 < 5.2%，内框优先保留右上角，外框让位至左上角 pin-tl。",
                "rel": "末段模块",
                "type": "part_of",
                "source": "figure",
                "source_ref": "右一卡片",
                "pin": [80, 27, 97, 66],
            },
            {
                "id": "foot",
                "label": "底部单行总纲",
                "summary": "高度 4% < 7.5% 自动使用 pin-thin 置于行上方留白。",
                "rel": "分工总纲",
                "type": "supports",
                "source": "figure",
                "source_ref": "页脚总纲",
                "pin": [3, 92, 58, 96],
            },
        ],
        "lanes": [
            {
                "title": "主路径",
                "steps": [
                    {
                        "id": "s1",
                        "label": "机理步骤",
                        "summary": "补充模型机理步骤。",
                        "rel": "展开",
                        "type": "causes",
                        "source": "model",
                    }
                ],
            }
        ],
        "next": [
            ["col5", "深入第五列", "展开第五列交付物。"],
            ["s1", "深入机理步骤", "展开机理步骤边界。"],
        ],
    }

    # Verify explicit --out-dir under a read-only DSH_AGENTS_HOME emits ZERO spurious fallback warnings
    ro_home = home / "v150_ro_home"
    ro_dsh = ro_home / "dsh_agents"
    ro_dsh.mkdir(parents=True, exist_ok=True)
    out_d = home / "v150_explicit_out"
    try:
        ro_dsh.chmod(0o555)
        p1 = _run_cli(
            ["--stdin", "--image", str(src_png), "--out-dir", str(out_d), "--report"],
            cwd,
            ro_home,
            stdin_data=json.dumps(r1_payload, ensure_ascii=False),
        )
        assert p1.returncode == 0, f"v1.5.0 R1 failed: {p1.stdout} {p1.stderr}"
        rep1 = json.loads(p1.stdout)
        assert not any("fell back to" in w for w in rep1.get("warnings", [])), (
            f"Explicit --out-dir must not emit spurious fallback warning: {rep1.get('warnings')}"
        )

        html1 = Path(rep1["round_html_path"]).read_text(encoding="utf-8")
        assert 'class="workspace"' in html1 and 'id="detail-card"' in html1 and 'id="d-close"' in html1
        assert 'class="fig-box pin-tl"' in html1, "Outer colliding wrapper box should yield to pin-tl"
        assert 'class="fig-box pin-thin"' in html1, "Thin strip box (bh < 7.5%) should get pin-thin"
        assert 'class="fig-box"' in html1, "Inner card box should keep clean default top-right fig-box"

        # Round 2 normal expansion (brings round to 2 so dual focus/overview views exist)
        d2 = {
            "focus": "s1",
            "lanes": [
                {
                    "title": "子展开",
                    "steps": [
                        {"id": "s2", "label": "第二步", "summary": "第 2 轮新增步骤。", "rel": "推进", "type": "causes", "source": "model"}
                    ],
                }
            ],
            "next": [
                ["s2", "继续第二步", "继续展开 s2。"],
                ["col5", "回看第五列", "回看第五列。"],
            ],
        }
        p2 = _run_cli(
            ["--stdin", "--merge", rep1["merge_handle"], "--report"],
            cwd,
            ro_home,
            stdin_data=json.dumps(d2, ensure_ascii=False),
        )
        assert p2.returncode == 0, f"v1.5.0 R2 failed: {p2.stdout} {p2.stderr}"
        rep2 = json.loads(p2.stdout)
        assert rep2["round"] == 2 and rep2["terminal"] is False
        assert not any("fell back to" in w for w in rep2.get("warnings", [])), rep2.get("warnings")
        html2 = Path(rep2["round_html_path"]).read_text(encoding="utf-8")
        assert 'id="vr-focus" checked' in html2, "Non-terminal R2 should default to focus view"

        # Non-terminal empty delta MUST still fail with rc=4
        _assert_structured_error(
            _run_cli(["--stdin", "--merge", rep2["merge_handle"], "--report"], cwd, ro_home, stdin_data=json.dumps({"focus": "s2"})),
            4,
            "add_nodes must be a non-empty list",
        )

        # Zero-node terminal wrap-up ({"terminal": true} without focus or add_nodes!) + --export-md
        notes_md = out_d / "wrapup-notes.md"
        p_term = _run_cli(
            ["--stdin", "--merge", rep2["merge_handle"], "--export-md", str(notes_md), "--report"],
            cwd,
            ro_home,
            stdin_data=json.dumps({"terminal": True}),
        )
        assert p_term.returncode == 0, f"Zero-node terminal wrap-up failed: {p_term.stdout} {p_term.stderr}"
        rep_t = json.loads(p_term.stdout)
        assert rep_t["round"] == 2, f"Zero-node wrap-up should preserve round=2, got {rep_t['round']}"
        assert rep_t["terminal"] is True and rep_t["next_hops"] == []
        assert notes_md.is_file() and "第二步" in notes_md.read_text(encoding="utf-8")
        html_t = Path(rep_t["round_html_path"]).read_text(encoding="utf-8")
        assert 'id="vr-overview" checked' in html_t, "Terminal round HTML must default to Full map (vr-overview checked)"
        assert "已完结" in html_t
    finally:
        try:
            ro_dsh.chmod(0o755)
        except OSError:
            pass


def main() -> int:
    test_contrast_and_aabb()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        home = root / "isolated_homes"
        cwd = root / "clean_workspace"
        home.mkdir()
        cwd.mkdir()
        test_bad_inputs_autoheal_and_merge_safety(home, cwd)
        test_compact_format_and_report_contract(home, cwd)
        test_semantics_dom_svg_and_layout_bugs(home, cwd)
        test_image_flag_and_inheritance(home, cwd)
        test_v131_wrap_latex_and_fence_guards(home, cwd)
        test_v132_triad_aliases_and_use_dedup(home, cwd)
        test_v140_export_round_filter_pins_and_pdf(home, cwd)
        test_v141_grid_preview_permille_and_box_badge(home, cwd)
        test_v150_zero_node_terminal_inspector_and_pin_anticollision(home, cwd)
        test_multiround_28nodes_and_html(home, cwd)
        test_isolation_and_atomic_failure(home)
        test_repo_examples_and_installer(home, cwd)
    test_readonly_home_fallback()
    print(json.dumps({"ok": True, "suite": "bear-learn-map-smoke", "version": rs.RENDERER_VERSION}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
