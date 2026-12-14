#!/usr/bin/env python3
"""Zero-dependency standalone smoke test suite for bear-learn-map.

Runs completely isolated using temporary DSH_AGENTS_HOME and temporary cwds,
with all test payloads embedded so the installed skill can be tested anywhere.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
RENDERER = SCRIPT_DIR / "render_subgraph.py"

sys.path.insert(0, str(SCRIPT_DIR))
import render_subgraph as rs  # noqa: E402


def _run_cli(args: List[str], cwd: Path, home: Path, stdin_data: str | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["DSH_AGENTS_HOME"] = str(home)
    return subprocess.run(
        [sys.executable, str(RENDERER)] + args,
        cwd=str(cwd),
        env=env,
        input=stdin_data,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _assert_structured_error(proc: subprocess.CompletedProcess, expected_rc: int, substr: str = "") -> None:
    assert proc.returncode == expected_rc, f"Expected rc={expected_rc}, got {proc.returncode}; stdout={proc.stdout!r} stderr={proc.stderr!r}"
    combined = (proc.stderr or proc.stdout).strip()
    assert "Traceback (most recent call last)" not in combined, f"Uncaught traceback: {combined}"
    data = json.loads(combined)
    assert data.get("ok") is False and data.get("errors"), f"Expected ok=false with errors, got {data}"
    if substr:
        joined = " ".join(data["errors"])
        assert substr in joined, f"Expected {substr!r} in errors {data['errors']}"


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
            {"id": "idx", "label": "测试核心概念", "english": "Core Idea", "summary": "用于验证渲染与合并的核心节点。", "analogy": "像主干网络。", "analogy_limit": "忽略极端边界。", "source": "model"},
            {"id": "b1", "label": "前置条件 A", "summary": "核心概念依赖的前提。", "source": "model"},
            {"id": "b2", "label": "对照方案 B", "summary": "与核心概念平行对比。", "source": "model"},
            {"id": "d1", "label": "机理第一步", "summary": "第一步演化。", "source": "model"},
            {"id": "d2", "label": "机理第二步", "summary": "第二步展开，两条路径共用。", "source": "model", "unverified_claims": ["经验阈值未检索核实"]},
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
        n["source"] = "figure" if n["id"] in ("idx", "b1") else "model"
    g["next_hops"] = [
        {"node_id": "d2", "title": "Explore shared step", "question": "Explain d2 in detail.", "recommended": True},
        {"node_id": "mk1", "title": "Inspect mk1 branch", "question": "Explain mk1 boundary."},
    ]
    return g


def test_contrast_and_aabb() -> None:
    ok, failures = rs.check_palette_contrast()
    assert ok, f"WCAG AA contrast failed: {failures}"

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


def test_bad_inputs_and_lint_parity(home: Path, cwd: Path) -> None:
    g_path = cwd / "g.json"
    # Save temp base graph in another dir so cwd stays clean for stdin tests
    tmp_store = home / "tmp_inputs"
    tmp_store.mkdir(parents=True, exist_ok=True)
    base_file = tmp_store / "base.json"
    base_file.write_text(json.dumps(_base_concept(), ensure_ascii=False), encoding="utf-8")

    # 1. add_edges with from/to instead of source/target
    bad_edges = {
        "schema_version": "1.2", "graph_id": "smoke-v1", "delta_id": "r2-1", "base_round": 1, "focus_id": "d2",
        "add_nodes": [{"id": "n1", "axis": "dfs", "label": "新节点", "summary": "说明"}],
        "add_edges": [{"from": "d2", "to": "n1", "relation": "触发", "relation_type": "causes"}],
        "next_hops": [
            {"node_id": "n1", "title": "看新节点", "question": "问1"},
            {"node_id": "d2", "title": "看原节点", "question": "问2"},
        ],
    }
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(bad_edges)), 4, "source")
    _assert_structured_error(_run_cli(["-", "--merge", str(base_file)], cwd, home, json.dumps(bad_edges)), 4, "source")

    # 2. >6 add_nodes, null elements, bad enums, short/long next_hops
    too_many = dict(bad_edges, add_edges=[], add_nodes=[{"id": f"x{i}", "label": f"N{i}", "summary": "S"} for i in range(7)])
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(too_many)), 4, "max 6")

    null_node = dict(bad_edges, add_edges=[], add_nodes=[None])
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(null_node)), 4)

    null_view = dict(_base_concept(), view=None)
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(null_view)), 4, "view must be")

    bad_enum = dict(_base_concept())
    bad_enum["edges"] = [{"source": "b1", "target": "idx", "relation": "x", "relation_type": "bogus"}]
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(bad_enum)), 4, "relation_type")

    bad_hops = dict(_base_concept(), next_hops=[{"node_id": "d2", "title": "只有一项", "question": "q"}])
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(bad_hops)), 4, "2-4")

    long_title = dict(_base_concept())
    long_title["next_hops"] = [
        {"node_id": "d2", "title": "超过十二个汉字的超级啰嗦标题在这里", "question": "q1"},
        {"node_id": "mk1", "title": "正常标题", "question": "q2"},
    ]
    _assert_structured_error(_run_cli(["--stdin", "--lint"], cwd, home, json.dumps(long_title)), 4, "CJK chars")

    # 3. Wrong base graph caught equally by --lint --merge and --merge
    other_base = tmp_store / "other.json"
    other_base.write_text(json.dumps(_base_concept("other", "other-v1"), ensure_ascii=False), encoding="utf-8")
    good_delta = dict(bad_edges, add_edges=[{"source": "d2", "target": "n1", "relation": "触发", "relation_type": "causes", "directed": True}])
    _assert_structured_error(_run_cli(["--stdin", "--lint", "--merge", str(other_base)], cwd, home, json.dumps(good_delta)), 4, "graph_id mismatch")
    _assert_structured_error(_run_cli(["--stdin", "--merge", str(other_base)], cwd, home, json.dumps(good_delta)), 4, "graph_id mismatch")
    assert not g_path.exists()


def test_multiround_28nodes_and_html(home: Path, cwd: Path) -> None:
    # Self-check CLI
    sc = _run_cli(["--self-check"], cwd, home)
    assert sc.returncode == 0 and json.loads(sc.stdout)["ok"] is True

    # Round 1 via stdin (0 files written to cwd)
    r1 = _run_cli(["--stdin"], cwd, home, json.dumps(_base_concept(), ensure_ascii=False))
    assert r1.returncode == 0, r1.stderr
    res1 = json.loads(r1.stdout)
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
    # Round 2: extend d2 (tail of lane 1) -> d3 -> d4 -> d5 (depth 5) + bfs_r2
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

    # Round 3: extend d5 -> d6 -> d7 -> d8 (8 layers deep!) + 3 more nodes (14 total)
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
    }  # intentionally omit next_hops -> inherit!
    r3 = _run_cli(["-", "--merge", "latest"], cwd, home, json.dumps(d_r3, ensure_ascii=False))
    assert r3.returncode == 0, r3.stderr
    res3 = json.loads(r3.stdout)
    assert len(res3["next_hops"]) == 2  # inherited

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
    # Root expansion visible in focus view!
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
    # 1. All 28 node IDs present in DATA
    m = re.search(r"var DATA = (\{.*?\});\n", html5)
    assert m, "DATA payload not found in HTML"
    data_obj = json.loads(m.group(1))
    assert len(data_obj) == 28, f"Expected 28 nodes in DATA, got {len(data_obj)}"
    # 2. _prefix_ids did NOT corrupt data-id="mk1"
    assert 'data-id="mk1"' in html5 and 'data-id="f-mk1"' not in html5 and 'data-id="o-mk1"' not in html5
    # 3. Overflow <details> contains depth-8 node summary statically for JS-disabled mode
    assert 'class="more-nodes"' in html5 and "第8层摘要必须进入折叠区" in html5
    # 4. Terminal suppresses next_hops card
    assert "接下来想了解哪个" not in html5
    # 5. Compact check on 28-node graph
    r5c = _run_cli(["-", "--merge", "smoke-concept", "--compact"], cwd, home, json.dumps(d_r5, ensure_ascii=False))
    assert r5c.returncode == 0
    assert list(cwd.iterdir()) == []


def test_isolation_and_atomic_failure(home: Path) -> None:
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
        latest1 = rs.cwd_bucket_dir(home / "user-data" / "bear-learn-map", w1) / "latest.json"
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
        ro_home = root / "ro_home"
        ws = root / "ro_ws"
        ro_home.mkdir()
        ws.mkdir()
        fb_bucket = rs.cwd_bucket_dir(rs.fallback_user_data_dir(), ws)
        try:
            ro_home.chmod(0o555)
            r1 = _run_cli(["--stdin"], ws, ro_home, json.dumps(_base_concept("ro-fallback", "ro-v1"), ensure_ascii=False))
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
            p_lint = _run_cli(["--stdin", "--lint", "--merge", "latest"], ws, ro_home, json.dumps(d_r2, ensure_ascii=False))
            assert p_lint.returncode == 0 and json.loads(p_lint.stdout)["ok"] is True, p_lint.stdout

            r2 = _run_cli(["--stdin", "--merge", "latest"], ws, ro_home, json.dumps(d_r2, ensure_ascii=False))
            assert r2.returncode == 0, r2.stderr
            res2 = json.loads(r2.stdout)
            assert res2["round"] == 2
            assert Path(res2["graph_path"]).resolve() == gp1
        finally:
            try:
                ro_home.chmod(0o755)
            except OSError:
                pass
            shutil.rmtree(fb_bucket, ignore_errors=True)


def main() -> int:
    test_contrast_and_aabb()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        home = root / "agents_home"
        cwd = root / "clean_workspace"
        home.mkdir()
        cwd.mkdir()
        test_bad_inputs_and_lint_parity(home, cwd)
        test_multiround_28nodes_and_html(home, cwd)
        test_isolation_and_atomic_failure(home)
    test_readonly_home_fallback()
    print(json.dumps({"ok": True, "suite": "bear-learn-map-smoke", "version": rs.RENDERER_VERSION}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
