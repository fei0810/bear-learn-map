#!/usr/bin/env python3
"""Knowledge-map validator, multi-round merger, and renderer (SVG + self-contained HTML).

Pure Python 3.9+ standard library implementation for `bear-learn-map` v1.5.0.
Outputs (single-file in-place iteration by default):
  - <slug>.html           (single living self-contained page updated in-place across rounds:
                           current focus + full map + historical round views + inspector/drawer)
  - <slug>.svg            (precomputed static vector map of active default view, light/dark aware)
  - graph.json            (idempotent accumulated state in out-of-tree user-data or --out-dir)
  - <slug>-r<round>.html/.svg (optional; emitted only when --keep-history is passed)
  - <slug>-overview.html  (optional; emitted only when --emit-overview is passed)
  - --export-md <path>    (optional structured Markdown study notes file)
  - --report              (single-call validate + merge + render + JSON report with ASCII outline)
  - --outline             (pure-ASCII indented tree safe for CJK terminals)
  - --markdown            (structured Markdown study notes to stdout)
  - --mermaid             (quoted, HTML-free Mermaid flowchart TD fallback)
"""

from __future__ import annotations

import argparse
import base64
import difflib
import hashlib
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = "1.2"
RENDERER_VERSION = "1.5.0"
ACCEPTED_SCHEMA_VERSIONS = {"1.1", "1.2", "compact-1"}
MAX_VISIBLE_NODES = 20
MAX_NEXT_HOPS = 4
MIN_NEXT_HOPS = 2
MAX_LANES = 5
MAX_DEPTH_FOCUS = 4
MAX_DEPTH_OVERVIEW = 7
MAX_DEPTH_COMPACT = 2
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_RAW_IMAGE_INPUT_BYTES = 64 * 1024 * 1024
MAX_PDF_INPUT_BYTES = 128 * 1024 * 1024
INLINE_IMAGE_MAX_BYTES = 512 * 1024

LEFT_RELATIONS = {"prerequisite", "generalizes", "part_of", "supports"}
RIGHT_RELATIONS = {"specializes", "applies_to", "confounds", "causes"}
SYMMETRIC_RELATIONS = {"contrasts", "other"}
VALID_RELATION_TYPES = LEFT_RELATIONS | RIGHT_RELATIONS | SYMMETRIC_RELATIONS
RELATION_TYPE_ALIASES: Dict[str, str] = {
    # Unambiguous prerequisite / dependency synonyms (left)
    "requires": "prerequisite",
    "require": "prerequisite",
    "required_by": "prerequisite",
    "depends_on": "prerequisite",
    "depends": "prerequisite",
    "dependency": "prerequisite",
    "assumes": "prerequisite",
    "based_on": "prerequisite",
    "enables": "prerequisite",
    "precondition": "prerequisite",
    "input": "prerequisite",
    # Unambiguous composition synonyms (left)
    "contains": "part_of",
    "includes": "part_of",
    "comprises": "part_of",
    "component_of": "part_of",
    "belongs_to": "part_of",
    "composed_of": "part_of",
    "has_part": "part_of",
    # Unambiguous generalization synonyms (left)
    "extends": "generalizes",
    "broadens": "generalizes",
    "abstracts": "generalizes",
    # Unambiguous evidential / derivation synonyms (left)
    "validates": "supports",
    "justifies": "supports",
    "proves": "supports",
    "evidences": "supports",
    "confirms": "supports",
    "explains": "supports",
    "backs": "supports",
    "derives": "supports",
    "indicates": "supports",
    # Unambiguous causal / effect / inhibition synonyms (right)
    "leads_to": "causes",
    "triggers": "causes",
    "produces": "causes",
    "induces": "causes",
    "drives": "causes",
    "results_in": "causes",
    "yields": "causes",
    "prevents": "causes",
    "mitigates": "causes",
    "inhibits": "causes",
    "blocks": "causes",
    "reduces": "causes",
    "increases": "causes",
    "determines": "causes",
    # Unambiguous scope / control / application synonyms (right)
    "addresses": "applies_to",
    "controls": "applies_to",
    "regulates": "applies_to",
    "governs": "applies_to",
    "modulates": "applies_to",
    "targets": "applies_to",
    "handles": "applies_to",
    "solves": "applies_to",
    "models": "applies_to",
    "quantifies": "applies_to",
    "measures": "applies_to",
    "uses": "applies_to",
    # Unambiguous specialization synonyms (right)
    "refines": "specializes",
    "instantiates": "specializes",
    "narrows": "specializes",
    "exemplifies": "specializes",
    "example_of": "specializes",
    # Unambiguous confounding / violation / constraint synonyms (right)
    "violates": "confounds",
    "breaks": "confounds",
    "disrupts": "confounds",
    "distorts": "confounds",
    "biases": "confounds",
    "limits": "confounds",
    "constrains": "confounds",
    # Unambiguous symmetric comparison synonyms
    "compares": "contrasts",
    "compares_with": "contrasts",
    "contrasts_with": "contrasts",
    "versus": "contrasts",
    "vs": "contrasts",
    "differs_from": "contrasts",
    "opposes": "contrasts",
    "tradeoff": "contrasts",
    "alternative": "contrasts",
    # Unambiguous neutral relation synonyms
    "relates_to": "other",
    "related_to": "other",
    "associated_with": "other",
}
VALID_MODES = {"concept", "figure"}
VALID_SOURCES = {"figure", "model"}
VALID_AXES = {"bfs", "dfs"}
VALID_CLOSURE_KINDS = {"anchor", "cross_branch", "prior_knowledge"}

UPPER_WIDE = set("MWQGO")
UPPER_STD = set("ABCDEFHJKLNPRSTUVXYZ")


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


