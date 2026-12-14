#!/usr/bin/env python3
"""Knowledge-map validator, multi-round merger, and renderer (SVG + self-contained HTML).

Pure Python 3.9+ standard library implementation for `bear-learn-map`.
Outputs:
  - <slug>-traverse.svg   (precomputed static vector map, light/dark aware)
  - <slug>-traverse.html  (self-contained page: map + detail panel + next-step cards)
  - <slug>-overview.html  (same page as -traverse.html but opens on the full map; round >= 2)
  - graph.json            (idempotent accumulated state in out-of-tree user-data dir)
  - --outline             (pure-ASCII indented tree safe for CJK terminals)
  - --mermaid             (quoted, HTML-free Mermaid flowchart TD fallback)
"""

from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = "1.2"
RENDERER_VERSION = "1.2.1"
MAX_VISIBLE_NODES = 20
MAX_NEXT_HOPS = 4
MIN_NEXT_HOPS = 2
MAX_LANES = 5
MAX_DEPTH_FOCUS = 4
MAX_DEPTH_OVERVIEW = 7
MAX_DEPTH_COMPACT = 2

LEFT_RELATIONS = {"prerequisite", "generalizes", "part_of", "supports"}
RIGHT_RELATIONS = {"specializes", "applies_to", "confounds", "causes"}
SYMMETRIC_RELATIONS = {"contrasts", "other"}
VALID_RELATION_TYPES = LEFT_RELATIONS | RIGHT_RELATIONS | SYMMETRIC_RELATIONS
VALID_MODES = {"concept", "figure"}
VALID_SOURCES = {"figure", "model"}
VALID_AXES = {"bfs", "dfs"}
VALID_CLOSURE_KINDS = {"anchor", "cross_branch", "prior_knowledge"}


def default_user_data_dir() -> Path:
    agents_home = os.environ.get("DSH_AGENTS_HOME", "").strip()
    base = Path(agents_home).expanduser() if agents_home else Path.home() / ".agents"
    return base / "user-data" / "bear-learn-map"


def fallback_user_data_dir() -> Path:
    return Path(tempfile.gettempdir()) / "bear-learn-map" / "user-data"


def _is_dir_writable(path: Path) -> bool:
    fd: Optional[int] = None
    probe_path: Optional[Path] = None
    try:
        path.mkdir(parents=True, exist_ok=True)
        fd, probe_name = tempfile.mkstemp(prefix=".bgt-probe-", dir=str(path))
        probe_path = Path(probe_name)
        return True
    except OSError:
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if probe_path is not None:
            try:
                probe_path.unlink(missing_ok=True)
            except OSError:
                pass


def resolve_writable_user_data_dir() -> Tuple[Path, Optional[str]]:
    primary = default_user_data_dir()
    if _is_dir_writable(primary):
        return primary, None
    fb = fallback_user_data_dir()
    return fb, f"Default user-data dir not writable ({primary}); fell back to {fb}"


def cwd_bucket_dir(base_user_dir: Path, cwd: Optional[Path] = None) -> Path:
    """Isolate output directories and latest.json per working directory."""
    resolved = str((cwd or Path.cwd()).resolve())
    bucket = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:10]
    return base_user_dir / bucket


def safe_slug(text: str) -> str:
    raw = str(text or "").strip()
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.lower()).strip("-_")
    if s:
        return s[:64]
    if raw:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
        return f"subgraph-{digest}"
    return "subgraph"


def _atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text via a sibling temporary file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(str(tmp_path), str(path))
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _char_em(ch: str) -> float:
    if ch == "\n":
        return 0.0
    eaw = unicodedata.east_asian_width(ch)
    if eaw in ("W", "F"):
        return 1.0
    if eaw == "A":
        return 0.85
    if ch in "iljItfr.,:;!|'\"()[]{}` ":
        return 0.36
    if ch in "MWmw@#%&QGO":
        return 0.78
    return 0.58


def measure_text_px(text: str, font_px: float, bold: bool = False) -> float:
    return sum(_char_em(ch) for ch in text) * font_px * (1.12 if bold else 1.07)


def wrap_text(text: str, max_px: float, font_px: float, max_lines: int = 3, bold: bool = False) -> List[str]:
    raw = " ".join(str(text or "").split())
    if not raw:
        return [""]
    lines: List[str] = []
    cur = ""
    i = 0
    closing_punct = set(")）]】}.,:;!?，。；：！？")

    def is_atom_char(c: str) -> bool:
        return c.isascii() and (c.isalnum() or c in "_-./()[]+")

    while i < len(raw):
        ch = raw[i]
        if is_atom_char(ch):
            j = i
            while j < len(raw) and is_atom_char(raw[j]):
                j += 1
            token = raw[i:j]
            candidate = (cur + token) if cur else token
            if measure_text_px(candidate, font_px, bold) <= max_px:
                cur = candidate
                i = j
                continue
            if cur.strip():
                lines.append(cur.rstrip())
                cur = ""
                if len(lines) >= max_lines:
                    break
                if measure_text_px(token, font_px, bold) <= max_px:
                    cur = token
                    i = j
                    continue
        candidate = cur + ch
        if measure_text_px(candidate, font_px, bold) <= max_px:
            cur = candidate
            i += 1
        else:
            # Avoid stranding closing punctuation alone at start of next line
            if ch in closing_punct and cur:
                cur += ch
                i += 1
                lines.append(cur.rstrip())
                cur = ""
                if len(lines) >= max_lines:
                    break
                continue
            if cur.strip():
                lines.append(cur.rstrip())
                cur = "" if ch == " " else ch
                i += 1
            else:
                lines.append(candidate)
                cur = ""
                i += 1
            if len(lines) >= max_lines:
                cur = ""
                break
    if cur.strip() and len(lines) < max_lines:
        lines.append(cur.rstrip())
    # Never leave an opening bracket/quote dangling at the end of a line.
    for k in range(len(lines) - 1):
        if lines[k] and lines[k][-1] in "（([【“‘《" and measure_text_px(lines[k][-1] + lines[k + 1], font_px, bold) <= max_px:
            lines[k + 1] = lines[k][-1] + lines[k + 1]
            lines[k] = lines[k][:-1].rstrip()
    # A lone closing bracket/punctuation hangs on the previous line instead of standing alone.
    if i >= len(raw) and len(lines) > 1 and len(lines[-1].strip()) == 1 and lines[-1].strip() in closing_punct:
        lines[-2] = lines[-2] + lines[-1].strip()
        lines.pop()
    # Avoid a one-character last line (e.g. "热" / "点"): pull one char down from the line above.
    if i >= len(raw) and len(lines) > 1 and len(lines[-1].strip()) == 1 and len(lines[-2]) > 2:
        prev = lines[-2]
        if not prev[-1].isascii():
            lines[-2] = prev[:-1].rstrip()
            lines[-1] = prev[-1] + lines[-1]
    if i < len(raw) and lines:
        last = lines[-1]
        while last and measure_text_px(last + "...", font_px, bold) > max_px:
            last = last[:-1]
        lines[-1] = last.rstrip() + "..."
    return lines[:max_lines]


def short_text(text: str, max_px: float, font_px: float, bold: bool = False) -> str:
    wrapped = wrap_text(text, max_px, font_px, max_lines=1, bold=bold)
    return wrapped[0] if wrapped else ""


