#!/usr/bin/env python3
"""Cross-platform offline installer & integrity check for bear-learn-map.

Installs `skills/bear-learn-map` (pure copy, no symlinks) to:
  - ~/.agents/skills/bear-learn-map   (DSH / Antigravity / universal)
  - ~/.claude/skills/bear-learn-map   (Claude Code, respects $CLAUDE_CONFIG_DIR)
  - ~/.codex/skills/bear-learn-map    (Codex, respects $CODEX_HOME)
Or into a project-scoped workspace via `--workspace <path>`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import Dict

SKILL_NAME = "bear-learn-map"
JUNK_NAMES = {"__pycache__", ".DS_Store", ".git"}


def _ignore_junk(_src: str, names: list[str]) -> list[str]:
    return [n for n in names if n in JUNK_NAMES]


def _remove_existing(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _tree_hashes(root_dir: Path) -> Dict[str, str]:
    resolved_root = root_dir.resolve()
    out: Dict[str, str] = {}
    for p in sorted(resolved_root.rglob("*")):
        rel_parts = p.relative_to(resolved_root).parts
        if any(part in JUNK_NAMES for part in rel_parts):
            continue
        if p.is_file():
            out["/".join(rel_parts)] = _sha256_file(p)
    return out


def resolve_target_roots(
    workspace: str | None, include_claude: bool, include_codex: bool
) -> list[Path]:
    if workspace:
        ws_root = Path(workspace).expanduser().resolve()
        return [ws_root / ".agents" / "skills"]

    agents_home_env = os.environ.get("DSH_AGENTS_HOME", "").strip()
    agents_home = Path(agents_home_env).expanduser() if agents_home_env else Path.home() / ".agents"
    roots = [agents_home / "skills"]
    if include_claude:
        claude_home_env = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
        claude_home = Path(claude_home_env).expanduser() if claude_home_env else Path.home() / ".claude"
        roots.append(claude_home / "skills")
    if include_codex:
        codex_home_env = os.environ.get("CODEX_HOME", "").strip()
        codex_home = Path(codex_home_env).expanduser() if codex_home_env else Path.home() / ".codex"
        roots.append(codex_home / "skills")
    return roots


def verify_bundle(repo_dir: Path) -> Path:
    skill_dir = repo_dir / "skills" / SKILL_NAME
    required = [
        skill_dir / "LICENSE",
        skill_dir / "SKILL.md",
        skill_dir / "agents" / "openai.yaml",
        skill_dir / "scripts" / "render_subgraph.py",
        skill_dir / "scripts" / "check_layout.py",
        skill_dir / "scripts" / "smoke_test.py",
        skill_dir / "references" / "subgraph-schema.md",
        skill_dir / "references" / "hosts.md",
    ]
    for p in required:
        if not p.is_file():
            raise FileNotFoundError(f"Missing required bundle file: {p}")

    root_lic = repo_dir / "LICENSE"
    if not root_lic.is_file():
        raise FileNotFoundError(f"Missing root LICENSE: {root_lic}")
    if _sha256_file(root_lic) != _sha256_file(skill_dir / "LICENSE"):
        raise ValueError("LICENSE drift between repository root and skill bundle.")

    for fn in ("plugin.json", "marketplace.json"):
        root_m = repo_dir / fn
        cc_m = repo_dir / ".claude-plugin" / fn
        if not root_m.is_file() or not cc_m.is_file():
            raise FileNotFoundError(f"Missing manifest pair for {fn}: {root_m} / {cc_m}")
        if json.loads(root_m.read_text("utf-8")) != json.loads(cc_m.read_text("utf-8")):
            raise ValueError(f"Manifest drift between {root_m} and {cc_m}")

    plugin_ver = str(json.loads((repo_dir / "plugin.json").read_text("utf-8")).get("version", "")).strip()
    skill_text = (skill_dir / "SKILL.md").read_text("utf-8")
    fm_m = re.match(r"^---\r?\n(.*?)\r?\n---", skill_text, re.S)
    ver_m = re.search(r'^\s*version:\s*["\']?([^"\'\r\n]+)["\']?\s*$', fm_m.group(1) if fm_m else "", re.M)
    skill_ver = ver_m.group(1).strip() if ver_m else ""
    ren_text = (skill_dir / "scripts" / "render_subgraph.py").read_text("utf-8")
    ren_m = re.search(r'^RENDERER_VERSION\s*=\s*["\']([^"\']+)["\']', ren_text, re.M)
    ren_ver = ren_m.group(1).strip() if ren_m else ""
    if not (plugin_ver and plugin_ver == skill_ver == ren_ver):
        raise ValueError(
            f"Version drift across bundle: plugin.json={plugin_ver!r}, "
            f"SKILL.md={skill_ver!r}, render_subgraph.py={ren_ver!r}"
        )
    return skill_dir


def verify_installed(roots: list[Path], src_dir: Path) -> int:
    expected = _tree_hashes(src_dir)
    ok = True
    for root in roots:
        dst = root / SKILL_NAME
        if not (dst / "SKILL.md").is_file():
            print(f"[MISSING] {dst}")
            ok = False
            continue
        actual = _tree_hashes(dst)
        if actual == expected:
            print(f"[PASS] {dst} ({len(expected)} files SHA-256 verified)")
        else:
            missing = sorted(set(expected) - set(actual))
            extra = sorted(set(actual) - set(expected))
            changed = sorted(k for k in set(expected) & set(actual) if expected[k] != actual[k])
            print(f"[DRIFT] {dst} missing={missing} extra={extra} changed={changed}")
            ok = False
    return 0 if ok else 1


def _install_atomic(src_dir: Path, root: Path, expected: Dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    dst = root / SKILL_NAME
    staging = root / f".{SKILL_NAME}.staging.{os.getpid()}"
    backup = root / f".{SKILL_NAME}.bak.{os.getpid()}"
    _remove_existing(staging)
    _remove_existing(backup)

    shutil.copytree(src_dir, staging, ignore=_ignore_junk, symlinks=False)
    if os.name != "nt":
        for name in ("render_subgraph.py", "check_layout.py", "smoke_test.py"):
            py_script = staging / "scripts" / name
            if py_script.is_file():
                py_script.chmod(py_script.stat().st_mode | 0o755)

    if _tree_hashes(staging) != expected:
        _remove_existing(staging)
        raise RuntimeError(f"Staging verification failed for {dst}")

    moved_old = False
    try:
        if dst.exists() or dst.is_symlink():
            if dst.is_symlink() or dst.is_file():
                dst.unlink()
            else:
                os.replace(str(dst), str(backup))
                moved_old = True
        os.replace(str(staging), str(dst))
        if moved_old:
            _remove_existing(backup)
    except Exception:
        _remove_existing(staging)
        if moved_old and backup.exists() and not dst.exists():
            os.replace(str(backup), str(dst))
        raise
    return dst


def uninstall_skill(roots: list[Path]) -> int:
    for root in roots:
        target = root / SKILL_NAME
        if target.exists() or target.is_symlink():
            _remove_existing(target)
            print(f"[UNINSTALL] Removed {target}")
        else:
            print(f"[SKIP] Not installed: {target}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=f"Offline installer for {SKILL_NAME}.")
    parser.add_argument("--workspace", help="Install into <workspace>/.agents/skills only.")
    parser.add_argument("--no-claude", action="store_true", help="Skip ~/.claude/skills.")
    parser.add_argument("--no-codex", action="store_true", help="Skip ~/.codex/skills.")
    parser.add_argument("--verify-only", action="store_true", help="Verify bundle and target paths only.")
    parser.add_argument("--uninstall", action="store_true", help="Remove installed skill copies.")
    args = parser.parse_args()

    repo_dir = Path(__file__).resolve().parent
    roots = resolve_target_roots(
        args.workspace,
        include_claude=not args.no_claude,
        include_codex=not args.no_codex,
    )

    if args.uninstall:
        return uninstall_skill(roots)

    src_dir = verify_bundle(repo_dir)
    print(f"[OK] Verified bundle: {src_dir}")

    if args.verify_only:
        return verify_installed(roots, src_dir)

    expected = _tree_hashes(src_dir)
    primary_dst: Path | None = None
    codex_home_env = os.environ.get("CODEX_HOME", "").strip()
    codex_skills_root = (Path(codex_home_env).expanduser() if codex_home_env else Path.home() / ".codex") / "skills"
    for idx, root in enumerate(roots):
        # Codex Desktop scans both ~/.agents/skills and ~/.codex/skills and deduplicates by realpath.
        # Linking ~/.codex/skills/bear-learn-map -> ~/.agents/skills/bear-learn-map prevents duplicate '$' menu entries.
        if (
            idx > 0
            and primary_dst is not None
            and os.name != "nt"
            and not args.workspace
            and root == codex_skills_root
        ):
            try:
                root.mkdir(parents=True, exist_ok=True)
                dst = root / SKILL_NAME
                tmp_link = root / f".{SKILL_NAME}.link.{os.getpid()}"
                _remove_existing(tmp_link)
                os.symlink(str(primary_dst), str(tmp_link))
                if dst.exists() and not dst.is_symlink() and dst.is_dir():
                    backup = root / f".{SKILL_NAME}.bak.{os.getpid()}"
                    _remove_existing(backup)
                    os.replace(str(dst), str(backup))
                    try:
                        os.replace(str(tmp_link), str(dst))
                        _remove_existing(backup)
                    except Exception:
                        if backup.exists() and not dst.exists():
                            os.replace(str(backup), str(dst))
                        raise
                else:
                    os.replace(str(tmp_link), str(dst))
                print(f"[LINKED] {dst} -> {primary_dst}")
                continue
            except OSError:
                pass
        dst = _install_atomic(src_dir, root, expected)
        if idx == 0:
            primary_dst = dst.resolve()
        print(f"[INSTALLED] {dst}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