def _atomic_write_bytes(path: Path, content: bytes) -> None:
    """Atomically write binary bytes via a sibling temporary file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        os.replace(str(tmp_path), str(path))
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _sniff_raster_magic(raw_head: bytes, display_name: str) -> Tuple[str, str]:
    if raw_head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if raw_head[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if raw_head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    if len(raw_head) >= 12 and raw_head[:4] == b"RIFF" and raw_head[8:12] == b"WEBP":
        return "webp", "image/webp"
    raise ValueError(
        f"Unsupported or unsafe image format in '{display_name}'; "
        "expected PNG, JPEG, WebP, or GIF magic bytes (SVG/HTML/script files are rejected)."
    )


def validate_raster_image(img_path: Path) -> Tuple[bytes, str, str]:
    """Verify local raster image by magic bytes (PNG/JPEG/WebP/GIF, <= 2 MB; reject SVG/HTML/scripts)."""
    if not img_path.exists() or not img_path.is_file():
        raise ValueError(f"Image file not found or not a regular file: {img_path}")
    size = img_path.stat().st_size
    if size <= 0:
        raise ValueError(f"Image file is empty: {img_path}")
    if size > MAX_IMAGE_BYTES:
        raise ValueError(f"Image file exceeds 2 MB limit ({size} bytes): {img_path}")
    raw = img_path.read_bytes()
    ext, mime = _sniff_raster_magic(raw[:16], img_path.name)
    return raw, ext, mime


def _parse_crop_box(
    crop_spec: Optional[str],
    warnings_out: Optional[List[str]] = None,
) -> Optional[Tuple[float, float, float, float]]:
    """Parse 'x1,y1,x2,y2' percentage crop box in [0, 100] (auto-rescaling 0..1000 permille with warning)."""
    if crop_spec is None or not str(crop_spec).strip():
        return None
    parts = [p.strip() for p in str(crop_spec).split(",")]
    if len(parts) != 4:
        raise ValueError(f"Invalid --crop '{crop_spec}'; expected 4 comma-separated percentages 'x1,y1,x2,y2' in 0..100.")
    try:
        vals = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError(f"Invalid numeric values in --crop '{crop_spec}'; expected numbers in 0..100.") from exc
    if all(0.0 <= v <= 1000.0 for v in vals) and any(v > 105.0 for v in vals):
        vals = [round(v / 10.0, 2) for v in vals]
        if warnings_out is not None:
            warnings_out.append(
                f"Normalized --crop '{crop_spec}' from 0..1000 permille scale to 0..100 percentages {vals}."
            )
    if any(not (0.0 <= v <= 100.0) for v in vals):
        raise ValueError(f"--crop values {vals} out of range; expected 0..100 percentages.")
    x1, y1, x2, y2 = vals
    if x2 - x1 < 2.0 or y2 - y1 < 2.0:
        raise ValueError(f"--crop region ({x1},{y1},{x2},{y2}) is too narrow; ensure x2-x1 >= 2 and y2-y1 >= 2.")
    return (x1, y1, x2, y2)


def _transform_raster_bytes(
    raw: bytes,
    ext: str,
    mime: str,
    crop_box: Optional[Tuple[float, float, float, float]] = None,
    max_dim: int = 1600,
) -> Tuple[bytes, str, str]:
    """Crop and/or downscale valid raster bytes to <= MAX_IMAGE_BYTES using Pillow or macOS sips."""
    import io

    pil_err: Optional[Exception] = None
    try:
        from PIL import Image, ImageOps  # type: ignore

        with Image.open(io.BytesIO(raw)) as im_in:
            try:
                im_in.seek(0)
            except Exception:
                pass
            try:
                im = ImageOps.exif_transpose(im_in)
            except Exception:
                im = im_in.copy()
            else:
                im = im.copy()

        if crop_box is not None:
            x1, y1, x2, y2 = crop_box
            w, h = im.size
            px1 = max(0, min(w - 1, int(round(w * x1 / 100.0))))
            py1 = max(0, min(h - 1, int(round(h * y1 / 100.0))))
            px2 = max(px1 + 1, min(w, int(round(w * x2 / 100.0))))
            py2 = max(py1 + 1, min(h, int(round(h * y2 / 100.0))))
            im = im.crop((px1, py1, px2, py2))

        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
        for dim in (max_dim, 1280, 1024, 800):
            work = im.copy()
            if max(work.size) > dim:
                work.thumbnail((dim, dim), resample)
            if ext == "jpg" and work.mode in ("RGB", "L"):
                buf = io.BytesIO()
                work.save(buf, format="JPEG", quality=85, optimize=True)
                data_b = buf.getvalue()
                if len(data_b) <= MAX_IMAGE_BYTES:
                    return data_b, "jpg", "image/jpeg"
            else:
                buf = io.BytesIO()
                png_work = work if work.mode in ("RGB", "RGBA", "L", "LA", "P") else work.convert("RGBA")
                png_work.save(buf, format="PNG", optimize=True)
                data_b = buf.getvalue()
                if len(data_b) <= MAX_IMAGE_BYTES:
                    return data_b, "png", "image/png"

            # Fallback to composited RGB JPEG if lossless PNG exceeds 2 MB
            if work.mode in ("RGBA", "LA") or (work.mode == "P" and "transparency" in work.info):
                rgba = work.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                rgb = bg
            else:
                rgb = work.convert("RGB")
            for qual in (84, 72):
                jbuf = io.BytesIO()
                rgb.save(jbuf, format="JPEG", quality=qual, optimize=True)
                jdata = jbuf.getvalue()
                if len(jdata) <= MAX_IMAGE_BYTES:
                    return jdata, "jpg", "image/jpeg"
    except ImportError as exc:
        pil_err = exc
    except Exception as exc:
        pil_err = exc

    sips_bin = Path("/usr/bin/sips")
    if crop_box is None and sips_bin.is_file():
        with tempfile.TemporaryDirectory(prefix="bgt-img-") as td:
            td_p = Path(td)
            src_p = td_p / f"in.{ext}"
            src_p.write_bytes(raw)
            for dim in (max_dim, 1280, 1024):
                for fmt, out_ext, out_mime, extra in (
                    ("png", "png", "image/png", []),
                    ("jpeg", "jpg", "image/jpeg", ["-s", "formatOptions", "82"]),
                ):
                    out_p = td_p / f"out_{dim}.{out_ext}"
                    cmd = [str(sips_bin), "-Z", str(dim), "-s", "format", fmt] + extra + [str(src_p), "--out", str(out_p)]
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
                    if proc.returncode == 0 and out_p.is_file():
                        sz = out_p.stat().st_size
                        if 0 < sz <= MAX_IMAGE_BYTES:
                            out_b = out_p.read_bytes()
                            _sniff_raster_magic(out_b[:16], out_p.name)
                            return out_b, out_ext, out_mime

    if crop_box is not None and isinstance(pil_err, ImportError):
        raise ValueError("--crop requires Python Pillow (PIL) when cropping raster images.")
    detail = f" ({pil_err})" if pil_err else ""
    raise ValueError(
        f"Image exceeds 2 MB limit ({len(raw)} bytes) and automatic downscaling failed or no local resizer (Pillow/sips) is available{detail}."
    )


def prepare_raster_image(
    img_path: Path,
    allow_resize: bool = True,
    crop_box: Optional[Tuple[float, float, float, float]] = None,
    max_dim: int = 1600,
) -> Tuple[bytes, str, str, List[str]]:
    """Verify magic bytes first; auto-downscale oversized (> 2 MB) valid rasters and/or crop when requested."""
    if not img_path.exists() or not img_path.is_file():
        raise ValueError(f"Image file not found or not a regular file: {img_path}")
    size = img_path.stat().st_size
    if size <= 0:
        raise ValueError(f"Image file is empty: {img_path}")
    if size > MAX_RAW_IMAGE_INPUT_BYTES:
        raise ValueError(f"Image file exceeds 64 MB safety cap ({size} bytes): {img_path}")
    with img_path.open("rb") as fh:
        head = fh.read(16)
    ext, mime = _sniff_raster_magic(head, img_path.name)
    if size > MAX_IMAGE_BYTES and not allow_resize:
        raise ValueError(f"Image file exceeds 2 MB limit ({size} bytes): {img_path}")
    raw = img_path.read_bytes()
    if size <= MAX_IMAGE_BYTES and crop_box is None:
        return raw, ext, mime, []
    out_b, out_ext, out_mime = _transform_raster_bytes(raw, ext, mime, crop_box=crop_box, max_dim=max_dim)
    warns: List[str] = []
    if size > MAX_IMAGE_BYTES:
        warns.append(
            f"Auto-optimized oversized image '{img_path.name}' ({size} B -> {len(out_b)} B) to fit <= 2 MB cap."
        )
    return out_b, out_ext, out_mime, warns


class _PdfPageRangeError(ValueError):
    """Raised when the requested 1-based PDF page number exceeds document page count."""


def extract_pdf_page_png(
    pdf_path: Path,
    page_num: int = 1,
    crop_box: Optional[Tuple[float, float, float, float]] = None,
    max_dim: int = 1600,
) -> Tuple[bytes, str, str, List[str]]:
    """Rasterize a single 1-based PDF page (with optional 0..100 percentage crop) to PNG/JPEG <= 2 MB."""
    if not isinstance(page_num, int) or isinstance(page_num, bool) or page_num < 1:
        raise ValueError(f"--page must be a positive 1-based integer (got {page_num!r}).")
    if not pdf_path.exists() or not pdf_path.is_file():
        raise ValueError(f"PDF file not found or not a regular file: {pdf_path}")
    size = pdf_path.stat().st_size
    if size <= 0:
        raise ValueError(f"PDF file is empty: {pdf_path}")
    if size > MAX_PDF_INPUT_BYTES:
        raise ValueError(f"PDF file exceeds 128 MB safety cap ({size} bytes): {pdf_path}")
    with pdf_path.open("rb") as fh:
        head = fh.read(1024)
    if b"%PDF-" not in head:
        raise ValueError(f"Invalid or unsafe PDF file '{pdf_path.name}'; missing '%PDF-' magic header.")

    warns: List[str] = []
    raw_png: Optional[bytes] = None
    already_cropped = False
    backend_errors: List[str] = []

    # 1. PyMuPDF (fitz) — supports vector-space clip before rasterization for maximum sharpness
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(pdf_path))
        try:
            total = len(doc)
            if page_num > total:
                raise _PdfPageRangeError(
                    f"PDF page {page_num} out of range for '{pdf_path.name}' (document has {total} page(s))."
                )
            page = doc[page_num - 1]
            rect = page.rect
            clip = None
            target_w, target_h = rect.width, rect.height
            if crop_box is not None:
                x1, y1, x2, y2 = crop_box
                clip = fitz.Rect(
                    rect.x0 + rect.width * x1 / 100.0,
                    rect.y0 + rect.height * y1 / 100.0,
                    rect.x0 + rect.width * x2 / 100.0,
                    rect.y0 + rect.height * y2 / 100.0,
                )
                target_w, target_h = max(1.0, clip.width), max(1.0, clip.height)
                already_cropped = True
            longest = max(1.0, target_w, target_h)
            zoom = min(3.5, max(1.5, float(max_dim) / longest))
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
            raw_png = pix.tobytes("png")
        finally:
            doc.close()
    except _PdfPageRangeError:
        raise
    except ImportError:
        pass
    except Exception as exc:
        backend_errors.append(f"fitz: {exc}")

    # 2. pypdfium2
    if raw_png is None:
        try:
            import io
            import pypdfium2 as pdfium  # type: ignore

            pdf = pdfium.PdfDocument(str(pdf_path))
            try:
                total = len(pdf)
                if page_num > total:
                    raise _PdfPageRangeError(
                        f"PDF page {page_num} out of range for '{pdf_path.name}' (document has {total} page(s))."
                    )
                page = pdf[page_num - 1]
                pw, ph = page.get_size()
                scale = min(3.5, max(1.6, float(max_dim) / max(1.0, pw, ph)))
                if crop_box is not None:
                    scale = min(4.0, scale * 1.4)
                bitmap = page.render(scale=scale)
                pil_im = bitmap.to_pil()
                buf = io.BytesIO()
                pil_im.save(buf, format="PNG")
                raw_png = buf.getvalue()
            finally:
                try:
                    pdf.close()
                except Exception:
                    pass
        except _PdfPageRangeError:
            raise
        except ImportError:
            pass
        except Exception as exc:
            backend_errors.append(f"pypdfium2: {exc}")

    # 3. Poppler pdftoppm
    if raw_png is None:
        pdftoppm_bin = shutil.which("pdftoppm")
        if pdftoppm_bin:
            with tempfile.TemporaryDirectory(prefix="bgt-pdf-") as td:
                out_prefix = Path(td) / "page"
                dpi = "200" if crop_box is not None else "150"
                cmd = [
                    pdftoppm_bin, "-png", "-r", dpi,
                    "-f", str(page_num), "-l", str(page_num),
                    "-singlefile", str(pdf_path), str(out_prefix),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
                out_png = Path(f"{out_prefix}.png")
                if proc.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 0:
                    raw_png = out_png.read_bytes()
                else:
                    err_s = (proc.stderr or proc.stdout or "").strip()
                    if "Wrong page range" in err_s or "last page" in err_s.lower():
                        raise _PdfPageRangeError(
                            f"PDF page {page_num} out of range for '{pdf_path.name}' ({err_s})."
                        )
                    backend_errors.append(f"pdftoppm: {err_s or f'rc={proc.returncode}'}")

    # 4. Ghostscript gs
    if raw_png is None:
        gs_bin = shutil.which("gs")
        if gs_bin:
            with tempfile.TemporaryDirectory(prefix="bgt-gs-") as td:
                out_png = Path(td) / "page.png"
                dpi = "200" if crop_box is not None else "150"
                cmd = [
                    gs_bin, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dQUIET",
                    "-sDEVICE=png16m", f"-r{dpi}",
                    f"-dFirstPage={page_num}", f"-dLastPage={page_num}",
                    f"-sOutputFile={out_png}", str(pdf_path),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
                if proc.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 0:
                    raw_png = out_png.read_bytes()
                else:
                    err_s = (proc.stderr or proc.stdout or "").strip()
                    backend_errors.append(f"gs: {err_s or f'rc={proc.returncode}'}")

    # 5. macOS sips fallback (page 1 only)
    if raw_png is None and page_num == 1 and Path("/usr/bin/sips").is_file():
        with tempfile.TemporaryDirectory(prefix="bgt-sips-pdf-") as td:
            out_png = Path(td) / "page1.png"
            cmd = ["/usr/bin/sips", "-s", "format", "png", "-Z", str(max_dim), str(pdf_path), "--out", str(out_png)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            if proc.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 0:
                raw_png = out_png.read_bytes()
            else:
                backend_errors.append(f"sips: {(proc.stderr or proc.stdout or '').strip()}")

    if raw_png is None:
        detail = f" Backend errors: {'; '.join(backend_errors)}" if backend_errors else ""
        raise ValueError(
            f"Unable to rasterize page {page_num} of '{pdf_path.name}' "
            f"(no working local PDF backend found; tried pymupdf/fitz, pypdfium2, pdftoppm, gs).{detail}"
        )

    ext, mime = _sniff_raster_magic(raw_png[:16], f"{pdf_path.name}#page={page_num}")
    rem_crop = None if already_cropped else crop_box
    if len(raw_png) > MAX_IMAGE_BYTES or rem_crop is not None:
        out_b, out_ext, out_mime = _transform_raster_bytes(raw_png, ext, mime, crop_box=rem_crop, max_dim=max_dim)
        return out_b, out_ext, out_mime, warns
    return raw_png, ext, mime, warns


def render_grid_preview_png(raw_img_bytes: bytes) -> Tuple[bytes, int, int]:
    """Overlay a zero-padding, exact-aspect-ratio 0..100% coordinate grid in-place onto a raster image.

    Preserves exact (width, height) pixel dimensions so vision models with native full-image
    normalized spatial encoders suffer zero outer-margin affine shift while lightweight models
    can read 10..90 percentage ticks directly along all 4 inner edges.
    """
    import io

    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore
    except ImportError as exc:
        raise ValueError("--grid-preview requires Python Pillow (PIL) to render percentage grid overlays.") from exc

    with Image.open(io.BytesIO(raw_img_bytes)) as im_in:
        rgb = im_in.convert("RGBA")
    w, h = rgb.size
    ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)

    font_px = max(11, min(15, round(min(w, h) * 0.022)))
    fnt: Any = None
    for cand in (
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/SFNSMono.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    ):
        if Path(cand).is_file():
            try:
                fnt = ImageFont.truetype(cand, font_px)
                break
            except Exception:
                pass
    if fnt is None:
        fnt = ImageFont.load_default()

    for pct in range(5, 100, 5):
        gx = round(w * pct / 100.0)
        gy = round(h * pct / 100.0)
        if pct % 10 != 0:
            od.line([(gx, 0), (gx, h)], fill=(30, 58, 138, 24), width=1)
            od.line([(0, gy), (w, gy)], fill=(30, 58, 138, 24), width=1)
        else:
            is_mid = pct == 50
            fg = (185, 28, 28, 135) if is_mid else (29, 78, 216, 110)
            bg = (255, 255, 255, 95)
            step = 8
            for y0 in range(0, h, step * 2):
                od.line([(gx, y0), (gx, min(h, y0 + step))], fill=fg, width=1)
                od.line([(gx, min(h, y0 + step)), (gx, min(h, y0 + step * 2))], fill=bg, width=1)
            for x0 in range(0, w, step * 2):
                od.line([(x0, gy), (min(w, x0 + step), gy)], fill=fg, width=1)
                od.line([(min(w, x0 + step), gy), (min(w, x0 + step * 2), gy)], fill=bg, width=1)
            lbl = str(pct)
            tcol = (185, 28, 28, 235) if is_mid else (29, 78, 216, 225)
            od.line([(gx, 0), (gx, 5)], fill=tcol, width=2)
            od.line([(gx, max(0, h - 6)), (gx, h)], fill=tcol, width=2)
            od.line([(0, gy), (5, gy)], fill=tcol, width=2)
            od.line([(max(0, w - 6), gy), (w, gy)], fill=tcol, width=2)
            for tx, ty, anc in ((gx, 7, "mt"), (gx, max(7, h - 7), "mb"), (7, gy, "lm"), (max(7, w - 7), gy, "rm")):
                try:
                    bb = od.textbbox((tx, ty), lbl, font=fnt, anchor=anc)
                    od.rectangle([bb[0] - 2, bb[1] - 1, bb[2] + 2, bb[3] + 1], fill=(255, 255, 255, 208))
                    od.text((tx, ty), lbl, font=fnt, fill=tcol, anchor=anc)
                except Exception:
                    od.text((tx, ty), lbl, font=fnt, fill=tcol)

    out_im = Image.alpha_composite(rgb, ov).convert("RGB")
    buf = io.BytesIO()
    out_im.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), w, h


def _char_em(ch: str) -> float:
    if ch == "\n":
        return 0.0
    eaw = unicodedata.east_asian_width(ch)
    if eaw in ("W", "F"):
        return 1.02
    if eaw == "A":
        return 0.85
    if ch in "iljItfr.,:;!|'\"()[]{}` ":
        return 0.36
    if ch in UPPER_WIDE:
        return 0.83
    if ch in "mw@#%&":
        return 0.78
    if ch in UPPER_STD:
        return 0.72
    return 0.58


def measure_text_px(text: str, font_px: float, bold: bool = False) -> float:
    """Upper-bound pixel width: CJK uses fixed 1.02em square without bold inflation."""
    latin_scale = 1.12 if bold else 1.07
    total = 0.0
    for ch in text:
        if ch == "\n":
            continue
        eaw = unicodedata.east_asian_width(ch)
        if eaw in ("W", "F"):
            total += 1.02
        else:
            total += _char_em(ch) * latin_scale
    return total * font_px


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
            if ch in closing_punct and len(cur) >= 2:
                if len(lines) + 1 >= max_lines:
                    break
                # Pull a short trailing token or character onto the next line with ch so neither line overflows max_px.
                pull = 1
                if cur[-1].isascii() and is_atom_char(cur[-1]):
                    k = len(cur) - 1
                    while k > 0 and is_atom_char(cur[k - 1]) and (len(cur) - (k - 1)) <= 6:
                        k -= 1
                    if k > 0:
                        pull = len(cur) - k
                head = cur[:-pull].rstrip()
                tail = cur[-pull:].lstrip() + ch
                if head and measure_text_px(tail, font_px, bold) <= max_px:
                    lines.append(head)
                    cur = tail
                    i += 1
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
    for k in range(len(lines) - 1):
        if lines[k] and lines[k][-1] in "（([【“‘《" and measure_text_px(lines[k][-1] + lines[k + 1], font_px, bold) <= max_px:
            lines[k + 1] = lines[k][-1] + lines[k + 1]
            lines[k] = lines[k][:-1].rstrip()
    if i >= len(raw) and len(lines) > 1 and len(lines[-1].strip()) == 1 and lines[-1].strip() in closing_punct:
        p_ch = lines[-1].strip()
        if measure_text_px(lines[-2] + p_ch, font_px, bold) <= max_px:
            lines[-2] = lines[-2] + p_ch
            lines.pop()
        elif len(lines[-2]) >= 2 and measure_text_px(lines[-2][-1] + p_ch, font_px, bold) <= max_px:
            lines[-1] = lines[-2][-1] + p_ch
            lines[-2] = lines[-2][:-1].rstrip()
    if i >= len(raw) and len(lines) > 1 and len(lines[-1].strip()) == 1 and len(lines[-2]) > 2:
        prev = lines[-2]
        if not prev[-1].isascii() and measure_text_px(prev[-1] + lines[-1], font_px, bold) <= max_px:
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


_FENCE_WRAP_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n(.*)\n\s*```\s*$", re.DOTALL)
_TRAILING_FENCE_RE = re.compile(r"\n\s*```[a-zA-Z0-9_-]*\s*$")
_AMBIGUOUS_LATEX_RE = re.compile(
    r"^(?:"
    r"frac|forall|fbox|flat|"
    r"beta|binom|bar|big|Big|bigl|bigr|bullet|bot|backslash|mathbf|mathbb|boldsymbol|"
    r"times|tau|theta|Theta|to|text|textbf|textrm|textit|tilde|top|triangle|triangleq|tfrac|"
    r"rightarrow|Rightarrow|rho|rangle|rceil|rfloor|rm|"
    r"neq|nabla|nu|notin|nmid"
    r")(?![A-Za-z])"
)
_HEX4_RE = re.compile(r"^[0-9a-fA-F]{4}")


def sanitize_json_text(raw_text: str) -> Tuple[str, List[str]]:
    """Strip outer/trailing Markdown fences, escape stray LaTeX backslashes in JSON strings, and drop trailing commas."""
    warns: List[str] = []
    s = raw_text.strip()
    m_wrap = _FENCE_WRAP_RE.match(s)
    if m_wrap:
        s = m_wrap.group(1).strip()
        warns.append("Stripped Markdown code fence wrapper from JSON input.")
    elif s.startswith("{") and _TRAILING_FENCE_RE.search(s):
        s = _TRAILING_FENCE_RE.sub("", s).strip()
        warns.append("Stripped trailing Markdown code fence from JSON input.")

    out: List[str] = []
    in_str = False
    n = len(s)
    i = 0
    latex_fixes = 0
    trailing_commas = 0

    while i < n:
        ch = s[i]
        if not in_str:
            if ch == '"':
                in_str = True
                out.append(ch)
                i += 1
                continue
            if ch == ",":
                j = i + 1
                while j < n and s[j] in " \t\r\n":
                    j += 1
                if j < n and s[j] in "}]":
                    trailing_commas += 1
                    i += 1
                    continue
            out.append(ch)
            i += 1
            continue

        # Inside JSON string literal
        if ch == '"':
            in_str = False
            out.append(ch)
            i += 1
            continue
        if ch == "\\":
            if i + 1 >= n:
                out.append("\\\\")
                latex_fixes += 1
                i += 1
                continue
            nxt = s[i + 1]
            if nxt in ('"', "\\", "/"):
                out.append("\\")
                out.append(nxt)
                i += 2
                continue
            if nxt == "u" and _HEX4_RE.match(s[i + 2 : i + 6]):
                out.append(s[i : i + 6])
                i += 6
                continue
            if nxt in ("b", "f", "n", "r", "t"):
                if _AMBIGUOUS_LATEX_RE.match(s[i + 1 : i + 16]):
                    out.append("\\\\")
                    latex_fixes += 1
                    i += 1
                    continue
                out.append("\\")
                out.append(nxt)
                i += 2
                continue
            # Any other \X is an invalid RFC 8259 escape (e.g. \sum, \Delta, \ln, \%, \approx)
            out.append("\\\\")
            latex_fixes += 1
            i += 1
            continue

        out.append(ch)
        i += 1

    if latex_fixes:
        warns.append(
            f"Escaped {latex_fixes} unescaped LaTeX backslash sequence(s) in JSON string input (prefer plain Unicode math symbols)."
        )
    if trailing_commas:
        warns.append(f"Removed {trailing_commas} trailing comma(s) before closing bracket in JSON input.")
    return "".join(out), warns


def _is_nonempty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _is_pos_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 1


def is_compact_delta(data: Any) -> bool:
    if (
        not isinstance(data, dict)
        or "add_nodes" in data
        or "root" in data
        or "nodes" in data
        or "root_id" in data
    ):
        return False
    return "focus" in data or (data.get("terminal") is True and "delta_id" not in data)


def is_compact_graph(data: Any) -> bool:
    return (
        isinstance(data, dict)
        and not is_compact_delta(data)
        and (data.get("format") == "compact-1" or ("root" in data and "nodes" not in data))
    )


def is_delta_payload(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    if is_compact_delta(data):
        return True
    return "delta_id" in data or ("add_nodes" in data and "nodes" not in data and "root_id" not in data)


def _unknown_id_msg(ctx: str, bad_id: Any, valid_ids: Sequence[str]) -> str:
    bad_s = str(bad_id)
    vlist = list(valid_ids)
    matches = difflib.get_close_matches(bad_s, vlist, n=3, cutoff=0.5)
    hint = f" Did you mean: {matches}?" if matches else ""
    return f"{ctx} '{bad_s}' not found in nodes[].{hint} Valid IDs: {vlist}"


def _delta_digest(delta: Dict[str, Any]) -> str:
    skip = {"add_lanes", "_auto_base_round"}
    if delta.get("_auto_base_round"):
        skip.add("base_round")
    clean = {k: v for k, v in delta.items() if k not in skip}
    canonical = json.dumps(clean, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _shorten_widget_title(t_clean: str) -> str:
    """Truncate a 13-20 CJK / 6-8 word title cleanly at punctuation or token boundaries."""
    cjk_cnt = sum(1 for ch in t_clean if "\u4e00" <= ch <= "\u9fff")
    if cjk_cnt == 0:
        words = t_clean.split()
        kept = words[:5]
        while len(kept) > 1 and (sum(_char_em(c) for c in " ".join(kept)) > 20.5 or len(" ".join(kept)) > 34):
            kept.pop()
        base = " ".join(kept).rstrip(",;:.-—–")
        return base + "…" if len(kept) < len(words) else base

    for sep in ("：", ":", "—", "–", " - ", "，", ",", "；", "（", "("):
        pos = t_clean.find(sep)
        if pos > 0:
            cand = t_clean[:pos].strip()
            c_cjk = sum(1 for ch in cand if "\u4e00" <= ch <= "\u9fff")
            c_em = sum(_char_em(ch) for ch in cand)
            if 4 <= c_cjk <= 12 and c_em <= 22.0 and len(cand) <= 36:
                return cand

    out = ""
    cur_cjk = 0
    i = 0
    while i < len(t_clean):
        ch = t_clean[i]
        if ch.isascii() and (ch.isalnum() or ch in "_-./+%"):
            j = i
            while j < len(t_clean) and t_clean[j].isascii() and (t_clean[j].isalnum() or t_clean[j] in "_-./+%"):
                j += 1
            tok = t_clean[i:j]
            cand = out + tok
            if sum(_char_em(c) for c in cand) + 1.0 <= 21.5 and len(cand) + 1 <= 35:
                out = cand
                i = j
                continue
            break
        add_cjk = 1 if "\u4e00" <= ch <= "\u9fff" else 0
        cand = out + ch
        if cur_cjk + add_cjk <= 11 and sum(_char_em(c) for c in cand) + 1.0 <= 21.5 and len(cand) + 1 <= 35:
            out = cand
            cur_cjk += add_cjk
            i += 1
        else:
            break
    return out.rstrip(" ，,：:；;、-—–（(") + "…"


def _normalize_relation_type(rtype: Any, ctx: str, warns: List[str]) -> Any:
    if not isinstance(rtype, str):
        return rtype
    cleaned = rtype.strip()
    if cleaned in VALID_RELATION_TYPES:
        return cleaned
    key = re.sub(r"[\s\-]+", "_", cleaned.lower())
    if key in VALID_RELATION_TYPES:
        if key != rtype:
            warns.append(f"{ctx} normalized relation_type {rtype!r} to '{key}'.")
        return key
    mapped = RELATION_TYPE_ALIASES.get(key)
    if mapped is not None:
        warns.append(f"{ctx} normalized non-canonical relation_type {rtype!r} to '{mapped}'.")
        return mapped
    return rtype


_TRIAD_DICT_SLOTS: Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]] = (
    ("spec", "unit", "units", "scope", "formula"),
    ("premise", "assume", "assumption", "assumptions", "precondition", "preconditions"),
    ("bound", "boundary", "breakdown", "failure", "limit"),
)
_TRIAD_ALLOWED_KEYS = {k for grp in _TRIAD_DICT_SLOTS for k in grp}


def _compile_triad_text(raw_triad: Any, ctx: str, lang: str, warns: List[str]) -> str:
    """Compile optional 3-slot scientific triad into natural canonical v1.2 detail prose."""
    slots: List[str] = []
    if isinstance(raw_triad, (list, tuple)):
        for si, item in enumerate(raw_triad):
            if item is None:
                slots.append("")
            elif isinstance(item, str):
                slots.append(item.strip())
            else:
                raise ValueError(f"{ctx} triad[{si}] must be a string.")
        if len(slots) != 3 or any(not s for s in slots[:3]):
            warns.append(
                f"{ctx} triad expects 3 non-empty strings [scope_and_units, assumptions, breakdown_boundary] (got {len(slots)})."
            )
    elif isinstance(raw_triad, dict):
        unknown = sorted(set(raw_triad.keys()) - _TRIAD_ALLOWED_KEYS)
        if unknown:
            raise ValueError(
                f"{ctx} triad has unknown key(s) {unknown}; expected spec/premise/bound."
            )
        for key_group in _TRIAD_DICT_SLOTS:
            val: Any = ""
            for k in key_group:
                if k in raw_triad and raw_triad[k] is not None:
                    val = raw_triad[k]
                    break
            if not isinstance(val, str):
                raise ValueError(f"{ctx} triad slot {key_group[0]!r} must be a string.")
            slots.append(val.strip())
        if any(not s for s in slots):
            warns.append(
                f"{ctx} triad object expects non-empty 'spec', 'premise', and 'bound' strings."
            )
    else:
        raise ValueError(
            f"{ctx} triad must be a 3-string list [scope_and_units, assumptions, breakdown_boundary] or {{spec, premise, bound}} object."
        )

    is_en = str(lang or "zh").lower().startswith("en")
    if is_en:
        meta = (
            ("Scope & units", r"^(?:scope|unit|units|formula|dimension)[^:]{0,16}:"),
            ("Assumptions", r"^(?:assumption|assumptions|precondition|preconditions|premise)[^:]{0,16}:"),
            ("Breakdown", r"^(?:breakdown|failure|boundary|limit|limits)[^:]{0,16}:"),
        )
        sep, colon, end_dot = "; ", ": ", "."
    else:
        meta = (
            ("口径与单位", r"^(?:核心)?(?:物理|统计)?(?:口径|精确单位|单位|公式|量纲)[^：:]{0,8}[：:]"),
            ("成立前提", r"^(?:核心|隐含|非平凡)?(?:成立)?(?:前提|假设|适用条件)[^：:]{0,6}[：:]"),
            ("失效边界", r"^(?:具体)?(?:失效|适用)?(?:边界|反例|局限|失效条件|失效场景)[^：:]{0,6}[：:]"),
        )
        sep, colon, end_dot = "；", "：", "。"

    formatted: List[str] = []
    for idx, val in enumerate(slots):
        if not val:
            continue
        trimmed = val.rstrip(" ；;。.")
        if idx < 3:
            lbl, pat = meta[idx]
            has_prefix = bool(re.match(pat, trimmed, flags=re.IGNORECASE))
            formatted.append(trimmed if has_prefix else f"{lbl}{colon}{trimmed}")
        else:
            formatted.append(trimmed)

    if not formatted:
        return ""
    joined = sep.join(formatted)
    if joined[-1] not in ".。!！?？":
        joined += end_dot
    return joined


def _apply_triad_to_node_dict(node: Dict[str, Any], raw_triad: Any, ctx: str, lang: str, warns: List[str]) -> None:
    if raw_triad is None:
        return
    triad_prose = _compile_triad_text(raw_triad, ctx, lang, warns)
    if not triad_prose:
        return
    existing = node.get("detail")
    if isinstance(existing, str) and existing.strip():
        base = existing.strip()
        if triad_prose not in base:
            if base[-1] not in ".。!！?？；;":
                base += "." if str(lang or "zh").lower().startswith("en") else "。"
            sep = " " if str(lang or "zh").lower().startswith("en") else ""
            node["detail"] = f"{base}{sep}{triad_prose}"
    else:
        node["detail"] = triad_prose


def _normalize_edge_obj(edge: Any, ctx: str, warns: List[str]) -> Any:
    if not isinstance(edge, dict):
        return edge
    has_from, has_src = "from" in edge, "source" in edge
    has_to, has_dst = "to" in edge, "target" in edge
    if has_from and has_src and edge["from"] != edge["source"]:
        raise ValueError(f"{ctx} has conflicting 'from' ({edge['from']!r}) and 'source' ({edge['source']!r}).")
    if has_to and has_dst and edge["to"] != edge["target"]:
        raise ValueError(f"{ctx} has conflicting 'to' ({edge['to']!r}) and 'target' ({edge['target']!r}).")
    out = dict(edge)
    if has_from and not has_src:
        out["source"] = out.pop("from")
        warns.append(f"{ctx} normalized 'from' alias to 'source'.")
    elif has_from:
        out.pop("from", None)
    if has_to and not has_dst:
        out["target"] = out.pop("to")
        warns.append(f"{ctx} normalized 'to' alias to 'target'.")
    elif has_to:
        out.pop("to", None)
    if "rel" in out and "relation" not in out:
        out["relation"] = out.pop("rel")
    if "type" in out and "relation_type" not in out:
        out["relation_type"] = out.pop("type")
    if "relation_type" in out:
        out["relation_type"] = _normalize_relation_type(out["relation_type"], ctx, warns)
    if "dir" in out:
        dval = out.pop("dir")
        if dval in ("<->", "--"):
            out["directed"] = False
        elif dval == "<-":
            out["source"], out["target"] = out.get("target"), out.get("source")
            out.setdefault("directed", True)
        elif dval == "->":
            out.setdefault("directed", True)
        else:
            raise ValueError(f"{ctx} invalid dir {dval!r}; must be '->', '<-', '<->', or '--'.")
    return out


def _normalize_pin(raw_pin: Any, ctx: str, warns: List[str]) -> Optional[List[float]]:
    """Normalize optional figure percentage anchor [x, y] or region box [x1, y1, x2, y2] in [0, 100]."""
    if raw_pin is None or raw_pin == []:
        return None
    if not isinstance(raw_pin, (list, tuple)) or len(raw_pin) not in (2, 4):
        warns.append(f"{ctx} ignored malformed pin {raw_pin!r}; expected [x, y] or [x1, y1, x2, y2] in 0..100.")
        return None
    raw_floats: List[float] = []
    for v in raw_pin:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            warns.append(f"{ctx} ignored non-numeric pin {raw_pin!r}; expected numbers in 0..100.")
            return None
        fv = float(v)
        if not (-1e9 < fv < 1e9):
            warns.append(f"{ctx} ignored out-of-range pin {raw_pin!r}; expected 0..100 percentages.")
            return None
        raw_floats.append(fv)
    if all(0.0 <= fv <= 1000.0 for fv in raw_floats) and any(fv > 105.0 for fv in raw_floats):
        raw_floats = [fv / 10.0 for fv in raw_floats]
        warns.append(f"{ctx} normalized 0..1000 permille pin {raw_pin!r} into 0..100 percentages.")
    vals: List[float] = []
    clamped = False
    for fv in raw_floats:
        if fv < -2.0 or fv > 102.0:
            warns.append(f"{ctx} ignored out-of-range pin {raw_pin!r}; expected 0..100 percentages.")
            return None
        if fv < 0.0:
            fv = 0.0
            clamped = True
        elif fv > 100.0:
            fv = 100.0
            clamped = True
        vals.append(round(fv, 2))
    if clamped:
        warns.append(f"{ctx} clamped pin {raw_pin!r} into [0, 100].")
    if len(vals) == 4:
        x1, y1, x2, y2 = vals
        if x1 > x2:
            x1, x2 = x2, x1
            warns.append(f"{ctx} swapped reversed pin x-coordinates ({vals[0]} > {vals[2]}).")
        if y1 > y2:
            y1, y2 = y2, y1
            warns.append(f"{ctx} swapped reversed pin y-coordinates ({vals[1]} > {vals[3]}).")
        if abs(x2 - x1) < 0.5 and abs(y2 - y1) < 0.5:
            return [round((x1 + x2) / 2.0, 2), round((y1 + y2) / 2.0, 2)]
        return [x1, y1, x2, y2]
    return vals


def _apply_pin_aliases_to_node_dict(node: Dict[str, Any], raw_src: Dict[str, Any], ctx: str, warns: List[str]) -> None:
    raw_pin = None
    for k in ("pin", "source_pin", "bbox"):
        if k in raw_src and raw_src[k] is not None:
            raw_pin = raw_src[k]
            break
    for alias in ("source_pin", "bbox"):
        node.pop(alias, None)
    if raw_pin is not None:
        norm_p = _normalize_pin(raw_pin, ctx, warns)
        if norm_p is not None:
            node["pin"] = norm_p
        else:
            node.pop("pin", None)
    elif "pin" in node and node["pin"] is None:
        node.pop("pin", None)


def _extract_compact_node(
    raw_n: Any,
    ctx: str,
    default_id: Optional[str] = None,
    lang: str = "zh",
    warns: Optional[List[str]] = None,
) -> Dict[str, Any]:
    if not isinstance(raw_n, dict):
        raise ValueError(f"{ctx} must be a JSON object.")
    nid = raw_n.get("id", default_id)
    if not _is_nonempty_str(nid):
        raise ValueError(f"{ctx} missing non-empty string id.")
    wlist = warns if warns is not None else []
    node: Dict[str, Any] = {"id": nid.strip()}
    if "label" in raw_n:
        node["label"] = raw_n["label"]
    if "summary" in raw_n:
        node["summary"] = raw_n["summary"]
    en = raw_n.get("english") if "english" in raw_n else raw_n.get("en")
    if en is not None:
        node["english"] = en
    if "detail" in raw_n and raw_n["detail"] is not None:
        node["detail"] = raw_n["detail"]
    if "triad" in raw_n and raw_n["triad"] is not None:
        _apply_triad_to_node_dict(node, raw_n["triad"], ctx, lang, wlist)
    if "analogy" in raw_n and raw_n["analogy"] is not None:
        node["analogy"] = raw_n["analogy"]
    lim = raw_n.get("analogy_limit") if "analogy_limit" in raw_n else raw_n.get("limit")
    if lim is not None:
        node["analogy_limit"] = lim
    _apply_pin_aliases_to_node_dict(node, raw_n, ctx, wlist)
    if "source" in raw_n:
        node["source"] = raw_n["source"]
    else:
        node["source"] = "figure" if (_is_nonempty_str(raw_n.get("source_ref")) or "pin" in node) else "model"
    if "source_ref" in raw_n and raw_n["source_ref"] is not None:
        node["source_ref"] = raw_n["source_ref"]
    uv = raw_n.get("unverified_claims") if "unverified_claims" in raw_n else raw_n.get("unverified")
    if uv is not None:
        node["unverified_claims"] = uv
    if "side" in raw_n and raw_n["side"] is not None:
        node["side"] = raw_n["side"]
    if "parent_id" in raw_n and raw_n["parent_id"] is not None:
        node["parent_id"] = raw_n["parent_id"]
    return node


def _build_compact_edge(
    anchor_or_prev: str,
    item_id: str,
    spec: Dict[str, Any],
    ctx: str,
    is_rel_to_anchor: bool,
    warns: Optional[List[str]] = None,
) -> Dict[str, Any]:
    rel = spec.get("relation") if "relation" in spec else spec.get("rel", "")
    default_type = "other" if is_rel_to_anchor else "causes"
    raw_rtype = spec.get("relation_type") if "relation_type" in spec else spec.get("type", default_type)
    rtype = _normalize_relation_type(raw_rtype, ctx, warns if warns is not None else [])
    dval = spec.get("dir")
    if dval is None:
        if is_rel_to_anchor:
            if rtype == "contrasts":
                dval = "<->"
            elif rtype in LEFT_RELATIONS:
                dval = "<-"
            else:
                dval = "->"
        else:
            dval = "<->" if spec.get("directed") is False else "->"

    if is_rel_to_anchor:
        # For rel[]: "<-" means item -> root/focus; "->" means root/focus -> item
        if dval == "<-":
            src, dst, directed = item_id, anchor_or_prev, True
        elif dval == "->":
            src, dst, directed = anchor_or_prev, item_id, True
        elif dval in ("<->", "--"):
            src, dst, directed = anchor_or_prev, item_id, False
        else:
            raise ValueError(f"{ctx} invalid dir {dval!r}; must be '->', '<-', '<->', or '--'.")
    else:
        # For lane steps: "->" means prev -> step; "<-" means step -> prev
        if dval == "->":
            src, dst, directed = anchor_or_prev, item_id, True
        elif dval == "<-":
            src, dst, directed = item_id, anchor_or_prev, True
        elif dval in ("<->", "--"):
            src, dst, directed = anchor_or_prev, item_id, False
        else:
            raise ValueError(f"{ctx} invalid dir {dval!r}; must be '->', '<-', '<->', or '--'.")

    edge: Dict[str, Any] = {
        "source": src,
        "target": dst,
        "relation": "" if rel is None else rel,
        "relation_type": rtype,
        "directed": directed,
    }
    return edge


def _normalize_loops(
    raw_loops: Any,
    field_name: str,
    anchor_id: Optional[str] = None,
    warns: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    if not isinstance(raw_loops, list):
        raise ValueError(f"{field_name} must be a list.")
    wlist = warns if warns is not None else []
    out: List[Dict[str, Any]] = []
    for ci, item in enumerate(raw_loops):
        if isinstance(item, dict):
            ce = dict(item)
            rk = ce.get("kind")
            to_v = ce.get("to")
            inferred = "anchor" if (anchor_id and isinstance(to_v, str) and to_v.strip() == anchor_id) else "cross_branch"
            if rk is None:
                ce["kind"] = inferred
            elif isinstance(rk, str):
                k_clean = re.sub(r"[\s\-]+", "_", rk.strip().lower())
                if k_clean in VALID_CLOSURE_KINDS:
                    ce["kind"] = k_clean
                else:
                    wlist.append(f"{field_name}[{ci}] normalized non-canonical loop kind {rk!r} to '{inferred}'.")
                    ce["kind"] = inferred
            out.append(ce)
        elif isinstance(item, (list, tuple)) and len(item) == 3:
            frm, to_v, third = item[0], item[1], item[2]
            inferred = "anchor" if (anchor_id and isinstance(to_v, str) and to_v.strip() == anchor_id) else "cross_branch"
            if isinstance(third, str) and third.strip() in VALID_CLOSURE_KINDS:
                out.append({"from": frm, "to": to_v, "kind": third.strip()})
            else:
                ce = {"from": frm, "to": to_v, "kind": inferred}
                if third is not None:
                    ce["label"] = third
                out.append(ce)
        elif isinstance(item, (list, tuple)) and len(item) == 4:
            frm, to_v, rk, lbl = item[0], item[1], item[2], item[3]
            inferred = "anchor" if (anchor_id and isinstance(to_v, str) and to_v.strip() == anchor_id) else "cross_branch"
            if isinstance(rk, str):
                k_clean = re.sub(r"[\s\-]+", "_", rk.strip().lower())
                if k_clean in VALID_CLOSURE_KINDS:
                    kind_val: Any = k_clean
                else:
                    wlist.append(f"{field_name}[{ci}] normalized non-canonical loop kind {rk!r} to '{inferred}'.")
                    kind_val = inferred
            else:
                kind_val = rk
            ce = {"from": frm, "to": to_v, "kind": kind_val}
            if lbl is not None:
                ce["label"] = lbl
            out.append(ce)
        else:
            raise ValueError(f"{field_name}[{ci}] must be an object, [from, to, label], or [from, to, kind, label] list.")
    return out


def _normalize_next_hops(raw_next: Any, set_default_rec: bool = False) -> List[Dict[str, Any]]:
    if not isinstance(raw_next, list):
        raise ValueError("next_hops must be a list.")
    out: List[Dict[str, Any]] = []
    for hi, item in enumerate(raw_next):
        if isinstance(item, dict):
            hop: Dict[str, Any] = {}
            nid = item.get("node_id") if "node_id" in item else item.get("id")
            if nid is not None:
                hop["node_id"] = nid
            if "title" in item:
                hop["title"] = item["title"]
            q = item.get("question") if "question" in item else item.get("q")
            if q is not None:
                hop["question"] = q
            rec = item.get("recommended") if "recommended" in item else item.get("rec")
            if rec is not None:
                hop["recommended"] = rec
            out.append(hop)
        elif isinstance(item, (list, tuple)) and len(item) in (3, 4):
            hop = {"node_id": item[0], "title": item[1], "question": item[2]}
            if len(item) == 4:
                hop["recommended"] = bool(item[3])
            out.append(hop)
        else:
            raise ValueError(f"next_hops[{hi}] must be an object or [node_id, title, question] list.")
    if set_default_rec and out and not any(h.get("recommended") for h in out):
        out[0]["recommended"] = True
    return out


def normalize_payload(
    raw: Any,
    prev_graph: Optional[Dict[str, Any]] = None,
    warnings_out: Optional[List[str]] = None,
) -> Any:
    """Normalize compact-1 or v1.1/v1.2 graph/delta payloads into canonical v1.2 structure."""
    if not isinstance(raw, dict):
        return raw
    warns = warnings_out if warnings_out is not None else []

    if is_compact_graph(raw):
        root_raw = raw.get("root")
        if not isinstance(root_raw, dict):
            raise ValueError("compact-1 payload requires 'root' object.")
        raw_slug = raw.get("slug")
        default_root_id = f"{safe_slug(raw_slug)}_root" if _is_nonempty_str(raw_slug) else "idx"
        mode = raw.get("mode", "concept")
        lang = raw.get("language") or raw.get("lang") or "zh"
        root_node = _extract_compact_node(root_raw, "root", default_id=default_root_id, lang=lang, warns=warns)
        root_id = root_node["id"]
        slug_str = raw_slug.strip() if _is_nonempty_str(raw_slug) else safe_slug(root_node.get("label") or root_id)
        graph_id = raw["graph_id"].strip() if _is_nonempty_str(raw.get("graph_id")) else safe_slug(slug_str)

        nodes: List[Dict[str, Any]] = [root_node]
        node_map: Dict[str, Dict[str, Any]] = {root_id: root_node}
        edges: List[Dict[str, Any]] = []
        edge_keys: set = set()

        def add_edge_unique(e: Dict[str, Any]) -> None:
            key = (e.get("source"), e.get("target"), e.get("relation", ""), e.get("relation_type", "other"), e.get("directed", True))
            if key not in edge_keys:
                edges.append(e)
                edge_keys.add(key)

        def pair_already_linked(cand: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            cs, ct, cdir = cand.get("source"), cand.get("target"), cand.get("directed", True)
            for e in edges:
                es, et, edir = e.get("source"), e.get("target"), e.get("directed", True)
                if es == cs and et == ct:
                    return e
                if (not cdir or not edir) and es == ct and et == cs:
                    return e
            return None

        bfs_ids: List[str] = []
        rel_list = raw.get("rel", [])
        if not isinstance(rel_list, list):
            raise ValueError("rel must be a list.")
        for ri, ritem in enumerate(rel_list):
            n = _extract_compact_node(ritem, f"rel[{ri}]", lang=lang, warns=warns)
            nid = n["id"]
            if nid in node_map:
                raise ValueError(f"Duplicate node id: {nid}")
            nodes.append(n)
            node_map[nid] = n
            bfs_ids.append(nid)
            add_edge_unique(_build_compact_edge(root_id, nid, ritem, f"rel[{ri}]", is_rel_to_anchor=True, warns=warns))

        lanes_raw = raw.get("lanes", [])
        if not isinstance(lanes_raw, list):
            raise ValueError("lanes must be a list.")
        # First pass: register all newly declared lane step nodes so cross-lane 'use' works in any order.
        for li, ln in enumerate(lanes_raw):
            if not isinstance(ln, dict):
                raise ValueError(f"lanes[{li}] must be a JSON object.")
            steps = ln.get("steps", [])
            if not isinstance(steps, list):
                raise ValueError(f"lanes[{li}].steps must be a list.")
            for si, step in enumerate(steps):
                if not isinstance(step, dict):
                    raise ValueError(f"lanes[{li}].steps[{si}] must be a JSON object.")
                if "use" in step:
                    continue
                n = _extract_compact_node(step, f"lanes[{li}].steps[{si}]", lang=lang, warns=warns)
                nid = n["id"]
                if nid in node_map:
                    raise ValueError(f"Duplicate node id: {nid} (use {{\"use\": {nid!r}}} to share a node across lanes).")
                nodes.append(n)
                node_map[nid] = n

        # Second pass: wire lane node_ids and edges, verifying every anchor / use / via reference.
        view_lanes: List[Dict[str, Any]] = []
        for li, ln in enumerate(lanes_raw):
            ln_anchor = ln.get("anchor") if "anchor" in ln else ln.get("anchor_id", root_id)
            if not _is_nonempty_str(ln_anchor):
                ln_anchor = root_id
            else:
                ln_anchor = ln_anchor.strip()
            if ln_anchor not in node_map:
                raise ValueError(_unknown_id_msg(f"lanes[{li}].anchor", ln_anchor, list(node_map.keys())))
            is_flat = bool(ln.get("flat", False))
            prev_id = ln_anchor
            ln_nids: List[str] = []
            for si, step in enumerate(ln.get("steps", [])):
                is_use = "use" in step
                if is_use:
                    uid = step["use"]
                    if not _is_nonempty_str(uid):
                        raise ValueError(f"lanes[{li}].steps[{si}].use must be a non-empty string.")
                    nid = uid.strip()
                    if nid not in node_map:
                        raise ValueError(_unknown_id_msg(f"lanes[{li}].steps[{si}].use", nid, list(node_map.keys())))
                else:
                    nid = step["id"].strip()
                via_id = step.get("via", "").strip() if _is_nonempty_str(step.get("via")) else prev_id
                if via_id not in node_map:
                    raise ValueError(_unknown_id_msg(f"lanes[{li}].steps[{si}].via", via_id, list(node_map.keys())))
                cand_e = _build_compact_edge(via_id, nid, step, f"lanes[{li}].steps[{si}]", is_rel_to_anchor=False, warns=warns)
                prior_e = pair_already_linked(cand_e) if is_use else None
                if is_use and prior_e is not None:
                    if (
                        cand_e.get("relation")
                        and prior_e.get("relation")
                        and cand_e.get("relation") != prior_e.get("relation")
                    ):
                        warns.append(
                            f"lanes[{li}].steps[{si}].use reused existing edge ({cand_e['source']} -> {cand_e['target']}); "
                            f"kept primary relation '{prior_e.get('relation')}'."
                        )
                else:
                    add_edge_unique(cand_e)
                if is_use and nid in ln_nids:
                    warns.append(
                        f"lanes[{li}].steps[{si}].use skipped duplicate placement of '{nid}' within the same lane."
                    )
                else:
                    ln_nids.append(nid)
                if not is_flat:
                    prev_id = nid
            l_obj: Dict[str, Any] = {
                "id": ln.get("id") or f"lane_{li + 1}",
                "title": ln.get("title", ""),
                "anchor_id": ln_anchor,
                "node_ids": ln_nids,
            }
            if is_flat:
                l_obj["flat"] = True
            view_lanes.append(l_obj)

        extra_edges = raw.get("extra_edges", [])
        if not isinstance(extra_edges, list):
            raise ValueError("extra_edges must be a list.")
        for ei, ee in enumerate(extra_edges):
            ne = _normalize_edge_obj(ee, f"extra_edges[{ei}]", warns)
            if isinstance(ne, dict):
                ne.setdefault("relation", "")
                ne.setdefault("relation_type", "other")
                ne.setdefault("directed", True)
                add_edge_unique(ne)

        raw_loops = raw.get("loops") if "loops" in raw else raw.get("closure_edges", [])
        closures = _normalize_loops(
            raw_loops, "loops" if "loops" in raw else "closure_edges", anchor_id=root_id, warns=warns
        )

        out_graph: Dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "graph_id": graph_id,
            "slug": slug_str,
            "round": raw.get("round", 1),
            "mode": mode,
            "language": lang,
            "root_id": root_id,
            "focus_id": raw.get("focus_id", root_id),
            "applied_deltas": list(raw.get("applied_deltas", [])),
            "nodes": nodes,
            "edges": edges,
            "view": {"bfs_ids": bfs_ids, "lanes": view_lanes},
            "closure_edges": closures,
        }
        if "question" in raw and raw["question"] is not None:
            out_graph["question"] = raw["question"]
        if "terminal" in raw:
            out_graph["terminal"] = raw["terminal"]
        raw_next = raw.get("next") if "next" in raw else raw.get("next_hops")
        if raw_next is not None:
            out_graph["next_hops"] = _normalize_next_hops(raw_next, set_default_rec=True)
        return out_graph

    if is_compact_delta(raw):
        focus_raw = raw.get("focus")
        if not _is_nonempty_str(focus_raw) and raw.get("terminal") is True and isinstance(prev_graph, dict):
            focus_raw = prev_graph.get("focus_id") or prev_graph.get("root_id")
        if not _is_nonempty_str(focus_raw):
            raise ValueError("compact delta requires non-empty string 'focus'.")
        focus_id = focus_raw.strip()
        canonical_raw = json.dumps(raw, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        delta_id = (
            raw["delta_id"].strip()
            if _is_nonempty_str(raw.get("delta_id"))
            else ("auto-" + hashlib.sha256(canonical_raw.encode("utf-8")).hexdigest()[:12])
        )

        prev_node_ids = [n["id"] for n in prev_graph.get("nodes", [])] if isinstance(prev_graph, dict) else []
        prev_set = set(prev_node_ids)
        if prev_graph is not None and focus_id not in prev_set:
            raise ValueError(_unknown_id_msg("focus", focus_id, prev_node_ids))
        delta_lang = (
            raw.get("language")
            or raw.get("lang")
            or (prev_graph.get("language") if isinstance(prev_graph, dict) else None)
            or "zh"
        )
        prev_edges = list(prev_graph.get("edges", [])) if isinstance(prev_graph, dict) else []

        add_nodes: List[Dict[str, Any]] = []
        new_map: Dict[str, Dict[str, Any]] = {}
        add_edges: List[Dict[str, Any]] = []
        edge_keys = set()

        def add_de_unique(e: Dict[str, Any]) -> None:
            key = (e.get("source"), e.get("target"), e.get("relation", ""), e.get("relation_type", "other"), e.get("directed", True))
            if key not in edge_keys:
                add_edges.append(e)
                edge_keys.add(key)

        def delta_pair_already_linked(cand: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            cs, ct, cdir = cand.get("source"), cand.get("target"), cand.get("directed", True)
            for e in prev_edges + add_edges:
                es, et, edir = e.get("source"), e.get("target"), e.get("directed", True)
                if es == cs and et == ct:
                    return e
                if (not cdir or not edir) and es == ct and et == cs:
                    return e
            return None

        rel_list = raw.get("rel", [])
        if not isinstance(rel_list, list):
            raise ValueError("rel must be a list.")
        for ri, ritem in enumerate(rel_list):
            n = _extract_compact_node(ritem, f"rel[{ri}]", lang=delta_lang, warns=warns)
            nid = n["id"]
            if nid in new_map:
                raise ValueError(f"Duplicate id in add_nodes: {nid}")
            n["axis"] = "bfs"
            n.setdefault("parent_id", focus_id)
            add_nodes.append(n)
            new_map[nid] = n
            add_de_unique(_build_compact_edge(focus_id, nid, ritem, f"rel[{ri}]", is_rel_to_anchor=True, warns=warns))

        lanes_raw = raw.get("lanes", [])
        if not isinstance(lanes_raw, list):
            raise ValueError("lanes must be a list.")
        for li, ln in enumerate(lanes_raw):
            if not isinstance(ln, dict):
                raise ValueError(f"lanes[{li}] must be a JSON object.")
            ltitle = ln.get("title") or ("Deepening Path" if str(delta_lang).lower().startswith("en") else "深入路径")
            steps = ln.get("steps", [])
            if not isinstance(steps, list):
                raise ValueError(f"lanes[{li}].steps must be a list.")
            for si, step in enumerate(steps):
                if not isinstance(step, dict):
                    raise ValueError(f"lanes[{li}].steps[{si}] must be a JSON object.")
                if "use" in step:
                    continue
                n = _extract_compact_node(step, f"lanes[{li}].steps[{si}]", lang=delta_lang, warns=warns)
                nid = n["id"]
                if nid in new_map:
                    raise ValueError(f"Duplicate id in add_nodes: {nid}")
                n["axis"] = "dfs"
                n["lane_title"] = ltitle
                add_nodes.append(n)
                new_map[nid] = n

        valid_all = list(dict.fromkeys(prev_node_ids + ([focus_id] if prev_graph is None else []) + list(new_map.keys())))
        valid_set = set(valid_all)
        add_lanes: List[Dict[str, Any]] = []
        for li, ln in enumerate(lanes_raw):
            ltitle = ln.get("title") or ("Deepening Path" if str(delta_lang).lower().startswith("en") else "深入路径")
            ln_anchor = ln.get("anchor") if "anchor" in ln else ln.get("anchor_id", focus_id)
            ln_anchor = ln_anchor.strip() if _is_nonempty_str(ln_anchor) else focus_id
            if prev_graph is not None and ln_anchor not in valid_set:
                raise ValueError(_unknown_id_msg(f"lanes[{li}].anchor", ln_anchor, valid_all))
            is_flat = bool(ln.get("flat", False))
            prev_id = ln_anchor
            ln_nids = []
            for si, step in enumerate(ln.get("steps", [])):
                is_use = "use" in step
                if is_use:
                    uid = step["use"]
                    if not _is_nonempty_str(uid):
                        raise ValueError(f"lanes[{li}].steps[{si}].use must be a non-empty string.")
                    nid = uid.strip()
                    if prev_graph is not None and nid not in valid_set:
                        raise ValueError(_unknown_id_msg(f"lanes[{li}].steps[{si}].use", nid, valid_all))
                else:
                    nid = step["id"].strip()
                    new_map[nid].setdefault("parent_id", prev_id)
                via_id = step.get("via", "").strip() if _is_nonempty_str(step.get("via")) else prev_id
                if prev_graph is not None and via_id not in valid_set:
                    raise ValueError(_unknown_id_msg(f"lanes[{li}].steps[{si}].via", via_id, valid_all))
                cand_e = _build_compact_edge(
                    via_id, nid, step, f"lanes[{li}].steps[{si}]", is_rel_to_anchor=False, warns=warns
                )
                prior_e = delta_pair_already_linked(cand_e) if is_use else None
                if is_use and prior_e is not None:
                    if (
                        cand_e.get("relation")
                        and prior_e.get("relation")
                        and cand_e.get("relation") != prior_e.get("relation")
                    ) or (
                        cand_e.get("relation_type", "other") != prior_e.get("relation_type", "other")
                        or cand_e.get("directed", True) != prior_e.get("directed", True)
                    ):
                        warns.append(
                            f"lanes[{li}].steps[{si}].use reused existing edge ({cand_e['source']} -> {cand_e['target']}); "
                            f"kept primary edge '{prior_e.get('relation', '')}'."
                        )
                else:
                    add_de_unique(cand_e)
                if is_use and nid in ln_nids:
                    warns.append(
                        f"lanes[{li}].steps[{si}].use skipped duplicate placement of '{nid}' within the same lane."
                    )
                else:
                    ln_nids.append(nid)
                if not is_flat:
                    prev_id = nid
            l_rec: Dict[str, Any] = {"title": ltitle, "anchor_id": ln_anchor, "node_ids": ln_nids}
            if is_flat:
                l_rec["flat"] = True
            add_lanes.append(l_rec)

        extra_edges = raw.get("extra_edges", [])
        if not isinstance(extra_edges, list):
            raise ValueError("extra_edges must be a list.")
        for ei, ee in enumerate(extra_edges):
            ne = _normalize_edge_obj(ee, f"extra_edges[{ei}]", warns)
            if isinstance(ne, dict):
                ne.setdefault("relation", "")
                ne.setdefault("relation_type", "other")
                ne.setdefault("directed", True)
                add_de_unique(ne)

        raw_loops = raw.get("loops") if "loops" in raw else raw.get("add_closure_edges", [])
        delta_root_anchor = prev_graph.get("root_id", focus_id) if isinstance(prev_graph, dict) else focus_id
        closures = _normalize_loops(
            raw_loops, "loops" if "loops" in raw else "add_closure_edges", anchor_id=delta_root_anchor, warns=warns
        )

        out_delta: Dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "delta_id": delta_id,
            "focus_id": focus_id,
            "add_nodes": add_nodes,
            "add_edges": add_edges,
            "add_closure_edges": closures,
        }
        if add_lanes:
            out_delta["add_lanes"] = add_lanes
        if _is_nonempty_str(raw.get("graph_id")):
            out_delta["graph_id"] = raw["graph_id"].strip()
        elif isinstance(prev_graph, dict) and _is_nonempty_str(prev_graph.get("graph_id")):
            out_delta["graph_id"] = prev_graph["graph_id"].strip()
        if _is_nonempty_str(raw.get("slug")):
            out_delta["slug"] = raw["slug"].strip()
        if "base_round" in raw:
            out_delta["base_round"] = raw["base_round"]
        elif isinstance(prev_graph, dict):
            out_delta["base_round"] = int(prev_graph.get("round", 1))
            out_delta["_auto_base_round"] = True
        if "mode" in raw:
            out_delta["mode"] = raw["mode"]
        if "terminal" in raw:
            out_delta["terminal"] = raw["terminal"]
        raw_next = raw.get("next") if "next" in raw else raw.get("next_hops")
        if raw_next is not None:
            out_delta["next_hops"] = _normalize_next_hops(raw_next, set_default_rec=True)
        return out_delta

    # Standard v1.1 / v1.2 payload: normalize unambiguous from/to/relation_type edge aliases & optional triad in-place on a copy.
    out_std = json.loads(json.dumps(raw, ensure_ascii=False))
    if is_delta_payload(out_std) and out_std.get("terminal") is True:
        if "add_nodes" not in out_std:
            out_std["add_nodes"] = []
        if not _is_nonempty_str(out_std.get("focus_id")) and isinstance(prev_graph, dict):
            fb_focus = prev_graph.get("focus_id") or prev_graph.get("root_id")
            if _is_nonempty_str(fb_focus):
                out_std["focus_id"] = fb_focus
    std_lang = (
        out_std.get("language")
        or out_std.get("lang")
        or (prev_graph.get("language") if isinstance(prev_graph, dict) else None)
        or "zh"
    )
    for nf in ("nodes", "add_nodes"):
        if isinstance(out_std.get(nf), list):
            for idx, nd in enumerate(out_std[nf]):
                if isinstance(nd, dict):
                    if "triad" in nd:
                        raw_tr = nd.pop("triad")
                        _apply_triad_to_node_dict(nd, raw_tr, f"{nf}[{idx}]", std_lang, warns)
                    if any(k in nd for k in ("pin", "source_pin", "bbox")):
                        _apply_pin_aliases_to_node_dict(nd, dict(nd), f"{nf}[{idx}]", warns)
    for ef in ("edges", "add_edges", "extra_edges"):
        if isinstance(out_std.get(ef), list):
            out_std[ef] = [_normalize_edge_obj(e, f"{ef}[{idx}]", warns) for idx, e in enumerate(out_std[ef])]
    if isinstance(out_std.get("extra_edges"), list) and isinstance(out_std.get("edges"), list):
        out_std["edges"].extend(out_std.pop("extra_edges"))
    return out_std


def _lint_node_common(
    node: Any,
    ctx_name: str,
    require_source: bool,
    errors: List[str],
    is_delta: bool = False,
    lang: str = "zh",
    warnings: Optional[List[str]] = None,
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
    if "triad" in node:
        raw_tr = node.pop("triad")
        try:
            _apply_triad_to_node_dict(node, raw_tr, ctx_name, lang, warnings if warnings is not None else [])
        except ValueError as exc:
            errors.append(str(exc))
    if any(k in node for k in ("pin", "source_pin", "bbox")):
        _apply_pin_aliases_to_node_dict(node, dict(node), ctx_name, warnings if warnings is not None else [])
    label = node.get("label")
    summary = node.get("summary")
    if not _is_nonempty_str(label) or not _is_nonempty_str(summary):
        errors.append(f"{ctx_name} ({nid_str or '?'}) requires non-empty string label and summary.")
    if "detail" in node and node["detail"] is not None and not isinstance(node["detail"], str):
        errors.append(f"{ctx_name} ({nid_str or '?'}) detail must be a string.")
    if "source_ref" in node and node["source_ref"] is not None and not isinstance(node["source_ref"], str):
        errors.append(f"{ctx_name} ({nid_str or '?'}) source_ref must be a string.")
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
    valid_ids = list(node_map.keys()) if node_map is not None else []
    for idx, edge in enumerate(edges):
        if not isinstance(edge, dict):
            errors.append(f"{field_name}[{idx}] must be a JSON object.")
            continue
        try:
            norm_e = _normalize_edge_obj(edge, f"{field_name}[{idx}]", warnings)
            edge.clear()
            edge.update(norm_e)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        src, dst = edge.get("source"), edge.get("target")
        if not _is_nonempty_str(src):
            errors.append(f"{field_name}[{idx}] missing non-empty string 'source'.")
        elif node_map is not None and src not in node_map:
            errors.append(_unknown_id_msg(f"{field_name}[{idx}] source", src, valid_ids))
        if not _is_nonempty_str(dst):
            errors.append(f"{field_name}[{idx}] missing non-empty string 'target'.")
        elif node_map is not None and dst not in node_map:
            errors.append(_unknown_id_msg(f"{field_name}[{idx}] target", dst, valid_ids))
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
    valid_ids = list(node_map.keys()) if node_map is not None else []
    for ci, ce in enumerate(closures):
        if not isinstance(ce, dict):
            errors.append(f"{field_name}[{ci}] must be a JSON object.")
            continue
        frm, to = ce.get("from"), ce.get("to")
        if not _is_nonempty_str(frm):
            errors.append(f"{field_name}[{ci}] missing non-empty string 'from'.")
        elif node_map is not None and frm not in node_map:
            errors.append(_unknown_id_msg(f"{field_name}[{ci}] from", frm, valid_ids))
        if not _is_nonempty_str(to):
            errors.append(f"{field_name}[{ci}] missing non-empty string 'to'.")
        elif node_map is not None and to not in node_map:
            errors.append(_unknown_id_msg(f"{field_name}[{ci}] to", to, valid_ids))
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
    valid_ids = list(node_map.keys()) if node_map is not None else []
    for hi, hop in enumerate(next_hops):
        if not isinstance(hop, dict):
            errors.append(f"next_hops[{hi}] must be a JSON object.")
            continue
        nid = hop.get("node_id")
        if not _is_nonempty_str(nid):
            errors.append(f"next_hops[{hi}] requires non-empty string node_id.")
        elif node_map is not None and nid not in node_map:
            errors.append(_unknown_id_msg(f"next_hops[{hi}] node_id", nid, valid_ids))
        title = hop.get("title")
        question = hop.get("question")
        if not _is_nonempty_str(title) or "\n" in title or "\r" in title:
            errors.append(f"next_hops[{hi}] requires a single-line non-empty title.")
        else:
            t_clean = title.strip()
            cjk_cnt = sum(1 for ch in t_clean if "\u4e00" <= ch <= "\u9fff")
            em_len = sum(_char_em(ch) for ch in t_clean)
            words = t_clean.split()
            if cjk_cnt > 20 or len(t_clean) > 48 or em_len > 34.0 or (cjk_cnt == 0 and len(words) > 8):
                errors.append(
                    f"next_hops[{hi}] title '{t_clean}' exceeds hard limit "
                    f"({cjk_cnt} CJK / {len(t_clean)} chars / {em_len:.1f}em; max 20 CJK / 48 chars / 34em)."
                )
            elif cjk_cnt > 12 or (cjk_cnt == 0 and len(words) > 5) or em_len > 22.0 or len(t_clean) > 36:
                short_t = _shorten_widget_title(t_clean)
                hop["title"] = short_t
                warnings.append(
                    f"next_hops[{hi}] title '{t_clean}' exceeds compact widget target (<=12 CJK / <=5 words / <=22em); "
                    f"shortened to '{short_t}'."
                )
            elif em_len > 15.5:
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

    if "schema_version" in data and data["schema_version"] not in ACCEPTED_SCHEMA_VERSIONS:
        errors.append(
            f"Unsupported schema_version {data['schema_version']!r}; expected one of {sorted(ACCEPTED_SCHEMA_VERSIONS)}."
        )
    if "format" in data and data["format"] not in ACCEPTED_SCHEMA_VERSIONS:
        errors.append(f"Unsupported format {data['format']!r}; expected 'compact-1'.")

    if is_compact_graph(data) or is_compact_delta(data):
        try:
            norm = normalize_payload(data, prev_graph=prev_data, warnings_out=warnings)
            data.clear()
            data.update(norm)
        except ValueError as exc:
            errors.append(str(exc))
            return errors, warnings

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
        delta_node_ids: List[str] = []
        if not isinstance(add_nodes, list):
            errors.append("add_nodes must be a non-empty list.")
        elif not add_nodes and not data.get("add_lanes") and data.get("terminal") is not True:
            errors.append("add_nodes must be a non-empty list (unless terminal is true for wrap-up).")
        if isinstance(add_nodes, list):
            if len(add_nodes) > 6:
                errors.append(f"add_nodes has {len(add_nodes)} nodes; max 6 per round.")
            seen_ids = set()
            delta_lang = (
                data.get("language")
                or (prev_data.get("language") if isinstance(prev_data, dict) else None)
                or "zh"
            )
            for idx, node in enumerate(add_nodes):
                nid = _lint_node_common(
                    node, f"add_nodes[{idx}]", require_source, errors, is_delta=True, lang=delta_lang, warnings=warnings
                )
                if nid:
                    if nid in seen_ids:
                        errors.append(f"Duplicate id in add_nodes: {nid}")
                    seen_ids.add(nid)
                    delta_node_ids.append(nid)

        combined_map: Optional[Dict[str, Any]] = None
        if isinstance(prev_data, dict) and isinstance(prev_data.get("nodes"), list):
            combined_map = {n["id"]: n for n in prev_data["nodes"] if isinstance(n, dict) and _is_nonempty_str(n.get("id"))}
            if _is_nonempty_str(data.get("focus_id")) and data["focus_id"].strip() not in combined_map:
                errors.append(_unknown_id_msg("focus_id", data["focus_id"].strip(), list(combined_map.keys())))
            for nid in delta_node_ids:
                combined_map.setdefault(nid, {"id": nid})

        if "add_edges" in data:
            _lint_edge_list(data["add_edges"], "add_edges", combined_map, errors, warnings)
        if "add_closure_edges" in data:
            _lint_closure_list(data["add_closure_edges"], "add_closure_edges", combined_map, errors)
        _lint_next_hops(data, True, combined_map, errors, warnings)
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
    graph_lang = data.get("language") or "zh"
    node_map: Dict[str, Dict[str, Any]] = {}
    for idx, node in enumerate(nodes):
        nid = _lint_node_common(
            node, f"nodes[{idx}]", require_source, errors, is_delta=False, lang=graph_lang, warnings=warnings
        )
        if nid:
            if nid in node_map:
                errors.append(f"Duplicate node id: {nid}")
            else:
                node_map[nid] = node
    if require_source and int(data.get("round", 1)) == 1:
        fig_nodes = [n for n in node_map.values() if n.get("source") == "figure"]
        if fig_nodes and not any(_is_nonempty_str(n.get("source_ref")) for n in fig_nodes):
            warnings.append(
                "mode='figure' has source='figure' nodes without 'source_ref'; add figure locations (e.g. '右上角图例')."
            )

    valid_ids = list(node_map.keys())
    root_id = data.get("root_id")
    if not _is_nonempty_str(root_id):
        errors.append("root_id must be a non-empty string.")
        root_id = None
    elif root_id not in node_map:
        errors.append(_unknown_id_msg("root_id", root_id, valid_ids))

    focus_id = data.get("focus_id", root_id)
    if focus_id is not None:
        if not _is_nonempty_str(focus_id):
            errors.append("focus_id must be a non-empty string.")
        elif focus_id not in node_map:
            errors.append(_unknown_id_msg("focus_id", focus_id, valid_ids))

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
                errors.append(_unknown_id_msg(f"view.bfs_ids[{bi}]", bid, valid_ids))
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
                    errors.append(_unknown_id_msg(f"view.lanes[{li}] anchor_id", aid, valid_ids))
            nids = lane.get("node_ids", [])
            if not isinstance(nids, list):
                errors.append(f"view.lanes[{li}].node_ids must be a list.")
                continue
            for nid in nids:
                if not _is_nonempty_str(nid) or nid not in node_map:
                    errors.append(_unknown_id_msg(f"view.lanes[{li}] node", nid, valid_ids))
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
                    errors.append(_unknown_id_msg("focus_views anchor", fv_anchor, valid_ids))
                if not isinstance(fv, dict):
                    errors.append(f"focus_views['{fv_anchor}'] must be a JSON object.")
                    continue
                for bid in fv.get("bfs_ids", []):
                    if not _is_nonempty_str(bid) or bid not in node_map:
                        errors.append(_unknown_id_msg(f"focus_views['{fv_anchor}'].bfs_ids", bid, valid_ids))
                for li, ln in enumerate(fv.get("lanes", [])):
                    if not isinstance(ln, dict):
                        errors.append(f"focus_views['{fv_anchor}'].lanes[{li}] must be a JSON object.")
                        continue
                    for nid in ln.get("node_ids", []):
                        if not _is_nonempty_str(nid) or nid not in node_map:
                            errors.append(_unknown_id_msg(f"focus_views['{fv_anchor}'].lanes[{li}]", nid, valid_ids))

    if "closure_edges" in data:
        _lint_closure_list(data["closure_edges"], "closure_edges", node_map, errors)

    _lint_next_hops(data, False, node_map, errors, warnings)
    return errors, warnings


def merge_delta(prev: Dict[str, Any], delta: Dict[str, Any]) -> Dict[str, Any]:
    """Idempotently merge a Round 2+ delta payload into the accumulated graph."""
    if not isinstance(prev, dict) or not isinstance(delta, dict):
        raise ValueError("Both previous graph and delta must be JSON objects.")
    if is_compact_delta(delta):
        delta = normalize_payload(delta, prev_graph=prev)
    if not is_delta_payload(delta):
        raise ValueError("Input passed to --merge is not a delta payload (missing delta_id/add_nodes/focus).")

    prev_err, _ = lint_payload(prev)
    if prev_err:
        raise ValueError("Previous graph is invalid: " + "; ".join(prev_err))
    delta_copy = json.loads(json.dumps(delta, ensure_ascii=False))
    delta_err, _ = lint_payload(delta_copy, prev_data=prev)
    if delta_err:
        raise ValueError("Delta payload is invalid: " + "; ".join(delta_err))
    delta = delta_copy

    if prev.get("graph_id") and delta.get("graph_id") and prev["graph_id"] != delta["graph_id"]:
        raise ValueError(f"graph_id mismatch: prev={prev['graph_id']} vs delta={delta['graph_id']}")
    if prev.get("slug") and delta.get("slug") and safe_slug(prev["slug"]) != safe_slug(delta["slug"]):
        raise ValueError(f"slug mismatch: prev={prev['slug']} vs delta={delta['slug']}")

    applied = list(prev.get("applied_deltas", []))
    digests = dict(prev.get("applied_delta_digests", {}))
    delta_id = delta["delta_id"]
    dig = _delta_digest(delta)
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
        raise ValueError(_unknown_id_msg("focus_id", focus_id, list(node_map.keys())))

    is_empty_terminal = bool(
        delta.get("terminal") is True
        and not delta.get("add_nodes")
        and not delta.get("add_edges")
        and not delta.get("add_closure_edges")
        and not delta.get("add_lanes")
    )
    new_round = cur_round if is_empty_terminal else (cur_round + 1)
    bfs_add: List[str] = []
    lane_groups: Dict[str, List[str]] = {}

    for raw_n in delta.get("add_nodes", []):
        nid = raw_n["id"]
        node_copy = {k: v for k, v in raw_n.items() if k not in ("axis", "lane_title")}
        node_copy.setdefault("parent_id", focus_id)
        node_copy["added_in_round"] = new_round
        if nid in node_map:
            existing_n = node_map[nid]
            for fld in ("label", "summary", "detail", "english", "source", "source_ref", "pin"):
                old_v = existing_n.get(fld)
                new_v = node_copy.get(fld)
                if new_v and old_v != new_v:
                    if fld == "pin" and not old_v:
                        existing_n["pin"] = new_v
                        continue
                    raise ValueError(
                        f"Conflicting node id '{nid}' on field '{fld}': {old_v!r} vs {new_v!r}"
                    )
                if old_v and fld in node_copy and new_v != old_v:
                    raise ValueError(
                        f"Conflicting node id '{nid}' on field '{fld}': {old_v!r} vs {new_v!r}"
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

    existing_edges_by_pair: Dict[Tuple[str, str], Dict[str, Any]] = {
        (e["source"], e["target"]): e for e in merged.get("edges", [])
    }
    for edge in delta.get("add_edges", []):
        if edge["source"] not in node_map:
            raise ValueError(_unknown_id_msg("add_edges source", edge["source"], list(node_map.keys())))
        if edge["target"] not in node_map:
            raise ValueError(_unknown_id_msg("add_edges target", edge["target"], list(node_map.keys())))
        pair_key = (edge["source"], edge["target"])
        if pair_key in existing_edges_by_pair:
            prev_e = existing_edges_by_pair[pair_key]
            if (
                prev_e.get("directed", True) != edge.get("directed", True)
                or prev_e.get("relation_type", "other") != edge.get("relation_type", "other")
                or (
                    edge.get("relation")
                    and prev_e.get("relation")
                    and prev_e.get("relation") != edge.get("relation")
                )
            ):
                raise ValueError(
                    f"Conflicting edge ({edge['source']} -> {edge['target']}): "
                    f"existing=({prev_e.get('relation', '')!r}, {prev_e.get('relation_type', 'other')!r}, {prev_e.get('directed', True)!r}) vs "
                    f"new=({edge.get('relation', '')!r}, {edge.get('relation_type', 'other')!r}, {edge.get('directed', True)!r})."
                )
        else:
            merged["edges"].append(edge)
            existing_edges_by_pair[pair_key] = edge

    existing_closures_by_pair: Dict[Tuple[str, str], Dict[str, Any]] = {
        (c["from"], c["to"]): c for c in merged.get("closure_edges", [])
    }
    for ce in delta.get("add_closure_edges", []):
        if ce["from"] not in node_map:
            raise ValueError(_unknown_id_msg("add_closure_edges from", ce["from"], list(node_map.keys())))
        if ce["to"] not in node_map:
            raise ValueError(_unknown_id_msg("add_closure_edges to", ce["to"], list(node_map.keys())))
        c_pair = (ce["from"], ce["to"])
        if c_pair in existing_closures_by_pair:
            prev_c = existing_closures_by_pair[c_pair]
            if prev_c.get("kind") != ce.get("kind") or (
                ce.get("label") and prev_c.get("label") and prev_c.get("label") != ce.get("label")
            ):
                raise ValueError(
                    f"Conflicting closure edge ({ce['from']} -> {ce['to']}): "
                    f"existing=({prev_c.get('kind')!r}, {prev_c.get('label')!r}) vs "
                    f"new=({ce.get('kind')!r}, {ce.get('label')!r})."
                )
        else:
            merged.setdefault("closure_edges", []).append(ce)
            existing_closures_by_pair[c_pair] = ce

    if not is_empty_terminal:
        focus_views = merged.setdefault("focus_views", {})
        fv = focus_views.setdefault(focus_id, {"bfs_ids": [], "lanes": []})
        for bid in bfs_add:
            if bid not in fv["bfs_ids"]:
                fv["bfs_ids"].append(bid)
        if delta.get("add_lanes"):
            for idx, aln in enumerate(delta["add_lanes"], 1):
                l_entry: Dict[str, Any] = {
                    "id": f"r{new_round}_lane_{idx}",
                    "title": aln.get("title", ""),
                    "anchor_id": aln.get("anchor_id", focus_id),
                    "node_ids": list(aln.get("node_ids", [])),
                }
                if aln.get("flat"):
                    l_entry["flat"] = True
                fv["lanes"].append(l_entry)
        else:
            for idx, (ltitle, nids) in enumerate(lane_groups.items(), 1):
                fv["lanes"].append(
                    {
                        "id": f"r{new_round}_lane_{idx}",
                        "title": ltitle,
                        "anchor_id": focus_id,
                        "node_ids": nids,
                    }
                )

    round_focuses = dict(merged.get("round_focuses") or {})
    round_focuses.setdefault("1", merged["root_id"])
    if not is_empty_terminal:
        round_focuses[str(new_round)] = focus_id
    merged["round_focuses"] = round_focuses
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
        for hi, h in enumerate(delta["next_hops"]):
            if h.get("node_id") not in node_map:
                raise ValueError(_unknown_id_msg(f"next_hops[{hi}] node_id", h.get("node_id"), list(node_map.keys())))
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
                "detail": n.get("detail", ""),
                "source_ref": n.get("source_ref", ""),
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
                if (_ln0.get("anchor_id") or fv_anchor) == fv_anchor and not _ln0.get("flat"):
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
                    l_copy: Dict[str, Any] = {
                        "id": ln["id"],
                        "title": f"{ln['title']}",
                        "anchor_id": ln.get("anchor_id") or fv_anchor,
                        "node_ids": new_nids,
                    }
                    if ln.get("flat"):
                        l_copy["flat"] = True
                    raw_lanes.append(l_copy)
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
    for e in edges:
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


def _resolve_edge(edges: List[Dict[str, Any]], a: str, b: str) -> Tuple[str, bool, bool, bool]:
    """Return (relation, directed, a_is_source, found) for the edge joining a and b."""
    for e in edges:
        if e["source"] == a and e["target"] == b:
            return e.get("relation", ""), e.get("directed", True), True, True
        if e["source"] == b and e["target"] == a:
            return e.get("relation", ""), e.get("directed", True), False, True
    return "", False, True, False


def _edge_between(edges: List[Dict[str, Any]], a: str, b: str) -> Tuple[str, bool, bool]:
    """Backward-compatible 3-tuple (relation, directed, a_is_source)."""
    rel, directed, fwd, found = _resolve_edge(edges, a, b)
    if not found:
        return "", True, True
    return rel, directed, fwd


I18N = {
    "zh": {
        "core": "核心概念", "focus": "当前聚焦", "related": "相关概念", "paths": "深入路径",
        "step": "第 {n} 步", "path_n": "路径 {n}", "shared": "与路径 {n} 共用", "unverified": "待核验",
        "new": "新增", "figure": "原图", "closure": "回扣与交汇", "closure_chip": "回扣 {n}",
        "from": "从「{x}」展开", "more": "还有 {n} 层", "crumb": "学习路径", "hidden": "另有 {n} 个节点见完整图谱",
        "analogy": "类比", "limit": "边界", "other_nodes": "其他节点", "src_loc": "原图位置",
        "all_nodes": "全部节点详情索引（{n} 个节点，无脚本亦可逐项阅读）", "relations": "关联关系",
    },
    "en": {
        "core": "Core concept", "focus": "Now exploring", "related": "Related ideas", "paths": "Deeper paths",
        "step": "Step {n}", "path_n": "Path {n}", "shared": "Shared with path {n}", "unverified": "Unverified",
        "new": "New", "figure": "From figure", "closure": "Loop-backs & crossings", "closure_chip": "Loop {n}",
        "from": "From \u201c{x}\u201d", "more": "{n} more", "crumb": "Your path", "hidden": "{n} more nodes in full map",
        "analogy": "Analogy", "limit": "Limit", "other_nodes": "Other nodes", "src_loc": "Figure location",
        "all_nodes": "All node details ({n} nodes — readable without JavaScript)", "relations": "Connections",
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
        ".bgt .node-a{text-decoration:none;outline:none}\n"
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
        ".bgt .edge.is-dim,.bgt .rail.is-dim,.bgt .edge-pill.is-dim{opacity:.22}\n"
        ".bgt .node.is-dim .card{stroke-opacity:.4;filter:none}\n"
        ".bgt .node.is-dim .hero{filter:none}\n"
        ".bgt .edge.is-round-dim,.bgt .rail.is-round-dim,.bgt .edge-pill.is-round-dim,.bgt .clo-row.is-round-dim{opacity:.18}\n"
        ".bgt .node.is-round-dim{opacity:.42}\n"
        ".bgt .node.is-round-dim.is-sel{opacity:1}\n"
        ".bgt .node.is-round-hit .card{stroke:var(--c0);stroke-width:2.3}\n"
        ".bgt .node.is-round-hit .hero{stroke:var(--c0);stroke-width:2.8}\n"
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
        if tx1 < cbox[0] + 1.5 or ty1 < cbox[1] + 0.5 or tx2 > cbox[2] - 1.5 or ty2 > cbox[3] - 0.5:
            errors.append(
                f"Text overflow in {tlbl}: text [{tx1:.1f},{ty1:.1f},{tx2:.1f},{ty2:.1f}] vs box {tuple(round(v, 1) for v in cbox)}"
            )
        elif tx1 < cbox[0] + 3.0 or ty1 < cbox[1] + 1.5 or tx2 > cbox[2] - 3.0 or ty2 > cbox[3] - 1.5:
            warnings.append(f"Tight text margin in {tlbl}")

    return errors, warnings


def render_svg_and_layout(
    data: Dict[str, Any],
    compact: bool = False,
    focus_override: Optional[str] = None,
    overview: bool = False,
    badge_round: Optional[int] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Compute a collision-free layout and emit a self-contained, theme-aware SVG."""
    lang = data.get("language", "zh")
    T = I18N.get(lang, I18N["zh"])
    cur_round = int(data.get("round", 1))
    eff_badge_round = cur_round if badge_round is None else int(badge_round)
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

    def chips_for(nid: str, kind: str, lane_idx: Optional[int]) -> List[Tuple[str, str]]:
        node = node_map[nid]
        out: List[Tuple[str, str]] = []
        if eff_badge_round > 1 and int(node.get("added_in_round", 1)) == eff_badge_round:
            out.append((T["new"], "new"))
        src_ref = str(node.get("source_ref") or "").strip()
        if src_ref:
            prefix = f"{T['figure']}: " if node.get("source") == "figure" else ""
            out.append((prefix + src_ref, "plain"))
        elif node.get("source") == "figure":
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
        chip_text_budget = max(24.0, max_w - 16.0)
        for raw_text, kind in chips:
            text = short_text(raw_text, chip_text_budget, 10.5, bold=True)
            w = measure_text_px(text, 10.5, bold=True) + 14
            if x + w > max_w and x > 0:
                row += 1
                x = 0.0
            placed.append((text, kind, x, row))
            x += w + 5
        return placed, (row + 1 if placed else 0)

    def measure_card(
        nid: str,
        w: int,
        kind: str,
        lane_idx: Optional[int] = None,
        step_no: int = 0,
        extra_chip: str = "",
    ) -> Dict[str, Any]:
        node = node_map[nid]
        off = 30 if kind == "step" else (6 if kind == "rel" else 0)
        title_w = w - 2 * pad - off
        t_lines = wrap_text(node["label"], title_w, f_title, max_lines=3, bold=True)
        title_h = max(len(t_lines) * f_title * LH, 20 if kind == "step" else 0)
        s_lines: List[str] = []
        if sum_lines_max:
            s_lines = _fit_lines(
                node["summary"],
                w - 2 * pad - (6 if kind == "rel" else 0),
                f_sum,
                sum_lines_max if kind == "step" else 2,
                5,
            )
        chip_list = chips_for(nid, kind, lane_idx)
        if extra_chip:
            chip_list = [(short_text(extra_chip, w - 2 * pad - 16, 10.5, bold=True), "plain")] + chip_list
        chips, chip_rows = flow_chips(chip_list, w - 2 * pad)
        h = pad + title_h
        if s_lines:
            h += 6 + len(s_lines) * f_sum * 1.45
        if chip_rows:
            h += 8 + chip_rows * 18 + (chip_rows - 1) * 4
        h += pad
        return {
            "id": nid,
            "kind": kind,
            "w": w,
            "h": int(round(h)),
            "t_lines": t_lines,
            "title_h": title_h,
            "s_lines": s_lines,
            "chips": chips,
            "chip_rows": chip_rows,
            "lane": lane_idx,
            "step_no": step_no,
            "off": off,
        }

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
            ana += (
                f"（{T['limit']}：{hero_node['analogy_limit']}）"
                if lang != "en"
                else f" ({T['limit']}: {hero_node['analogy_limit']})"
            )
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
    eyebrow_reserve = 18.0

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
    node_ctx: Dict[str, Dict[str, Any]] = {}
    visible: List[str] = []
    card_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    pill_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    top_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    text_checks: List[Tuple[str, float, float, float, float, Tuple[float, float, float, float]]] = []

    def txt(x: float, y: float, s: str, size: float, cls: str = "ink", anchor: str = "start", extra: str = "") -> str:
        return (
            f'<text x="{_fmt(x)}" y="{_fmt(y)}" font-size="{size}" class="{cls}" '
            f'text-anchor="{anchor}"{extra}>{esc(s)}</text>'
        )

    def rec_text(
        label: str,
        x: float,
        y_base: float,
        s: str,
        size: float,
        anchor: str,
        bold: bool,
        cbox: Tuple[float, float, float, float],
    ) -> None:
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
        rec_text(f"pill:{fr}->{to}", cx, cy + 4, s, f_rel, "middle", True, pbox)
        cls = "pill lane" if lane_cls else "pill"
        tcls = "act b" if lane_cls else "mut b"
        return (
            f'<g class="edge-pill {lane_cls}" data-from="{esc(fr)}" data-to="{esc(to)}">'
            f'<rect class="{cls}" x="{_fmt(pbox[0])}" y="{_fmt(pbox[1])}" width="{_fmt(pw)}" height="20" rx="10"/>'
            + txt(cx, cy + 4, s, f_rel, tcls, "middle")
            + "</g>"
        )

    def draw_chips(
        nid: str,
        x0: float,
        y0: float,
        chips: List[Tuple[str, str, float, int]],
        cbox: Tuple[float, float, float, float],
    ) -> str:
        out = []
        for ci, (text, kind, cx, row) in enumerate(chips):
            w = measure_text_px(text, 10.5, bold=True) + 14
            cy = y0 + row * 22
            rbox = (x0 + cx, cy, x0 + cx + w, cy + 18)
            rect_cls = {"new": "chip new", "warn": "chip warn", "clo": "chip clo"}.get(kind, "chip")
            t_cls = {"new": "onac b", "warn": "chip-t warn b", "clo": "chip-t clo b"}.get(kind, "chip-t b")
            out.append(
                f'<rect class="{rect_cls}" x="{_fmt(rbox[0])}" y="{_fmt(rbox[1])}" width="{_fmt(w)}" height="18" rx="9"/>'
            )
            out.append(txt(x0 + cx + w / 2, cy + 12.5, text, 10.5, t_cls, "middle"))
            rec_text(f"chip:{nid}:{ci}", x0 + cx + w / 2, cy + 12.5, text, 10.5, "middle", True, rbox)
            rec_text(f"card-chip:{nid}:{ci}", x0 + cx + w / 2, cy + 12.5, text, 10.5, "middle", True, cbox)
        return "".join(out)

    def draw_card(m: Dict[str, Any], x: float, y: float, ac: Optional[int]) -> None:
        nid, w, h, kind = m["id"], m["w"], m["h"], m["kind"]
        node = node_map[nid]
        cbox = (x, y, x + w, y + h)
        card_boxes.append((nid, cbox))
        tip = f"{node['label']}\n{node['summary']}"
        if node.get("source_ref"):
            tip += f"\n[{T['src_loc']}] {node['source_ref']}"
        if node.get("unverified_claims"):
            tip += "\n[" + T["unverified"] + "] " + "; ".join(node["unverified_claims"])
        acls = f" ac{ac}" if ac is not None else ""
        n_rnd = int(node.get("added_in_round", 1))
        g = [
            f'<a href="#nd-{esc(nid)}" class="node-a" tabindex="-1">',
            f'<g class="node{acls}" data-id="{esc(nid)}" data-round="{n_rnd}" tabindex="0" role="button" aria-label="{esc(node["label"])}">',
            f"<title>{esc(tip)}</title>",
        ]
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
            g.append(draw_chips(nid, x + pad, cy + 8, m["chips"], cbox))
        g.append("</g></a>")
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
        if hidden_count and compact:
            hidden_str = short_text(hidden_str, cw * 0.34, 11.5)
        hidden_w = (measure_text_px(hidden_str, 11.5) + 18) if hidden_count else 0.0
        avail = max(80.0, cw + M - x - hidden_w)
        crumb_cap_px = 170.0

        def crumb_widths(items: List[str], cap_px: float) -> List[float]:
            return [measure_text_px(short_text(s, cap_px, 12, bold=True), 12, bold=True) + 22 for s in items]

        items = crumbs[:]
        while sum(crumb_widths(items, crumb_cap_px)) + 16 * (len(items) - 1) > avail and len(items) > 2:
            if len(items) > 3 and "…" not in items:
                items = [items[0], "…"] + items[-2:]
            elif "…" in items and len(items) > 3:
                items.pop(2)
            else:
                items = [items[0], items[-1]]

        # Dynamic per-crumb budget when <= 2 items still exceed avail (prevents compact 2-crumb collision).
        if sum(crumb_widths(items, crumb_cap_px)) + 16 * (len(items) - 1) > avail:
            dots_cnt = sum(1 for it in items if it == "…")
            text_cnt = max(1, len(items) - dots_cnt)
            dots_w = dots_cnt * (measure_text_px("…", 12, bold=True) + 22)
            fixed_pad = 22 * text_cnt + 16 * max(0, len(items) - 1) + dots_w
            crumb_cap_px = max(28.0, (avail - fixed_pad) / text_cnt - 2.0)

        layers["top"].append(txt(M, y + 17.5, label_t, 11.5, "mut b"))
        for ci, s in enumerate(items):
            s2 = short_text(s, crumb_cap_px, 12, bold=True)
            w = measure_text_px(s2, 12, bold=True) + 22
            last = ci == len(items) - 1
            c_rect = (x, y + 3, x + w, y + 27)
            top_boxes.append((f"crumb:{ci}", c_rect))
            layers["top"].append(
                f'<rect class="crumb{" last" if last else ""}" x="{_fmt(x)}" y="{_fmt(y + 3)}" width="{_fmt(w)}" height="24" rx="12"/>'
            )
            layers["top"].append(txt(x + w / 2, y + 19, s2, 12, "onac b" if last else "ink b", "middle"))
            rec_text(f"crumb:{ci}:txt", x + w / 2, y + 19, s2, 12, "middle", True, c_rect)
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

    left_req_h = (stack_h(left_ms) + eyebrow_reserve) if left_ms else 0.0
    right_req_h = (stack_h(right_ms) + eyebrow_reserve) if right_ms else 0.0
    row_h = max(float(hero_h), left_req_h, right_req_h)
    hero_y = y + (row_h - hero_h) / 2
    hero_cy = hero_y + hero_h / 2

    # hero card
    hbox = (hero_x, hero_y, hero_x + hero_w, hero_y + hero_h)
    card_boxes.append((anchor_id, hbox))
    hero_tip = hero_node["label"] + "\n" + hero_node["summary"]
    if hero_node.get("source_ref"):
        hero_tip += f"\n[{T['src_loc']}] {hero_node['source_ref']}"
    hero_rnd = int(hero_node.get("added_in_round", 1))
    hg = [
        f'<a href="#nd-{esc(anchor_id)}" class="node-a" tabindex="-1">',
        f'<g class="node" data-id="{esc(anchor_id)}" data-round="{hero_rnd}" tabindex="0" role="button" aria-label="{esc(hero_node["label"])}">',
        f"<title>{esc(hero_tip)}</title>",
        f'<rect class="hero" x="{_fmt(hero_x)}" y="{_fmt(hero_y)}" width="{hero_w}" height="{hero_h}" rx="20" filter="url(#sh)"/>',
    ]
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
        for ci, (text, kind, cx, row) in enumerate(hero_chips):
            w = measure_text_px(text, 10.5, bold=True) + 14
            cyy = hy + row * 22
            rbox = (hx0 + cx, cyy, hx0 + cx + w, cyy + 18)
            if kind == "new":
                hg.append(f'<rect class="chip new" x="{_fmt(rbox[0])}" y="{_fmt(cyy)}" width="{_fmt(w)}" height="18" rx="9"/>')
                hg.append(txt(hx0 + cx + w / 2, cyy + 12.5, text, 10.5, "onac b", "middle"))
            else:
                hg.append(
                    f'<rect x="{_fmt(rbox[0])}" y="{_fmt(cyy)}" width="{_fmt(w)}" height="18" rx="9" fill="none" stroke="#BCC6DD" stroke-width="1"/>'
                )
                hg.append(txt(hx0 + cx + w / 2, cyy + 12.5, text, 10.5, "hero-s b", "middle"))
            rec_text(f"hero-chip:{anchor_id}:{ci}", hx0 + cx + w / 2, cyy + 12.5, text, 10.5, "middle", True, rbox)
            rec_text(f"hero-card-chip:{anchor_id}:{ci}", hx0 + cx + w / 2, cyy + 12.5, text, 10.5, "middle", True, hbox)
    hg.append("</g></a>")
    layers["card"].append("".join(hg))
    visible.append(anchor_id)
    node_ctx[anchor_id] = {"role": "focus" if (cur_round > 1 and anchor_id != data.get("root_id")) else "core"}

    # related stacks
    stack_bottom_max = hero_y + hero_h

    def place_stack(ms: List[Dict[str, Any]], is_left: bool) -> None:
        nonlocal stack_bottom_max
        if not ms:
            return
        total = stack_h(ms)
        ideal_cy = hero_y + (hero_h - total) / 2
        cy = max(y + eyebrow_reserve, ideal_cy)
        x = bx0 if is_left else (hero_x + hero_w + gap)
        eyebrow_x = x
        eyebrow_w = measure_text_px(T["related"], 11.5, bold=True) + 6
        eyebrow_box = (eyebrow_x, cy - 20, eyebrow_x + eyebrow_w, cy - 3)
        top_boxes.append((f"related-hdr-{'L' if is_left else 'R'}", eyebrow_box))
        layers["top"].append(txt(eyebrow_x + 2, cy - 7, T["related"], 11.5, "mut b", extra=' letter-spacing="0.6"'))
        edge_x = hero_x if is_left else hero_x + hero_w
        bus_x = (hero_x - 24) if is_left else (hero_x + hero_w + 24)
        for m in ms:
            nid = m["id"]
            draw_card(m, x, cy, None)
            ccy = cy + m["h"] / 2
            rel_direct, dir_direct, fwd_direct, found_direct = _resolve_edge(edges, anchor_id, nid)
            if found_direct:
                rel, directed, forward = rel_direct, dir_direct, fwd_direct
            else:
                rel, directed, forward = rel_meta.get(nid, ("", False, True))
            card_edge = (x + rel_w) if is_left else x
            if not found_direct:
                d = _elbow_path(edge_x, hero_cy, bus_x, card_edge, ccy)
                layers["edge"].append(
                    f'<path class="edge" stroke-dasharray="4 4" data-from="{esc(anchor_id)}" data-to="{esc(nid)}" d="{d}"/>'
                )
            elif forward or not directed:
                d = _elbow_path(edge_x, hero_cy, bus_x, card_edge, ccy)
                mk = ' marker-end="url(#mk-edge)"' if directed else ""
                layers["edge"].append(f'<path class="edge" data-from="{esc(anchor_id)}" data-to="{esc(nid)}" d="{d}"{mk}/>')
            else:
                d = _elbow_path(card_edge, ccy, bus_x, edge_x, hero_cy)
                layers["edge"].append(
                    f'<path class="edge" data-from="{esc(nid)}" data-to="{esc(anchor_id)}" d="{d}" marker-end="url(#mk-edge)"/>'
                )
            if found_direct and not directed:
                layers["edge"].append(f'<circle class="mk-edge" cx="{_fmt(edge_x)}" cy="{_fmt(hero_cy)}" r="3.2"/>')
                layers["edge"].append(f'<circle class="mk-edge" cx="{_fmt(card_edge)}" cy="{_fmt(ccy)}" r="3.2"/>')
            if found_direct and rel:
                stub_mid = (bus_x + card_edge) / 2
                layers["pill"].append(pill(stub_mid, ccy, rel, anchor_id, nid))
            node_ctx[nid] = {"role": "related", "relation": rel if found_direct else ""}
            cy += m["h"] + stack_gap
        stack_bottom_max = max(stack_bottom_max, cy - stack_gap)

    place_stack(left_ms, True)
    place_stack(right_ms, False)
    y = max(y + row_h, stack_bottom_max)

    # lanes
    lane_bottom = y
    if lanes:
        y_bus = y + 36
        y_panel = y_bus + 28
        lane_x0 = M + (cw - lanes_total) / 2
        lane_ms: List[List[Dict[str, Any]]] = []
        hdr_hs: List[float] = []
        hdr_lines: List[List[str]] = []
        has_any_step0_rel = False
        for li, ln in enumerate(lanes):
            ln_anchor = ln.get("anchor_id") or anchor_id
            title = _strip_path_prefix(ln.get("title", "")) or T["path_n"].format(n=li + 1)
            tl = wrap_text(title, step_w - 34, 13.5, max_lines=2, bold=True)
            hdr_lines.append(tl)
            hdr_hs.append(len(tl) * 13.5 * 1.3 + (15 if ln_anchor != anchor_id else 0))
            if ln.get("flat"):
                ms = [
                    measure_card(nid, step_w, "rel", li, 0, _resolve_edge(edges, ln_anchor, nid)[0])
                    for nid in ln.get("node_ids", [])[:6]
                ]
            else:
                nids_slice = ln.get("node_ids", [])[:max_depth]
                ms = [measure_card(nid, step_w, "step", li, di + 1) for di, nid in enumerate(nids_slice)]
                if nids_slice:
                    r0, _, _, f0 = _resolve_edge(edges, ln_anchor, nids_slice[0])
                    if f0 and r0:
                        has_any_step0_rel = True
            lane_ms.append(ms)
        hdr_h = max(hdr_hs) + 2 * 12
        rail_gap = 40 if not compact else 32
        step0_gap = rail_gap if has_any_step0_rel else 16
        gaps = [14 if ln.get("flat") else rail_gap for ln in lanes]
        panel_inner = [sum(m["h"] for m in ms) + g * max(0, len(ms) - 1) for ms, g in zip(lane_ms, gaps)]
        has_more = [
            ln.get("_full_len", len(ln.get("node_ids", []))) > len(ms) and not ln.get("flat")
            for ln, ms in zip(lanes, lane_ms)
        ]
        body_h = max(panel_inner) + (26 if any(has_more) else 0)
        panel_h = hdr_h + step0_gap + body_h + lane_pad

        trunk_x = hero_cx
        centers = [lane_x0 + li * (lane_w + lane_gap) + lane_w / 2 for li in range(n_lanes)]
        layers["edge"].append(f'<path class="edge" d="M {_fmt(trunk_x)} {_fmt(hero_y + hero_h)} L {_fmt(trunk_x)} {_fmt(y_bus)}"/>')
        if len(centers) > 1 or abs(centers[0] - trunk_x) > 1:
            xs = centers + [trunk_x]
            layers["edge"].append(f'<path class="edge" d="M {_fmt(min(xs))} {_fmt(y_bus)} L {_fmt(max(xs))} {_fmt(y_bus)}"/>')
        for li, cx in enumerate(centers):
            ln = lanes[li]
            ln_anchor = ln.get("anchor_id") or anchor_id
            first_nids = ln.get("node_ids", [])
            if ln_anchor != anchor_id:
                # Overview sub-lane anchored on a non-root node: neutral dashed grouping drop, NO false root causal edge.
                layers["edge"].append(
                    f'<path class="edge" stroke-dasharray="4 4" d="M {_fmt(cx)} {_fmt(y_bus)} L {_fmt(cx)} {_fmt(y_panel)}"/>'
                )
            elif first_nids:
                first_id = first_nids[0]
                _, dir0, fwd0, fnd0 = _resolve_edge(edges, anchor_id, first_id)
                if not fnd0:
                    layers["edge"].append(
                        f'<path class="edge" stroke-dasharray="4 4" d="M {_fmt(cx)} {_fmt(y_bus)} L {_fmt(cx)} {_fmt(y_panel)}"/>'
                    )
                elif not dir0:
                    layers["edge"].append(
                        f'<path class="edge" data-from="{esc(anchor_id)}" data-to="{esc(first_id)}" '
                        f'd="M {_fmt(cx)} {_fmt(y_bus)} L {_fmt(cx)} {_fmt(y_panel)}"/>'
                    )
                elif fwd0:
                    layers["edge"].append(
                        f'<path class="edge" data-from="{esc(anchor_id)}" data-to="{esc(first_id)}" '
                        f'd="M {_fmt(cx)} {_fmt(y_bus)} L {_fmt(cx)} {_fmt(y_panel)}" marker-end="url(#mk-edge)"/>'
                    )
                else:
                    layers["edge"].append(
                        f'<path class="edge" data-from="{esc(first_id)}" data-to="{esc(anchor_id)}" '
                        f'd="M {_fmt(cx)} {_fmt(y_bus)} L {_fmt(cx)} {_fmt(y_panel)}" marker-start="url(#mkr-edge)"/>'
                    )
            else:
                layers["edge"].append(f'<path class="edge" d="M {_fmt(cx)} {_fmt(y_bus)} L {_fmt(cx)} {_fmt(y_panel)}"/>')

        paths_pw = measure_text_px(T["paths"], f_rel, True) + 20
        p_hdr_box = (trunk_x - paths_pw / 2, y_bus - 26, trunk_x + paths_pw / 2, y_bus - 6)
        pill_boxes.append(("paths-header", p_hdr_box))
        rec_text("pill:paths-header", trunk_x, y_bus - 12, T["paths"], f_rel, "middle", True, p_hdr_box)
        layers["pill"].append(
            f'<g><rect class="pill" x="{_fmt(p_hdr_box[0])}" y="{_fmt(p_hdr_box[1])}" '
            f'width="{_fmt(paths_pw)}" height="20" rx="10"/>'
            + txt(trunk_x, y_bus - 12, T["paths"], f_rel, "mut b", "middle")
            + "</g>"
        )

        for li, ln in enumerate(lanes):
            ac = li % LANE_COUNT_ACCENTS
            ln_anchor = ln.get("anchor_id") or anchor_id
            px = lane_x0 + li * (lane_w + lane_gap)
            cxl = px + lane_w / 2
            hdr_box = (px, y_panel, px + lane_w, y_panel + hdr_h)
            g = [
                f'<g class="ac{ac}">',
                f'<rect class="panel" x="{_fmt(px)}" y="{_fmt(y_panel)}" width="{lane_w}" height="{_fmt(panel_h)}" rx="18"/>',
                f'<circle class="acf" cx="{_fmt(px + lane_pad + 11)}" cy="{_fmt(y_panel + 12 + 11)}" r="11"/>',
                txt(px + lane_pad + 11, y_panel + 12 + 15.3, str(li + 1), 12.5, "onac b", "middle"),
            ]
            ty = y_panel + 12 + 13.5
            for line in hdr_lines[li]:
                g.append(txt(px + lane_pad + 30, ty, line, 13.5, "ink b"))
                rec_text(f"lane:{li}:title", px + lane_pad + 30, ty, line, 13.5, "start", True, hdr_box)
                ty += 13.5 * 1.3
            if ln_anchor != anchor_id and ln_anchor in node_map:
                sub = short_text(T["from"].format(x=node_map[ln_anchor]["label"]), step_w - 34, 11)
                g.append(txt(px + lane_pad + 30, ty + 0.5, sub, 11, "mut"))
                rec_text(f"lane:{li}:sub", px + lane_pad + 30, ty + 0.5, sub, 11, "start", False, hdr_box)
            g.append("</g>")
            layers["panel"].append("".join(g))

            cy = y_panel + hdr_h + step0_gap
            ms = lane_ms[li]
            prev_bottom = y_panel + hdr_h
            prev_id = ln_anchor
            if ln.get("flat"):
                cy_flat = y_panel + hdr_h + 16
                for m in ms:
                    draw_card(m, px + lane_pad, cy_flat, ac)
                    rel = _resolve_edge(edges, ln_anchor, m["id"])[0]
                    node_ctx.setdefault(m["id"], {"role": "related", "relation": rel})
                    cy_flat += m["h"] + 14
                continue
            for di, m in enumerate(ms):
                cx0 = px + lane_pad
                rel, directed, forward, found = _resolve_edge(edges, prev_id, m["id"])
                if not found:
                    layers["edge"].append(
                        f'<g class="ac{ac}"><path class="rail" stroke-dasharray="4 4" '
                        f'd="M {_fmt(cxl)} {_fmt(prev_bottom)} L {_fmt(cxl)} {_fmt(cy)}"/></g>'
                    )
                elif not directed:
                    layers["edge"].append(
                        f'<g class="ac{ac}"><path class="rail" data-from="{esc(prev_id)}" data-to="{esc(m["id"])}" '
                        f'd="M {_fmt(cxl)} {_fmt(prev_bottom)} L {_fmt(cxl)} {_fmt(cy)}"/></g>'
                    )
                elif forward:
                    layers["edge"].append(
                        f'<g class="ac{ac}"><path class="rail" data-from="{esc(prev_id)}" data-to="{esc(m["id"])}" '
                        f'd="M {_fmt(cxl)} {_fmt(prev_bottom)} L {_fmt(cxl)} {_fmt(cy)}" marker-end="url(#mk{ac})"/></g>'
                    )
                else:
                    layers["edge"].append(
                        f'<g class="ac{ac}"><path class="rail" data-from="{esc(m["id"])}" data-to="{esc(prev_id)}" '
                        f'd="M {_fmt(cxl)} {_fmt(prev_bottom)} L {_fmt(cxl)} {_fmt(cy)}" marker-start="url(#mkr{ac})"/></g>'
                    )
                if found and rel:
                    d_from, d_to = (prev_id, m["id"]) if (forward or not directed) else (m["id"], prev_id)
                    layers["pill"].append(
                        f'<g class="ac{ac}">' + pill(cxl, (prev_bottom + cy) / 2, rel, d_from, d_to, "lane") + "</g>"
                    )
                draw_card(m, cx0, cy, ac)
                node_ctx.setdefault(
                    m["id"],
                    {
                        "role": "step",
                        "lane": li + 1,
                        "step": di + 1,
                        "lane_title": _strip_path_prefix(ln.get("title", "")),
                    },
                )
                prev_bottom = cy + m["h"]
                prev_id = m["id"]
                cy += m["h"] + rail_gap
            if has_more[li] and ms:
                extra = ln.get("_full_len", len(ln.get("node_ids", []))) - len(ms)
                layers["edge"].append(txt(cxl, prev_bottom + 18, T["more"].format(n=extra), 11, "mut", "middle"))
        lane_bottom = y_panel + panel_h
    y = lane_bottom

    # closures legend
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
        clo_box = (float(M), y, float(M + cw), y + pnl_h)
        layers["panel"].append(
            f'<rect x="{_fmt(M)}" y="{_fmt(y)}" width="{_fmt(cw)}" height="{_fmt(pnl_h)}" rx="16" '
            f'fill="var(--clo)" fill-opacity=".06" stroke="var(--clo)" stroke-opacity=".35" stroke-width="1.2"/>'
        )
        layers["panel"].append(txt(M + 18, y + 26, T["closure"], 13, "ink b"))
        ry = y + 16 + 22
        for idx, lines in rows:
            ce = closures[idx - 1]
            hh = len(lines) * 12.5 * 1.45 + 12
            layers["panel"].append(
                f'<g class="clo-row" data-from="{esc(ce["from"])}" data-to="{esc(ce["to"])}">'
                f'<rect class="clo-bg" x="{_fmt(M + 8)}" y="{_fmt(ry - 4)}" width="{_fmt(cw - 16)}" height="{_fmt(hh - 2)}" rx="8" fill="none"/>'
                f'<circle class="clo-dot" cx="{_fmt(M + 26)}" cy="{_fmt(ry + 10)}" r="9"/>'
                + txt(M + 26, ry + 14, str(idx), 11, "onac b", "middle")
            )
            ly = ry + 13
            for ln_ in lines:
                layers["panel"].append(txt(M + 46, ly, ln_, 12.5, "ink"))
                rec_text(f"clo:{idx}", M + 46, ly, ln_, 12.5, "start", False, clo_box)
                ly += 12.5 * 1.45
            layers["panel"].append("</g>")
            ry += hh
        y += pnl_h

    canvas_h = int(y + M)
    geo_errors, geo_warnings = _check_layout_geometry(
        card_boxes, pill_boxes, top_boxes, text_checks, canvas_w, canvas_h
    )

    defs = (
        '<defs><filter id="sh" x="-10%" y="-10%" width="120%" height="130%">'
        '<feDropShadow dx="0" dy="1.5" stdDeviation="2.2" flood-color="#1B2433" flood-opacity="0.10"/></filter>'
        + "".join(
            f'<marker id="mk{k}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto">'
            f'<path class="mk{k}" d="M 0.5 1.5 L 9.5 5 L 0.5 8.5 z"/></marker>'
            f'<marker id="mkr{k}" viewBox="0 0 10 10" refX="1.5" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto">'
            f'<path class="mk{k}" d="M 9.5 1.5 L 0.5 5 L 9.5 8.5 z"/></marker>'
            for k in range(4)
        )
        + '<marker id="mk-edge" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto">'
        '<path class="mk-edge" d="M 0.5 1.5 L 9.5 5 L 0.5 8.5 z"/></marker>'
        '<marker id="mkr-edge" viewBox="0 0 10 10" refX="1.5" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto">'
        '<path class="mk-edge" d="M 9.5 1.5 L 0.5 5 L 9.5 8.5 z"/></marker></defs>'
    )
    font = "-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB','Microsoft YaHei','Noto Sans SC','Segoe UI',sans-serif"
    svg_doc = (
        f'<svg class="bgt" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {canvas_w} {canvas_h}" width="100%" '
        f'role="group" aria-label="{esc(hero_node["label"])}" '
        f'style="max-width:{canvas_w}px;height:auto;display:block;font-family:{font};">\n'
        f"<style>{SVG_STYLE}</style>\n{defs}\n"
        f'<rect class="paper" x="0.5" y="0.5" width="{canvas_w - 1}" height="{canvas_h - 1}" rx="22"/>\n'
        + "\n".join(layers["top"])
        + "\n"
        + "\n".join(layers["panel"])
        + "\n"
        + "\n".join(layers["edge"])
        + "\n"
        + "\n".join(layers["pill"])
        + "\n"
        + "\n".join(layers["card"])
        + "\n</svg>"
    )

    new_ids = [n["id"] for n in data["nodes"] if cur_round > 1 and int(n.get("added_in_round", 1)) == cur_round]
    meta = {
        "canvas_w": canvas_w,
        "canvas_h": canvas_h,
        "anchor_id": anchor_id,
        "visible_node_ids": visible,
        "overflow_nodes": overflow_nodes,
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


def _node_edge_summaries(nid: str, node_map: Dict[str, Dict[str, Any]], edges: List[Dict[str, Any]], lang: str) -> List[str]:
    out: List[str] = []
    for e in edges:
        src, dst = e.get("source", ""), e.get("target", "")
        if src != nid and dst != nid:
            continue
        rel = e.get("relation", "")
        directed = e.get("directed", True)
        other_id = dst if src == nid else src
        other_lbl = node_map.get(other_id, {}).get("label", other_id)
        if not directed:
            arrow = "↔"
        elif src == nid:
            arrow = "→"
        else:
            arrow = "←"
        rel_part = f"（{rel}）" if (rel and lang != "en") else (f" ({rel})" if rel else "")
        out.append(f"{arrow} {other_lbl}{rel_part}")
    return out


def _synthesize_contextual_prompt(
    nid: str,
    node: Dict[str, Any],
    node_map: Dict[str, Dict[str, Any]],
    edges: List[Dict[str, Any]],
    ctx: Dict[str, Any],
    lang: str,
) -> str:
    """Synthesize a graph-grounded follow-up question from actual incident edges and lane context."""
    lbl = node["label"]
    incident: List[Tuple[str, str, bool, bool]] = []
    for e in edges:
        src, dst = e.get("source", ""), e.get("target", "")
        if src == nid and dst in node_map:
            incident.append((node_map[dst]["label"], e.get("relation", ""), e.get("directed", True), True))
        elif dst == nid and src in node_map:
            incident.append((node_map[src]["label"], e.get("relation", ""), e.get("directed", True), False))

    lane_title = ctx.get("lane_title", "")
    if lang == "en":
        if lane_title and incident:
            nbr, rel, _, _ = incident[0]
            rel_s = f" ({rel} with “{nbr}”)" if rel else f" (linked to “{nbr}”)"
            return f"In path “{lane_title}”, unpack “{lbl}”{rel_s}: what are its mechanism, preconditions, and failure boundaries?"
        if incident:
            nbr, rel, _, _ = incident[0]
            rel_s = f" via “{rel}”" if rel else ""
            return f"Starting from the link between “{lbl}” and “{nbr}”{rel_s}, explain how “{lbl}” works and where it breaks down."
        return f"Unpack the core mechanism, key assumptions, and concrete counterexamples of “{lbl}”."

    if lane_title and incident:
        nbr, rel, _, _ = incident[0]
        rel_s = f"（与「{nbr}」：{rel}）" if rel else f"（关联「{nbr}」）"
        return f"沿着「{lane_title}」展开「{lbl}」{rel_s}：它的具体机理、成立前提与失效边界是什么？"
    if incident:
        nbr, rel, _, _ = incident[0]
        rel_s = f"「{rel}」" if rel else "关联"
        return f"结合「{lbl}」与「{nbr}」的{rel_s}关系，具体展开「{lbl}」的作用机制与适用条件。"
    return f"围绕核心概念「{lbl}」，进一步拆解其关键机理、隐含前提与典型边界反例。"


HTML_CSS = f"""
:root{{--onaccent:{THEME_PALETTES['light']['onac']};--paper:{THEME_PALETTES['light']['paper']};--card:{THEME_PALETTES['light']['card']};--ink:{THEME_PALETTES['light']['ink']};--muted:{THEME_PALETTES['light']['muted']};--line:{THEME_PALETTES['light']['line']};--accent:{THEME_PALETTES['light']['c0']};--clo:{THEME_PALETTES['light']['clo']};--warn:{THEME_PALETTES['light']['warn']}}}
@media (prefers-color-scheme:dark){{:root{{--onaccent:{THEME_PALETTES['dark']['onac']};--paper:{THEME_PALETTES['dark']['paper']};--card:{THEME_PALETTES['dark']['card']};--ink:{THEME_PALETTES['dark']['ink']};--muted:{THEME_PALETTES['dark']['muted']};--line:{THEME_PALETTES['dark']['line']};--accent:{THEME_PALETTES['dark']['c0']};--clo:{THEME_PALETTES['dark']['clo']};--warn:{THEME_PALETTES['dark']['warn']}}}}}
*{{box-sizing:border-box}}[hidden]{{display:none!important}}
html,body{{margin:0;background:var(--paper);color:var(--ink)}}
body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC","Segoe UI",sans-serif;font-size:14px;line-height:1.55;-webkit-font-smoothing:antialiased}}
.page{{margin:0 auto;padding:22px 20px 32px}}
.top{{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;margin:0 auto 14px}}
.kicker{{font-size:12px;letter-spacing:.08em;color:var(--muted);font-weight:600}}
h1{{margin:2px 0 0;font-size:24px;line-height:1.25;font-weight:700;letter-spacing:-.01em}}
.q{{margin:4px 0 0;color:var(--muted);font-size:13px}}
.top-ctrl{{display:flex;align-items:center;gap:8px;flex-wrap:wrap}}
.act-bar{{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap}}
.act-btn{{padding:6px 12px;border:1px solid var(--line);border-radius:999px;background:var(--card);color:var(--ink);font:inherit;font-size:12.5px;font-weight:600;cursor:pointer;white-space:nowrap;transition:border-color .15s,color .15s}}
.act-btn:hover,.act-btn:focus-visible{{border-color:var(--accent);color:var(--accent);outline:none}}
.rnd-bar{{margin:0 auto 12px;padding:7px 12px;border:1px solid var(--line);border-radius:14px;background:var(--card);display:flex;align-items:center;gap:6px;flex-wrap:wrap}}
.rnd-lbl{{font-size:12px;font-weight:700;color:var(--muted);margin-right:4px;letter-spacing:.04em}}
.rnd-pill{{padding:3px 11px;border:1px solid var(--line);border-radius:999px;background:var(--paper);color:var(--ink);font:inherit;font-size:12px;font-weight:600;cursor:pointer;transition:border-color .15s,background .15s,color .15s}}
.rnd-pill:hover,.rnd-pill:focus-visible{{border-color:var(--accent);outline:none}}
.rnd-pill.on{{background:var(--accent);border-color:var(--accent);color:var(--onaccent)}}
.more-item.is-round-dim,.nd-card.is-round-dim{{opacity:.45}}
.vr{{position:absolute;opacity:0;pointer-events:none}}
.seg{{display:inline-flex;gap:4px;padding:4px;border:1px solid var(--line);border-radius:999px;background:var(--card)}}
.seg label{{padding:6px 16px;border:1px solid transparent;border-radius:999px;font-size:13px;font-weight:600;color:var(--ink);cursor:pointer;user-select:none}}
.seg label:hover{{color:var(--accent)}}
.vr:focus-visible ~ .top .seg{{outline:2px solid var(--accent)}}
.stage{{margin:0 auto}}.view{{margin:0 auto}}
.src-fig{{margin:0 auto 14px;padding:14px 16px;background:var(--card);border:1px solid var(--line);border-radius:18px;display:grid;grid-template-columns:minmax(220px,1.1fr) minmax(220px,1fr);gap:16px;align-items:center}}
.src-fig.no-pins{{grid-template-columns:minmax(0,1fr)}}
.src-fig-wrap{{display:block;width:100%;min-width:0;padding:6px 0;text-align:center}}
.src-fig-stage{{position:relative;display:inline-block;max-width:100%;min-width:0;line-height:0;vertical-align:middle}}
.src-fig img{{display:block;max-width:100%;max-height:300px;width:auto;height:auto;margin:0;border-radius:10px;border:1px solid var(--line)}}
.fig-spot{{position:absolute;transform:translate(-50%,-50%);width:22px;height:22px;border-radius:999px;background:#1E2D4F;color:#FFFFFF;border:2px solid #FFFFFF;box-shadow:0 2px 6px rgba(0,0,0,.35);display:inline-flex;align-items:center;justify-content:center;font-size:11px;font-weight:750;line-height:1;text-decoration:none;cursor:pointer;z-index:2;transition:transform .15s,background .15s,box-shadow .15s,opacity .15s}}
.fig-spot:hover,.fig-spot:focus-visible{{transform:translate(-50%,-50%) scale(1.14);background:var(--accent);outline:none;z-index:4}}
.fig-spot.on{{transform:translate(-50%,-50%) scale(1.2);background:var(--clo);box-shadow:0 0 0 4px rgba(109,40,217,.32),0 2px 8px rgba(0,0,0,.4);z-index:5}}
.fig-box{{position:absolute;border:1.8px solid rgba(59,91,219,.78);border-radius:6px;background:rgba(59,91,219,.05);box-shadow:0 0 0 1px rgba(255,255,255,.8);text-decoration:none;cursor:pointer;z-index:1;transition:border-color .15s,background .15s,box-shadow .15s,opacity .15s}}
.fig-box > span{{position:absolute;top:3px;right:3px;min-width:18px;height:18px;padding:0 5px;border-radius:6px;background:rgba(30,45,79,.88);color:#FFFFFF;border:1.5px solid rgba(255,255,255,.92);box-shadow:0 1px 4px rgba(0,0,0,.28);display:inline-flex;align-items:center;justify-content:center;font-size:10.5px;font-weight:750;line-height:1}}
.fig-box.pin-tl > span{{right:auto;left:3px}}
.fig-box.pin-br > span{{top:auto;bottom:3px}}
.fig-box.pin-bl > span{{top:auto;bottom:3px;right:auto;left:3px}}
.fig-box.pin-thin > span{{top:-19px;left:-1px;right:auto;border-radius:999px}}
.fig-box.pin-thin-r > span{{top:-19px;right:-1px;left:auto;border-radius:999px}}
.fig-box.pin-low > span{{top:auto;bottom:-19px;left:-1px;right:auto;border-radius:999px}}
.fig-box:hover,.fig-box:focus-visible{{border-color:var(--clo);background:rgba(109,40,217,.12);outline:none;z-index:3}}
.fig-box.on{{border-color:var(--clo);border-width:2.5px;background:rgba(109,40,217,.16);box-shadow:0 0 0 3px rgba(109,40,217,.26),0 0 0 1.5px rgba(255,255,255,.9);z-index:4}}
.fig-box.on > span{{background:var(--clo)}}
.src-fig-stage.has-sel .fig-spot:not(.on),.src-fig-stage.has-sel .fig-box:not(.on){{opacity:.24}}
.src-fig figcaption{{font-size:12.5px;color:var(--muted)}}
.src-fig-title{{font-size:12px;font-weight:700;letter-spacing:.05em;color:var(--accent);margin-bottom:8px}}
.fig-pins{{display:flex;flex-wrap:wrap;gap:6px}}
.fig-pin{{display:inline-flex;align-items:center;gap:5px;padding:4px 10px;border:1px solid var(--line);border-radius:999px;background:var(--paper);color:var(--ink);text-decoration:none;font-size:12px;cursor:pointer;transition:border-color .15s,box-shadow .15s}}
.fig-pin:hover,.fig-pin:focus-visible{{border-color:var(--accent);outline:none}}
.fig-pin.on{{border-color:var(--clo);box-shadow:0 0 0 1.5px var(--clo) inset}}
.fig-num{{display:inline-flex;align-items:center;justify-content:center;min-width:17px;height:17px;padding:0 4px;border-radius:999px;background:var(--accent);color:var(--onaccent);font-style:normal;font-size:10.5px;font-weight:750;line-height:1}}
.fig-pin.on .fig-num{{background:var(--clo)}}
.fig-pin span{{color:var(--muted);font-size:11px}}
@media (max-width:780px){{.src-fig{{grid-template-columns:minmax(0,1fr)}}}}
.more-nodes,.all-nodes{{margin:12px auto 0;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:12px 16px}}
.more-nodes summary,.all-nodes > summary{{cursor:pointer;font-size:13px;font-weight:700;color:var(--ink)}}
.more-list{{list-style:none;margin:10px 0 0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px}}
.more-item{{width:100%;text-align:left;border:1px solid var(--line);border-radius:12px;padding:10px 12px;background:transparent;color:inherit;font:inherit;cursor:pointer}}
.more-item:hover,.more-item:focus-visible{{border-color:var(--accent);outline:none}}
.more-item b{{display:block;font-size:13.5px}}
.more-meta{{display:block;font-size:11.5px;color:var(--muted);margin-top:2px}}
.more-sum{{display:block;font-size:12.5px;color:var(--muted);margin-top:4px}}
.more-warn{{display:inline-block;margin-top:4px;font-size:11px;font-weight:700;color:var(--warn)}}
.nd-grid{{margin-top:10px;display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:10px}}
.nd-card{{border:1px solid var(--line);border-radius:12px;padding:9px 12px;background:var(--paper)}}
.nd-card:target{{border-color:var(--clo);box-shadow:0 0 0 2px var(--clo)}}
.nd-card > summary{{cursor:pointer;font-size:13.5px;font-weight:650;color:var(--ink)}}
.nd-role{{display:inline-block;margin-left:6px;font-size:11px;font-weight:600;color:var(--muted)}}
.nd-body{{margin-top:6px;font-size:12.5px;color:var(--ink)}}
.nd-body p{{margin:4px 0}}
.nd-meta{{color:var(--muted);font-size:11.5px}}
.nd-q{{margin-top:6px;padding:5px 8px;border:1px dashed var(--line);border-radius:8px;font-size:11.5px;color:var(--muted);user-select:all}}
.workspace{{display:block}}
.lower{{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(0,1fr);gap:16px;margin:16px auto 0;align-items:start}}
@media (max-width:820px){{.lower{{grid-template-columns:1fr}}}}
.panel{{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:18px 20px}}
.panel h3{{margin:0 0 10px;font-size:13px;letter-spacing:.06em;color:var(--muted);font-weight:700}}
.panel-hdr{{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:0 0 10px}}
.panel-hdr h3{{margin:0}}
.drawer-close{{display:none;padding:3px 10px;border:1px solid var(--line);border-radius:999px;background:var(--paper);color:var(--muted);font:inherit;font-size:12px;font-weight:600;cursor:pointer;line-height:1.4}}
.drawer-close:hover,.drawer-close:focus-visible{{border-color:var(--accent);color:var(--accent);outline:none}}
@keyframes bgt-pulse{{0%{{box-shadow:0 0 0 0 rgba(59,91,219,.42)}}100%{{box-shadow:0 0 0 6px rgba(59,91,219,0)}}}}
.detail-panel.is-flash{{animation:bgt-pulse .4s ease-out}}
@media (min-width:1180px){{
  body:not(.compact) .page{{max-width:calc(var(--cw,1184px) + 400px)!important}}
  body:not(.compact) .top{{max-width:none!important}}
  body:not(.compact) .workspace{{display:grid;grid-template-columns:minmax(0,1fr) 344px;gap:18px;align-items:start}}
  body:not(.compact) .stage{{width:100%;min-width:0;margin:0}}
  body:not(.compact) .lower{{display:flex;flex-direction:column;gap:14px;margin:0;max-width:none!important;position:sticky;top:16px;max-height:calc(100vh - 32px);overflow-y:auto;overscroll-behavior:contain}}
}}
@media (max-width:1179px){{
  body:not(.compact).drawer-open .page{{padding-bottom:44vh}}
  body:not(.compact).drawer-open .detail-panel{{position:fixed;left:12px;right:12px;bottom:12px;z-index:50;max-width:780px;margin:0 auto;max-height:44vh;overflow-y:auto;border-color:var(--accent);box-shadow:0 14px 38px rgba(15,23,42,.26),0 0 0 1px var(--accent)}}
  body:not(.compact).drawer-open .drawer-close{{display:inline-flex;align-items:center}}
}}
.d-kicker{{font-size:12px;color:var(--accent);font-weight:700;letter-spacing:.04em}}
.d-title{{margin:2px 0 0;font-size:19px;line-height:1.3;font-weight:700}}
.d-en{{color:var(--muted);font-size:13px;margin-top:1px}}
.d-src{{display:inline-block;margin-top:6px;padding:2px 9px;border-radius:999px;border:1px solid var(--line);font-size:12px;color:var(--muted);font-weight:600}}
.d-sum{{margin:10px 0 0;font-size:14.5px}}
.d-detail{{margin:8px 0 0;font-size:13.5px;color:var(--muted)}}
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
@media (max-width:760px){{.view{{overflow-x:auto}}.view svg{{min-width:860px}}}}
.compact .top-title,.compact .act-bar,.compact .rnd-bar{{display:none}}.compact .top.no-seg{{display:none}}.compact .top{{justify-content:flex-end;margin-bottom:8px}}
.compact .page{{padding:0}}.compact .lower{{margin-top:8px}}.compact .hint{{display:none}}
.compact .panel{{padding:12px 14px}}.compact .d-sum{{font-size:13px}}
""".strip()


def _safe_script_json(obj: Any) -> str:
    """Serialize JSON safely for inline HTML <script> embedding, escaping '<' as '\\u003c'."""
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c")


def render_html(
    data: Dict[str, Any],
    views: List[Dict[str, Any]],
    compact: bool = False,
    default_key: Optional[str] = None,
    figure_src: Optional[str] = None,
    round_view_map: Optional[Dict[str, str]] = None,
) -> str:
    """Self-contained page: static SVG + full-node DATA + server-rendered detail/next-step/all-node panels."""
    lang = data.get("language", "zh")
    T = I18N.get(lang, I18N["zh"])
    esc = html_lib.escape
    node_map = {n["id"]: n for n in data["nodes"]}
    edges = data.get("edges", [])
    is_terminal = data.get("terminal") is True
    hops = [] if is_terminal else [h for h in data.get("next_hops", []) if h.get("node_id") in node_map]
    hop_q = {h["node_id"]: h["question"] for h in hops}
    default_key = default_key or views[0]["key"]
    dview = next((v for v in views if v["key"] == default_key), views[0])
    meta = dview["meta"]

    ctx_all: Dict[str, Dict[str, Any]] = {}
    ov_all: Dict[str, Dict[str, Any]] = {}
    for view in reversed([dview] + [v for v in views if v is not dview]):
        ctx_all.update(view["meta"].get("node_ctx", {}))
        for ov in view["meta"].get("overflow_nodes", []):
            ov_all.setdefault(ov["id"], ov)

    payload: Dict[str, Any] = {}
    for n in data["nodes"]:
        nid = n["id"]
        n_ctx = ctx_all.get(nid, {})
        synth_q = _synthesize_contextual_prompt(nid, n, node_map, edges, n_ctx, lang)
        if nid in ctx_all:
            kicker = _html_ctx_label(T, n_ctx)
        elif nid in ov_all:
            ov = ov_all[nid]
            kicker = f"{ov['group']} · {T['from'].format(x=ov['from_label'])}" if ov.get("group") else T["other_nodes"]
        else:
            kicker = T["other_nodes"]
        payload[nid] = {
            "label": n["label"],
            "english": n.get("english", ""),
            "summary": n["summary"],
            "detail": n.get("detail", ""),
            "analogy": n.get("analogy", ""),
            "limit": n.get("analogy_limit", ""),
            "kicker": kicker,
            "unverified": n.get("unverified_claims", []),
            "source_ref": n.get("source_ref", ""),
            "round": int(n.get("added_in_round", 1)),
            "prompt": hop_q.get(nid, synth_q),
        }

    anchor = payload[meta["anchor_id"]]
    title_txt = node_map[data.get("root_id", meta["anchor_id"])]["label"] if len(views) > 1 else anchor["label"]
    rnd = int(data.get("round", 1))
    md_notes_txt = render_markdown_notes(data)
    L = {
        "kicker": (
            (f"知识地图 · 第 {rnd} 轮 · 已完结" if is_terminal else f"知识地图 · 第 {rnd} 轮")
            if lang != "en"
            else (f"Knowledge map · Round {rnd} · Completed" if is_terminal else f"Knowledge map · Round {rnd}")
        ),
        "copy": "复制追问" if lang != "en" else "Copy question",
        "done": "已复制" if lang != "en" else "Copied",
        "close": "收起 ✕" if lang != "en" else "Close ✕",
        "copy_md": "复制笔记" if lang != "en" else "Copy Markdown",
        "done_md": "已复制笔记" if lang != "en" else "Copied notes",
        "dl_svg": "下载 SVG" if lang != "en" else "Download SVG",
        "rnd_lbl": "轮次轨迹" if lang != "en" else "Round history",
        "rnd_all": "全部 ({n})" if lang != "en" else "All ({n})",
        "rnd_1": "第 1 轮 ({n})" if lang != "en" else "Round 1 ({n})",
        "rnd_n": "第 {r} 轮新增 ({n})" if lang != "en" else "+Round {r} ({n})",
        "next": "接下来想了解哪个" if lang != "en" else "WHAT TO EXPLORE NEXT",
        "hint": "点击图中任意卡片查看详情，再复制追问发给助手即可继续。"
        if lang != "en"
        else "Click any card for details, then copy the follow-up question to your assistant.",
        "rec": "推荐" if lang != "en" else "Top pick",
        "warn": "待核验" if lang != "en" else "Unverified",
        "detail": "详情" if lang != "en" else "DETAILS",
        "analogy": T["analogy"],
        "limit": T["limit"],
        "src_loc": T["src_loc"],
        "fig_hdr": "原图对照与锚点（点击定位节点）" if lang != "en" else "Source Figure & Anchors (click to locate node)",
        "more_hdr": "其余 {n} 个折叠节点（点击展开阅读）" if lang != "en" else "More folded nodes ({n} — click to expand)",
        "ask_lbl": "追问" if lang != "en" else "Follow-up",
    }

    def detail_html(p: Dict[str, Any]) -> str:
        src_txt = f'{esc(L["src_loc"])}：{esc(p["source_ref"])}' if (p["source_ref"] and lang != "en") else (
            f'{esc(L["src_loc"])}: {esc(p["source_ref"])}' if p["source_ref"] else ""
        )
        parts = [
            f'<div class="d-kicker" id="d-kicker">{esc(p["kicker"])}</div>',
            f'<h2 class="d-title" id="d-title">{esc(p["label"])}</h2>',
            f'<div class="d-en" id="d-en"{"" if p["english"] else " hidden"}>{esc(p["english"])}</div>',
            f'<div class="d-src" id="d-src"{"" if src_txt else " hidden"}>{src_txt}</div>',
            f'<p class="d-sum" id="d-sum">{esc(p["summary"])}</p>',
            f'<p class="d-detail" id="d-detail"{"" if p["detail"] else " hidden"}>{esc(p["detail"])}</p>',
        ]
        note = ""
        if p["analogy"]:
            note = f'{esc(L["analogy"])}：{esc(p["analogy"])}' if lang != "en" else f'{esc(L["analogy"])}: {esc(p["analogy"])}'
            if p["limit"]:
                note += f'（{esc(L["limit"])}：{esc(p["limit"])}）' if lang != "en" else f' ({esc(L["limit"])}: {esc(p["limit"])})'
        parts.append(f'<div class="d-note" id="d-note"{"" if note else " hidden"}>{note}</div>')
        warn = ""
        if p["unverified"]:
            warn = f'[{esc(L["warn"])}] ' + esc("; ".join(p["unverified"]))
        parts.append(f'<div class="d-warn" id="d-warn"{"" if warn else " hidden"}>{warn}</div>')
        parts.append(
            f'<div class="d-ask"><input id="d-q" type="text" readonly value="{esc(p["prompt"])}" aria-label="{esc(L["copy"])}"/>'
            f'<button class="btn" id="d-copy" type="button">{esc(L["copy"])}</button></div>'
        )
        return "".join(parts)

    hop_html = ""
    if hops:
        items = []
        for h in hops:
            rec = f'<em>{esc(L["rec"])}</em>' if h.get("recommended") else ""
            items.append(
                f'<li><button class="hop" type="button" data-node="{esc(h["node_id"])}">'
                f'<b>{esc(h["title"])}{rec}</b><span>{esc(h["question"])}</span></button></li>'
            )
        hop_html = f'<aside class="panel"><h3>{esc(L["next"])}</h3><ul class="hops">{"".join(items)}</ul></aside>'

    def overflow_html(ov_list: List[Dict[str, Any]], max_w: int) -> str:
        if not ov_list:
            return ""
        cards_h = []
        for ov in ov_list:
            wbadge = (
                f'<span class="more-warn">[{esc(L["warn"])}] {"; ".join(esc(c) for c in ov["unverified"])}</span>'
                if ov.get("unverified")
                else ""
            )
            src_part = f" · {L['src_loc']}: {ov['source_ref']}" if ov.get("source_ref") else ""
            meta_txt = (f"{ov['group']} · {T['from'].format(x=ov['from_label'])}" if ov.get("group") else "") + src_part
            ov_rnd = int(node_map.get(ov["id"], {}).get("added_in_round", 1))
            cards_h.append(
                f'<li><button class="more-item" type="button" data-node="{esc(ov["id"])}" data-round="{ov_rnd}">'
                f'<b>{esc(ov["label"])}</b>'
                f'<span class="more-meta">{esc(meta_txt)}</span>'
                f'<span class="more-sum">{esc(ov["summary"])}</span>'
                f"{wbadge}</button></li>"
            )
        return (
            f'<details class="more-nodes" style="max-width:{max_w}px">'
            f'<summary>{esc(L["more_hdr"].format(n=len(ov_list)))}</summary>'
            f'<ul class="more-list">{"".join(cards_h)}</ul></details>'
        )

    def all_nodes_directory_html(max_w: int) -> str:
        cards = []
        for n in data["nodes"]:
            nid = n["id"]
            p = payload[nid]
            rels = _node_edge_summaries(nid, node_map, edges, lang)
            body_parts = []
            if p["english"] and p["english"] != p["label"]:
                body_parts.append(f'<p class="nd-meta">{esc(p["english"])}</p>')
            if p["source_ref"]:
                body_parts.append(f'<p class="nd-meta">{esc(L["src_loc"])}：{esc(p["source_ref"])}</p>')
            body_parts.append(f'<p>{esc(p["summary"])}</p>')
            if p["detail"]:
                body_parts.append(f'<p class="nd-meta">{esc(p["detail"])}</p>')
            if rels:
                body_parts.append(f'<p class="nd-meta">{esc(T["relations"])}：{esc(" ； ".join(rels))}</p>')
            if p["analogy"]:
                ana_s = p["analogy"] + (f'（{L["limit"]}：{p["limit"]}）' if p["limit"] else "")
                body_parts.append(f'<p class="nd-meta">{esc(L["analogy"])}：{esc(ana_s)}</p>')
            if p["unverified"]:
                body_parts.append(f'<p class="more-warn">[{esc(L["warn"])}] {esc("; ".join(p["unverified"]))}</p>')
            body_parts.append(f'<div class="nd-q">{esc(L["ask_lbl"])}：{esc(p["prompt"])}</div>')
            cards.append(
                f'<details id="nd-{esc(nid)}" class="nd-card" data-round="{p["round"]}" open>'
                f'<summary>{esc(p["label"])}<span class="nd-role">{esc(p["kicker"])}</span></summary>'
                f'<div class="nd-body">{"".join(body_parts)}</div></details>'
            )
        return (
            f'<details class="all-nodes" style="max-width:{max_w}px">'
            f'<summary>{esc(T["all_nodes"].format(n=len(data["nodes"])))}</summary>'
            f'<div class="nd-grid">{"".join(cards)}</div></details>'
        )

    cw = max(v["meta"]["canvas_w"] for v in views)
    fig_block = ""
    if figure_src:
        fig_nodes = [n for n in data["nodes"] if n.get("source") == "figure" or n.get("source_ref") or n.get("pin")]
        pins_html = ""
        overlays_html = ""
        if fig_nodes:
            pins = []
            spot_map: Dict[int, str] = {}
            placed_anchors: List[Tuple[float, float]] = []
            rect_items: List[Tuple[float, int, Dict[str, Any], float, float, float, float]] = []
            has_any_coord = any(isinstance(fn.get("pin"), list) and len(fn["pin"]) in (2, 4) for fn in fig_nodes)
            for f_idx, fn in enumerate(fig_nodes, 1):
                fn_id = esc(fn["id"])
                fn_lbl = esc(fn["label"])
                sref = f'<span>{esc(fn["source_ref"])}</span>' if fn.get("source_ref") else ""
                num_badge = f'<i class="fig-num">{f_idx}</i>' if has_any_coord else ""
                pins.append(
                    f'<a class="fig-pin" href="#nd-{fn_id}" data-node="{fn_id}">'
                    f"{num_badge}<b>{fn_lbl}</b>{sref}</a>"
                )
                fpin = fn.get("pin")
                if isinstance(fpin, list) and len(fpin) == 2:
                    px, py = float(fpin[0]), float(fpin[1])
                    placed_anchors.append((px, py))
                    tip_s = esc(f"{f_idx}. {fn['label']}" + (f" ({fn['source_ref']})" if fn.get("source_ref") else ""))
                    spot_map[f_idx] = (
                        f'<a class="fig-spot" href="#nd-{fn_id}" data-node="{fn_id}" '
                        f'style="left:{px:.2f}%;top:{py:.2f}%" title="{tip_s}" aria-label="{tip_s}">'
                        f"<span>{f_idx}</span></a>"
                    )
                elif isinstance(fpin, list) and len(fpin) == 4:
                    x1, y1, x2, y2 = float(fpin[0]), float(fpin[1]), float(fpin[2]), float(fpin[3])
                    bw, bh = max(1.5, x2 - x1), max(1.5, y2 - y1)
                    rect_items.append((bw * bh, f_idx, fn, x1, y1, bw, bh))

            def _min_anchor_dist(ax: float, ay: float) -> float:
                if not placed_anchors:
                    return 999.0
                return min(((ax - px) ** 2 + (ay - py) ** 2) ** 0.5 for px, py in placed_anchors)

            # 1) Assign corners smallest-box-first so inner cards keep clean top-right badges and outer wrappers yield.
            box_classes: Dict[int, str] = {}
            for _area, f_idx, fn, x1, y1, bw, bh in sorted(rect_items, key=lambda r: (r[0], r[1])):
                x2, y2 = x1 + bw, y1 + bh
                if y1 < 5.5:
                    bcls = "fig-box pin-low"
                    chosen_anchor = (x1, min(100.0, y2 + 3.5))
                elif bh < 7.5 or (bw >= 72.0 and bh >= 28.0 and len(rect_items) >= 3):
                    cands_thin = [
                        ("fig-box pin-thin", (x1, max(0.0, y1 - 3.5))),
                        ("fig-box pin-thin-r", (x2, max(0.0, y1 - 3.5))),
                    ]
                    bcls, chosen_anchor = cands_thin[0]
                    if _min_anchor_dist(*chosen_anchor) < 5.2 and _min_anchor_dist(*cands_thin[1][1]) >= 5.2:
                        bcls, chosen_anchor = cands_thin[1]
                else:
                    cands = [
                        ("fig-box", (max(0.0, x2 - 1.5), min(100.0, y1 + 1.5))),
                        ("fig-box pin-tl", (min(100.0, x1 + 1.5), min(100.0, y1 + 1.5))),
                        ("fig-box pin-br", (max(0.0, x2 - 1.5), max(0.0, y2 - 1.5))),
                        ("fig-box pin-bl", (min(100.0, x1 + 1.5), max(0.0, y2 - 1.5))),
                    ]
                    bcls, chosen_anchor = next(
                        ((cls_c, anc_c) for cls_c, anc_c in cands if _min_anchor_dist(*anc_c) >= 5.2),
                        max(cands, key=lambda c: _min_anchor_dist(*c[1])),
                    )
                placed_anchors.append(chosen_anchor)
                box_classes[f_idx] = bcls

            # 2) Paint largest boxes first and smallest boxes + point spots last so inner boxes are never pointer-blocked by outer wrappers!
            ordered_overlays: List[str] = []
            for _area, f_idx, fn, x1, y1, bw, bh in sorted(rect_items, key=lambda r: (-r[0], r[1])):
                fn_id = esc(fn["id"])
                bcls = box_classes[f_idx]
                tip_s = esc(f"{f_idx}. {fn['label']}" + (f" ({fn['source_ref']})" if fn.get("source_ref") else ""))
                ordered_overlays.append(
                    f'<a class="{bcls}" href="#nd-{fn_id}" data-node="{fn_id}" '
                    f'style="left:{x1:.2f}%;top:{y1:.2f}%;width:{bw:.2f}%;height:{bh:.2f}%" '
                    f'title="{tip_s}" aria-label="{tip_s}"><span>{f_idx}</span></a>'
                )
            for k in sorted(spot_map):
                ordered_overlays.append(spot_map[k])
            overlays_html = "".join(ordered_overlays)
            pins_html = f'<figcaption><div class="src-fig-title">{esc(L["fig_hdr"])}</div><div class="fig-pins">{"".join(pins)}</div></figcaption>'
        fig_cls = "src-fig" if pins_html else "src-fig no-pins"
        fig_block = (
            f'<figure class="{fig_cls}" style="max-width:{cw}px">'
            f'<div class="src-fig-wrap"><div class="src-fig-stage" id="fig-stage">'
            f'<img src="{esc(figure_src)}" alt="{esc(title_txt)}" />{overlays_html}</div></div>'
            f"{pins_html}</figure>\n"
        )

    link_html = ""
    radios = ""
    rnd_counts: Dict[int, int] = {}
    for n in data["nodes"]:
        nr = int(n.get("added_in_round", 1))
        rnd_counts[nr] = rnd_counts.get(nr, 0) + 1
    rnd_bar_html = ""
    if rnd >= 2 and len(rnd_counts) >= 2:
        pills_r = [
            f'<button class="rnd-pill on" type="button" data-rnd="all">{esc(L["rnd_all"].format(n=len(data["nodes"])))}</button>'
        ]
        for r_idx in sorted(rnd_counts):
            cnt_r = rnd_counts[r_idx]
            lbl_r = L["rnd_1"].format(n=cnt_r) if r_idx == 1 else L["rnd_n"].format(r=r_idx, n=cnt_r)
            pills_r.append(
                f'<button class="rnd-pill" type="button" data-rnd="{r_idx}">{esc(lbl_r)}</button>'
            )
        rnd_bar_html = (
            f'<nav class="rnd-bar" style="max-width:{cw}px" aria-label="{esc(L["rnd_lbl"])}">'
            f'<span class="rnd-lbl">{esc(L["rnd_lbl"])}</span>{"".join(pills_r)}</nav>\n'
        )

    act_html = (
        '<div class="act-bar">'
        f'<button class="act-btn" id="btn-copy-md" type="button">{esc(L["copy_md"])}</button>'
        f'<button class="act-btn" id="btn-dl-svg" type="button">{esc(L["dl_svg"])}</button>'
        "</div>"
    )

    stage_html = rnd_bar_html + fig_block
    inline_style_tag = f"<style>{SVG_STYLE}</style>\n"
    seg_views = [v for v in views if v.get("in_seg", True)]
    if len(views) > 1:
        radios = "".join(
            f'<input class="vr" type="radio" name="bgt-view" id="vr-{v["key"]}"{" checked" if v is dview else ""}>'
            for v in views
        )
    if len(seg_views) > 1:
        link_html = (
            '<div class="seg" role="tablist">'
            + "".join(f'<label for="vr-{v["key"]}" role="tab">{esc(v["label"])}</label>' for v in seg_views)
            + "</div>"
        )
    for v in views:
        ov_block = overflow_html(v["meta"].get("overflow_nodes", []), v["meta"]["canvas_w"])
        dedup_svg = v["svg"].replace(inline_style_tag, "", 1)
        stage_html += f'<div class="view view-{v["key"]}" style="max-width:{v["meta"]["canvas_w"]}px">\n{dedup_svg}\n{ov_block}\n</div>\n'
    stage_html += all_nodes_directory_html(cw) + "\n"

    seg_css = (
        "".join(
            f'#vr-{v["key"]}:checked ~ .workspace .view:not(.view-{v["key"]}){{display:none}}'
            + (
                f'#vr-{v["key"]}:checked ~ .top .seg label[for="vr-{v["key"]}"]{{background:var(--accent);color:var(--onaccent);border-color:var(--accent)}}'
                if v.get("in_seg", True)
                else ""
            )
            for v in views
        )
        if len(views) > 1
        else ""
    )

    safe_json = _safe_script_json(payload)
    safe_md = _safe_script_json(md_notes_txt)
    safe_rviews = _safe_script_json(round_view_map or {})
    svg_dl_base = safe_slug(data.get("slug") or data.get("root_id") or "knowledge-map")
    q_line = data.get("question", "")
    q_html = f'<p class="q">{esc(q_line)}</p>' if q_line else ""
    body_cls = "compact" if compact else ""
    top_cls = "top" if link_html else "top no-seg"
    lower_cls = "lower" if hop_html else "lower lower-single"
    ctrl_html = f'<div class="top-ctrl">{link_html}{act_html}</div>'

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
<style id="bgt-svg-style">
{SVG_STYLE}
</style>
</head>
<body class="{body_cls}">
<div class="page" style="--cw:{cw}px;max-width:{cw + 40}px">
  {radios}
  <header class="{top_cls}" style="max-width:{cw}px">
    <div class="top-title"><div class="kicker">{esc(L["kicker"])}</div><h1>{esc(title_txt)}</h1>{q_html}</div>
    {ctrl_html}
  </header>
  <div class="workspace">
    <main class="stage" style="max-width:{cw}px">
{stage_html}    </main>
    <section class="{lower_cls}" id="inspector" style="max-width:{cw}px">
      <article class="panel detail-panel" id="detail-card" aria-live="polite"><div class="panel-hdr"><h3>{esc(L["detail"])}</h3><button class="drawer-close" id="d-close" type="button">{esc(L["close"])}</button></div><div id="detail">{detail_html(anchor)}</div><div class="hint">{esc(L["hint"])}</div></article>
      {hop_html}
    </section>
  </div>
</div>
<script>
(function () {{
  var DATA = {safe_json};
  var MD_NOTES = {safe_md};
  var ROUND_VIEWS = {safe_rviews};
  var SVG_BASE = {_safe_script_json(svg_dl_base)};
  var nodeLinks = [].slice.call(document.querySelectorAll('.bgt .node-a'));
  var nodes = [].slice.call(document.querySelectorAll('.bgt .node'));
  var lines = [].slice.call(document.querySelectorAll('.bgt .edge[data-from], .bgt .rail[data-from], .bgt .edge-pill'));
  var clos = [].slice.call(document.querySelectorAll('.bgt .clo-row'));
  var hopBtns = [].slice.call(document.querySelectorAll('.hop, .more-item, .fig-pin, .fig-spot, .fig-box'));
  var figStage = document.getElementById('fig-stage');
  var figSpots = [].slice.call(document.querySelectorAll('.fig-spot, .fig-box'));
  var rndPills = [].slice.call(document.querySelectorAll('.rnd-pill'));
  var roundCards = [].slice.call(document.querySelectorAll('.more-item[data-round], .nd-card[data-round]'));
  var copyLabel = {_safe_script_json(L["copy"])}, doneLabel = {_safe_script_json(L["done"])};
  var copyMdLabel = {_safe_script_json(L["copy_md"])}, doneMdLabel = {_safe_script_json(L["done_md"])};
  var srcPrefix = {_safe_script_json(L["src_loc"] + ("：" if lang != "en" else ": "))};
  function $(id) {{ return document.getElementById(id); }}
  function setText(id, v) {{ var e = $(id); if (!e) return; e.textContent = v || ''; e.hidden = !v; }}
  function copyText(txt, btn, okText, origText) {{
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(txt).then(function () {{
        if (btn) {{ btn.textContent = okText; setTimeout(function () {{ btn.textContent = origText; }}, 1800); }}
      }}, function () {{ fallbackCopy(txt, btn, okText, origText); }});
      return;
    }}
    fallbackCopy(txt, btn, okText, origText);
  }}
  function fallbackCopy(txt, btn, okText, origText) {{
    var ta = document.createElement('textarea');
    ta.value = txt; ta.setAttribute('readonly', '');
    ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try {{
      if (document.execCommand && document.execCommand('copy') && btn) {{
        btn.textContent = okText; setTimeout(function () {{ btn.textContent = origText; }}, 1800);
      }}
    }} catch (err) {{}}
    document.body.removeChild(ta);
  }}
  if (location.hash === '#overview' && $('vr-overview')) {{ $('vr-overview').checked = true; }}
  var mainViewId = ($('vr-overview') && $('vr-overview').checked) ? 'vr-overview' : 'vr-focus';
  ['vr-focus', 'vr-overview'].forEach(function (vid) {{
    var el = $(vid);
    if (!el) return;
    el.addEventListener('change', function () {{
      if (!el.checked) return;
      mainViewId = vid;
      rndPills.forEach(function (b) {{ b.classList.toggle('on', b.getAttribute('data-rnd') === 'all'); }});
      nodes.forEach(function (n) {{ n.classList.remove('is-round-dim', 'is-round-hit'); }});
      lines.forEach(function (l) {{ l.classList.remove('is-round-dim'); }});
      clos.forEach(function (c) {{ c.classList.remove('is-round-dim'); }});
      roundCards.forEach(function (c) {{ c.classList.remove('is-round-dim'); }});
    }});
  }});
  function countRoundNodesInView(viewKey, targetR) {{
    var box = document.querySelector('.view-' + viewKey);
    if (!box) return 0;
    var cnt = 0;
    [].slice.call(box.querySelectorAll('.node')).forEach(function (n) {{
      if (parseInt(n.getAttribute('data-round') || '1', 10) === targetR) cnt++;
    }});
    return cnt;
  }}
  function setRoundFilter(rVal) {{
    rndPills.forEach(function (b) {{ b.classList.toggle('on', b.getAttribute('data-rnd') === rVal); }});
    if (rVal === 'all') {{
      if ($(mainViewId)) $(mainViewId).checked = true;
      nodes.forEach(function (n) {{ n.classList.remove('is-round-dim', 'is-round-hit'); }});
      lines.forEach(function (l) {{ l.classList.remove('is-round-dim'); }});
      clos.forEach(function (c) {{ c.classList.remove('is-round-dim'); }});
      roundCards.forEach(function (c) {{ c.classList.remove('is-round-dim'); }});
      return;
    }}
    var targetR = parseInt(rVal, 10) || 1;
    var mappedVid = ROUND_VIEWS[String(targetR)];
    if (mappedVid && $(mappedVid)) {{
      var mappedKey = mappedVid.replace(/^vr-/, '');
      var ovCnt = countRoundNodesInView('overview', targetR);
      var mapCnt = countRoundNodesInView(mappedKey, targetR);
      if (mainViewId !== 'vr-overview' || ovCnt < mapCnt || ovCnt === 0) {{
        $(mappedVid).checked = true;
      }} else if ($('vr-overview')) {{
        $('vr-overview').checked = true;
      }}
    }}
    var activeBox = null;
    [].slice.call(document.querySelectorAll('.view')).forEach(function (v) {{
      if (getComputedStyle(v).display !== 'none') activeBox = v;
    }});
    var firstHit = null;
    var isOverviewActive = !!(activeBox && activeBox.classList.contains('view-overview'));
    nodes.forEach(function (n) {{
      var nr = parseInt(n.getAttribute('data-round') || '1', 10);
      var hit = (nr === targetR);
      var keepHero = (!isOverviewActive && activeBox && activeBox.contains(n) && !!n.querySelector('rect.hero'));
      if (hit && !firstHit && (!activeBox || activeBox.contains(n))) firstHit = n.getAttribute('data-id');
      n.classList.toggle('is-round-hit', hit);
      n.classList.toggle('is-round-dim', !hit && !keepHero);
    }});
    if (!firstHit) {{
      nodes.forEach(function (n) {{
        if (!firstHit && parseInt(n.getAttribute('data-round') || '1', 10) === targetR) firstHit = n.getAttribute('data-id');
      }});
    }}
    function edgeMatchesRound(f, t) {{
      var rf = (DATA[f] && DATA[f].round) || 1, rt = (DATA[t] && DATA[t].round) || 1;
      if (targetR === 1) return rf === 1 && rt === 1;
      return (rf === targetR && rt <= targetR) || (rt === targetR && rf <= targetR);
    }}
    lines.forEach(function (l) {{
      var f = l.getAttribute('data-from'), t = l.getAttribute('data-to');
      l.classList.toggle('is-round-dim', !edgeMatchesRound(f, t));
    }});
    clos.forEach(function (c) {{
      var f = c.getAttribute('data-from'), t = c.getAttribute('data-to');
      c.classList.toggle('is-round-dim', !edgeMatchesRound(f, t));
    }});
    roundCards.forEach(function (c) {{
      var cr = parseInt(c.getAttribute('data-round') || '1', 10);
      c.classList.toggle('is-round-dim', cr !== targetR);
    }});
    if (firstHit && DATA[firstHit]) showDetailOnly(firstHit);
  }}
  function showDetailOnly(id) {{
    var p = DATA[id]; if (!p) return;
    setText('d-kicker', p.kicker); setText('d-title', p.label); setText('d-en', p.english);
    setText('d-src', p.source_ref ? (srcPrefix + p.source_ref) : '');
    setText('d-sum', p.summary); setText('d-detail', p.detail);
    var note = ''; if (p.analogy) {{ note = p.analogy; if (p.limit) note += ' (' + p.limit + ')'; }}
    setText('d-note', note ? ({_safe_script_json(L["analogy"])} + ': ' + note) : '');
    setText('d-warn', p.unverified.length ? ('[' + {_safe_script_json(L["warn"])} + '] ' + p.unverified.join('; ')) : '');
    $('d-q').value = p.prompt; $('d-copy').textContent = copyLabel;
  }}
  function closeDrawer() {{
    document.body.classList.remove('drawer-open');
  }}
  function flashDetailCard() {{
    var dc = $('detail-card');
    if (!dc) return;
    dc.scrollTop = 0;
    dc.classList.remove('is-flash');
    void dc.offsetWidth;
    dc.classList.add('is-flash');
  }}
  function clearSel() {{
    nodes.forEach(function (n) {{ n.classList.remove('is-sel', 'is-dim'); }});
    lines.forEach(function (l) {{ l.classList.remove('is-dim'); }});
    clos.forEach(function (c) {{ c.classList.remove('is-active'); }});
    hopBtns.forEach(function (b) {{ b.classList.remove('on'); }});
    if (figStage) figStage.classList.remove('has-sel');
    closeDrawer();
  }}
  function select(id, fromUser) {{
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
    var anySpotHit = false;
    hopBtns.forEach(function (b) {{
      var hit = (b.getAttribute('data-node') === id);
      b.classList.toggle('on', hit);
      if (hit && (b.classList.contains('fig-spot') || b.classList.contains('fig-box'))) anySpotHit = true;
    }});
    if (figStage) figStage.classList.toggle('has-sel', anySpotHit && figSpots.length > 1);
    showDetailOnly(id);
    if (fromUser) {{
      if (window.innerWidth < 1180 && !document.body.classList.contains('compact')) {{
        document.body.classList.add('drawer-open');
      }}
      flashDetailCard();
    }}
  }}
  nodeLinks.forEach(function (a) {{
    a.addEventListener('click', function (e) {{ e.preventDefault(); }});
  }});
  nodes.forEach(function (n) {{
    n.addEventListener('click', function (e) {{ e.preventDefault(); e.stopPropagation(); select(n.getAttribute('data-id'), true); }});
    n.addEventListener('keydown', function (e) {{
      if (e.key === 'Enter' || e.key === ' ') {{ e.preventDefault(); select(n.getAttribute('data-id'), true); }}
    }});
  }});
  hopBtns.forEach(function (b) {{
    b.addEventListener('click', function (e) {{ e.preventDefault(); e.stopPropagation(); select(b.getAttribute('data-node'), true); }});
  }});
  if ($('d-close')) {{
    $('d-close').addEventListener('click', function (e) {{ e.preventDefault(); e.stopPropagation(); closeDrawer(); }});
  }}
  [].slice.call(document.querySelectorAll('svg.bgt')).forEach(function (svgEl) {{
    svgEl.addEventListener('click', function (e) {{
      if (!e.target.closest || !e.target.closest('.node')) closeDrawer();
    }});
  }});
  rndPills.forEach(function (b) {{
    b.addEventListener('click', function () {{ setRoundFilter(b.getAttribute('data-rnd') || 'all'); }});
  }});
  document.addEventListener('keydown', function (e) {{
    if (e.key === 'Escape') {{ clearSel(); if (rndPills.length) setRoundFilter('all'); }}
  }});
  $('d-copy').addEventListener('click', function () {{
    var q = $('d-q'), btn = $('d-copy');
    if (typeof window.sendPrompt === 'function') {{ window.sendPrompt(q.value); return; }}
    q.focus(); q.select();
    copyText(q.value, btn, doneLabel, copyLabel);
  }});
  if ($('btn-copy-md')) {{
    $('btn-copy-md').addEventListener('click', function () {{
      copyText(MD_NOTES, $('btn-copy-md'), doneMdLabel, copyMdLabel);
    }});
  }}
  if ($('btn-dl-svg')) {{
    $('btn-dl-svg').addEventListener('click', function () {{
      var activeSvg = null;
      var activeKey = 'focus';
      var views = [].slice.call(document.querySelectorAll('.view'));
      for (var i = 0; i < views.length; i++) {{
        if (getComputedStyle(views[i]).display !== 'none') {{
          activeSvg = views[i].querySelector('svg.bgt');
          var km = (views[i].className || '').match(/view-([a-zA-Z0-9_-]+)/);
          if (km) activeKey = km[1];
          if (activeSvg) break;
        }}
      }}
      if (!activeSvg) activeSvg = document.querySelector('svg.bgt');
      if (!activeSvg) return;
      var clone = activeSvg.cloneNode(true);
      [].slice.call(clone.querySelectorAll('.is-sel,.is-dim,.is-round-dim,.is-round-hit,.is-active')).forEach(function (el) {{
        el.classList.remove('is-sel', 'is-dim', 'is-round-dim', 'is-round-hit', 'is-active');
      }});
      var styleSrc = $('bgt-svg-style');
      if (styleSrc && !clone.querySelector('style')) {{
        var st = document.createElementNS('http://www.w3.org/2000/svg', 'style');
        st.textContent = styleSrc.textContent;
        clone.insertBefore(st, clone.firstChild);
      }}
      var dlSuffix = activeKey === 'overview' ? '-overview.svg' : (activeKey === 'focus' ? '.svg' : '-' + activeKey + '.svg');
      var fname = SVG_BASE + dlSuffix;
      var xml = '<?xml version="1.0" encoding="UTF-8"?>\\n' + new XMLSerializer().serializeToString(clone);
      var blob = new Blob([xml], {{type: 'image/svg+xml;charset=utf-8'}});
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url; a.download = fname;
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      setTimeout(function () {{ URL.revokeObjectURL(url); }}, 1500);
    }});
  }}
}})();
</script>
</body>
</html>
"""


def _fmt_node_outline_label(node: Dict[str, Any]) -> str:
    sref = str(node.get("source_ref") or "").strip()
    return f"{node['label']} @{sref}" if sref else node["label"]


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
    lines.append(f"* [{head}] {_fmt_node_outline_label(node_map[anchor_id])}")

    related = left_bfs + right_bfs
    if related:
        lines.append(f"  |-- [{T['related']}]")
        for bid in related:
            rel, directed, forward, found = _resolve_edge(edges, anchor_id, bid)
            lbl = _fmt_node_outline_label(node_map[bid])
            if not found:
                r_fb, d_fb, f_fb = bfs_rel.get(bid, ("", True, True))
                if not d_fb:
                    conn = f"[-- {r_fb} --]" if r_fb else "--"
                elif f_fb:
                    conn = f"-> ({r_fb})" if r_fb else "->"
                else:
                    conn = f"[<- {r_fb} --]" if r_fb else "<-"
            elif not directed:
                conn = f"[-- {rel} --]" if rel else "--"
            elif forward:
                conn = f"-> ({rel})" if rel else "->"
            else:
                conn = f"[<- {rel} --]" if rel else "<-"
            lines.append(f"  |     {conn} {lbl}")

    for li, ln in enumerate(lanes, 1):
        title = _strip_path_prefix(ln.get("title", ""))
        lines.append(f"  |-- [{T['path_n'].format(n=li)}] {title}".rstrip())
        prev_id = ln.get("anchor_id") or anchor_id
        for di, nid in enumerate(ln.get("node_ids", []), 1):
            rel, directed, forward, found = _resolve_edge(edges, prev_id, nid)
            lbl = _fmt_node_outline_label(node_map[nid])
            if not found:
                conn = ".."
            elif not directed:
                conn = f"[-- {rel} --]" if rel else "--"
            elif forward:
                conn = f"-> ({rel})" if rel else "->"
            else:
                conn = f"[<- {rel} --]" if rel else "<-"
            lines.append(f"  |     {di}. {conn} {lbl}")
            if not ln.get("flat"):
                prev_id = nid

    if overflow_nodes:
        lines.append(f"  |-- [{T['other_nodes']}] ({len(overflow_nodes)})")
        for ov in overflow_nodes:
            sref = f" @{ov['source_ref']}" if ov.get("source_ref") else ""
            lines.append(f"  |     - {ov['label']}{sref}")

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
            op = "---" if not e.get("directed", True) else "-->"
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


def render_markdown_notes(data: Dict[str, Any], focus_override: Optional[str] = None) -> str:
    """Export a clean, lossless Markdown study note covering all accumulated nodes, paths, and claims."""
    lang = data.get("language", "zh")
    is_en = str(lang).lower().startswith("en")
    T = I18N.get(lang, I18N["zh"])
    node_map = {n["id"]: n for n in data["nodes"]}
    edges = data.get("edges", [])
    cur_round = int(data.get("round", 1))
    root_id = data["root_id"]
    focus_id = focus_override or data.get("focus_id", root_id)
    breadcrumbs = compute_breadcrumbs(data, focus_id)
    _, bfs_ids, lanes, _, _, _ = _pick_active_view(data, None, overview=True)
    left_bfs, right_bfs, bfs_rel = _classify_bfs_sides(root_id, bfs_ids, edges, node_map)

    root_node = node_map[root_id]
    root_en = root_node.get("english", "")
    title_head = root_node["label"]
    if root_en and root_en != root_node["label"]:
        title_head += f" ({root_en})"

    lines: List[str] = [f"# {title_head}", ""]
    q_txt = str(data.get("question") or "").strip()
    if q_txt:
        lines.append(f"> **{'Question' if is_en else '问题'}**: {q_txt}" if is_en else f"> **问题**：{q_txt}")
    meta_bits = [f"Round {cur_round}" if is_en else f"第 {cur_round} 轮（共 {len(data['nodes'])} 个节点）"]
    if len(breadcrumbs) > 1:
        crumb_str = " › ".join(c["label"] for c in breadcrumbs)
        meta_bits.append((f"Path: {crumb_str}") if is_en else (f"当前学习路径：{crumb_str}"))
    lines.append("> " + " · ".join(meta_bits))
    lines.append("")

    lane_membership: Dict[str, List[int]] = {}
    for li, ln in enumerate(lanes, 1):
        for nid in ln.get("node_ids", []):
            if li not in lane_membership.setdefault(nid, []):
                lane_membership[nid].append(li)

    printed_detail: set = set()
    visited_nodes: set = set()

    def fmt_node_lines(nid: str, prefix: str, indent: str = "  ", cur_lane: Optional[int] = None) -> List[str]:
        node = node_map[nid]
        visited_nodes.add(nid)
        en = node.get("english", "")
        en_s = f" ({en})" if (en and en != node["label"] and nid != root_id) else ""
        sref = str(node.get("source_ref") or "").strip()
        sref_s = f" `@{sref}`" if sref else ""
        nr = int(node.get("added_in_round", 1))
        rnd_s = ""
        if cur_round > 1 and nr > 1:
            rnd_s = f" *(+R{nr})*" if is_en else f" *（第 {nr} 轮新增）*"
        shared_s = ""
        if cur_lane is not None:
            others = [i for i in lane_membership.get(nid, []) if i != cur_lane]
            if others:
                shared_s = f" *(shared with Path {others[0]})*" if is_en else f" *（与路径 {others[0]} 共用）*"
        head = f"{prefix}**{node['label']}**{en_s}{sref_s}{rnd_s}{shared_s}: {node['summary']}" if is_en else (
            f"{prefix}**{node['label']}**{en_s}{sref_s}{rnd_s}{shared_s}：{node['summary']}"
        )
        out = [head]
        if nid not in printed_detail:
            printed_detail.add(nid)
            detail = str(node.get("detail") or "").strip()
            if detail:
                lbl_d = "Details" if is_en else "深入解析"
                out.append(f"{indent}- **{lbl_d}**: {detail}" if is_en else f"{indent}- **{lbl_d}**：{detail}")
            ana = str(node.get("analogy") or "").strip()
            if ana:
                lim = str(node.get("analogy_limit") or "").strip()
                ana_full = ana + ((f" ({T['limit']}: {lim})" if is_en else f"（{T['limit']}：{lim}）") if lim else "")
                out.append(f"{indent}- **{T['analogy']}**: {ana_full}" if is_en else f"{indent}- **{T['analogy']}**：{ana_full}")
            uv = node.get("unverified_claims") or []
            if uv:
                uv_s = "; ".join(str(c) for c in uv)
                out.append(f"{indent}- **[{T['unverified']}]**: {uv_s}" if is_en else f"{indent}- **[{T['unverified']}]**：{uv_s}")
        return out

    lines.append(f"## {T['core']}")
    lines.append("")
    lines.extend(fmt_node_lines(root_id, "- "))
    lines.append("")

    related = left_bfs + right_bfs
    if related:
        lines.append(f"## {T['related']}")
        lines.append("")
        for bid in related:
            rel, directed, forward, found = _resolve_edge(edges, root_id, bid)
            if not found:
                rel, directed, forward = bfs_rel.get(bid, ("", True, True))
            arrow = "↔" if not directed else ("→" if forward else "←")
            rel_tag = f"{arrow} [{rel}] " if rel else f"{arrow} "
            lines.extend(fmt_node_lines(bid, f"- {rel_tag}"))
        lines.append("")

    if lanes:
        lines.append(f"## {T['paths']}")
        lines.append("")
        for li, ln in enumerate(lanes, 1):
            ltitle = _strip_path_prefix(ln.get("title", "")) or T["path_n"].format(n=li)
            ln_anchor = ln.get("anchor_id") or root_id
            from_s = ""
            if ln_anchor != root_id and ln_anchor in node_map:
                from_s = f" ({T['from'].format(x=node_map[ln_anchor]['label'])})" if is_en else (
                    f"（{T['from'].format(x=node_map[ln_anchor]['label'])}）"
                )
            lines.append(f"### {T['path_n'].format(n=li)}: {ltitle}{from_s}" if is_en else f"### {T['path_n'].format(n=li)}：{ltitle}{from_s}")
            lines.append("")
            prev_id = ln_anchor
            for di, nid in enumerate(ln.get("node_ids", []), 1):
                rel, directed, forward, found = _resolve_edge(edges, prev_id, nid)
                if found and rel:
                    arrow = "↔" if not directed else ("→" if forward else "←")
                    step_prefix = f"{di}. {arrow} [{rel}] "
                else:
                    step_prefix = f"{di}. "
                lines.extend(fmt_node_lines(nid, step_prefix, indent="   ", cur_lane=li))
                if not ln.get("flat"):
                    prev_id = nid
            lines.append("")

    remaining = [n["id"] for n in data["nodes"] if n["id"] not in visited_nodes]
    if remaining:
        lines.append(f"## {T['other_nodes']}")
        lines.append("")
        for nid in remaining:
            lines.extend(fmt_node_lines(nid, "- "))
        lines.append("")

    closures = [c for c in data.get("closure_edges", []) if c.get("from") in node_map and c.get("to") in node_map]
    if closures:
        lines.append(f"## {T['closure']}")
        lines.append("")
        for ce in closures:
            fl = node_map[ce["from"]]["label"]
            tl = node_map[ce["to"]]["label"]
            clbl = str(ce.get("label") or "").strip()
            tail = (f": {clbl}" if is_en else f"：{clbl}") if clbl else ""
            lines.append(f"- **{fl}** → **{tl}**{tail}")
        lines.append("")

    if not data.get("terminal") and data.get("next_hops"):
        nh_hdr = "Next Follow-up Questions" if is_en else "下一步追问建议"
        rec_lbl = "Recommended" if is_en else "推荐"
        lines.append(f"## {nh_hdr}")
        lines.append("")
        for h in data["next_hops"]:
            rec_s = (f" *({rec_lbl})*" if is_en else f" *（{rec_lbl}）*") if h.get("recommended") else ""
            lines.append(
                f"- [ ] **{h['title']}**{rec_s}: {h['question']}" if is_en else f"- [ ] **{h['title']}**{rec_s}：{h['question']}"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _prefix_ids(svg: str, p: str) -> str:
    """Make SVG defs filter/marker ids unique per inline SVG without touching data-id attributes."""
    svg = re.sub(r'(\s)id="(sh|mk[^"]*)"', lambda m: f'{m.group(1)}id="{p}{m.group(2)}"', svg)
    return re.sub(r'url\(#(sh|mk[^"]*)\)', lambda m: f'url(#{p}{m.group(1)})', svg)


def _infer_round_focuses(graph: Dict[str, Any]) -> Dict[int, str]:
    """Resolve focus anchor node_id for each round 1..cur_round (from round_focuses or lane/node metadata)."""
    root_id = graph["root_id"]
    cur_round = int(graph.get("round", 1))
    node_map = {n["id"]: n for n in graph.get("nodes", [])}
    out: Dict[int, str] = {1: root_id}
    raw_rf = graph.get("round_focuses")
    if isinstance(raw_rf, dict):
        for k, v in raw_rf.items():
            try:
                rk = int(k)
            except (TypeError, ValueError):
                continue
            if isinstance(v, str) and v in node_map:
                out[rk] = v
    fvs = graph.get("focus_views") or {}
    if isinstance(fvs, dict):
        for fv_anchor, fv in fvs.items():
            if fv_anchor not in node_map or not isinstance(fv, dict):
                continue
            for ln in fv.get("lanes", []):
                m = re.match(r"^r(\d+)_lane_", str(ln.get("id") or ""))
                if m:
                    out.setdefault(int(m.group(1)), fv_anchor)
    for n in graph.get("nodes", []):
        nr = int(n.get("added_in_round", 1))
        pid = n.get("parent_id")
        if nr > 1 and nr not in out and isinstance(pid, str) and pid in node_map:
            out[nr] = pid
    if cur_round > 1 and graph.get("focus_id") in node_map:
        out.setdefault(cur_round, graph["focus_id"])
    return out


def _render_artifacts_in_memory(
    out_dir: Path,
    slug: str,
    suffix: str,
    graph: Dict[str, Any],
    args: argparse.Namespace,
    figure_src: Optional[str] = None,
) -> Tuple[
    List[Tuple[Path, str]],
    Path,
    Path,
    Path,
    Path,
    Dict[str, Any],
    Optional[Path],
    Optional[Dict[str, Any]],
    List[str],
    List[str],
]:
    """Build SVG/HTML documents in memory and check AABB collisions before touching disk."""
    lang = graph.get("language", "zh")
    cur_round = int(graph.get("round", 1))
    multi = cur_round > 1
    canon_name = f"{slug}{suffix}"
    over_name = f"{slug}-overview{suffix}"
    round_name = f"{slug}-r{cur_round}{suffix}"
    emit_overview = bool(getattr(args, "emit_overview", False))
    keep_history = bool(getattr(args, "keep_history", False))

    focus_svg, focus_meta = render_svg_and_layout(
        graph, compact=args.compact, focus_override=args.focus, overview=args.overview and not multi
    )
    geo_errors = list(focus_meta.get("geo_errors", []))
    geo_warnings = list(focus_meta.get("geo_warnings", []))

    if not multi:
        html_doc = render_html(
            graph,
            [{"key": "focus", "label": "", "svg": focus_svg, "meta": focus_meta, "in_seg": True}],
            compact=args.compact,
            figure_src=figure_src,
        )
        svg_p = out_dir / f"{canon_name}.svg"
        html_p = out_dir / f"{canon_name}.html"
        files = [
            (svg_p, focus_svg),
            (html_p, html_doc),
        ]
        r_svg_p, r_html_p = svg_p, html_p
        if keep_history:
            r_svg_p = out_dir / f"{round_name}.svg"
            r_html_p = out_dir / f"{round_name}.html"
            files.extend([(r_svg_p, focus_svg), (r_html_p, html_doc)])
        return files, svg_p, html_p, r_svg_p, r_html_p, focus_meta, None, None, geo_errors, geo_warnings

    over_svg, over_meta = render_svg_and_layout(graph, compact=args.compact, focus_override=args.focus, overview=True)
    geo_errors.extend(f"[overview] {e}" for e in over_meta.get("geo_errors", []))
    geo_warnings.extend(f"[overview] {w}" for w in over_meta.get("geo_warnings", []))

    views: List[Dict[str, Any]] = [
        {"key": "focus", "label": "聚焦视图" if lang != "en" else "Focus view", "svg": _prefix_ids(focus_svg, "f-"), "meta": focus_meta, "in_seg": True},
        {"key": "overview", "label": "完整图谱" if lang != "en" else "Full map", "svg": _prefix_ids(over_svg, "o-"), "meta": over_meta, "in_seg": True},
    ]
    round_focuses = _infer_round_focuses(graph)
    cur_anchor = focus_meta["anchor_id"]
    root_id = graph["root_id"]
    round_view_map: Dict[str, str] = {"1": "vr-overview", str(cur_round): "vr-focus"}
    anchor_to_vkey: Dict[str, str] = {cur_anchor: "focus"}
    if not args.focus:
        for r_idx in range(2, cur_round):
            rf_anchor = round_focuses.get(r_idx)
            if not rf_anchor:
                continue
            if rf_anchor in anchor_to_vkey:
                round_view_map[str(r_idx)] = f"vr-{anchor_to_vkey[rf_anchor]}"
                continue
            if rf_anchor == root_id:
                round_view_map[str(r_idx)] = "vr-overview"
                continue
            vkey = f"r{r_idx}"
            h_svg, h_meta = render_svg_and_layout(
                graph, compact=args.compact, focus_override=rf_anchor, overview=False, badge_round=r_idx
            )
            geo_errors.extend(f"[{vkey}] {e}" for e in h_meta.get("geo_errors", []))
            geo_warnings.extend(f"[{vkey}] {w}" for w in h_meta.get("geo_warnings", []))
            views.append(
                {
                    "key": vkey,
                    "label": f"R{r_idx}",
                    "svg": _prefix_ids(h_svg, f"{vkey}-"),
                    "meta": h_meta,
                    "in_seg": False,
                }
            )
            anchor_to_vkey[rf_anchor] = vkey
            round_view_map[str(r_idx)] = f"vr-{vkey}"

    prefer_overview = bool(args.overview or graph.get("terminal") is True)
    first = "overview" if prefer_overview else "focus"
    main_html_doc = render_html(
        graph, views, compact=args.compact, default_key=first, figure_src=figure_src, round_view_map=round_view_map
    )
    shown_svg_doc = over_svg if prefer_overview else focus_svg
    svg_p = out_dir / f"{canon_name}.svg"
    main_html_p = out_dir / f"{canon_name}.html"

    files = [
        (svg_p, shown_svg_doc),
        (main_html_p, main_html_doc),
    ]
    r_svg_p, r_html_p = svg_p, main_html_p
    if keep_history:
        r_svg_p = out_dir / f"{round_name}.svg"
        r_html_p = out_dir / f"{round_name}.html"
        files.extend([(r_svg_p, shown_svg_doc), (r_html_p, main_html_doc)])

    over_html_p: Optional[Path] = None
    if emit_overview:
        over_html_p = out_dir / f"{over_name}.html"
        over_html_doc = render_html(
            graph, views, compact=args.compact, default_key="overview", figure_src=figure_src, round_view_map=round_view_map
        )
        files.append((over_html_p, over_html_doc))

    shown_meta = over_meta if prefer_overview else focus_meta
    return files, svg_p, main_html_p, r_svg_p, r_html_p, shown_meta, over_html_p, over_meta, geo_errors, geo_warnings


def _parse_merge_handle(merge_arg: str) -> Tuple[str, Optional[str], Optional[int]]:
    """Parse optional '<target>@<graph_id>#r<round>' handle syntax."""
    m = re.match(r"^(?P<target>.+)@(?P<gid>[^@#]+)#r(?P<rnd>\d+)$", merge_arg.strip())
    if m:
        return m.group("target"), m.group("gid"), int(m.group("rnd"))
    return merge_arg.strip(), None, None


def _list_available_handles(bucket_dirs: Sequence[Path]) -> List[str]:
    handles: List[str] = []
    seen_paths: set = set()
    for b in bucket_dirs:
        rb = b.resolve()
        if not rb.is_dir():
            continue
        for gp in sorted(rb.glob("*/graph.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            rgp = gp.resolve()
            if rgp in seen_paths:
                continue
            seen_paths.add(rgp)
            try:
                g = json.loads(rgp.read_text(encoding="utf-8"))
                gid = g.get("graph_id") or safe_slug(g.get("slug") or g.get("root_id") or gp.parent.name)
                rnd = int(g.get("round", 1))
                handles.append(f"{rgp}@{gid}#r{rnd}")
            except Exception:
                continue
    return handles[:10]


def _resolve_merge_source(merge_arg: str, bucket_dirs: Sequence[Path]) -> Path:
    target_arg, _, _ = _parse_merge_handle(merge_arg)
    seen: List[Path] = []
    for b in bucket_dirs:
        rb = b.resolve()
        if rb not in seen:
            seen.append(rb)
    if target_arg == "latest":
        candidates = [b / "latest.json" for b in seen if (b / "latest.json").is_file()]
        if not candidates:
            raise FileNotFoundError(f"latest.json not found in {[str(b) for b in seen]}")
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        ptr = json.loads(candidates[0].read_text(encoding="utf-8"))
        return Path(ptr["graph_path"]).expanduser().resolve()
    cand = Path(target_arg).expanduser()
    if cand.is_file() or any(sep in target_arg for sep in ("/", "\\")) or target_arg.endswith(".json"):
        return cand.resolve()
    if re.fullmatch(r"[a-zA-Z0-9_-]+", target_arg):
        slug_hits = [b / target_arg / "graph.json" for b in seen if (b / target_arg / "graph.json").is_file()]
        if slug_hits:
            slug_hits.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return slug_hits[0].resolve()
        return (seen[0] / target_arg / "graph.json").resolve()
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
    parser.add_argument("--report", action="store_true", help="Validate, merge, render, write files, and emit full JSON report with outline.")
    parser.add_argument("--merge", metavar="PREV_GRAPH", help="Merge delta into previous graph.json ('latest', merge_handle, path, or slug).")
    parser.add_argument("--out-graph", help="Output path for merged graph.json (default: next to previous graph, or out-dir/graph.json).")
    parser.add_argument("--out-dir", help="Directory to write .svg, .html, and graph.json.")
    parser.add_argument("--keep-history", action="store_true", help="Also emit immutable per-round <slug>-r<N>.html/.svg snapshots.")
    parser.add_argument("--emit-overview", action="store_true", help="Also emit a separate <slug>-overview.html file in round >= 2.")
    parser.add_argument("--image", metavar="IMAGE_PATH", help="Optional local raster image (PNG/JPEG/WebP/GIF; >2 MB auto-downscaled) for figure mode.")
    parser.add_argument("--no-auto-resize", action="store_true", help="Strictly reject raster images > 2 MB instead of auto-downscaling.")
    parser.add_argument("--pdf", metavar="PDF_PATH", help="Optional local PDF file to rasterize a single page for figure mode.")
    parser.add_argument("--page", type=int, default=1, help="1-based page number when using --pdf (default: 1).")
    parser.add_argument("--crop", metavar="X1,Y1,X2,Y2", help="Optional crop box in 0..100 percentages applied to --image or --pdf.")
    parser.add_argument(
        "--grid-preview",
        metavar="GRID_PNG_PATH",
        help="Write a zero-padding 0..100%% coordinate grid preview PNG for --image or --pdf [--page] [--crop] and exit.",
    )
    parser.add_argument("--focus", help="Override focus_id when rendering.")
    parser.add_argument("--overview", action="store_true", help="Render the full accumulated map instead of the focus view.")
    parser.add_argument("--compact", action="store_true", help="Render a smaller variant for inline embedding.")
    parser.add_argument("--export-md", metavar="MD_PATH", help="Write structured Markdown study notes to MD_PATH.")
    parser.add_argument("--outline", action="store_true", help="Print a plain-text outline to stdout.")
    parser.add_argument("--markdown", action="store_true", help="Print structured Markdown study notes to stdout.")
    parser.add_argument("--mermaid", action="store_true", help="Print a Mermaid flowchart to stdout.")
    args = parser.parse_args(argv)

    if args.self_check:
        ok, failures = check_palette_contrast()
        print(json.dumps({"ok": ok, "failures": failures, "renderer_version": RENDERER_VERSION, "schema_version": SCHEMA_VERSION}, ensure_ascii=False, indent=2))
        return 0 if ok else 4

    if args.grid_preview:
        if bool(args.image) == bool(args.pdf):
            print(
                json.dumps({"ok": False, "errors": ["--grid-preview requires either --image or --pdf (not both)."], "warnings": []}, ensure_ascii=False, indent=2),
                file=sys.stderr,
            )
            return 4
        gp_warns: List[str] = []
        try:
            gp_crop = _parse_crop_box(args.crop, warnings_out=gp_warns)
            if args.image:
                src_b, _, _, iw = prepare_raster_image(
                    Path(args.image).expanduser().resolve(),
                    allow_resize=not bool(args.no_auto_resize),
                    crop_box=gp_crop,
                )
            else:
                src_b, _, _, iw = extract_pdf_page_png(
                    Path(args.pdf).expanduser().resolve(),
                    page_num=int(args.page),
                    crop_box=gp_crop,
                )
            gp_warns.extend(iw)
            grid_b, gw, gh = render_grid_preview_png(src_b)
            gp_out = Path(args.grid_preview).expanduser().resolve()
            gp_out.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_bytes(gp_out, grid_b)
        except ValueError as exc:
            print(json.dumps({"ok": False, "errors": [str(exc)], "warnings": gp_warns}, ensure_ascii=False, indent=2), file=sys.stderr)
            return 4
        print(
            json.dumps(
                {
                    "ok": True,
                    "renderer_version": RENDERER_VERSION,
                    "grid_preview_path": str(gp_out),
                    "width": gw,
                    "height": gh,
                    "warnings": gp_warns,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    use_stdin = args.stdin or args.input_json == "-"
    if not use_stdin and not args.input_json:
        print(json.dumps({"ok": False, "errors": ["Missing input_json (pass a file path, '-', or --stdin)."]}, ensure_ascii=False), file=sys.stderr)
        return 2

    in_path: Optional[Path] = None
    norm_warnings: List[str] = []
    try:
        if use_stdin:
            raw_text = sys.stdin.read()
        else:
            in_path = Path(args.input_json).expanduser().resolve()
            raw_text = in_path.read_text(encoding="utf-8")
        clean_text, pre_warns = sanitize_json_text(raw_text)
        norm_warnings.extend(pre_warns)
        raw_payload = json.loads(clean_text)
    except Exception as exc:
        print(json.dumps({"ok": False, "errors": [f"Failed to read JSON: {exc}"]}, ensure_ascii=False), file=sys.stderr)
        return 2

    img_bytes: Optional[bytes] = None
    img_ext: Optional[str] = None
    img_mime: Optional[str] = None
    if args.image and args.pdf:
        out_stream = sys.stdout if args.lint else sys.stderr
        print(json.dumps({"ok": False, "errors": ["Pass either --image or --pdf, not both."], "warnings": []}, ensure_ascii=False, indent=2), file=out_stream)
        return 4
    if args.image or args.pdf:
        try:
            crop_box = _parse_crop_box(args.crop, warnings_out=norm_warnings)
            if args.image:
                img_bytes, img_ext, img_mime, img_warns = prepare_raster_image(
                    Path(args.image).expanduser().resolve(),
                    allow_resize=not bool(args.no_auto_resize),
                    crop_box=crop_box,
                )
            else:
                img_bytes, img_ext, img_mime, img_warns = extract_pdf_page_png(
                    Path(args.pdf).expanduser().resolve(),
                    page_num=int(args.page),
                    crop_box=crop_box,
                )
            norm_warnings.extend(img_warns)
        except ValueError as exc:
            out_stream = sys.stdout if args.lint else sys.stderr
            print(json.dumps({"ok": False, "errors": [str(exc)], "warnings": []}, ensure_ascii=False, indent=2), file=out_stream)
            return 4
    elif args.crop:
        out_stream = sys.stdout if args.lint else sys.stderr
        print(json.dumps({"ok": False, "errors": ["--crop requires --image or --pdf."], "warnings": []}, ensure_ascii=False, indent=2), file=out_stream)
        return 4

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
        merge_target, handle_gid, handle_rnd = _parse_merge_handle(args.merge)
        try:
            prev_path = _resolve_merge_source(args.merge, candidate_buckets)
            prev_data = json.loads(prev_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(json.dumps({"ok": False, "errors": [f"Failed to read previous graph ({args.merge}): {exc}"]}, ensure_ascii=False), file=sys.stderr)
            return 2

        prev_gid = prev_data.get("graph_id") or safe_slug(prev_data.get("slug") or prev_data.get("root_id") or "subgraph")
        prev_slug = safe_slug(prev_data.get("slug") or prev_data.get("root_id") or "subgraph")
        prev_rnd = int(prev_data.get("round", 1))

        if handle_gid is not None and handle_gid != prev_gid:
            out_stream = sys.stdout if args.lint else sys.stderr
            print(
                json.dumps(
                    {
                        "ok": False,
                        "errors": [f"merge_handle graph_id mismatch: expected '{handle_gid}', found '{prev_gid}' in {prev_path}."],
                        "warnings": [],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                file=out_stream,
            )
            return 4

        # Guard --merge latest BEFORE normalize_payload fills graph_id from prev_data!
        if merge_target == "latest" and isinstance(raw_payload, dict):
            raw_gid = raw_payload.get("graph_id", "").strip() if _is_nonempty_str(raw_payload.get("graph_id")) else ""
            raw_slug = safe_slug(raw_payload["slug"]) if _is_nonempty_str(raw_payload.get("slug")) else ""
            avail = _list_available_handles(candidate_buckets)
            if not raw_gid and not raw_slug:
                out_stream = sys.stdout if args.lint else sys.stderr
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "errors": [
                                f"--merge latest requires 'graph_id' or 'slug' in delta payload to prevent wrong-graph merge "
                                f"(or pass an explicit merge_handle). Available graphs: {avail}"
                            ],
                            "warnings": [],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    file=out_stream,
                )
                return 4
            if (raw_gid and raw_gid != prev_gid) or (raw_slug and raw_slug != prev_slug):
                out_stream = sys.stdout if args.lint else sys.stderr
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "errors": [
                                f"--merge latest target mismatch: latest is graph_id='{prev_gid}' (slug='{prev_slug}'), "
                                f"but delta specifies graph_id='{raw_gid or '?'}' (slug='{raw_slug or '?'}'). "
                                f"Available graphs: {avail}"
                            ],
                            "warnings": [],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    file=out_stream,
                )
                return 4

        if handle_rnd is not None and handle_rnd != prev_rnd:
            # Allow exact idempotent replay if delta_id was already applied; otherwise reject handle round mismatch.
            tmp_norm = normalize_payload(raw_payload, prev_graph=prev_data) if isinstance(raw_payload, dict) else {}
            d_id = tmp_norm.get("delta_id") if isinstance(tmp_norm, dict) else None
            if not (d_id and d_id in prev_data.get("applied_deltas", [])):
                out_stream = sys.stdout if args.lint else sys.stderr
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "errors": [
                                f"merge_handle round mismatch: handle specifies #r{handle_rnd}, "
                                f"but {prev_path} is at round {prev_rnd}."
                            ],
                            "warnings": [],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    file=out_stream,
                )
                return 4

    try:
        payload = normalize_payload(raw_payload, prev_graph=prev_data, warnings_out=norm_warnings)
    except ValueError as exc:
        out_stream = sys.stdout if args.lint else sys.stderr
        print(json.dumps({"ok": False, "errors": [str(exc)], "warnings": norm_warnings}, ensure_ascii=False, indent=2), file=out_stream)
        return 4

    errors, warnings = lint_payload(payload, prev_data=prev_data)
    warnings = norm_warnings + [w for w in warnings if w not in norm_warnings]
    merge_target_raw = _parse_merge_handle(args.merge)[0] if args.merge else ""
    uses_explicit_target = bool(args.out_dir) or bool(
        merge_target_raw
        and (any(sep in merge_target_raw for sep in ("/", "\\")) or merge_target_raw.endswith(".json"))
    )
    if dir_warn and not uses_explicit_target:
        warnings.append(dir_warn)
    if errors:
        out_stream = sys.stdout if args.lint else sys.stderr
        print(json.dumps({"ok": False, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2), file=out_stream)
        return 4

    if args.merge:
        assert prev_data is not None
        try:
            graph = merge_delta(prev_data, payload)
        except ValueError as exc:
            out_stream = sys.stdout if args.lint else sys.stderr
            print(json.dumps({"ok": False, "errors": [str(exc)], "warnings": warnings}, ensure_ascii=False, indent=2), file=out_stream)
            return 4
        post_err, post_warn = lint_payload(graph)
        warnings.extend(w for w in post_warn if w not in warnings)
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
    graph["schema_version"] = SCHEMA_VERSION
    if not _is_nonempty_str(graph.get("graph_id")):
        graph["graph_id"] = slug
    graph_id = graph["graph_id"]
    graph.pop("add_lanes", None)
    graph.pop("_auto_base_round", None)

    if args.out_dir:
        out_dir = Path(args.out_dir).expanduser().resolve()
    elif prev_path is not None:
        out_dir = prev_path.parent
    else:
        out_dir = bucket_dir / slug

    # Attach or inherit figure image metadata (NEVER store base64 in graph.json).
    figure_src: Optional[str] = None
    inherited_fig_bytes: Optional[bytes] = None
    if img_bytes is not None and img_ext is not None and img_mime is not None:
        fig_filename = f"source_figure.{img_ext}"
        graph["figure_file"] = fig_filename
        graph["figure_mime"] = img_mime
        if len(img_bytes) <= INLINE_IMAGE_MAX_BYTES:
            b64 = base64.b64encode(img_bytes).decode("ascii")
            figure_src = f"data:{img_mime};base64,{b64}"
        else:
            figure_src = fig_filename
            warnings.append(
                f"Source figure ({len(img_bytes)} B) exceeds 512 KB inline cap; linked as relative '{fig_filename}'."
            )
    elif _is_nonempty_str(graph.get("figure_file")):
        fig_filename = graph["figure_file"]
        fig_mime = graph.get("figure_mime") or "image/png"
        cand_fig_paths = [out_dir / fig_filename]
        if prev_path is not None:
            cand_fig_paths.append(prev_path.parent / fig_filename)
        for cfp in cand_fig_paths:
            if cfp.is_file():
                try:
                    fbytes, _, detected_mime = validate_raster_image(cfp)
                    fig_mime = detected_mime
                    if out_dir / fig_filename != cfp:
                        inherited_fig_bytes = fbytes
                    if len(fbytes) <= INLINE_IMAGE_MAX_BYTES:
                        b64 = base64.b64encode(fbytes).decode("ascii")
                        figure_src = f"data:{fig_mime};base64,{b64}"
                    else:
                        figure_src = fig_filename
                        warnings.append(
                            f"Inherited figure ({len(fbytes)} B) exceeds 512 KB inline cap; linked as '{fig_filename}'."
                        )
                except ValueError as exc:
                    warnings.append(f"Skipped invalid inherited figure '{cfp}': {exc}")
                break

    graph_out = Path(args.out_graph).expanduser().resolve() if args.out_graph else (out_dir / "graph.json")
    suffix = "-compact" if args.compact else ""

    (
        files_to_write,
        svg_path,
        html_path,
        round_svg_path,
        round_html_path,
        meta,
        overview_html,
        over_meta,
        geo_err,
        geo_warn,
    ) = _render_artifacts_in_memory(out_dir, slug, suffix, graph, args, figure_src=figure_src)
    warnings.extend(geo_warn)
    if geo_err:
        out_stream = sys.stdout if args.lint else sys.stderr
        print(json.dumps({"ok": False, "errors": geo_err, "warnings": warnings}, ensure_ascii=False, indent=2), file=out_stream)
        return 4

    if args.lint:
        print(json.dumps({"ok": True, "errors": [], "warnings": warnings}, ensure_ascii=False, indent=2))
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    lock_fh = None
    try:
        try:
            import fcntl
            lock_fh = open(out_dir / ".lock", "w", encoding="utf-8")
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        except ImportError:
            pass

        if args.merge and prev_path is not None and graph_out == prev_path and graph_out.exists():
            latest_prev = json.loads(graph_out.read_text(encoding="utf-8"))
            if int(latest_prev.get("round", 1)) != int(prev_data.get("round", 1)):  # type: ignore[union-attr]
                raise ValueError(
                    f"Concurrent update detected on {graph_out}: expected round {prev_data.get('round', 1)}, "  # type: ignore[union-attr]
                    f"found round {latest_prev.get('round', 1)}."
                )

        if img_bytes is not None and graph.get("figure_file"):
            _atomic_write_bytes(out_dir / graph["figure_file"], img_bytes)
        elif inherited_fig_bytes is not None and graph.get("figure_file"):
            _atomic_write_bytes(out_dir / graph["figure_file"], inherited_fig_bytes)

        graph_json_str = json.dumps(graph, ensure_ascii=False, indent=2)
        for fpath, content in files_to_write:
            _atomic_write_text(fpath, content)
        _atomic_write_text(graph_out, graph_json_str)
        if args.export_md:
            md_out_path = Path(args.export_md).expanduser().resolve()
            _atomic_write_text(md_out_path, render_markdown_notes(graph, focus_override=args.focus))

        cur_round = int(graph.get("round", 1))
        merge_handle = f"{graph_out}@{graph_id}#r{cur_round}"
        try:
            _atomic_write_text(
                bucket_dir / "latest.json",
                json.dumps(
                    {
                        "slug": slug,
                        "graph_id": graph_id,
                        "graph_path": str(graph_out),
                        "merge_handle": merge_handle,
                        "round": cur_round,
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
        if graph.get("figure_file"):
            protected.append(out_dir / graph["figure_file"])
        clean_warn = _safe_clean_input(in_path, protected)
        if clean_warn:
            warnings.append(clean_warn)

    outline_str = render_ascii_outline(graph, focus_override=args.focus, overview=args.overview)
    if not args.report:
        if args.outline:
            print(outline_str)
            return 0
        if args.markdown:
            print(render_markdown_notes(graph, focus_override=args.focus), end="")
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

    cur_round = int(graph.get("round", 1))
    merge_handle = f"{graph_out}@{graph_id}#r{cur_round}"
    stats_obj: Dict[str, Any] = {
        "total_nodes": len(graph.get("nodes", [])),
        "total_edges": len(graph.get("edges", [])),
        "focus": view_stats(meta),
    }
    if over_meta is not None:
        stats_obj["overview"] = view_stats(over_meta)

    result: Dict[str, Any] = {
        "ok": True,
        "renderer_version": RENDERER_VERSION,
        "schema_version": graph.get("schema_version", SCHEMA_VERSION),
        "graph_id": graph_id,
        "slug": slug,
        "round": cur_round,
        "mode": graph.get("mode", "concept"),
        "root_id": graph["root_id"],
        "focus_id": meta["anchor_id"],
        "terminal": bool(graph.get("terminal", False)),
        "path": [c["label"] for c in meta["breadcrumbs"]],
        "new_node_ids": meta["new_node_ids"],
        "svg_path": str(svg_path),
        "html_path": str(html_path),
        "round_svg_path": str(round_svg_path),
        "round_html_path": str(round_html_path),
        "graph_path": str(graph_out),
        "merge_handle": merge_handle,
        "canvas_w": meta["canvas_w"],
        "canvas_h": meta["canvas_h"],
        "focus": view_stats(meta),
        "stats": stats_obj,
        "next_hops": [
            {
                "node_id": h["node_id"],
                "title": h["title"],
                "question": h["question"],
                **({"recommended": True} if h.get("recommended") else {}),
            }
            for h in graph.get("next_hops", [])
        ],
        "outline": outline_str,
        "warnings": warnings,
    }
    if over_meta is not None:
        result["overview"] = view_stats(over_meta)
    if overview_html is not None:
        result["overview_html_path"] = str(overview_html)
    if args.export_md:
        result["markdown_path"] = str(Path(args.export_md).expanduser().resolve())
    if graph.get("figure_file"):
        result["figure_path"] = str(out_dir / graph["figure_file"])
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