def is_delta_payload(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    return "delta_id" in data or ("add_nodes" in data and "nodes" not in data and "root_id" not in data)


def _is_nonempty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _is_pos_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 1


def _delta_digest(delta: Dict[str, Any]) -> str:
    canonical = json.dumps(delta, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _lint_node_common(
    node: Any,
    ctx_name: str,
    require_source: bool,
    errors: List[str],
    is_delta: bool = False,
) -> Optional[str]:
    if not isinstance(node, dict):
        errors.append(f"{ctx_name} must be a JSON object.")
        return None
    nid = node.get("id")
    if not _is_nonempty_str(nid):
        errors.append(f"{ctx_name} missing non-empty string id.")
        nid_str = None
    else:
        nid_str = nid.strip()
    label = node.get("label")
    summary = node.get("summary")
    if not _is_nonempty_str(label) or not _is_nonempty_str(summary):
        errors.append(f"{ctx_name} ({nid_str or '?'}) requires non-empty string label and summary.")
    if "source" in node:
        if node["source"] not in VALID_SOURCES:
            errors.append(f"{ctx_name} ({nid_str or '?'}) invalid source '{node['source']}'; must be 'figure' or 'model'.")
    elif require_source:
        errors.append(f"{ctx_name} ({nid_str or '?'}) requires source ('figure' or 'model') when mode is 'figure'.")
    if "unverified_claims" in node:
        claims = node["unverified_claims"]
        if not isinstance(claims, list) or any(not _is_nonempty_str(c) for c in claims):
            errors.append(f"{ctx_name} ({nid_str or '?'}) unverified_claims must be a list of non-empty strings.")
    if is_delta:
        if "axis" in node and node["axis"] not in VALID_AXES:
            errors.append(f"{ctx_name} ({nid_str or '?'}) invalid axis '{node['axis']}'; must be 'bfs' or 'dfs'.")
        if "parent_id" in node and not _is_nonempty_str(node["parent_id"]):
            errors.append(f"{ctx_name} ({nid_str or '?'}) parent_id must be a non-empty string.")
        if "lane_title" in node and node["lane_title"] is not None and not isinstance(node["lane_title"], str):
            errors.append(f"{ctx_name} ({nid_str or '?'}) lane_title must be a string.")
    return nid_str


def _lint_edge_list(
    edges: Any,
    field_name: str,
    node_map: Optional[Dict[str, Any]],
    errors: List[str],
    warnings: List[str],
) -> None:
    if not isinstance(edges, list):
        errors.append(f"{field_name} must be a list.")
        return
    for idx, edge in enumerate(edges):
        if not isinstance(edge, dict):
            errors.append(f"{field_name}[{idx}] must be a JSON object.")
            continue
        if ("from" in edge or "to" in edge) and ("source" not in edge or "target" not in edge):
            errors.append(f"{field_name}[{idx}] uses 'from'/'to'; use 'source'/'target' instead.")
            continue
        src, dst = edge.get("source"), edge.get("target")
        if not _is_nonempty_str(src):
            errors.append(f"{field_name}[{idx}] missing non-empty string 'source'.")
        elif node_map is not None and src not in node_map:
            errors.append(f"{field_name}[{idx}] source '{src}' not found in nodes[].")
        if not _is_nonempty_str(dst):
            errors.append(f"{field_name}[{idx}] missing non-empty string 'target'.")
        elif node_map is not None and dst not in node_map:
            errors.append(f"{field_name}[{idx}] target '{dst}' not found in nodes[].")
        if "relation_type" in edge and edge["relation_type"] not in VALID_RELATION_TYPES:
            errors.append(
                f"{field_name}[{idx}] invalid relation_type '{edge['relation_type']}'; "
                f"must be one of {sorted(VALID_RELATION_TYPES)}."
            )
        if "directed" in edge and not isinstance(edge["directed"], bool):
            errors.append(f"{field_name}[{idx}] directed must be a boolean.")
        rel = edge.get("relation", "")
        if rel is not None and not isinstance(rel, str):
            errors.append(f"{field_name}[{idx}] relation must be a string.")
        elif isinstance(rel, str) and measure_text_px(rel, 11.5, True) > 104:
            warnings.append(
                f"{field_name}[{idx}] relation '{rel}' is too long for the edge label; keep <= 8 CJK / 14 Latin chars."
            )


def _lint_closure_list(
    closures: Any,
    field_name: str,
    node_map: Optional[Dict[str, Any]],
    errors: List[str],
) -> None:
    if not isinstance(closures, list):
        errors.append(f"{field_name} must be a list.")
        return
    for ci, ce in enumerate(closures):
        if not isinstance(ce, dict):
            errors.append(f"{field_name}[{ci}] must be a JSON object.")
            continue
        frm, to = ce.get("from"), ce.get("to")
        if not _is_nonempty_str(frm):
            errors.append(f"{field_name}[{ci}] missing non-empty string 'from'.")
        elif node_map is not None and frm not in node_map:
            errors.append(f"{field_name}[{ci}] from '{frm}' not found in nodes[].")
        if not _is_nonempty_str(to):
            errors.append(f"{field_name}[{ci}] missing non-empty string 'to'.")
        elif node_map is not None and to not in node_map:
            errors.append(f"{field_name}[{ci}] to '{to}' not found in nodes[].")
        kind = ce.get("kind")
        if not _is_nonempty_str(kind) or kind not in VALID_CLOSURE_KINDS:
            errors.append(
                f"{field_name}[{ci}] kind must be one of {sorted(VALID_CLOSURE_KINDS)} (got {kind!r})."
            )
        if "label" in ce and ce["label"] is not None and not isinstance(ce["label"], str):
            errors.append(f"{field_name}[{ci}] label must be a string.")


def _lint_next_hops(
    data: Dict[str, Any],
    is_delta: bool,
    node_map: Optional[Dict[str, Any]],
    errors: List[str],
    warnings: List[str],
) -> None:
    if "terminal" in data and not isinstance(data["terminal"], bool):
        errors.append("terminal must be a boolean.")
        return
    is_terminal = data.get("terminal") is True
    has_hops = "next_hops" in data
    if is_terminal:
        if has_hops:
            nh = data["next_hops"]
            if not isinstance(nh, list) or len(nh) > 0:
                errors.append("terminal=true requires next_hops to be omitted or an empty list [].")
        return

    if not has_hops:
        if not is_delta:
            errors.append("graph payload requires 2-4 next_hops unless terminal=true.")
        return

    next_hops = data["next_hops"]
    if not isinstance(next_hops, list):
        errors.append("next_hops must be a list.")
        return
    if len(next_hops) < MIN_NEXT_HOPS or len(next_hops) > MAX_NEXT_HOPS:
        errors.append(
            f"next_hops must have {MIN_NEXT_HOPS}-{MAX_NEXT_HOPS} items unless terminal=true (got {len(next_hops)})."
        )
    for hi, hop in enumerate(next_hops):
        if not isinstance(hop, dict):
            errors.append(f"next_hops[{hi}] must be a JSON object.")
            continue
        nid = hop.get("node_id")
        if not _is_nonempty_str(nid):
            errors.append(f"next_hops[{hi}] requires non-empty string node_id.")
        elif node_map is not None and nid not in node_map:
            errors.append(f"next_hops[{hi}] node_id '{nid}' not found in nodes[].")
        title = hop.get("title")
        question = hop.get("question")
        if not _is_nonempty_str(title) or "\n" in title or "\r" in title:
            errors.append(f"next_hops[{hi}] requires a single-line non-empty title.")
        else:
            t_clean = title.strip()
            cjk_cnt = sum(1 for ch in t_clean if "\u4e00" <= ch <= "\u9fff")
            em_len = sum(_char_em(ch) for ch in t_clean)
            if cjk_cnt > 12:
                errors.append(f"next_hops[{hi}] title '{t_clean}' has {cjk_cnt} CJK chars (max 12).")
            elif cjk_cnt == 0 and len(t_clean.split()) > 5:
                errors.append(f"next_hops[{hi}] English title '{t_clean}' exceeds 5 words.")
            elif em_len > 22.0 or len(t_clean) > 36:
                errors.append(
                    f"next_hops[{hi}] title '{t_clean}' exceeds visual width limit ({em_len:.1f}em / {len(t_clean)} chars)."
                )
            elif em_len > 15.0:
                warnings.append(
                    f"next_hops[{hi}] title '{t_clean}' is wide ({em_len:.1f}em); consider tightening."
                )
        if not _is_nonempty_str(question):
            errors.append(f"next_hops[{hi}] requires non-empty question.")


def lint_payload(data: Any, prev_data: Optional[Dict[str, Any]] = None) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []

    if not isinstance(data, dict):
        return ["Payload must be a JSON object."], warnings

    if "mode" in data and data["mode"] not in VALID_MODES:
        errors.append(f"Invalid mode '{data['mode']}'; must be 'concept' or 'figure'.")

    if is_delta_payload(data):
        for req in ("delta_id", "focus_id", "add_nodes"):
            if req not in data:
                errors.append(f"delta payload missing required field: {req}")
        if "delta_id" in data and not _is_nonempty_str(data["delta_id"]):
            errors.append("delta_id must be a non-empty string.")
        if "focus_id" in data and not _is_nonempty_str(data["focus_id"]):
            errors.append("focus_id must be a non-empty string.")
        if "base_round" not in data:
            warnings.append("base_round missing; assuming the current round of the previous graph.")
        elif not _is_pos_int(data["base_round"]):
            errors.append("base_round must be a positive integer.")

        eff_mode = data.get("mode") or (prev_data.get("mode") if isinstance(prev_data, dict) else "concept")
        require_source = eff_mode == "figure"

        add_nodes = data.get("add_nodes")
        if not isinstance(add_nodes, list) or not add_nodes:
            errors.append("add_nodes must be a non-empty list.")
        else:
            if len(add_nodes) > 6:
                errors.append(f"add_nodes has {len(add_nodes)} nodes; max 6 per round.")
            seen_ids = set()
            for idx, node in enumerate(add_nodes):
                nid = _lint_node_common(node, f"add_nodes[{idx}]", require_source, errors, is_delta=True)
                if nid:
                    if nid in seen_ids:
                        errors.append(f"Duplicate id in add_nodes: {nid}")
                    seen_ids.add(nid)

        if "add_edges" in data:
            _lint_edge_list(data["add_edges"], "add_edges", None, errors, warnings)
        if "add_closure_edges" in data:
            _lint_closure_list(data["add_closure_edges"], "add_closure_edges", None, errors)
        _lint_next_hops(data, True, None, errors, warnings)
        return errors, warnings

    for req in ("root_id", "nodes", "edges", "view"):
        if req not in data:
            errors.append(f"graph payload missing required field: {req}")

    if "round" in data and not _is_pos_int(data["round"]):
        errors.append("round must be a positive integer.")

    nodes = data.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        errors.append("nodes must be a non-empty list.")
        return errors, warnings

    require_source = data.get("mode") == "figure"
    node_map: Dict[str, Dict[str, Any]] = {}
    for idx, node in enumerate(nodes):
        nid = _lint_node_common(node, f"nodes[{idx}]", require_source, errors, is_delta=False)
        if nid:
            if nid in node_map:
                errors.append(f"Duplicate node id: {nid}")
            else:
                node_map[nid] = node

    root_id = data.get("root_id")
    if not _is_nonempty_str(root_id):
        errors.append("root_id must be a non-empty string.")
        root_id = None
    elif root_id not in node_map:
        errors.append(f"root_id '{root_id}' not found in nodes[].")

    focus_id = data.get("focus_id", root_id)
    if focus_id is not None:
        if not _is_nonempty_str(focus_id):
            errors.append("focus_id must be a non-empty string.")
        elif focus_id not in node_map:
            errors.append(f"focus_id '{focus_id}' not found in nodes[].")

    _lint_edge_list(data.get("edges"), "edges", node_map, errors, warnings)

    view = data.get("view")
    if not isinstance(view, dict):
        errors.append("view must be a JSON object.")
    else:
        bfs_ids = view.get("bfs_ids", [])
        lanes = view.get("lanes", [])
        if not isinstance(bfs_ids, list):
            errors.append("view.bfs_ids must be a list.")
            bfs_ids = []
        if not isinstance(lanes, list):
            errors.append("view.lanes must be a list.")
            lanes = []
        visible_ids = {root_id} if root_id else set()
        for bi, bid in enumerate(bfs_ids):
            if not _is_nonempty_str(bid):
                errors.append(f"view.bfs_ids[{bi}] must be a non-empty string.")
            elif bid not in node_map:
                errors.append(f"view.bfs_ids references missing node '{bid}'.")
            else:
                visible_ids.add(bid)
        if len(lanes) > 4 and data.get("round", 1) == 1:
            warnings.append(f"view.lanes has {len(lanes)} lanes; recommend <= 4 lanes to fit <= 1200px.")
        for li, lane in enumerate(lanes):
            if not isinstance(lane, dict):
                errors.append(f"view.lanes[{li}] must be a JSON object.")
                continue
            if "anchor_id" in lane and lane["anchor_id"] is not None:
                aid = lane["anchor_id"]
                if not _is_nonempty_str(aid) or aid not in node_map:
                    errors.append(f"view.lanes[{li}] anchor_id '{aid}' not found in nodes[].")
            nids = lane.get("node_ids", [])
            if not isinstance(nids, list):
                errors.append(f"view.lanes[{li}].node_ids must be a list.")
                continue
            for nid in nids:
                if not _is_nonempty_str(nid) or nid not in node_map:
                    errors.append(f"view.lanes[{li}] references missing node '{nid}'.")
                else:
                    visible_ids.add(nid)
        if data.get("round", 1) == 1 and len(visible_ids) > MAX_VISIBLE_NODES:
            errors.append(
                f"Round 1 visible nodes ({len(visible_ids)}) exceeds cap {MAX_VISIBLE_NODES}."
            )

    if "focus_views" in data:
        fvs = data["focus_views"]
        if not isinstance(fvs, dict):
            errors.append("focus_views must be a JSON object.")
        else:
            for fv_anchor, fv in fvs.items():
                if fv_anchor not in node_map:
                    errors.append(f"focus_views anchor '{fv_anchor}' not found in nodes[].")
                if not isinstance(fv, dict):
                    errors.append(f"focus_views['{fv_anchor}'] must be a JSON object.")
                    continue
                for bid in fv.get("bfs_ids", []):
                    if not _is_nonempty_str(bid) or bid not in node_map:
                        errors.append(f"focus_views['{fv_anchor}'].bfs_ids references missing node '{bid}'.")
                for li, ln in enumerate(fv.get("lanes", [])):
                    if not isinstance(ln, dict):
                        errors.append(f"focus_views['{fv_anchor}'].lanes[{li}] must be a JSON object.")
                        continue
                    for nid in ln.get("node_ids", []):
                        if not _is_nonempty_str(nid) or nid not in node_map:
                            errors.append(f"focus_views['{fv_anchor}'].lanes[{li}] references missing node '{nid}'.")

    if "closure_edges" in data:
        _lint_closure_list(data["closure_edges"], "closure_edges", node_map, errors)

    _lint_next_hops(data, False, node_map, errors, warnings)
    return errors, warnings


def merge_delta(prev: Dict[str, Any], delta: Dict[str, Any]) -> Dict[str, Any]:
    """Idempotently merge a Round 2+ delta payload into the accumulated graph."""
    if not isinstance(prev, dict) or not isinstance(delta, dict):
        raise ValueError("Both previous graph and delta must be JSON objects.")
    if not is_delta_payload(delta):
        raise ValueError("Input passed to --merge is not a delta payload (missing delta_id/add_nodes).")

    prev_err, _ = lint_payload(prev)
    if prev_err:
        raise ValueError("Previous graph is invalid: " + "; ".join(prev_err))
    delta_err, _ = lint_payload(delta, prev_data=prev)
    if delta_err:
        raise ValueError("Delta payload is invalid: " + "; ".join(delta_err))

    if prev.get("graph_id") and delta.get("graph_id") and prev["graph_id"] != delta["graph_id"]:
        raise ValueError(f"graph_id mismatch: prev={prev['graph_id']} vs delta={delta['graph_id']}")

    applied = list(prev.get("applied_deltas", []))
    digests = dict(prev.get("applied_delta_digests", {}))
    delta_id = delta["delta_id"]
    dig = _delta_digest(delta)
    # Idempotency check runs BEFORE round comparison so exact replay never fails as stale.
    if delta_id in applied:
        if delta_id in digests and digests[delta_id] != dig:
            raise ValueError(
                f"Conflicting replay for delta_id '{delta_id}': payload differs from already-applied delta."
            )
        return prev

    cur_round = int(prev.get("round", 1))
    base_round = int(delta.get("base_round", cur_round))
    if base_round < cur_round:
        raise ValueError(
            f"Stale delta base_round={base_round} < current round={cur_round}; re-anchor on current round first."
        )
    if base_round > cur_round:
        raise ValueError(
            f"Future delta base_round={base_round} > current round={cur_round}; cannot merge ahead of current round."
        )

    prev_mode = prev.get("mode", "concept")
    if "mode" in delta and delta["mode"] != prev_mode:
        raise ValueError(f"mode mismatch: prev={prev_mode} vs delta={delta['mode']}")

    merged = json.loads(json.dumps(prev, ensure_ascii=False))
    node_map = {n["id"]: n for n in merged.get("nodes", [])}
    focus_id = delta["focus_id"]
    if focus_id not in node_map:
        raise ValueError(f"focus_id '{focus_id}' not found in previous graph.")

    new_round = cur_round + 1
    bfs_add: List[str] = []
    lane_groups: Dict[str, List[str]] = {}

    for raw_n in delta.get("add_nodes", []):
        nid = raw_n["id"]
        node_copy = {k: v for k, v in raw_n.items() if k not in ("axis", "lane_title")}
        node_copy.setdefault("parent_id", focus_id)
        node_copy["added_in_round"] = new_round
        if nid in node_map:
            if node_map[nid].get("label") != node_copy.get("label"):
                raise ValueError(
                    f"Conflicting node id '{nid}': '{node_map[nid].get('label')}' vs '{node_copy.get('label')}'"
                )
        else:
            merged["nodes"].append(node_copy)
            node_map[nid] = node_copy

        axis = raw_n.get("axis", "dfs")
        if axis == "bfs":
            if nid not in bfs_add:
                bfs_add.append(nid)
        else:
            ltitle = raw_n.get("lane_title") or (
                "Deepening Path" if merged.get("language") == "en" else "深入路径"
            )
            lane_groups.setdefault(ltitle, []).append(nid)

    existing_edges = {(e["source"], e["target"], e.get("relation", "")) for e in merged.get("edges", [])}
    for edge in delta.get("add_edges", []):
        if edge["source"] not in node_map or edge["target"] not in node_map:
            raise ValueError(f"add_edges references unknown node: {edge}")
        key = (edge["source"], edge["target"], edge.get("relation", ""))
        if key not in existing_edges:
            merged["edges"].append(edge)
            existing_edges.add(key)

    existing_closures = {
        (c["from"], c["to"], c.get("label", "")) for c in merged.get("closure_edges", [])
    }
    for ce in delta.get("add_closure_edges", []):
        if ce["from"] not in node_map or ce["to"] not in node_map:
            raise ValueError(f"add_closure_edges references unknown node: {ce}")
        key = (ce["from"], ce["to"], ce.get("label", ""))
        if key not in existing_closures:
            merged.setdefault("closure_edges", []).append(ce)
            existing_closures.add(key)

    focus_views = merged.setdefault("focus_views", {})
    fv = focus_views.setdefault(focus_id, {"bfs_ids": [], "lanes": []})
    for bid in bfs_add:
        if bid not in fv["bfs_ids"]:
            fv["bfs_ids"].append(bid)
    for idx, (ltitle, nids) in enumerate(lane_groups.items(), 1):
        fv["lanes"].append(
            {
                "id": f"r{new_round}_lane_{idx}",
                "title": ltitle,
                "anchor_id": focus_id,
                "node_ids": nids,
            }
        )

    merged["schema_version"] = SCHEMA_VERSION
    merged["round"] = new_round
    merged["focus_id"] = focus_id
    applied.append(delta_id)
    digests[delta_id] = dig
    merged["applied_deltas"] = applied
    merged["applied_delta_digests"] = digests

    if delta.get("terminal") is True:
        merged["terminal"] = True
        merged["next_hops"] = []
    elif "next_hops" in delta:
        merged["next_hops"] = delta["next_hops"]
        merged["terminal"] = False

    return merged


def _build_parent_index(data: Dict[str, Any]) -> Dict[str, str]:
    """Infer parent links from explicit parent_id, view lanes, and edges."""
    parents: Dict[str, str] = {}
    root_id = data["root_id"]
    view = data.get("view", {})
    for bid in view.get("bfs_ids", []):
        parents.setdefault(bid, root_id)
    for lane in view.get("lanes", []):
        prev = lane.get("anchor_id", root_id)
        for nid in lane.get("node_ids", []):
            parents.setdefault(nid, prev)
            prev = nid
    for fv_anchor, fv in data.get("focus_views", {}).items():
        for bid in fv.get("bfs_ids", []):
            parents.setdefault(bid, fv_anchor)
        for lane in fv.get("lanes", []):
            prev = lane.get("anchor_id", fv_anchor)
            for nid in lane.get("node_ids", []):
                parents.setdefault(nid, prev)
                prev = nid
    for n in data.get("nodes", []):
        if n.get("parent_id"):
            parents[n["id"]] = n["parent_id"]
    # BFS shortest-path fallback along edges
    if len(parents) < len(data.get("nodes", [])):
        adj: Dict[str, List[str]] = {}
        for e in data.get("edges", []):
            adj.setdefault(e["source"], []).append(e["target"])
            if not e.get("directed", True):
                adj.setdefault(e["target"], []).append(e["source"])
        queue = [root_id]
        visited = {root_id}
        while queue:
            cur = queue.pop(0)
            for nxt in adj.get(cur, []):
                if nxt not in visited:
                    visited.add(nxt)
                    parents.setdefault(nxt, cur)
                    queue.append(nxt)
    return parents


def compute_breadcrumbs(data: Dict[str, Any], focus_id: str) -> List[Dict[str, str]]:
    root_id = data["root_id"]
    node_map = {n["id"]: n for n in data["nodes"]}
    parents = _build_parent_index(data)
    chain: List[str] = []
    cur = focus_id
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        chain.append(cur)
        if cur == root_id:
            break
        cur = parents.get(cur, "")
    if not chain or chain[-1] != root_id:
        chain.append(root_id)
    chain.reverse()
    return [{"id": nid, "label": node_map.get(nid, {}).get("label", nid)} for nid in chain]


def _collect_overflow(
    node_map: Dict[str, Dict[str, Any]],
    nids: Sequence[str],
    group_title: str,
    anchor_label: str,
    visible_ids: set,
    seen_ov: set,
    out: List[Dict[str, Any]],
) -> None:
    for nid in nids:
        if nid in visible_ids or nid in seen_ov or nid not in node_map:
            continue
        seen_ov.add(nid)
        n = node_map[nid]
        out.append(
            {
                "id": nid,
                "label": n["label"],
                "english": n.get("english", ""),
                "summary": n["summary"],
                "unverified": list(n.get("unverified_claims", [])),
                "group": group_title,
                "from_label": anchor_label,
            }
        )


def _pick_active_view(
    data: Dict[str, Any], focus_override: Optional[str], overview: bool, compact: bool = False
) -> Tuple[str, List[str], List[Dict[str, Any]], List[Dict[str, str]], int, List[Dict[str, Any]]]:
    """Return (anchor_id, bfs_ids, lanes, breadcrumbs, hidden_count, overflow_nodes)."""
    lang = data.get("language", "zh")
    T = I18N.get(lang, I18N["zh"])
    root_id = data["root_id"]
    cur_round = int(data.get("round", 1))
    node_map = {n["id"]: n for n in data.get("nodes", [])}
    focus_id = focus_override or data.get("focus_id", root_id)
    breadcrumbs = compute_breadcrumbs(data, focus_id)
    base_view = data.get("view", {})
    focus_views = data.get("focus_views", {})
    lane_cap = 3 if compact else MAX_LANES
    depth_cap = MAX_DEPTH_COMPACT if compact else (MAX_DEPTH_OVERVIEW if overview else MAX_DEPTH_FOCUS)
    bfs_cap = 4 if compact else 99
    overflow_nodes: List[Dict[str, Any]] = []

    if (
        not overview
        and focus_id != root_id
        and focus_id not in focus_views
        and focus_id in node_map
    ):
        # Node never expanded: show it with its direct neighbours.
        nbrs: List[str] = []
        for e in data.get("edges", []):
            other = e["target"] if e["source"] == focus_id else (e["source"] if e["target"] == focus_id else None)
            if other and other not in nbrs:
                nbrs.append(other)
        shown_nbrs = nbrs[: min(6, bfs_cap)]
        hidden_count = max(0, len(node_map) - 1 - len(shown_nbrs))
        return focus_id, shown_nbrs, [], breadcrumbs, hidden_count, overflow_nodes

    if not overview and focus_id in focus_views and (focus_id != root_id or cur_round > 1):
        fv = focus_views[focus_id]
        raw_bfs = list(fv.get("bfs_ids", []))
        raw_lanes = [dict(ln, node_ids=list(ln.get("node_ids", []))) for ln in fv.get("lanes", [])]
        bfs_ids = raw_bfs[:bfs_cap]
        dropped_lanes = raw_lanes[:-lane_cap] if len(raw_lanes) > lane_cap else []
        lanes = raw_lanes[-lane_cap:] if len(raw_lanes) > lane_cap else raw_lanes

        vis_ids = {focus_id} | set(bfs_ids)
        trimmed_lanes: List[Dict[str, Any]] = []
        for ln in lanes:
            nids = ln.get("node_ids", [])
            cap = 6 if ln.get("flat") else depth_cap
            vis_ids.update(nids[:cap])
            trimmed_lanes.append(dict(ln, node_ids=nids[:cap], _full_len=len(nids)))

        seen_ov: set = set()
        anchor_lbl = node_map.get(focus_id, {}).get("label", focus_id)
        _collect_overflow(node_map, raw_bfs[bfs_cap:], T["related"], anchor_lbl, vis_ids, seen_ov, overflow_nodes)
        for ln in dropped_lanes:
            _collect_overflow(node_map, ln.get("node_ids", []), _strip_path_prefix(ln.get("title", "")), anchor_lbl, vis_ids, seen_ov, overflow_nodes)
        for ln, raw_ln in zip(trimmed_lanes, lanes):
            cap = 6 if ln.get("flat") else depth_cap
            _collect_overflow(node_map, raw_ln.get("node_ids", [])[cap:], _strip_path_prefix(raw_ln.get("title", "")), anchor_lbl, vis_ids, seen_ov, overflow_nodes)

        hidden_count = max(0, len(node_map) - len(vis_ids))
        return focus_id, bfs_ids, trimmed_lanes, breadcrumbs, hidden_count, overflow_nodes

    # Overview or Round 1 / Root base view
    raw_lanes = [dict(ln, node_ids=list(ln.get("node_ids", []))) for ln in base_view.get("lanes", [])]
    raw_bfs = list(base_view.get("bfs_ids", []))
    if overview and focus_views:
        seen_all = {root_id} | set(raw_bfs) | {nid for ln in raw_lanes for nid in ln.get("node_ids", [])}
        for fv_anchor, fv in focus_views.items():
            fv_lanes = []
            for ln in fv.get("lanes", []):
                new_nids = [nid for nid in ln.get("node_ids", []) if nid not in seen_all]
                if new_nids:
                    fv_lanes.append((ln, new_nids))

            continued = False
            if len(fv_lanes) == 1:
                _ln0, new_nids0 = fv_lanes[0]
                for target_ln in raw_lanes:
                    if (
                        not target_ln.get("flat")
                        and target_ln.get("node_ids")
                        and target_ln["node_ids"][-1] == fv_anchor
                        and len(target_ln["node_ids"]) < MAX_DEPTH_OVERVIEW
                    ):
                        target_ln["node_ids"].extend(new_nids0)
                        seen_all.update(new_nids0)
                        continued = True
                        break

            if not continued:
                for ln, new_nids in fv_lanes:
                    raw_lanes.append(
                        {
                            "id": ln["id"],
                            "title": f"{ln['title']}",
                            "anchor_id": fv_anchor,
                            "node_ids": new_nids,
                        }
                    )
                    seen_all.update(new_nids)

            flat = [b for b in fv.get("bfs_ids", []) if b not in seen_all]
            if flat:
                raw_lanes.append(
                    {
                        "id": f"flat_{fv_anchor}",
                        "title": T["related"],
                        "anchor_id": fv_anchor,
                        "node_ids": flat,
                        "flat": True,
                    }
                )
                seen_all.update(flat)
        breadcrumbs = compute_breadcrumbs(data, root_id)

    bfs_ids = raw_bfs[:bfs_cap]
    lanes = raw_lanes[:lane_cap]
    dropped_lanes = raw_lanes[lane_cap:]
    vis_ids = {root_id} | set(bfs_ids)
    trimmed_lanes = []
    for ln in lanes:
        nids = ln.get("node_ids", [])
        cap = 6 if ln.get("flat") else depth_cap
        vis_ids.update(nids[:cap])
        trimmed_lanes.append(dict(ln, node_ids=nids[:cap], _full_len=len(nids)))

    seen_ov = set()
    root_lbl = node_map.get(root_id, {}).get("label", root_id)
    _collect_overflow(node_map, raw_bfs[bfs_cap:], T["related"], root_lbl, vis_ids, seen_ov, overflow_nodes)
    for ln, orig in zip(trimmed_lanes, lanes):
        cap = 6 if ln.get("flat") else depth_cap
        anc_lbl = node_map.get(orig.get("anchor_id") or root_id, {}).get("label", root_lbl)
        _collect_overflow(node_map, orig.get("node_ids", [])[cap:], _strip_path_prefix(orig.get("title", "")), anc_lbl, vis_ids, seen_ov, overflow_nodes)
    for ln in dropped_lanes:
        anc_lbl = node_map.get(ln.get("anchor_id") or root_id, {}).get("label", root_lbl)
        _collect_overflow(node_map, ln.get("node_ids", []), _strip_path_prefix(ln.get("title", "")), anc_lbl, vis_ids, seen_ov, overflow_nodes)
    if overview:
        # Ensure total coverage: any node not visible on SVG enters overflow_nodes
        extra_ids = [n["id"] for n in data.get("nodes", []) if n["id"] not in vis_ids and n["id"] not in seen_ov]
        _collect_overflow(node_map, extra_ids, T["other_nodes"], root_lbl, vis_ids, seen_ov, overflow_nodes)
        hidden_count = 0
    else:
        hidden_count = max(0, len(node_map) - len(vis_ids))

    return root_id, bfs_ids, trimmed_lanes, breadcrumbs, hidden_count, overflow_nodes


def _classify_bfs_sides(
    anchor_id: str, bfs_ids: List[str], edges: List[Dict[str, Any]], node_map: Dict[str, Any]
) -> Tuple[List[str], List[str], Dict[str, Tuple[str, bool, bool]]]:
    """Split related nodes into left/right stacks; return {id: (relation, directed, anchor_is_source)}."""
    edge_info: Dict[str, Tuple[str, str, bool, bool]] = {}
    for e in edges:
        src, dst = e["source"], e["target"]
        rec = (e.get("relation", ""), e.get("relation_type", "other"), e.get("directed", True))
        if src == anchor_id and dst in bfs_ids and dst not in edge_info:
            edge_info[dst] = rec + (True,)
        elif dst == anchor_id and src in bfs_ids and src not in edge_info:
            edge_info[src] = rec + (False,)
    for e in edges:  # fallback: any edge touching the node (overview of later rounds)
        for a, b, fwd in ((e["source"], e["target"], False), (e["target"], e["source"], True)):
            if a in bfs_ids and a not in edge_info and b != a:
                edge_info[a] = (e.get("relation", ""), e.get("relation_type", "other"), e.get("directed", True), fwd)

    left: List[str] = []
    right: List[str] = []
    neutral: List[str] = []
    for bid in bfs_ids:
        explicit_side = node_map.get(bid, {}).get("side")
        if explicit_side == "left":
            left.append(bid)
            continue
        if explicit_side == "right":
            right.append(bid)
            continue
        rtype = edge_info.get(bid, ("", "other", True, True))[1]
        if rtype in LEFT_RELATIONS:
            left.append(bid)
        elif rtype in RIGHT_RELATIONS:
            right.append(bid)
        else:
            neutral.append(bid)

    for bid in neutral:
        (left if len(left) <= len(right) else right).append(bid)

    # Keep the two stacks within one card of each other (readable symmetric layout)
    while len(left) - len(right) > 1:
        right.append(left.pop())
    while len(right) - len(left) > 1:
        left.append(right.pop())
    if not left and len(right) >= 2:
        left.append(right.pop(0))

    rel_meta: Dict[str, Tuple[str, bool, bool]] = {}
    for bid in bfs_ids:
        rel, _, directed, fwd = edge_info.get(bid, ("", "other", True, True))
        rel_meta[bid] = (rel, directed, fwd)
    return left, right, rel_meta


def visible_closures(
    data: Dict[str, Any], anchor_id: str, bfs_ids: List[str], lanes: List[Dict[str, Any]], max_depth: int = 99
) -> List[Dict[str, Any]]:
    """Closure links whose two ends are both on screen, renumbered from 1."""
    vis = {anchor_id} | set(bfs_ids)
    for ln in lanes:
        vis.update(ln.get("node_ids", [])[:max_depth])
    return [c for c in data.get("closure_edges", []) if c.get("from") in vis and c.get("to") in vis]


def _edge_between(edges: List[Dict[str, Any]], a: str, b: str) -> Tuple[str, bool, bool]:
    """Return (relation, directed, a_is_source) for the edge joining a and b."""
    for e in edges:
        if e["source"] == a and e["target"] == b:
            return e.get("relation", ""), e.get("directed", True), True
        if e["source"] == b and e["target"] == a:
            return e.get("relation", ""), e.get("directed", True), False
    return "", True, True


I18N = {
    "zh": {
        "core": "核心概念", "focus": "当前聚焦", "related": "相关概念", "paths": "深入路径",
        "step": "第 {n} 步", "path_n": "路径 {n}", "shared": "与路径 {n} 共用", "unverified": "待核验",
        "new": "新增", "figure": "原图", "closure": "回扣与交汇", "closure_chip": "回扣 {n}",
        "from": "从「{x}」展开", "more": "还有 {n} 层", "crumb": "学习路径", "hidden": "另有 {n} 个节点见完整图谱",
        "analogy": "类比", "limit": "边界", "other_nodes": "其他节点",
    },
    "en": {
        "core": "Core concept", "focus": "Now exploring", "related": "Related ideas", "paths": "Deeper paths",
        "step": "Step {n}", "path_n": "Path {n}", "shared": "Shared with path {n}", "unverified": "Unverified",
        "new": "New", "figure": "From figure", "closure": "Loop-backs & crossings", "closure_chip": "Loop {n}",
        "from": "From \u201c{x}\u201d", "more": "{n} more", "crumb": "Your path", "hidden": "{n} more nodes in full map",
        "analogy": "Analogy", "limit": "Limit", "other_nodes": "Other nodes",
    },
}

LANE_COUNT_ACCENTS = 4


def _strip_path_prefix(title: str) -> str:
    return re.sub(r"^\s*(路径|Path)\s*\d+\s*[:：.\-\u2013\u2014]?\s*", "", title or "").strip() or (title or "")


def _first_sentence(text: str) -> str:
    m = re.search(r"[。；;！？]|\.\s", text)
    if m and m.end() >= 10:
        return text[: m.end()].strip()
    return text


def _fit_lines(text: str, max_px: float, font_px: float, max_lines: int, hard_max: Optional[int] = None) -> List[str]:
    """Wrap text without dropping words: prefer max_lines, then the first sentence, then grow to hard_max."""
    lines = wrap_text(text, max_px, font_px, max_lines=max_lines)
    if not (lines and lines[-1].endswith("...")):
        return lines
    short = _first_sentence(text)
    if short != text:
        alt = wrap_text(short, max_px, font_px, max_lines=max_lines)
        if not alt[-1].endswith("..."):
            return alt
    return wrap_text(text, max_px, font_px, max_lines=hard_max or max_lines)


THEME_PALETTES = {
    "light": {
        "paper": "#FAF8F4", "card": "#FFFFFF", "ink": "#1B2433", "muted": "#5E6A7D",
        "line": "#DCD6CA", "edge": "#8B97A8", "hero": "#1E2D4F", "hero-ink": "#F7F5EF",
        "hero-sub": "#BCC6DD", "clo": "#6D28D9", "new": "#0369A1", "warn": "#9A4108",
        "c0": "#3B5BDB", "c1": "#0A7B6E", "c2": "#B45309", "c3": "#B8325B",
        "onac": "#FFFFFF",
    },
    "dark": {
        "paper": "#12161F", "card": "#1A2030", "ink": "#ECEFF5", "muted": "#9AA5B8",
        "line": "#2D3548", "edge": "#68758C", "hero": "#2C4274", "hero-ink": "#FFFFFF",
        "hero-sub": "#C9D3EA", "clo": "#B79BFF", "new": "#59B8E6", "warn": "#F2B066",
        "c0": "#8EA2FF", "c1": "#4FD1BC", "c2": "#F2A65A", "c3": "#F28BAA",
        "onac": "#12161F",
    },
}


def _relative_luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    rgb = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _blend_alpha(fg_hex: str, bg_hex: str, alpha: float) -> str:
    fg = [int(fg_hex.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4)]
    bg = [int(bg_hex.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4)]
    mixed = [round(alpha * f + (1.0 - alpha) * b) for f, b in zip(fg, bg)]
    return "#" + "".join(f"{v:02x}" for v in mixed)


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1, l2 = _relative_luminance(fg_hex), _relative_luminance(bg_hex)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def check_palette_contrast(min_ratio: float = 4.5) -> Tuple[bool, List[Dict[str, Any]]]:
    """Verify WCAG AA contrast on all active light/dark text+background combinations (including alpha blends)."""
    failures: List[Dict[str, Any]] = []
    checked = 0
    for theme_name, pal in THEME_PALETTES.items():
        pairs = [
            ("ink on paper", pal["ink"], pal["paper"]),
            ("ink on card", pal["ink"], pal["card"]),
            ("muted on paper", pal["muted"], pal["paper"]),
            ("muted on card", pal["muted"], pal["card"]),
            ("hero-ink on hero", pal["hero-ink"], pal["hero"]),
            ("hero-sub on hero", pal["hero-sub"], pal["hero"]),
            ("onac on c0", pal["onac"], pal["c0"]),
            ("onac on c1", pal["onac"], pal["c1"]),
            ("onac on c2", pal["onac"], pal["c2"]),
            ("onac on c3", pal["onac"], pal["c3"]),
            ("onac on new", pal["onac"], pal["new"]),
            ("onac on clo", pal["onac"], pal["clo"]),
            ("warn on warn-chip(card)", pal["warn"], _blend_alpha(pal["warn"], pal["card"], 0.12)),
            ("clo on clo-chip(card)", pal["clo"], _blend_alpha(pal["clo"], pal["card"], 0.12)),
            ("ink on clo-panel(paper)", pal["ink"], _blend_alpha(pal["clo"], pal["paper"], 0.06)),
            ("ink on d-warn(card)", pal["warn"], _blend_alpha(pal["warn"], pal["card"], 0.12)),
        ]
        for k in ("c0", "c1", "c2", "c3"):
            pairs.append((f"{k} pill on paper", pal[k], pal["paper"]))
            pairs.append((f"ink on {k}-panel", pal["ink"], _blend_alpha(pal[k], pal["paper"], 0.07)))
        for label, fg, bg in pairs:
            checked += 1
            ratio = _contrast_ratio(fg, bg)
            if ratio < min_ratio:
                failures.append({"theme": theme_name, "pair": label, "fg": fg, "bg": bg, "ratio": round(ratio, 2)})
    return len(failures) == 0, failures


def _build_svg_style() -> str:
    L = THEME_PALETTES["light"]
    D = THEME_PALETTES["dark"]
    return (
        f".bgt{{--paper:{L['paper']};--card:{L['card']};--ink:{L['ink']};--muted:{L['muted']};"
        f"--line:{L['line']};--edge:{L['edge']};--hero:{L['hero']};--hero-ink:{L['hero-ink']};"
        f"--hero-sub:{L['hero-sub']};--clo:{L['clo']};--new:{L['new']};--warn:{L['warn']};"
        f"--c0:{L['c0']};--c1:{L['c1']};--c2:{L['c2']};--c3:{L['c3']}}}\n"
        ".bgt .paper{fill:var(--paper);stroke:var(--line)}\n"
        ".bgt .ink{fill:var(--ink)}.bgt .mut{fill:var(--muted)}.bgt .wht{fill:#fff}.bgt .onac{fill:#fff}.bgt .b{font-weight:650}\n"
        f"@media (prefers-color-scheme:dark){{.bgt{{--paper:{D['paper']};--card:{D['card']};--ink:{D['ink']};--muted:{D['muted']};"
        f"--line:{D['line']};--edge:{D['edge']};--hero:{D['hero']};--hero-ink:{D['hero-ink']};"
        f"--hero-sub:{D['hero-sub']};--clo:{D['clo']};--new:{D['new']};--warn:{D['warn']};"
        f"--c0:{D['c0']};--c1:{D['c1']};--c2:{D['c2']};--c3:{D['c3']}}}.bgt .onac{{fill:{D['onac']}}}}}\n"
        ".bgt .card{fill:var(--card);stroke:var(--line);stroke-width:1.2}\n"
        ".bgt .hero{fill:var(--hero)}.bgt .hero-t{fill:var(--hero-ink)}.bgt .hero-s{fill:var(--hero-sub)}\n"
        ".bgt .ac0{--ac:var(--c0)}.bgt .ac1{--ac:var(--c1)}.bgt .ac2{--ac:var(--c2)}.bgt .ac3{--ac:var(--c3)}\n"
        ".bgt .acf{fill:var(--ac)}.bgt .act{fill:var(--ac)}.bgt .acs{stroke:var(--ac)}\n"
        ".bgt .panel{fill:var(--ac);fill-opacity:.07;stroke:var(--ac);stroke-opacity:.35;stroke-width:1.2}\n"
        ".bgt .step{stroke:var(--ac);stroke-opacity:.55}\n"
        ".bgt .bar{fill:var(--edge)}\n"
        ".bgt .edge{fill:none;stroke:var(--edge);stroke-width:1.7;stroke-linecap:round}\n"
        ".bgt .rail{fill:none;stroke:var(--ac);stroke-width:1.9;stroke-linecap:round}\n"
        ".bgt .pill{fill:var(--paper);stroke:var(--edge);stroke-width:1}\n"
        ".bgt .pill.lane{stroke:var(--ac)}\n"
        ".bgt .mk-edge{fill:var(--edge)}.bgt .mk0{fill:var(--c0)}.bgt .mk1{fill:var(--c1)}.bgt .mk2{fill:var(--c2)}.bgt .mk3{fill:var(--c3)}\n"
        ".bgt .chip{fill:none;stroke:var(--muted);stroke-width:.9}\n"
        ".bgt .chip-t{fill:var(--muted)}\n"
        ".bgt .chip.new{fill:var(--new);stroke:none}.bgt .chip.warn{fill:var(--warn);fill-opacity:.12;stroke:var(--warn)}\n"
        ".bgt .chip-t.warn{fill:var(--warn)}\n"
        ".bgt .chip.clo{fill:var(--clo);fill-opacity:.12;stroke:var(--clo)}.bgt .chip-t.clo{fill:var(--clo)}\n"
        ".bgt .clo-dot{fill:var(--clo)}.bgt .clo-row.is-active .clo-bg{fill:var(--clo);fill-opacity:.10}\n"
        ".bgt .crumb{fill:var(--card);stroke:var(--line)}.bgt .crumb.last{fill:var(--c0);stroke:none}\n"
        ".bgt .node{cursor:pointer;outline:none}\n"
        ".bgt .node:hover .card,.bgt .node:focus-visible .card{stroke:var(--ink);stroke-opacity:.55}\n"
        ".bgt .node.is-sel .card{stroke:var(--clo);stroke-width:2.6}\n"
        ".bgt .node.is-sel .hero{stroke:var(--clo);stroke-width:3}\n"
        ".bgt .is-dim{opacity:.26}\n"
        ".bgt .node,.bgt .edge,.bgt .rail,.bgt .edge-pill{transition:opacity .15s ease}"
    )


SVG_STYLE = _build_svg_style()


def _fmt(v: float) -> str:
    return f"{v:.1f}"


def _elbow_path(x1: float, y1: float, xm: float, x2: float, y2: float, r: float = 10.0) -> str:
    """Rounded horizontal-vertical-horizontal connector."""
    if abs(y1 - y2) < 1.0:
        return f"M {_fmt(x1)} {_fmt(y1)} L {_fmt(x2)} {_fmt(y2)}"
    sx = 1.0 if xm >= x1 else -1.0
    sy = 1.0 if y2 >= y1 else -1.0
    r = min(r, abs(y2 - y1) / 2, abs(xm - x1))
    ex = 1.0 if x2 >= xm else -1.0
    return (
        f"M {_fmt(x1)} {_fmt(y1)} L {_fmt(xm - sx * r)} {_fmt(y1)} "
        f"Q {_fmt(xm)} {_fmt(y1)} {_fmt(xm)} {_fmt(y1 + sy * r)} "
        f"L {_fmt(xm)} {_fmt(y2 - sy * r)} "
        f"Q {_fmt(xm)} {_fmt(y2)} {_fmt(xm + ex * r)} {_fmt(y2)} "
        f"L {_fmt(x2)} {_fmt(y2)}"
    )


def _drop_path(x1: float, y1: float, bus_y: float, x2: float, y2: float, r: float = 10.0) -> str:
    """Rounded vertical-horizontal-vertical connector (top-down)."""
    if abs(x1 - x2) < 1.0:
        return f"M {_fmt(x1)} {_fmt(y1)} L {_fmt(x2)} {_fmt(y2)}"
    sx = 1.0 if x2 >= x1 else -1.0
    r = min(r, abs(x2 - x1) / 2, abs(bus_y - y1))
    return (
        f"M {_fmt(x1)} {_fmt(y1)} L {_fmt(x1)} {_fmt(bus_y - r)} "
        f"Q {_fmt(x1)} {_fmt(bus_y)} {_fmt(x1 + sx * r)} {_fmt(bus_y)} "
        f"L {_fmt(x2 - sx * r)} {_fmt(bus_y)} "
        f"Q {_fmt(x2)} {_fmt(bus_y)} {_fmt(x2)} {_fmt(bus_y + r)} "
        f"L {_fmt(x2)} {_fmt(y2)}"
    )


def _boxes_overlap(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float], tol: float = 0.0) -> bool:
    return (a[0] + tol < b[2]) and (b[0] + tol < a[2]) and (a[1] + tol < b[3]) and (b[1] + tol < a[3])


def _check_layout_geometry(
    card_boxes: List[Tuple[str, Tuple[float, float, float, float]]],
    pill_boxes: List[Tuple[str, Tuple[float, float, float, float]]],
    top_boxes: List[Tuple[str, Tuple[float, float, float, float]]],
    text_checks: List[Tuple[str, float, float, float, float, Tuple[float, float, float, float]]],
    canvas_w: int,
    canvas_h: int,
) -> Tuple[List[str], List[str]]:
    """Zero-browser AABB collision and canvas-bounds gate."""
    errors: List[str] = []
    warnings: List[str] = []

    for label, box in card_boxes + pill_boxes + top_boxes:
        if box[0] < 0 or box[1] < 0 or box[2] > canvas_w or box[3] > canvas_h:
            errors.append(f"Layout out of bounds [{canvas_w}x{canvas_h}]: {label} {tuple(round(v, 1) for v in box)}")

    for i in range(len(card_boxes)):
        for j in range(i + 1, len(card_boxes)):
            if _boxes_overlap(card_boxes[i][1], card_boxes[j][1]):
                errors.append(f"Card collision: {card_boxes[i][0]} overlaps {card_boxes[j][0]}")

    for plbl, pbox in pill_boxes:
        for clbl, cbox in card_boxes:
            if _boxes_overlap(pbox, cbox):
                errors.append(f"Pill-card collision: {plbl} overlaps {clbl}")
    for i in range(len(pill_boxes)):
        for j in range(i + 1, len(pill_boxes)):
            if _boxes_overlap(pill_boxes[i][1], pill_boxes[j][1]):
                errors.append(f"Pill collision: {pill_boxes[i][0]} overlaps {pill_boxes[j][0]}")

    for i in range(len(top_boxes)):
        for j in range(i + 1, len(top_boxes)):
            if _boxes_overlap(top_boxes[i][1], top_boxes[j][1]):
                errors.append(f"Header collision: {top_boxes[i][0]} overlaps {top_boxes[j][0]}")

    for tlbl, tx1, ty1, tx2, ty2, cbox in text_checks:
        if tx1 < cbox[0] - 2.5 or ty1 < cbox[1] - 2.5 or tx2 > cbox[2] + 2.5 or ty2 > cbox[3] + 2.5:
            errors.append(f"Text overflow in {tlbl}: text [{tx1:.1f},{ty1:.1f},{tx2:.1f},{ty2:.1f}] vs box {tuple(round(v, 1) for v in cbox)}")
        elif tx1 < cbox[0] + 0.5 or ty1 < cbox[1] + 0.5 or tx2 > cbox[2] - 0.5 or ty2 > cbox[3] - 0.5:
            warnings.append(f"Tight text margin in {tlbl}")

    return errors, warnings


def render_svg_and_layout(
    data: Dict[str, Any],
    compact: bool = False,
    focus_override: Optional[str] = None,
    overview: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    """Compute a collision-free layout and emit a self-contained, theme-aware SVG."""
    lang = data.get("language", "zh")
    T = I18N.get(lang, I18N["zh"])
    cur_round = int(data.get("round", 1))
    node_map = {n["id"]: n for n in data["nodes"]}
    edges = data.get("edges", [])
    esc = html_lib.escape

    anchor_id, bfs_ids, lanes, breadcrumbs, hidden_count, overflow_nodes = _pick_active_view(
        data, focus_override, overview, compact=compact
    )
    depth_cap = MAX_DEPTH_COMPACT if compact else (MAX_DEPTH_OVERVIEW if overview else MAX_DEPTH_FOCUS)
    closures = visible_closures(data, anchor_id, bfs_ids, lanes, depth_cap)
    left_ids, right_ids, rel_meta = _classify_bfs_sides(anchor_id, bfs_ids, edges, node_map)

    n_lanes = len(lanes)
    # ---- sizing ------------------------------------------------------------
    if compact:
        M, pad = 18, 12
        f_title, f_sum, f_rel = 13.0, 11.5, 10.5
        rel_w, hero_w, gap = 156, 280, 140
        lane_w = {0: 250, 1: 280, 2: 250, 3: 222}.get(n_lanes, 200)
        lane_gap, f_hero = 12, 19.0
    else:
        M, pad = 30, 14
        f_title, f_sum, f_rel = 14.0, 12.0, 11.5
        rel_w, hero_w, gap = 216, 380, 156
        lane_w = {0: 300, 1: 320, 2: 300, 3: 272}.get(n_lanes, 246)
        lane_gap, f_hero = 18, 22.0
    lane_pad = 14 if not compact else 10
    step_w = lane_w - 2 * lane_pad
    sum_lines_max = 0 if compact else 3
    LH = 1.32

    closure_by_src: Dict[str, List[Dict[str, Any]]] = {}
    for ci, ce in enumerate(closures):
        closure_by_src.setdefault(ce["from"], []).append({**ce, "_idx": ci + 1})

    lane_of: Dict[str, List[int]] = {}
    for li, ln in enumerate(lanes):
        for nid in ln.get("node_ids", []):
            lane_of.setdefault(nid, []).append(li)

    max_depth = depth_cap

    # ---- card measurement --------------------------------------------------
    def chips_for(nid: str, kind: str, lane_idx: Optional[int]) -> List[Tuple[str, str]]:
        node = node_map[nid]
        out: List[Tuple[str, str]] = []
        if cur_round > 1 and int(node.get("added_in_round", 1)) == cur_round:
            out.append((T["new"], "new"))
        if node.get("source") == "figure":
            out.append((T["figure"], "plain"))
        if node.get("unverified_claims"):
            out.append((T["unverified"], "warn"))
        others = [i for i in lane_of.get(nid, []) if i != lane_idx]
        if kind == "step" and others:
            out.append((T["shared"].format(n=others[0] + 1), "plain"))
        for ce in closure_by_src.get(nid, [])[:1]:
            out.append((T["closure_chip"].format(n=ce["_idx"]), "clo"))
        return out

    def flow_chips(chips: List[Tuple[str, str]], max_w: float) -> Tuple[List[Tuple[str, str, float, int]], int]:
        placed: List[Tuple[str, str, float, int]] = []
        x, row = 0.0, 0
        for text, kind in chips:
            w = measure_text_px(text, 10.5, bold=True) + 14
            if x + w > max_w and x > 0:
                row += 1
                x = 0.0
            placed.append((text, kind, x, row))
            x += w + 5
        return placed, (row + 1 if placed else 0)

    def measure_card(nid: str, w: int, kind: str, lane_idx: Optional[int] = None, step_no: int = 0,
                     extra_chip: str = "") -> Dict[str, Any]:
        node = node_map[nid]
        off = 30 if kind == "step" else (6 if kind == "rel" else 0)
        title_w = w - 2 * pad - off
        t_lines = wrap_text(node["label"], title_w, f_title, max_lines=3, bold=True)
        title_h = max(len(t_lines) * f_title * LH, 20 if kind == "step" else 0)
        s_lines: List[str] = []
        if sum_lines_max:
            s_lines = _fit_lines(node["summary"], w - 2 * pad - (6 if kind == "rel" else 0), f_sum, sum_lines_max if kind == "step" else 2, 5)
        chip_list = chips_for(nid, kind, lane_idx)
        if extra_chip:
            chip_list = [(short_text(extra_chip, w - 2 * pad - 14, 10.5, bold=True), "plain")] + chip_list
        chips, chip_rows = flow_chips(chip_list, w - 2 * pad)
        h = pad + title_h
        if s_lines:
            h += 6 + len(s_lines) * f_sum * 1.45
        if chip_rows:
            h += 8 + chip_rows * 18 + (chip_rows - 1) * 4
        h += pad
        return {"id": nid, "kind": kind, "w": w, "h": int(round(h)), "t_lines": t_lines, "title_h": title_h,
                "s_lines": s_lines, "chips": chips, "chip_rows": chip_rows, "lane": lane_idx, "step_no": step_no, "off": off}

    # hero
    hero_node = node_map[anchor_id]
    hp = 16 if compact else 22
    h_inner = hero_w - 2 * hp
    f_h_sum = 12.5 if compact else 13.5
    hero_title = wrap_text(hero_node["label"], h_inner, f_hero, max_lines=2, bold=True)
    hero_en = hero_node.get("english", "") if hero_node.get("english", "") != hero_node["label"] else ""
    hero_sum = _fit_lines(hero_node["summary"], h_inner, f_h_sum, 3 if compact else 4, 6)
    hero_ana: List[str] = []
    if not compact and hero_node.get("analogy"):
        ana = f"{T['analogy']}：{hero_node['analogy']}" if lang != "en" else f"{T['analogy']}: {hero_node['analogy']}"
        if hero_node.get("analogy_limit"):
            ana += (f"（{T['limit']}：{hero_node['analogy_limit']}）" if lang != "en"
                    else f" ({T['limit']}: {hero_node['analogy_limit']})")
        hero_ana = wrap_text(ana, h_inner, 12.0, max_lines=6)
    hero_chips, hero_chip_rows = flow_chips(chips_for(anchor_id, "hero", None), h_inner)
    hero_h = hp + 14 + 8 + len(hero_title) * f_hero * 1.25
    if hero_en:
        hero_h += 4 + 17
    hero_h += 10 + len(hero_sum) * f_h_sum * 1.55
    if hero_ana:
        hero_h += 10 + len(hero_ana) * 12.0 * 1.5
    if hero_chip_rows:
        hero_h += 10 + hero_chip_rows * 18 + (hero_chip_rows - 1) * 4
    hero_h = int(round(hero_h + hp))

    left_ms = [measure_card(i, rel_w, "rel") for i in left_ids]
    right_ms = [measure_card(i, rel_w, "rel") for i in right_ids]
    stack_gap = 14 if compact else 18

    def stack_h(ms: List[Dict[str, Any]]) -> float:
        return sum(m["h"] for m in ms) + stack_gap * max(0, len(ms) - 1)

    lw = rel_w if left_ms else 0
    rw = rel_w if right_ms else 0
    bfs_total = lw + (gap if lw else 0) + hero_w + (gap if rw else 0) + rw
    lanes_total = n_lanes * lane_w + max(0, n_lanes - 1) * lane_gap
    cw = max(bfs_total, lanes_total, 520 if compact else 700)
    canvas_w = int(cw + 2 * M)
    bx0 = M + (cw - bfs_total) / 2
    hero_x = bx0 + lw + (gap if lw else 0)
    hero_cx = hero_x + hero_w / 2

    layers: Dict[str, List[str]] = {"panel": [], "edge": [], "pill": [], "card": [], "top": []}
    edge_records: List[Dict[str, Any]] = []
    node_ctx: Dict[str, Dict[str, Any]] = {}
    visible: List[str] = []
    card_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    pill_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    top_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    text_checks: List[Tuple[str, float, float, float, float, Tuple[float, float, float, float]]] = []

    def txt(x: float, y: float, s: str, size: float, cls: str = "ink", anchor: str = "start", extra: str = "") -> str:
        return (f'<text x="{_fmt(x)}" y="{_fmt(y)}" font-size="{size}" class="{cls}" '
                f'text-anchor="{anchor}"{extra}>{esc(s)}</text>')

    def rec_text(label: str, x: float, y_base: float, s: str, size: float, anchor: str, bold: bool,
                 cbox: Tuple[float, float, float, float]) -> None:
        tw = measure_text_px(s, size, bold=bold)
        if anchor == "middle":
            x1, x2 = x - tw / 2, x + tw / 2
        elif anchor == "end":
            x1, x2 = x - tw, x
        else:
            x1, x2 = x, x + tw
        text_checks.append((label, x1, y_base - size * 0.85, x2, y_base + size * 0.2, cbox))

    pill_max = gap - 50

    def pill(cx: float, cy: float, s: str, fr: str, to: str, lane_cls: str = "") -> str:
        s = short_text(s, pill_max, f_rel, bold=True)
        pw = measure_text_px(s, f_rel, bold=True) + 18
        pbox = (cx - pw / 2, cy - 10, cx + pw / 2, cy + 10)
        pill_boxes.append((f"{fr}->{to}:{s}", pbox))
        cls = "pill lane" if lane_cls else "pill"
        tcls = "act b" if lane_cls else "mut b"
        return (f'<g class="edge-pill {lane_cls}" data-from="{esc(fr)}" data-to="{esc(to)}">'
                f'<rect class="{cls}" x="{_fmt(pbox[0])}" y="{_fmt(pbox[1])}" width="{_fmt(pw)}" height="20" rx="10"/>'
                + txt(cx, cy + 4, s, f_rel, tcls, "middle") + "</g>")

    def draw_chips(x0: float, y0: float, chips: List[Tuple[str, str, float, int]]) -> str:
        out = []
        for text, kind, cx, row in chips:
            w = measure_text_px(text, 10.5, bold=True) + 14
            cy = y0 + row * 22
            rect_cls = {"new": "chip new", "warn": "chip warn", "clo": "chip clo"}.get(kind, "chip")
            t_cls = {"new": "onac b", "warn": "chip-t warn b", "clo": "chip-t clo b"}.get(kind, "chip-t b")
            out.append(f'<rect class="{rect_cls}" x="{_fmt(x0 + cx)}" y="{_fmt(cy)}" width="{_fmt(w)}" height="18" rx="9"/>')
            out.append(txt(x0 + cx + w / 2, cy + 12.5, text, 10.5, t_cls, "middle"))
        return "".join(out)

    def draw_card(m: Dict[str, Any], x: float, y: float, ac: Optional[int]) -> None:
        nid, w, h, kind = m["id"], m["w"], m["h"], m["kind"]
        node = node_map[nid]
        cbox = (x, y, x + w, y + h)
        card_boxes.append((nid, cbox))
        tip = f"{node['label']}\n{node['summary']}"
        if node.get("unverified_claims"):
            tip += "\n[" + T["unverified"] + "] " + "; ".join(node["unverified_claims"])
        acls = f" ac{ac}" if ac is not None else ""
        g = [f'<g class="node{acls}" data-id="{esc(nid)}" tabindex="0" role="button" aria-label="{esc(node["label"])}">',
             f"<title>{esc(tip)}</title>"]
        card_cls = "card step" if kind == "step" else "card"
        g.append(f'<rect class="{card_cls}" x="{_fmt(x)}" y="{_fmt(y)}" width="{w}" height="{h}" rx="12" filter="url(#sh)"/>')
        if kind == "rel":
            g.append(f'<rect class="bar" x="{_fmt(x + 8)}" y="{_fmt(y + 12)}" width="3" height="{_fmt(h - 24)}" rx="1.5"/>')
        ty = y + pad
        if kind == "step":
            g.append(f'<circle class="acf" cx="{_fmt(x + pad + 10)}" cy="{_fmt(ty + 10)}" r="10"/>')
            g.append(txt(x + pad + 10, ty + 14.2, str(m["step_no"]), 12, "onac b", "middle"))
        tx = x + pad + m["off"]
        base = ty + f_title
        if kind == "step" and len(m["t_lines"]) * f_title * LH < 20:
            base = ty + (20 - f_title * LH) / 2 + f_title
        for line in m["t_lines"]:
            g.append(txt(tx, base, line, f_title, "ink b"))
            rec_text(f"card:{nid}:title", tx, base, line, f_title, "start", True, cbox)
            base += f_title * LH
        cy = ty + m["title_h"]
        if m["s_lines"]:
            cy += 6
            sx = x + pad + (6 if kind == "rel" else 0)
            sy = cy + f_sum
            for line in m["s_lines"]:
                g.append(txt(sx, sy, line, f_sum, "mut"))
                rec_text(f"card:{nid}:sum", sx, sy, line, f_sum, "start", False, cbox)
                sy += f_sum * 1.45
            cy += len(m["s_lines"]) * f_sum * 1.45
        if m["chips"]:
            g.append(draw_chips(x + pad, cy + 8, m["chips"]))
        g.append("</g>")
        layers["card"].append("".join(g))
        visible.append(nid)

    # ---- vertical flow -----------------------------------------------------
    y = float(M)
    crumb_h = 0.0
    show_crumbs = len(breadcrumbs) > 1 or hidden_count > 0
    if show_crumbs:
        crumbs = [c["label"] for c in breadcrumbs]
        label_t = T["crumb"]
        lbl_w = measure_text_px(label_t, 11.5, bold=True)
        top_boxes.append(("crumb-label", (M, y + 4, M + lbl_w, y + 22)))
        x = M + lbl_w + 12
        hidden_str = T["hidden"].format(n=hidden_count) if hidden_count else ""
        hidden_w = (measure_text_px(hidden_str, 11.5) + 18) if hidden_count else 0.0
        avail = cw + M - x - hidden_w

        def crumb_widths(items: List[str]) -> List[float]:
            return [measure_text_px(short_text(s, 170, 12, bold=True), 12, bold=True) + 22 for s in items]

        items = crumbs[:]
        while sum(crumb_widths(items)) + 16 * (len(items) - 1) > avail and len(items) > 2:
            if len(items) > 3 and "…" not in items:
                items = [items[0], "…"] + items[-2:]
            elif "…" in items and len(items) > 3:
                items.pop(2)
            else:
                items = [items[0], items[-1]]
        layers["top"].append(txt(M, y + 17.5, label_t, 11.5, "mut b"))
        for ci, s in enumerate(items):
            s2 = short_text(s, 170, 12, bold=True)
            w = measure_text_px(s2, 12, bold=True) + 22
            last = ci == len(items) - 1
            top_boxes.append((f"crumb:{ci}", (x, y + 3, x + w, y + 27)))
            layers["top"].append(f'<rect class="crumb{" last" if last else ""}" x="{_fmt(x)}" y="{_fmt(y + 3)}" width="{_fmt(w)}" height="24" rx="12"/>')
            layers["top"].append(txt(x + w / 2, y + 19, s2, 12, "onac b" if last else "ink b", "middle"))
            x += w
            if not last:
                layers["top"].append(txt(x + 8, y + 19, "›", 14, "mut", "middle"))
                x += 16
        if hidden_count:
            hw = measure_text_px(hidden_str, 11.5)
            top_boxes.append(("hidden-count", (cw + M - hw, y + 4, cw + M, y + 24)))
            layers["top"].append(txt(cw + M, y + 19, hidden_str, 11.5, "mut", "end"))
        crumb_h = 50.0
    y += crumb_h

    row_h = max(hero_h, stack_h(left_ms), stack_h(right_ms))
    hero_y = y + (row_h - hero_h) / 2
    hero_cy = hero_y + hero_h / 2

    # hero card
    hbox = (hero_x, hero_y, hero_x + hero_w, hero_y + hero_h)
    card_boxes.append((anchor_id, hbox))
    hg = [f'<g class="node" data-id="{esc(anchor_id)}" tabindex="0" role="button" aria-label="{esc(hero_node["label"])}">',
          f"<title>{esc(hero_node['label'] + chr(10) + hero_node['summary'])}</title>",
          f'<rect class="hero" x="{_fmt(hero_x)}" y="{_fmt(hero_y)}" width="{hero_w}" height="{hero_h}" rx="20" filter="url(#sh)"/>']
    hx0 = hero_x + hp
    hy = hero_y + hp
    eyebrow = T["focus"] if (cur_round > 1 and anchor_id != data.get("root_id")) else T["core"]
    hg.append(txt(hx0, hy + 11, eyebrow.upper() if lang == "en" else eyebrow, 11, "hero-s b", extra=' letter-spacing="1.4"'))
    hy += 14 + 8
    for line in hero_title:
        hy += f_hero * 1.25
        hg.append(txt(hx0, hy - f_hero * 0.22, line, f_hero, "hero-t b"))
        rec_text(f"hero:{anchor_id}:title", hx0, hy - f_hero * 0.22, line, f_hero, "start", True, hbox)
    if hero_en:
        hy += 4
        en_s = short_text(hero_en, h_inner, 12.5)
        hg.append(txt(hx0, hy + 13, en_s, 12.5, "hero-s"))
        rec_text(f"hero:{anchor_id}:en", hx0, hy + 13, en_s, 12.5, "start", False, hbox)
        hy += 17
    hy += 10
    for line in hero_sum:
        hy += f_h_sum * 1.55
        hg.append(txt(hx0, hy - f_h_sum * 0.3, line, f_h_sum, "hero-t"))
        rec_text(f"hero:{anchor_id}:sum", hx0, hy - f_h_sum * 0.3, line, f_h_sum, "start", False, hbox)
    if hero_ana:
        hy += 10
        for line in hero_ana:
            hy += 12.0 * 1.5
            hg.append(txt(hx0, hy - 3.5, line, 12.0, "hero-s"))
            rec_text(f"hero:{anchor_id}:ana", hx0, hy - 3.5, line, 12.0, "start", False, hbox)
    if hero_chips:
        hy += 10
        for text, kind, cx, row in hero_chips:
            w = measure_text_px(text, 10.5, bold=True) + 14
            cyy = hy + row * 22
            if kind == "new":
                hg.append(f'<rect class="chip new" x="{_fmt(hx0 + cx)}" y="{_fmt(cyy)}" width="{_fmt(w)}" height="18" rx="9"/>')
                hg.append(txt(hx0 + cx + w / 2, cyy + 12.5, text, 10.5, "onac b", "middle"))
            else:
                hg.append(f'<rect x="{_fmt(hx0 + cx)}" y="{_fmt(cyy)}" width="{_fmt(w)}" height="18" rx="9" fill="none" stroke="#BCC6DD" stroke-width="1"/>')
                hg.append(txt(hx0 + cx + w / 2, cyy + 12.5, text, 10.5, "hero-s b", "middle"))
    hg.append("</g>")
    layers["card"].append("".join(hg))
    visible.append(anchor_id)
    node_ctx[anchor_id] = {"role": "focus" if (cur_round > 1 and anchor_id != data.get("root_id")) else "core"}

    # related stacks
    def place_stack(ms: List[Dict[str, Any]], is_left: bool) -> None:
        if not ms:
            return
        total = stack_h(ms)
        cy = hero_y + hero_h / 2 - total / 2 if total >= hero_h else hero_y + (hero_h - total) / 2
        x = (bx0) if is_left else (hero_x + hero_w + gap)
        eyebrow_x = x
        layers["top"].append(txt(eyebrow_x + 2, cy - 10, T["related"], 11.5, "mut b", extra=' letter-spacing="0.6"'))
        edge_x = hero_x if is_left else hero_x + hero_w
        bus_x = (hero_x - 24) if is_left else (hero_x + hero_w + 24)
        for m in ms:
            nid = m["id"]
            draw_card(m, x, cy, None)
            ccy = cy + m["h"] / 2
            rel, directed, forward = rel_meta.get(nid, ("", True, True))
            card_edge = (x + rel_w) if is_left else x
            if forward or not directed:
                d = _elbow_path(edge_x, hero_cy, bus_x, card_edge, ccy)
                mk = ' marker-end="url(#mk-edge)"' if directed else ""
            else:
                d = _elbow_path(card_edge, ccy, bus_x, edge_x, hero_cy)
                mk = ' marker-end="url(#mk-edge)"'
            layers["edge"].append(f'<path class="edge" data-from="{esc(anchor_id)}" data-to="{esc(nid)}" d="{d}"{mk}/>')
            if not directed:
                layers["edge"].append(f'<circle class="mk-edge" cx="{_fmt(edge_x)}" cy="{_fmt(hero_cy)}" r="3.2"/>')
                layers["edge"].append(f'<circle class="mk-edge" cx="{_fmt(card_edge)}" cy="{_fmt(ccy)}" r="3.2"/>')
            if rel:
                stub_mid = (bus_x + card_edge) / 2
                layers["pill"].append(pill(stub_mid, ccy, rel, anchor_id, nid))
            edge_records.append({"from": anchor_id, "to": nid, "relation": rel})
            node_ctx[nid] = {"role": "related", "relation": rel}
            cy += m["h"] + stack_gap

    place_stack(left_ms, True)
    place_stack(right_ms, False)
    y += row_h

    # lanes
    lane_bottom = y
    card_pos: Dict[str, Tuple[float, float, int, int]] = {}
    if lanes:
        y_bus = y + 36
        y_panel = y_bus + 28
        lane_x0 = M + (cw - lanes_total) / 2
        lane_ms: List[List[Dict[str, Any]]] = []
        hdr_hs: List[float] = []
        hdr_lines: List[List[str]] = []
        for li, ln in enumerate(lanes):
            title = _strip_path_prefix(ln.get("title", "")) or T["path_n"].format(n=li + 1)
            tl = wrap_text(title, step_w - 34, 13.5, max_lines=2, bold=True)
            hdr_lines.append(tl)
            hdr_hs.append(len(tl) * 13.5 * 1.3 + (15 if ln.get("anchor_id") and ln.get("anchor_id") != anchor_id else 0))
            if ln.get("flat"):
                ms = [measure_card(nid, step_w, "rel", li, 0, _edge_between(edges, ln.get("anchor_id") or anchor_id, nid)[0])
                      for nid in ln.get("node_ids", [])[:6]]
            else:
                ms = [measure_card(nid, step_w, "step", li, di + 1) for di, nid in enumerate(ln.get("node_ids", [])[:max_depth])]
            lane_ms.append(ms)
        hdr_h = max(hdr_hs) + 2 * 12
        rail_gap = 40 if not compact else 32
        gaps = [14 if ln.get("flat") else rail_gap for ln in lanes]
        panel_inner = [sum(m["h"] for m in ms) + g * max(0, len(ms) - 1) for ms, g in zip(lane_ms, gaps)]
        has_more = [ln.get("_full_len", len(ln.get("node_ids", []))) > len(ms) and not ln.get("flat") for ln, ms in zip(lanes, lane_ms)]
        body_h = max(panel_inner) + (26 if any(has_more) else 0)
        panel_h = hdr_h + 16 + body_h + lane_pad

        trunk_x = hero_cx
        centers = [lane_x0 + li * (lane_w + lane_gap) + lane_w / 2 for li in range(n_lanes)]
        layers["edge"].append(f'<path class="edge" d="M {_fmt(trunk_x)} {_fmt(hero_y + hero_h)} L {_fmt(trunk_x)} {_fmt(y_bus)}"/>')
        if len(centers) > 1 or abs(centers[0] - trunk_x) > 1:
            xs = centers + [trunk_x]
            layers["edge"].append(f'<path class="edge" d="M {_fmt(min(xs))} {_fmt(y_bus)} L {_fmt(max(xs))} {_fmt(y_bus)}"/>')
        for li, cx in enumerate(centers):
            layers["edge"].append(
                f'<path class="edge" data-from="{esc(anchor_id)}" data-to="{esc(lanes[li].get("node_ids", [anchor_id])[0] if lanes[li].get("node_ids") else anchor_id)}" '
                f'd="M {_fmt(cx)} {_fmt(y_bus)} L {_fmt(cx)} {_fmt(y_panel)}" marker-end="url(#mk-edge)"/>')
        paths_pw = measure_text_px(T["paths"], f_rel, True) + 20
        pill_boxes.append(("paths-header", (trunk_x - paths_pw / 2, y_bus - 26, trunk_x + paths_pw / 2, y_bus - 6)))
        layers["pill"].append(
            f'<g><rect class="pill" x="{_fmt(trunk_x - paths_pw / 2)}" y="{_fmt(y_bus - 26)}" '
            f'width="{_fmt(paths_pw)}" height="20" rx="10"/>'
            + txt(trunk_x, y_bus - 12, T["paths"], f_rel, "mut b", "middle") + "</g>"
        )

        for li, ln in enumerate(lanes):
            ac = li % LANE_COUNT_ACCENTS
            px = lane_x0 + li * (lane_w + lane_gap)
            cxl = px + lane_w / 2
            hdr_box = (px, y_panel, px + lane_w, y_panel + hdr_h)
            g = [f'<g class="ac{ac}">',
                 f'<rect class="panel" x="{_fmt(px)}" y="{_fmt(y_panel)}" width="{lane_w}" height="{_fmt(panel_h)}" rx="18"/>',
                 f'<circle class="acf" cx="{_fmt(px + lane_pad + 11)}" cy="{_fmt(y_panel + 12 + 11)}" r="11"/>',
                 txt(px + lane_pad + 11, y_panel + 12 + 15.3, str(li + 1), 12.5, "onac b", "middle")]
            ty = y_panel + 12 + 13.5
            for line in hdr_lines[li]:
                g.append(txt(px + lane_pad + 30, ty, line, 13.5, "ink b"))
                rec_text(f"lane:{li}:title", px + lane_pad + 30, ty, line, 13.5, "start", True, hdr_box)
                ty += 13.5 * 1.3
            if ln.get("anchor_id") and ln.get("anchor_id") != anchor_id and ln["anchor_id"] in node_map:
                sub = short_text(T["from"].format(x=node_map[ln["anchor_id"]]["label"]), step_w - 34, 11)
                g.append(txt(px + lane_pad + 30, ty + 0.5, sub, 11, "mut"))
                rec_text(f"lane:{li}:sub", px + lane_pad + 30, ty + 0.5, sub, 11, "start", False, hdr_box)
            g.append("</g>")
            layers["panel"].append("".join(g))

            cy = y_panel + hdr_h + 16
            ms = lane_ms[li]
            prev_bottom = y_panel + hdr_h
            prev_id = anchor_id
            if ln.get("flat"):
                for m in ms:
                    draw_card(m, px + lane_pad, cy, ac)
                    rel = _edge_between(edges, ln.get("anchor_id") or anchor_id, m["id"])[0]
                    node_ctx.setdefault(m["id"], {"role": "related", "relation": rel})
                    cy += m["h"] + 14
                continue
            for di, m in enumerate(ms):
                cx0 = px + lane_pad
                rel, directed, _fw = _edge_between(edges, prev_id, m["id"])
                rail_marker = f' marker-end="url(#mk{ac})"'
                layers["edge"].append(
                    f'<g class="ac{ac}"><path class="rail" data-from="{esc(prev_id)}" data-to="{esc(m["id"])}" '
                    f'd="M {_fmt(cxl)} {_fmt(prev_bottom)} L {_fmt(cxl)} {_fmt(cy)}"{rail_marker}/></g>')
                if di > 0 and rel:
                    layers["pill"].append(f'<g class="ac{ac}">' + pill(cxl, (prev_bottom + cy) / 2, rel, prev_id, m["id"], "lane") + "</g>")
                if di > 0:
                    edge_records.append({"from": prev_id, "to": m["id"], "relation": rel})
                draw_card(m, cx0, cy, ac)
                card_pos[m["id"]] = (cx0, cy, m["w"], m["h"])
                node_ctx.setdefault(m["id"], {"role": "step", "lane": li + 1, "step": di + 1,
                                              "lane_title": _strip_path_prefix(ln.get("title", ""))})
                prev_bottom = cy + m["h"]
                prev_id = m["id"]
                cy += m["h"] + rail_gap
            if has_more[li] and ms:
                extra = ln.get("_full_len", len(ln.get("node_ids", []))) - len(ms)
                layers["edge"].append(txt(cxl, prev_bottom + 18, T["more"].format(n=extra), 11, "mut", "middle"))
        lane_bottom = y_panel + panel_h
    y = lane_bottom

    # closures legend (never truncated)
    clo_items = [c for c in closures if c["from"] in node_map and c["to"] in node_map]
    if clo_items:
        y += 28
        rows: List[Tuple[int, List[str]]] = []
        for ci, ce in enumerate(closures):
            if ce["from"] not in node_map or ce["to"] not in node_map:
                continue
            body = f"{node_map[ce['from']]['label']}  →  {node_map[ce['to']]['label']}"
            if ce.get("label"):
                body += f"：{ce['label']}" if lang != "en" else f": {ce['label']}"
            rows.append((ci + 1, wrap_text(body, cw - 70, 12.5, max_lines=3)))
        pnl_h = 16 + 22 + sum(len(r[1]) * 12.5 * 1.45 + 12 for r in rows) + 6
        layers["panel"].append(
            f'<rect x="{_fmt(M)}" y="{_fmt(y)}" width="{_fmt(cw)}" height="{_fmt(pnl_h)}" rx="16" '
            f'fill="var(--clo)" fill-opacity=".06" stroke="var(--clo)" stroke-opacity=".35" stroke-width="1.2"/>')
        layers["panel"].append(txt(M + 18, y + 26, T["closure"], 13, "ink b"))
        ry = y + 16 + 22
        for idx, lines in rows:
            ce = closures[idx - 1]
            hh = len(lines) * 12.5 * 1.45 + 12
            layers["panel"].append(
                f'<g class="clo-row" data-from="{esc(ce["from"])}" data-to="{esc(ce["to"])}">'
                f'<rect class="clo-bg" x="{_fmt(M + 8)}" y="{_fmt(ry - 4)}" width="{_fmt(cw - 16)}" height="{_fmt(hh - 2)}" rx="8" fill="none"/>'
                f'<circle class="clo-dot" cx="{_fmt(M + 26)}" cy="{_fmt(ry + 10)}" r="9"/>'
                + txt(M + 26, ry + 14, str(idx), 11, "onac b", "middle"))
            ly = ry + 13
            for ln_ in lines:
                layers["panel"].append(txt(M + 46, ly, ln_, 12.5, "ink"))
                ly += 12.5 * 1.45
            layers["panel"].append("</g>")
            ry += hh
        y += pnl_h

    canvas_h = int(y + M)
    geo_errors, geo_warnings = _check_layout_geometry(
        card_boxes, pill_boxes, top_boxes, text_checks, canvas_w, canvas_h
    )

    defs = ('<defs><filter id="sh" x="-10%" y="-10%" width="120%" height="130%">'
            '<feDropShadow dx="0" dy="1.5" stdDeviation="2.2" flood-color="#1B2433" flood-opacity="0.10"/></filter>'
            + "".join(
                f'<marker id="mk{k}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto">'
                f'<path class="mk{k}" d="M 0.5 1.5 L 9.5 5 L 0.5 8.5 z"/></marker>' for k in range(4))
            + '<marker id="mk-edge" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto">'
              '<path class="mk-edge" d="M 0.5 1.5 L 9.5 5 L 0.5 8.5 z"/></marker></defs>')
    font = "-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB','Microsoft YaHei','Noto Sans SC','Segoe UI',sans-serif"
    svg_doc = (
        f'<svg class="bgt" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {canvas_w} {canvas_h}" width="100%" '
        f'role="group" aria-label="{esc(hero_node["label"])}" '
        f'style="max-width:{canvas_w}px;height:auto;display:block;font-family:{font};">\n'
        f"<style>{SVG_STYLE}</style>\n{defs}\n"
        f'<rect class="paper" x="0.5" y="0.5" width="{canvas_w - 1}" height="{canvas_h - 1}" rx="22"/>\n'
        + "\n".join(layers["top"]) + "\n"
        + "\n".join(layers["panel"]) + "\n"
        + "\n".join(layers["edge"]) + "\n"
        + "\n".join(layers["pill"]) + "\n"
        + "\n".join(layers["card"]) + "\n</svg>"
    )

    new_ids = [n["id"] for n in data["nodes"] if cur_round > 1 and int(n.get("added_in_round", 1)) == cur_round]
    meta = {
        "canvas_w": canvas_w,
        "canvas_h": canvas_h,
        "anchor_id": anchor_id,
        "visible_node_ids": visible,
        "overflow_nodes": overflow_nodes,
        "edge_records": edge_records,
        "node_ctx": node_ctx,
        "new_node_ids": new_ids,
        "breadcrumbs": breadcrumbs,
        "hidden_count": hidden_count,
        "geo_errors": geo_errors,
        "geo_warnings": geo_warnings,
    }
    return svg_doc, meta


def _html_ctx_label(T: Dict[str, str], ctx: Dict[str, Any]) -> str:
    role = ctx.get("role")
    if role == "core":
        return T["core"]
    if role == "focus":
        return T["focus"]
    if role == "related":
        return T["related"] + (f" · {ctx['relation']}" if ctx.get("relation") else "")
    if role == "step":
        head = T["path_n"].format(n=ctx.get("lane", 1))
        if ctx.get("lane_title"):
            head += f" · {ctx['lane_title']}"
        return f"{head} · {T['step'].format(n=ctx.get('step', 1))}"
    return ""


HTML_CSS = f"""
:root{{--onaccent:{THEME_PALETTES['light']['onac']};--paper:{THEME_PALETTES['light']['paper']};--card:{THEME_PALETTES['light']['card']};--ink:{THEME_PALETTES['light']['ink']};--muted:{THEME_PALETTES['light']['muted']};--line:{THEME_PALETTES['light']['line']};--accent:{THEME_PALETTES['light']['c0']};--clo:{THEME_PALETTES['light']['clo']};--warn:{THEME_PALETTES['light']['warn']}}}
@media (prefers-color-scheme:dark){{:root{{--onaccent:{THEME_PALETTES['dark']['onac']};--paper:{THEME_PALETTES['dark']['paper']};--card:{THEME_PALETTES['dark']['card']};--ink:{THEME_PALETTES['dark']['ink']};--muted:{THEME_PALETTES['dark']['muted']};--line:{THEME_PALETTES['dark']['line']};--accent:{THEME_PALETTES['dark']['c0']};--clo:{THEME_PALETTES['dark']['clo']};--warn:{THEME_PALETTES['dark']['warn']}}}}}
*{{box-sizing:border-box}}
html,body{{margin:0;background:var(--paper);color:var(--ink)}}
body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC","Segoe UI",sans-serif;font-size:14px;line-height:1.55;-webkit-font-smoothing:antialiased}}
.page{{margin:0 auto;padding:22px 20px 32px}}
.top{{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;margin:0 auto 14px}}
.kicker{{font-size:12px;letter-spacing:.08em;color:var(--muted);font-weight:600}}
h1{{margin:2px 0 0;font-size:24px;line-height:1.25;font-weight:700;letter-spacing:-.01em}}
.q{{margin:4px 0 0;color:var(--muted);font-size:13px}}
.vr{{position:absolute;opacity:0;pointer-events:none}}
.seg{{display:inline-flex;gap:4px;padding:4px;border:1px solid var(--line);border-radius:999px;background:var(--card)}}
.seg label{{padding:6px 16px;border:1px solid transparent;border-radius:999px;font-size:13px;font-weight:600;color:var(--ink);cursor:pointer;user-select:none}}
.seg label:hover{{color:var(--accent)}}
.vr:focus-visible ~ .top .seg{{outline:2px solid var(--accent)}}
.stage{{margin:0 auto}}.view{{margin:0 auto}}
.more-nodes{{margin:12px auto 0;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:12px 16px}}
.more-nodes summary{{cursor:pointer;font-size:13px;font-weight:700;color:var(--ink)}}
.more-list{{list-style:none;margin:10px 0 0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px}}
.more-item{{width:100%;text-align:left;border:1px solid var(--line);border-radius:12px;padding:10px 12px;background:transparent;color:inherit;font:inherit;cursor:pointer}}
.more-item:hover,.more-item:focus-visible{{border-color:var(--accent);outline:none}}
.more-item b{{display:block;font-size:13.5px}}
.more-meta{{display:block;font-size:11.5px;color:var(--muted);margin-top:2px}}
.more-sum{{display:block;font-size:12.5px;color:var(--muted);margin-top:4px}}
.more-warn{{display:inline-block;margin-top:4px;font-size:11px;font-weight:700;color:var(--warn)}}
.lower{{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(0,1fr);gap:16px;margin:16px auto 0;align-items:start}}
@media (max-width:820px){{.lower{{grid-template-columns:1fr}}}}
.panel{{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:18px 20px}}
.panel h3{{margin:0 0 10px;font-size:13px;letter-spacing:.06em;color:var(--muted);font-weight:700}}
.d-kicker{{font-size:12px;color:var(--accent);font-weight:700;letter-spacing:.04em}}
.d-title{{margin:2px 0 0;font-size:19px;line-height:1.3;font-weight:700}}
.d-en{{color:var(--muted);font-size:13px;margin-top:1px}}
.d-sum{{margin:10px 0 0;font-size:14.5px}}
.d-note{{margin:10px 0 0;padding:9px 12px;border-radius:10px;font-size:13px;background:rgba(109,40,217,.07);border:1px solid rgba(109,40,217,.25)}}
.d-warn{{margin:10px 0 0;padding:9px 12px;border-radius:10px;font-size:13px;color:var(--warn);background:rgba(154,65,8,.12);border:1px solid rgba(154,65,8,.35)}}
.d-ask{{display:flex;gap:8px;margin-top:14px}}
.d-ask input{{flex:1;min-width:0;padding:8px 12px;border:1px solid var(--line);border-radius:10px;background:transparent;color:inherit;font:inherit;font-size:13px}}
.btn{{padding:8px 16px;border:0;border-radius:10px;background:var(--accent);color:var(--onaccent);font:inherit;font-size:13px;font-weight:700;cursor:pointer;white-space:nowrap}}
.btn:hover{{filter:brightness(1.08)}}
.hint{{margin-top:12px;font-size:12px;color:var(--muted)}}
.hops{{list-style:none;margin:0;padding:0;display:grid;gap:10px}}
.hop{{width:100%;text-align:left;border:1px solid var(--line);background:transparent;border-radius:14px;padding:11px 14px;color:inherit;font:inherit;cursor:pointer;transition:border-color .15s,transform .15s}}
.hop:hover,.hop:focus-visible{{border-color:var(--accent);transform:translateY(-1px);outline:none}}
.hop b{{display:block;font-size:14px}}
.hop span{{display:block;margin-top:2px;font-size:12.5px;color:var(--muted)}}
.hop em{{font-style:normal;font-size:11px;font-weight:700;color:var(--onaccent);background:var(--accent);padding:1px 8px;border-radius:999px;margin-left:8px;vertical-align:1px}}
.hop.on{{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent) inset}}
@media (max-width:760px){{.stage{{overflow-x:auto}}.stage svg{{min-width:860px}}}}
.compact .top{{display:none}}.compact .page{{padding:0}}.compact .lower{{margin-top:8px}}.compact .hint{{display:none}}
.compact .panel{{padding:12px 14px}}.compact .d-sum{{font-size:13px}}
""".strip()


def render_html(
    data: Dict[str, Any],
    views: List[Dict[str, Any]],
    compact: bool = False,
    default_key: Optional[str] = None,
) -> str:
    """Self-contained page: static SVG + full-node DATA + server-rendered detail/next-step/overflow panels."""
    lang = data.get("language", "zh")
    T = I18N.get(lang, I18N["zh"])
    esc = html_lib.escape
    node_map = {n["id"]: n for n in data["nodes"]}
    is_terminal = data.get("terminal") is True
    hops = [] if is_terminal else [h for h in data.get("next_hops", []) if h.get("node_id") in node_map]
    hop_q = {h["node_id"]: h["question"] for h in hops}
    default_key = default_key or views[0]["key"]
    dview = next((v for v in views if v["key"] == default_key), views[0])
    meta = dview["meta"]

    # Collect ctx from visible views, then fallback to overflow metadata and full node list.
    ctx_all: Dict[str, Dict[str, Any]] = {}
    ov_all: Dict[str, Dict[str, Any]] = {}
    for view in reversed([dview] + [v for v in views if v is not dview]):
        ctx_all.update(view["meta"].get("node_ctx", {}))
        for ov in view["meta"].get("overflow_nodes", []):
            ov_all.setdefault(ov["id"], ov)

    payload: Dict[str, Any] = {}
    for n in data["nodes"]:
        nid = n["id"]
        default_q = (f"Continue with “{n['label']}”: explain how it works and when it applies."
                     if lang == "en" else f"继续了解「{n['label']}」的原理与适用条件。")
        if nid in ctx_all:
            kicker = _html_ctx_label(T, ctx_all[nid])
        elif nid in ov_all:
            ov = ov_all[nid]
            kicker = f"{ov['group']} · {T['from'].format(x=ov['from_label'])}" if ov.get("group") else T["other_nodes"]
        else:
            kicker = T["other_nodes"]
        payload[nid] = {
            "label": n["label"], "english": n.get("english", ""), "summary": n["summary"],
            "analogy": n.get("analogy", ""), "limit": n.get("analogy_limit", ""),
            "kicker": kicker,
            "unverified": n.get("unverified_claims", []), "source_ref": n.get("source_ref", ""),
            "prompt": hop_q.get(nid, default_q),
        }

    anchor = payload[meta["anchor_id"]]
    title_txt = node_map[data.get("root_id", meta["anchor_id"])]["label"] if len(views) > 1 else anchor["label"]
    rnd = int(data.get("round", 1))
    L = {
        "kicker": (f"知识地图 · 第 {rnd} 轮" if lang != "en" else f"Knowledge map · Round {rnd}"),
        "copy": "复制追问" if lang != "en" else "Copy question",
        "done": "已复制" if lang != "en" else "Copied",
        "next": "接下来想了解哪个" if lang != "en" else "WHAT TO EXPLORE NEXT",
        "hint": "点击图中任意卡片查看详情，再复制追问发给助手即可继续。" if lang != "en"
        else "Click any card for details, then copy the follow-up question to your assistant.",
        "rec": "推荐" if lang != "en" else "Top pick",
        "warn": "待核验" if lang != "en" else "Unverified",
        "detail": "详情" if lang != "en" else "DETAILS",
        "analogy": T["analogy"], "limit": T["limit"],
        "more_hdr": "其余 {n} 个折叠节点（点击展开阅读）" if lang != "en" else "More folded nodes ({n} — click to expand)",
    }

    def detail_html(p: Dict[str, Any]) -> str:
        parts = [f'<div class="d-kicker" id="d-kicker">{esc(p["kicker"])}</div>',
                 f'<h2 class="d-title" id="d-title">{esc(p["label"])}</h2>',
                 f'<div class="d-en" id="d-en">{esc(p["english"])}</div>',
                 f'<p class="d-sum" id="d-sum">{esc(p["summary"])}</p>']
        note = ""
        if p["analogy"]:
            note = f'{esc(L["analogy"])}：{esc(p["analogy"])}' if lang != "en" else f'{esc(L["analogy"])}: {esc(p["analogy"])}'
            if p["limit"]:
                note += (f'（{esc(L["limit"])}：{esc(p["limit"])}）' if lang != "en" else f' ({esc(L["limit"])}: {esc(p["limit"])})')
        parts.append(f'<div class="d-note" id="d-note"{"" if note else " hidden"}>{note}</div>')
        warn = ""
        if p["unverified"]:
            warn = f'[{esc(L["warn"])}] ' + esc("; ".join(p["unverified"]))
        parts.append(f'<div class="d-warn" id="d-warn"{"" if warn else " hidden"}>{warn}</div>')
        parts.append(f'<div class="d-ask"><input id="d-q" type="text" readonly value="{esc(p["prompt"])}" aria-label="{esc(L["copy"])}"/>'
                     f'<button class="btn" id="d-copy" type="button">{esc(L["copy"])}</button></div>')
        return "".join(parts)

    hop_html = ""
    if hops:
        items = []
        for h in hops:
            rec = f'<em>{esc(L["rec"])}</em>' if h.get("recommended") else ""
            items.append(f'<li><button class="hop" type="button" data-node="{esc(h["node_id"])}">'
                         f'<b>{esc(h["title"])}{rec}</b><span>{esc(h["question"])}</span></button></li>')
        hop_html = f'<aside class="panel"><h3>{esc(L["next"])}</h3><ul class="hops">{"".join(items)}</ul></aside>'

    def overflow_html(ov_list: List[Dict[str, Any]], max_w: int) -> str:
        if not ov_list:
            return ""
        cards_h = []
        for ov in ov_list:
            wbadge = f'<span class="more-warn">[{esc(L["warn"])}] {"; ".join(esc(c) for c in ov["unverified"])}</span>' if ov.get("unverified") else ""
            meta_txt = f"{ov['group']} · {T['from'].format(x=ov['from_label'])}" if ov.get("group") else ""
            cards_h.append(
                f'<li><button class="more-item" type="button" data-node="{esc(ov["id"])}">'
                f'<b>{esc(ov["label"])}</b>'
                f'<span class="more-meta">{esc(meta_txt)}</span>'
                f'<span class="more-sum">{esc(ov["summary"])}</span>'
                f'{wbadge}</button></li>'
            )
        return (
            f'<details class="more-nodes" style="max-width:{max_w}px">'
            f'<summary>{esc(L["more_hdr"].format(n=len(ov_list)))}</summary>'
            f'<ul class="more-list">{"".join(cards_h)}</ul></details>'
        )

    # View switcher: pure-CSS radio tabs (no script, no navigation) so it works inside sandboxed previews.
    link_html = ""
    radios = ""
    stage_html = ""
    if len(views) > 1:
        radios = "".join(
            f'<input class="vr" type="radio" name="bgt-view" id="vr-{v["key"]}"{" checked" if v is dview else ""}>' for v in views)
        link_html = '<div class="seg" role="tablist">' + "".join(
            f'<label for="vr-{v["key"]}" role="tab">{esc(v["label"])}</label>' for v in views) + "</div>"
    for v in views:
        ov_block = overflow_html(v["meta"].get("overflow_nodes", []), v["meta"]["canvas_w"])
        stage_html += f'<div class="view view-{v["key"]}" style="max-width:{v["meta"]["canvas_w"]}px">\n{v["svg"]}\n{ov_block}\n</div>\n'
    seg_css = "".join(
        f'#vr-{v["key"]}:checked ~ .stage .view:not(.view-{v["key"]}){{display:none}}'
        f'#vr-{v["key"]}:checked ~ .top .seg label[for="vr-{v["key"]}"]{{background:var(--accent);color:var(--onaccent);border-color:var(--accent)}}'
        for v in views) if len(views) > 1 else ""

    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    q_line = data.get("question", "")
    q_html = f'<p class="q">{esc(q_line)}</p>' if q_line and rnd == 1 else ""
    body_cls = "compact" if compact else ""
    cw = max(v["meta"]["canvas_w"] for v in views)
    lower_cls = "lower" if hop_html else "lower lower-single"

    return f"""<!DOCTYPE html>
<html lang="{esc(lang)}">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="color-scheme" content="light dark" />
<title>{esc(title_txt)}</title>
<style>
{HTML_CSS}
.lower-single{{grid-template-columns:1fr}}
{seg_css}
</style>
</head>
<body class="{body_cls}">
<div class="page" style="max-width:{cw + 40}px">
  {radios}
  <header class="top" style="max-width:{cw}px">
    <div><div class="kicker">{esc(L["kicker"])}</div><h1>{esc(title_txt)}</h1>{q_html}</div>
    {link_html}
  </header>
  <main class="stage" style="max-width:{cw}px">
{stage_html}  </main>
  <section class="{lower_cls}" style="max-width:{cw}px">
    <article class="panel" aria-live="polite"><h3>{esc(L["detail"])}</h3><div id="detail">{detail_html(anchor)}</div><div class="hint">{esc(L["hint"])}</div></article>
    {hop_html}
  </section>
</div>
<script>
(function () {{
  var DATA = {safe_json};
  var nodes = [].slice.call(document.querySelectorAll('.bgt .node'));
  var lines = [].slice.call(document.querySelectorAll('.bgt .edge[data-from], .bgt .rail, .bgt .edge-pill'));
  var clos = [].slice.call(document.querySelectorAll('.bgt .clo-row'));
  var hopBtns = [].slice.call(document.querySelectorAll('.hop, .more-item'));
  var copyLabel = {json.dumps(L["copy"], ensure_ascii=False)}, doneLabel = {json.dumps(L["done"], ensure_ascii=False)};
  function $(id) {{ return document.getElementById(id); }}
  function setText(id, v) {{ var e = $(id); e.textContent = v || ''; e.hidden = !v; }}
  function clearSel() {{
    nodes.forEach(function (n) {{ n.classList.remove('is-sel', 'is-dim'); }});
    lines.forEach(function (l) {{ l.classList.remove('is-dim'); }});
    clos.forEach(function (c) {{ c.classList.remove('is-active'); }});
    hopBtns.forEach(function (b) {{ b.classList.remove('on'); }});
  }}
  function select(id) {{
    var p = DATA[id]; if (!p) return;
    var rel = {{}}; rel[id] = 1;
    lines.forEach(function (l) {{
      var f = l.getAttribute('data-from'), t = l.getAttribute('data-to'), hit = (f === id || t === id);
      if (hit) {{ rel[f] = 1; rel[t] = 1; }}
      l.classList.toggle('is-dim', !hit);
    }});
    clos.forEach(function (c) {{
      var f = c.getAttribute('data-from'), t = c.getAttribute('data-to'), hit = (f === id || t === id);
      if (hit) {{ rel[f] = 1; rel[t] = 1; }}
      c.classList.toggle('is-active', hit);
    }});
    nodes.forEach(function (n) {{
      var k = n.getAttribute('data-id');
      n.classList.toggle('is-sel', k === id);
      n.classList.toggle('is-dim', !rel[k]);
    }});
    hopBtns.forEach(function (b) {{ b.classList.toggle('on', b.getAttribute('data-node') === id); }});
    setText('d-kicker', p.kicker); setText('d-title', p.label); setText('d-en', p.english); setText('d-sum', p.summary);
    var note = ''; if (p.analogy) {{ note = p.analogy; if (p.limit) note += ' (' + p.limit + ')'; }}
    setText('d-note', note ? ({json.dumps(L["analogy"], ensure_ascii=False)} + ': ' + note) : '');
    setText('d-warn', p.unverified.length ? ('[' + {json.dumps(L["warn"], ensure_ascii=False)} + '] ' + p.unverified.join('; ')) : '');
    $('d-q').value = p.prompt; $('d-copy').textContent = copyLabel;
  }}
  nodes.forEach(function (n) {{
    n.addEventListener('click', function (e) {{ e.stopPropagation(); select(n.getAttribute('data-id')); }});
    n.addEventListener('keydown', function (e) {{
      if (e.key === 'Enter' || e.key === ' ') {{ e.preventDefault(); select(n.getAttribute('data-id')); }}
    }});
  }});
  hopBtns.forEach(function (b) {{ b.addEventListener('click', function () {{ select(b.getAttribute('data-node')); }}); }});
  document.addEventListener('keydown', function (e) {{ if (e.key === 'Escape') clearSel(); }});
  $('d-copy').addEventListener('click', function () {{
    var q = $('d-q'), btn = $('d-copy');
    if (typeof window.sendPrompt === 'function') {{ window.sendPrompt(q.value); return; }}
    q.focus(); q.select();
    try {{ if (document.execCommand && document.execCommand('copy')) btn.textContent = doneLabel; }} catch (err) {{}}
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(q.value).then(function () {{ btn.textContent = doneLabel; }}, function () {{}});
    }}
  }});
}})();
</script>
</body>
</html>
"""


def render_ascii_outline(data: Dict[str, Any], focus_override: Optional[str] = None, overview: bool = False) -> str:
    """Plain-text outline that stays aligned in any terminal (ASCII markers only)."""
    lang = data.get("language", "zh")
    T = I18N.get(lang, I18N["zh"])
    node_map = {n["id"]: n for n in data["nodes"]}
    edges = data.get("edges", [])
    anchor_id, bfs_ids, lanes, breadcrumbs, _, overflow_nodes = _pick_active_view(data, focus_override, overview)
    left_bfs, right_bfs, bfs_rel = _classify_bfs_sides(anchor_id, bfs_ids, edges, node_map)

    lines: List[str] = []
    if len(breadcrumbs) > 1:
        lines.append(f"{T['crumb']}: " + " > ".join(c["label"] for c in breadcrumbs))
    head = T["focus"] if (int(data.get("round", 1)) > 1 and anchor_id != data.get("root_id")) else T["core"]
    lines.append(f"* [{head}] {node_map[anchor_id]['label']}")

    related = left_bfs + right_bfs
    if related:
        lines.append(f"  |-- [{T['related']}]")
        for bid in related:
            rel, directed, forward = bfs_rel.get(bid, ("", True, True))
            arrow = "<->" if not directed else ("->" if forward else "<-")
            rel_s = f"({rel}) " if rel else ""
            lines.append(f"  |     {arrow} {rel_s}{node_map[bid]['label']}")

    for li, ln in enumerate(lanes, 1):
        title = _strip_path_prefix(ln.get("title", ""))
        lines.append(f"  |-- [{T['path_n'].format(n=li)}] {title}".rstrip())
        prev_id = ln.get("anchor_id") or anchor_id
        for di, nid in enumerate(ln.get("node_ids", []), 1):
            rel, directed, _fw = _edge_between(edges, prev_id, nid)
            arrow = "<->" if not directed else "->"
            rel_s = f"({rel}) " if (rel and di > 1) else ""
            lines.append(f"  |     {di}. {arrow} {rel_s}{node_map[nid]['label']}")
            prev_id = nid

    if overflow_nodes:
        lines.append(f"  |-- [{T['other_nodes']}] ({len(overflow_nodes)})")
        for ov in overflow_nodes:
            lines.append(f"  |     - {ov['label']}")

    depth_cap = MAX_DEPTH_OVERVIEW if overview else MAX_DEPTH_FOCUS
    closures = visible_closures(data, anchor_id, bfs_ids, lanes, depth_cap)
    if closures:
        lines.append(f"  +-- [{T['closure']}]")
        for ce in closures:
            fl = node_map.get(ce["from"], {}).get("label", ce["from"])
            tl = node_map.get(ce["to"], {}).get("label", ce["to"])
            lbl = ce.get("label", "")
            lines.append(f"        {fl} --> {tl}" + (f" [{lbl}]" if lbl else ""))
    return "\n".join(lines)


def render_mermaid(data: Dict[str, Any], focus_override: Optional[str] = None, overview: bool = False) -> str:
    """Emit HTML-free, double-quoted Mermaid flowchart TD."""
    node_map = {n["id"]: n for n in data["nodes"]}
    edges = data.get("edges", [])
    anchor_id, bfs_ids, lanes, _, _, _ = _pick_active_view(data, focus_override, overview)

    def m_id(nid: str) -> str:
        return "N_" + re.sub(r"[^a-zA-Z0-9_]", "_", nid)

    def m_lbl(text: str) -> str:
        return text.replace('"', "'").replace("<", "(").replace(">", ")").replace("\n", " ")

    lines = ["```mermaid", "flowchart TD"]
    visible = [anchor_id] + [b for b in bfs_ids if b != anchor_id]
    for ln in lanes:
        visible.extend(n for n in ln.get("node_ids", []) if n not in visible)

    for nid in visible:
        lines.append(f'    {m_id(nid)}["{m_lbl(node_map[nid]["label"])}"]')

    vis = set(visible)
    for e in edges:
        if e["source"] in vis and e["target"] in vis:
            rel = m_lbl(e.get("relation", ""))
            op = "<-->" if not e.get("directed", True) else "-->"
            if rel:
                lines.append(f'    {m_id(e["source"])} {op}|"{rel}"| {m_id(e["target"])}')
            else:
                lines.append(f'    {m_id(e["source"])} {op} {m_id(e["target"])}')

    depth_cap = MAX_DEPTH_OVERVIEW if overview else MAX_DEPTH_FOCUS
    for ce in visible_closures(data, anchor_id, bfs_ids, lanes, depth_cap):
        if ce["from"] in vis and ce["to"] in vis:
            lines.append(f'    {m_id(ce["from"])} -.->|"{m_lbl(ce.get("label", "loop"))}"| {m_id(ce["to"])}')

    lines.append(f"    style {m_id(anchor_id)} fill:#1E2D4F,color:#fff")
    for bid in bfs_ids:
        lines.append(f"    style {m_id(bid)} fill:#EEF1F6,stroke:#8B97A8,color:#1B2433")
    lines.append("```")
    return "\n".join(lines)


def _prefix_ids(svg: str, p: str) -> str:
    """Make SVG defs filter/marker ids unique per inline SVG without touching data-id attributes."""
    svg = re.sub(r'(\s)id="(sh|mk[^"]*)"', lambda m: f'{m.group(1)}id="{p}{m.group(2)}"', svg)
    return re.sub(r'url\(#(sh|mk[^"]*)\)', lambda m: f'url(#{p}{m.group(1)})', svg)


def _render_artifacts_in_memory(
    out_dir: Path, slug: str, suffix: str, graph: Dict[str, Any], args: argparse.Namespace
) -> Tuple[List[Tuple[Path, str]], Path, Path, Dict[str, Any], Optional[Path], Optional[Dict[str, Any]], List[str], List[str]]:
    """Build SVG/HTML documents in memory and check AABB collisions before touching disk."""
    lang = graph.get("language", "zh")
    multi = int(graph.get("round", 1)) > 1
    main_name, over_name = f"{slug}-traverse{suffix}", f"{slug}-overview{suffix}"

    focus_svg, focus_meta = render_svg_and_layout(graph, compact=args.compact, focus_override=args.focus, overview=args.overview and not multi)
    geo_errors = list(focus_meta.get("geo_errors", []))
    geo_warnings = list(focus_meta.get("geo_warnings", []))

    if not multi:
        html_doc = render_html(graph, [{"key": "focus", "label": "", "svg": focus_svg, "meta": focus_meta}], compact=args.compact)
        files = [
            (out_dir / f"{main_name}.svg", focus_svg),
            (out_dir / f"{main_name}.html", html_doc),
        ]
        return files, out_dir / f"{main_name}.svg", out_dir / f"{main_name}.html", focus_meta, None, None, geo_errors, geo_warnings

    over_svg, over_meta = render_svg_and_layout(graph, compact=args.compact, focus_override=args.focus, overview=True)
    geo_errors.extend(f"[overview] {e}" for e in over_meta.get("geo_errors", []))
    geo_warnings.extend(f"[overview] {w}" for w in over_meta.get("geo_warnings", []))

    views = [
        {"key": "focus", "label": "聚焦视图" if lang != "en" else "Focus view", "svg": _prefix_ids(focus_svg, "f-"), "meta": focus_meta},
        {"key": "overview", "label": "完整图谱" if lang != "en" else "Full map", "svg": _prefix_ids(over_svg, "o-"), "meta": over_meta},
    ]
    first = "overview" if args.overview else "focus"
    files = [
        (out_dir / f"{main_name}.svg", focus_svg),
        (out_dir / f"{over_name}.svg", over_svg),
        (out_dir / f"{main_name}.html", render_html(graph, views, compact=args.compact, default_key=first)),
        (out_dir / f"{over_name}.html", render_html(graph, views, compact=args.compact, default_key="overview")),
    ]
    shown_meta = over_meta if args.overview else focus_meta
    shown_svg = out_dir / f"{(over_name if args.overview else main_name)}.svg"
    return files, shown_svg, out_dir / f"{main_name}.html", shown_meta, out_dir / f"{over_name}.html", over_meta, geo_errors, geo_warnings


def _resolve_merge_source(merge_arg: str, bucket_dirs: Sequence[Path]) -> Path:
    seen: List[Path] = []
    for b in bucket_dirs:
        rb = b.resolve()
        if rb not in seen:
            seen.append(rb)
    if merge_arg == "latest":
        candidates = [b / "latest.json" for b in seen if (b / "latest.json").is_file()]
        if not candidates:
            raise FileNotFoundError(f"latest.json not found in {[str(b) for b in seen]}")
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        ptr = json.loads(candidates[0].read_text(encoding="utf-8"))
        return Path(ptr["graph_path"]).expanduser().resolve()
    cand = Path(merge_arg).expanduser()
    if cand.is_file() or any(sep in merge_arg for sep in ("/", "\\")) or merge_arg.endswith(".json"):
        return cand.resolve()
    if re.fullmatch(r"[a-zA-Z0-9_-]+", merge_arg):
        slug_hits = [b / merge_arg / "graph.json" for b in seen if (b / merge_arg / "graph.json").is_file()]
        if slug_hits:
            slug_hits.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return slug_hits[0].resolve()
        return (seen[0] / merge_arg / "graph.json").resolve()
    raise ValueError(f"Invalid --merge target '{merge_arg}'.")


def _safe_clean_input(in_path: Path, protected: Sequence[Path]) -> Optional[str]:
    try:
        if in_path.is_symlink() or not in_path.is_file():
            return "Skip --clean-input: input is not a regular file."
        resolved = in_path.resolve()
        for p in protected:
            if resolved == p.resolve():
                return "Skip --clean-input: input path matches a graph/output artifact."
        tmp_roots = [Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()]
        if not any(resolved.is_relative_to(tr) for tr in tmp_roots):
            return "Skip --clean-input: input file is outside system temp directory."
        resolved.unlink()
        return None
    except OSError as exc:
        return f"Failed to clean temporary input: {exc}"


def _run_impl(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Validate, merge, and render knowledge maps (round 1 graph or round 2+ delta).")
    parser.add_argument("input_json", nargs="?", help="Path to graph.json or delta.json, or '-' for stdin")
    parser.add_argument("--stdin", action="store_true", help="Read JSON payload from stdin.")
    parser.add_argument("--clean-input", action="store_true", help="Remove input JSON if it is a regular file in temp dir.")
    parser.add_argument("--self-check", action="store_true", help="Run internal palette WCAG AA contrast check and exit.")
    parser.add_argument("--lint", action="store_true", help="Validate JSON schema and layout bounds without writing files.")
    parser.add_argument("--merge", metavar="PREV_GRAPH", help="Merge delta into previous graph.json ('latest', path, or slug).")
    parser.add_argument("--out-graph", help="Output path for merged graph.json (default: next to previous graph, or out-dir/graph.json).")
    parser.add_argument("--out-dir", help="Directory to write .svg, .html, and graph.json.")
    parser.add_argument("--focus", help="Override focus_id when rendering.")
    parser.add_argument("--overview", action="store_true", help="Render the full accumulated map instead of the focus view.")
    parser.add_argument("--compact", action="store_true", help="Render a smaller variant for inline embedding.")
    parser.add_argument("--outline", action="store_true", help="Print a plain-text outline to stdout.")
    parser.add_argument("--mermaid", action="store_true", help="Print a Mermaid flowchart to stdout.")
    args = parser.parse_args(argv)

    if args.self_check:
        ok, failures = check_palette_contrast()
        print(json.dumps({"ok": ok, "failures": failures, "renderer_version": RENDERER_VERSION, "schema_version": SCHEMA_VERSION}, ensure_ascii=False, indent=2))
        return 0 if ok else 4

    use_stdin = args.stdin or args.input_json == "-"
    if not use_stdin and not args.input_json:
        print(json.dumps({"ok": False, "errors": ["Missing input_json (pass a file path, '-', or --stdin)."]}, ensure_ascii=False), file=sys.stderr)
        return 2

    in_path: Optional[Path] = None
    try:
        if use_stdin:
            raw_text = sys.stdin.read()
        else:
            in_path = Path(args.input_json).expanduser().resolve()
            raw_text = in_path.read_text(encoding="utf-8")
        payload = json.loads(raw_text)
    except Exception as exc:
        print(json.dumps({"ok": False, "errors": [f"Failed to read JSON: {exc}"]}, ensure_ascii=False), file=sys.stderr)
        return 2

    primary_bucket = cwd_bucket_dir(default_user_data_dir())
    fallback_bucket = cwd_bucket_dir(fallback_user_data_dir())
    dir_warn: Optional[str] = None
    if args.lint:
        bucket_dir = primary_bucket
    else:
        base_user_dir, dir_warn = resolve_writable_user_data_dir()
        bucket_dir = cwd_bucket_dir(base_user_dir)
    candidate_buckets = [bucket_dir, fallback_bucket, primary_bucket]
    prev_path: Optional[Path] = None
    prev_data: Optional[Dict[str, Any]] = None

    if args.merge:
        try:
            prev_path = _resolve_merge_source(args.merge, candidate_buckets)
            prev_data = json.loads(prev_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(json.dumps({"ok": False, "errors": [f"Failed to read previous graph ({args.merge}): {exc}"]}, ensure_ascii=False), file=sys.stderr)
            return 2

    errors, warnings = lint_payload(payload, prev_data=prev_data)
    if dir_warn:
        warnings.append(dir_warn)
    if errors:
        out_stream = sys.stdout if args.lint else sys.stderr
        print(json.dumps({"ok": False, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2), file=out_stream)
        return 4

    if args.merge:
        assert prev_data is not None
        graph = merge_delta(prev_data, payload)
        post_err, post_warn = lint_payload(graph)
        warnings.extend(post_warn)
        if post_err:
            out_stream = sys.stdout if args.lint else sys.stderr
            print(json.dumps({"ok": False, "errors": post_err, "warnings": warnings}, ensure_ascii=False, indent=2), file=out_stream)
            return 4
    else:
        if is_delta_payload(payload):
            if args.lint:
                print(json.dumps({"ok": True, "errors": [], "warnings": warnings}, ensure_ascii=False, indent=2))
                return 0
            print(json.dumps({"ok": False, "errors": ["Delta payload requires --merge <prev_graph.json>"]}, ensure_ascii=False), file=sys.stderr)
            return 2
        graph = payload

    slug = safe_slug(graph.get("slug") or graph.get("root_id") or "subgraph")
    if args.out_dir:
        out_dir = Path(args.out_dir).expanduser().resolve()
    elif prev_path is not None:
        out_dir = prev_path.parent
    else:
        out_dir = bucket_dir / slug

    graph_out = Path(args.out_graph).expanduser().resolve() if args.out_graph else (out_dir / "graph.json")
    suffix = "-compact" if args.compact else ""

    # Render in memory & run geometric collision check BEFORE touching disk.
    files_to_write, svg_path, html_path, meta, overview_html, over_meta, geo_err, geo_warn = _render_artifacts_in_memory(
        out_dir, slug, suffix, graph, args
    )
    warnings.extend(geo_warn)
    if geo_err:
        out_stream = sys.stdout if args.lint else sys.stderr
        print(json.dumps({"ok": False, "errors": geo_err, "warnings": warnings}, ensure_ascii=False, indent=2), file=out_stream)
        return 4

    if args.lint:
        print(json.dumps({"ok": True, "errors": [], "warnings": warnings}, ensure_ascii=False, indent=2))
        return 0

    if args.outline:
        # Note: --outline / --mermaid still commit artifacts when invoked without --lint.
        pass

    out_dir.mkdir(parents=True, exist_ok=True)
    lock_fh = None
    try:
        try:
            import fcntl  # POSIX advisory lock to protect concurrent same-graph updates
            lock_fh = open(out_dir / ".lock", "w", encoding="utf-8")
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        except ImportError:
            pass

        # Re-check round under lock to avoid lost updates on concurrent merges
        if args.merge and prev_path is not None and graph_out == prev_path and graph_out.exists():
            latest_prev = json.loads(graph_out.read_text(encoding="utf-8"))
            if int(latest_prev.get("round", 1)) != int(prev_data.get("round", 1)):  # type: ignore[union-attr]
                raise ValueError(
                    f"Concurrent update detected on {graph_out}: expected round {prev_data.get('round', 1)}, "  # type: ignore[union-attr]
                    f"found round {latest_prev.get('round', 1)}."
                )

        graph_json_str = json.dumps(graph, ensure_ascii=False, indent=2)
        for fpath, content in files_to_write:
            _atomic_write_text(fpath, content)
        _atomic_write_text(graph_out, graph_json_str)

        try:
            _atomic_write_text(
                bucket_dir / "latest.json",
                json.dumps(
                    {
                        "slug": slug,
                        "graph_path": str(graph_out),
                        "round": graph.get("round", 1),
                        "focus_id": graph.get("focus_id", graph.get("root_id")),
                        "terminal": bool(graph.get("terminal", False)),
                        "next_hops": graph.get("next_hops", []),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        except OSError as exc:
            warnings.append(f"Failed to update latest.json pointer: {exc}")
    finally:
        if lock_fh is not None:
            try:
                import fcntl
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            lock_fh.close()

    if args.clean_input and in_path is not None:
        protected = [p for p, _ in files_to_write] + [graph_out]
        if prev_path is not None:
            protected.append(prev_path)
        clean_warn = _safe_clean_input(in_path, protected)
        if clean_warn:
            warnings.append(clean_warn)

    if args.outline:
        print(render_ascii_outline(graph, focus_override=args.focus, overview=args.overview))
        return 0
    if args.mermaid:
        print(render_mermaid(graph, focus_override=args.focus, overview=args.overview))
        return 0

    def view_stats(m: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "canvas_w": m["canvas_w"],
            "canvas_h": m["canvas_h"],
            "visible_count": len(m["visible_node_ids"]),
            "overflow_count": len(m.get("overflow_nodes", [])),
        }

    result: Dict[str, Any] = {
        "ok": True,
        "renderer_version": RENDERER_VERSION,
        "schema_version": graph.get("schema_version", SCHEMA_VERSION),
        "slug": slug,
        "round": graph.get("round", 1),
        "focus_id": meta["anchor_id"],
        "terminal": bool(graph.get("terminal", False)),
        "path": [c["label"] for c in meta["breadcrumbs"]],
        "new_node_ids": meta["new_node_ids"],
        "svg_path": str(svg_path),
        "html_path": str(html_path),
        "graph_path": str(graph_out),
        "canvas_w": meta["canvas_w"],
        "canvas_h": meta["canvas_h"],
        "focus": view_stats(meta),
        "next_hops": [{"node_id": h["node_id"], "title": h["title"]} for h in graph.get("next_hops", [])],
        "warnings": warnings,
    }
    if over_meta is not None:
        result["overview"] = view_stats(over_meta)
    if overview_html:
        result["overview_html_path"] = str(overview_html)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        return _run_impl(argv)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)]}, ensure_ascii=False), file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
