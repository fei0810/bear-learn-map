#!/usr/bin/env python3
"""Optional layout check: open a rendered .html in headless Chrome/Edge and report
text overflow, card/pill/header collisions, and export screenshots.

Usage: python3 scripts/check_layout.py <file.html> [--png out.png] [--width 1280] [--no-sandbox]
Zero third-party dependencies; needs a local Chrome, Chromium or Edge (set CHROME to override).
Exit code 0 = clean, 1 = problems found, 2 = no browser available.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

CANDIDATES = [
    os.environ.get("CHROME", ""),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]

PROBE = """
<script>
window.addEventListener('load', function () {
  var out = {overflow: [], overlap: [], texts: 0, cards: 0, pills: 0, views: 0};
  function box(el) { var b = el.getBBox(); return {x: b.x, y: b.y, r: b.x + b.width, b: b.y + b.height}; }
  function hit(a, c) { return a.x < c.r && c.x < a.r && a.y < c.b && c.y < a.b; }
  function check(svg, tag) {
    if (!svg) { out.overflow.push(tag + 'missing svg'); return; }
    var vb = svg.viewBox.baseVal, cards = [], pills = [], crumbs = [];
    out.views++;
    svg.querySelectorAll('.node').forEach(function (g) {
      var rect = g.querySelector('rect.card, rect.hero'); if (!rect) return;
      var rb = box(rect); cards.push({id: g.getAttribute('data-id'), b: rb}); out.cards++;
      g.querySelectorAll('text').forEach(function (t) {
        out.texts++; var tb = box(t);
        if (tb.r > rb.r - 3 || tb.x < rb.x + 3 || tb.y < rb.y + 2 || tb.b > rb.b - 2) {
          out.overflow.push(tag + g.getAttribute('data-id') + ': ' + t.textContent.slice(0, 24));
        }
      });
    });
    svg.querySelectorAll('.edge-pill').forEach(function (g) {
      var rect = g.querySelector('rect'), t = g.querySelector('text'); if (!rect || !t) return;
      var rb = box(rect), tb = box(t); out.texts++; out.pills++;
      pills.push({id: t.textContent.slice(0, 20), b: rb});
      if (tb.r > rb.r - 4 || tb.x < rb.x + 4 || tb.y < rb.y + 1 || tb.b > rb.b - 1) {
        out.overflow.push(tag + 'pill: ' + t.textContent);
      }
    });
    svg.querySelectorAll('rect.crumb').forEach(function (r, idx) {
      crumbs.push({id: 'crumb-' + idx, b: box(r)});
    });
    svg.querySelectorAll(':scope > text').forEach(function (t) {
      var tb = box(t);
      if (tb.y < 60 && t.getAttribute('text-anchor') === 'end') {
        crumbs.push({id: 'hidden-count', b: tb});
      }
    });
    svg.querySelectorAll('text').forEach(function (t) {
      var tb = box(t);
      if (tb.r > vb.width - 4 || tb.x < 4 || tb.y < 2 || tb.b > vb.height - 2) {
        out.overflow.push(tag + 'canvas edge: ' + t.textContent.slice(0, 24));
      }
    });
    for (var i = 0; i < cards.length; i++) {
      for (var j = i + 1; j < cards.length; j++) {
        if (hit(cards[i].b, cards[j].b)) out.overlap.push(tag + cards[i].id + ' x ' + cards[j].id);
      }
      for (var p = 0; p < pills.length; p++) {
        if (hit(cards[i].b, pills[p].b)) out.overlap.push(tag + cards[i].id + ' x pill:' + pills[p].id);
      }
    }
    for (var p1 = 0; p1 < pills.length; p1++) {
      for (var p2 = p1 + 1; p2 < pills.length; p2++) {
        if (hit(pills[p1].b, pills[p2].b)) out.overlap.push(tag + 'pill:' + pills[p1].id + ' x pill:' + pills[p2].id);
      }
    }
    for (var c1 = 0; c1 < crumbs.length; c1++) {
      for (var c2 = c1 + 1; c2 < crumbs.length; c2++) {
        if (hit(crumbs[c1].b, crumbs[c2].b)) out.overlap.push(tag + crumbs[c1].id + ' x ' + crumbs[c2].id);
      }
    }
  }
  var radios = [].slice.call(document.querySelectorAll('input.vr'));
  if (!radios.length) check(document.querySelector('svg.bgt'), '');
  radios.forEach(function (r) {
    r.checked = true;
    var vis = [].slice.call(document.querySelectorAll('.view')).filter(function (v) { return getComputedStyle(v).display !== 'none'; });
    if (vis.length !== 1) out.overflow.push('tab switch failed: ' + r.id + ' shows ' + vis.length + ' views');
    vis.forEach(function (v) { check(v.querySelector('svg.bgt'), r.id.replace('vr-', '') + ':'); });
  });
  var pre = document.createElement('pre'); pre.id = 'bgt-check'; pre.textContent = JSON.stringify(out);
  document.body.appendChild(pre);
});
</script>
"""


def find_browser():
    for c in CANDIDATES:
        if c and Path(c).exists():
            return c
    return None


class BrowserExitError(RuntimeError):
    pass


def _run_browser(cmd, timeout=30):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Browser timed out after {timeout}s: {' '.join(cmd[:4])}") from exc
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip()[:400]
        raise BrowserExitError(f"Browser exited with code {proc.returncode}: {err_msg}")
    return proc


def _screenshot_pair(src: Path, png_arg: Path, common):
    """Capture single PNG, or focus+overview PNGs when sibling -overview.html exists."""
    overview_src = None
    if "-traverse" in src.name:
        cand = src.with_name(src.name.replace("-traverse", "-overview"))
        if cand.is_file():
            overview_src = cand
    elif not src.stem.endswith("-overview"):
        cand = src.with_name(f"{src.stem}-overview{src.suffix}")
        if cand.is_file():
            overview_src = cand

    targets = []
    if overview_src is not None:
        focus_png = png_arg.with_name(f"{png_arg.stem}-focus{png_arg.suffix or '.png'}")
        over_png = png_arg.with_name(f"{png_arg.stem}-overview{png_arg.suffix or '.png'}")
        targets.append((src, focus_png))
        targets.append((overview_src, over_png))
    else:
        targets.append((src, png_arg))

    saved = []
    for html_file, out_png in targets:
        out_png.parent.mkdir(parents=True, exist_ok=True)
        _run_browser(common + [f"--screenshot={out_png}", html_file.as_uri()])
        if not out_png.is_file() or out_png.stat().st_size <= 1024:
            raise RuntimeError(f"Screenshot missing or empty: {out_png}")
        saved.append(str(out_png))
    return saved


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("html")
    ap.add_argument("--png")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=1600)
    ap.add_argument("--no-sandbox", action="store_true", help="Pass --no-sandbox --disable-dev-shm-usage for restricted containers.")
    args = ap.parse_args()
    browser = find_browser()
    if not browser:
        print("No Chrome/Chromium/Edge found; set CHROME=/path/to/browser", file=sys.stderr)
        return 2
    src = Path(args.html).resolve()
    if not src.is_file():
        print(f"HTML file not found: {src}", file=sys.stderr)
        return 1
    html = src.read_text(encoding="utf-8").replace("</body>", PROBE + "</body>")
    with tempfile.TemporaryDirectory(prefix="bgt-chrome-") as td:
        tmp_dir = Path(td)
        common = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--disable-crash-reporter",
            f"--user-data-dir={tmp_dir / 'profile'}",
            f"--disk-cache-dir={tmp_dir / 'cache'}",
            f"--window-size={args.width},{args.height}",
        ]
        if args.no_sandbox:
            common.extend(["--no-sandbox", "--disable-dev-shm-usage"])

        try:
            probe = tmp_dir / "probe.html"
            probe.write_text(html, encoding="utf-8")
            try:
                dom = _run_browser(common + ["--virtual-time-budget=3000", "--dump-dom", probe.as_uri()]).stdout
            except BrowserExitError as exc:
                if args.no_sandbox:
                    raise
                print(f"Headless browser exited abnormally ({exc}); retrying with --no-sandbox...", file=sys.stderr)
                common.extend(["--no-sandbox", "--disable-dev-shm-usage"])
                dom = _run_browser(common + ["--virtual-time-budget=3000", "--dump-dom", probe.as_uri()]).stdout
            saved_pngs = _screenshot_pair(src, Path(args.png).resolve(), common) if args.png else []
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            return 1

    m = re.search(r'<pre id="bgt-check">(.*?)</pre>', dom, re.S)
    if not m:
        print("Probe did not run (no SVG found?)", file=sys.stderr)
        return 1
    res = json.loads(m.group(1).replace("&quot;", '"').replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">"))
    if saved_pngs:
        res["screenshots"] = saved_pngs
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if not res["overflow"] and not res["overlap"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
