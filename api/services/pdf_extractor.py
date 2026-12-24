"""
api/services/pdf_extractor.py — Page-by-page PDF text extraction.

Engine strategy:
  1. Primary: PyMuPDF (fitz) — fastest, rich span/font/bbox extraction.
  2. Resilient fallback: pdfplumber (pdfminer.six) + pypdf — pure-Python
     engine used automatically if PyMuPDF cannot be imported or its native
     DLL is blocked by OS application control policies (e.g. Windows WDAC /
     Smart App Control).

Capabilities across BOTH engines:
  - Extracts text page by page with 1-indexed page numbers
  - Preserves original raw text for evidence verification
  - Detects section headings using font size, bold weight, and heading patterns
  - Removes repeated running headers and footers across multi-page documents
  - Records bounding boxes [x0, y0, x1, y1] for each extracted text segment
  - Handles empty pages, corrupted PDFs, and password-protected PDFs gracefully
  - Detects scanned PDFs/pages (low text + embedded raster images)
  - Optional Tesseract OCR fallback when pytesseract + tesseract binary exist
  - Reports actual processing latency (ms) and per-page extraction stats
"""
from __future__ import annotations

import logging
import re
import shutil
import statistics
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Typed extraction exceptions
# ---------------------------------------------------------------------------

class PDFExtractionError(Exception):
    """Base error for PDF extraction failures."""


class CorruptedPDFError(PDFExtractionError):
    """Raised when the file is not a valid PDF or is structurally corrupted."""


class PasswordProtectedPDFError(PDFExtractionError):
    """Raised when the PDF requires a password to read."""


class EmptyPDFError(PDFExtractionError):
    """Raised when the PDF has zero pages."""


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------

@dataclass
class ExtractedSegment:
    page_number: int
    segment_index: int
    section_heading: Optional[str]
    text_content: str
    raw_text: str
    bbox: Optional[List[float]]
    extraction_method: str  # "pymupdf" | "pdfplumber" | "tesseract_ocr" | "empty"
    is_scanned_page: bool = False
    char_count: int = 0


@dataclass
class PDFExtractionResult:
    page_count: int
    segments: List[ExtractedSegment] = field(default_factory=list)
    is_scanned: bool = False
    scanned_pages: int = 0
    empty_pages: int = 0
    headers_removed_count: int = 0
    ocr_used: bool = False
    ocr_available: bool = False
    extraction_method: str = "pymupdf"
    latency_ms: float = 0.0
    warnings: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Heading & header/footer heuristics
# ---------------------------------------------------------------------------

_PAGE_NUM_PATTERN = re.compile(
    r"^\s*(page\s+\d+(\s+of\s+\d+)?|\d+\s*/\s*\d+|\-\s*\d+\s*\-|\d+)\s*$",
    re.IGNORECASE,
)

_NUMBERED_HEADING_PATTERN = re.compile(
    r"^\s*(?:section|article|chapter|part|appendix|schedule|exhibit)?\s*"
    r"(?:[IVXLCDM]+|\d+(?:\.\d+)*)\s*[\.\:\-\)]\s+\S+",
    re.IGNORECASE,
)

_WHITESPACE_RE = re.compile(r"[ \t]+")
_DIGITS_RE = re.compile(r"\d+")


def _normalize_for_repeat_check(line: str) -> str:
    cleaned = _WHITESPACE_RE.sub(" ", line.strip().lower())
    cleaned = _DIGITS_RE.sub("#", cleaned)
    return cleaned


def _looks_like_heading(
    text: str,
    max_font_size: float,
    body_font_size: float,
    is_bold: bool,
) -> bool:
    stripped = text.strip()
    if not stripped or len(stripped) > 120:
        return False
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    if len(lines) > 2:
        return False
    if stripped.endswith(".") and len(stripped) > 65:
        return False

    if body_font_size > 0 and max_font_size >= body_font_size + 1.5:
        return True

    if _NUMBERED_HEADING_PATTERN.match(lines[0]) and len(stripped) <= 95:
        if is_bold or max_font_size >= body_font_size:
            return True

    letters = [c for c in stripped if c.isalpha()]
    if len(letters) >= 4 and stripped.isupper() and len(stripped) <= 75:
        return True

    if is_bold and len(stripped) <= 65 and not stripped.endswith(","):
        if re.match(r"^[A-Z][A-Za-z0-9\s,&\-/\(\)\:]+$", lines[0]):
            return True

    return False


def _clean_text(text: str) -> str:
    lines = [_WHITESPACE_RE.sub(" ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def is_tesseract_available() -> bool:
    if shutil.which("tesseract") is None:
        return False
    try:
        import pytesseract  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except ImportError:
        return False


def _try_import_fitz():
    """Attempt to import PyMuPDF; return module or None if unavailable/blocked."""
    try:
        import pymupdf  # type: ignore[import-not-found]
        return pymupdf
    except Exception:
        try:
            import fitz  # type: ignore[import-not-found]
            return fitz
        except Exception as exc:
            logger.warning(
                "PyMuPDF unavailable (%s); falling back to pure-Python pdfplumber/pypdf extractor.",
                exc,
            )
            return None


def _run_ocr_on_fitz_page(page: object, dpi: int = 200) -> str:
    import io
    import pytesseract
    from PIL import Image

    pix = page.get_pixmap(dpi=dpi)  # type: ignore[attr-defined]
    img_bytes = pix.tobytes("png")
    with Image.open(io.BytesIO(img_bytes)) as img:
        return pytesseract.image_to_string(img) or ""


def _run_ocr_on_pdfplumber_page(page: object, dpi: int = 200) -> str:
    import pytesseract

    pil_img = page.to_image(resolution=dpi).original  # type: ignore[attr-defined]
    return pytesseract.image_to_string(pil_img) or ""


# ---------------------------------------------------------------------------
# Internal page block representation
# ---------------------------------------------------------------------------

@dataclass
class _RawBlock:
    page_number: int
    text: str
    bbox: List[float]
    max_font_size: float
    is_bold: bool
    extraction_method: str = "pymupdf"
    is_scanned_page: bool = False


def _detect_repeated_headers_footers(
    pages_blocks: List[List[_RawBlock]],
    page_count: int,
) -> Set[str]:
    if page_count < 3:
        return set()

    edge_counter: Counter[str] = Counter()
    for blocks in pages_blocks:
        if not blocks:
            continue
        seen_on_page: Set[str] = set()
        candidates: List[_RawBlock] = [blocks[0]]
        if len(blocks) >= 2:
            candidates.append(blocks[-1])

        for blk in candidates:
            for ln in blk.text.splitlines():
                stripped = ln.strip()
                if not stripped or len(stripped) > 140:
                    continue
                if _PAGE_NUM_PATTERN.match(stripped):
                    continue
                norm = _normalize_for_repeat_check(stripped)
                if norm and norm not in seen_on_page:
                    seen_on_page.add(norm)
                    edge_counter[norm] += 1

    threshold = max(2, int(page_count * 0.6))
    return {norm for norm, count in edge_counter.items() if count >= threshold}


def _finalize_segments(
    pages_blocks: List[List[_RawBlock]],
    all_font_sizes: List[float],
    page_is_scanned: List[bool],
    page_count: int,
    base_method: str,
    ocr_used: bool,
    ocr_available: bool,
    warnings: List[str],
    start_time: float,
) -> PDFExtractionResult:
    body_font_size = statistics.median(all_font_sizes) if all_font_sizes else 0.0
    repeated_edge_norms = _detect_repeated_headers_footers(pages_blocks, page_count)

    segments: List[ExtractedSegment] = []
    headers_removed_count = 0
    empty_pages = 0
    scanned_pages = sum(1 for flag in page_is_scanned if flag)
    current_heading: Optional[str] = None

    for page_idx, blocks in enumerate(pages_blocks):
        page_num = page_idx + 1
        scanned_flag = page_is_scanned[page_idx]
        seg_idx = 0
        page_segments_before = len(segments)
        stripped_header_raw: List[str] = []
        stripped_footer_raw: List[str] = []

        for blk_pos, blk in enumerate(blocks):
            raw_text = blk.text
            lines = raw_text.splitlines()
            filtered_lines: List[str] = []

            is_edge_block = blk_pos == 0 or blk_pos == len(blocks) - 1
            for ln in lines:
                stripped = ln.strip()
                if not stripped:
                    continue
                norm = _normalize_for_repeat_check(stripped)
                if is_edge_block and (
                    norm in repeated_edge_norms or _PAGE_NUM_PATTERN.match(stripped)
                ):
                    headers_removed_count += 1
                    continue
                filtered_lines.append(stripped)

            cleaned = _clean_text("\n".join(filtered_lines))
            if not cleaned:
                if blk_pos == 0:
                    stripped_header_raw.append(raw_text)
                else:
                    stripped_footer_raw.append(raw_text)
                continue

            if blk.extraction_method != "tesseract_ocr" and _looks_like_heading(
                cleaned, blk.max_font_size, body_font_size, blk.is_bold
            ):
                current_heading = cleaned.replace("\n", " ")[:200]

            segments.append(
                ExtractedSegment(
                    page_number=page_num,
                    segment_index=seg_idx,
                    section_heading=current_heading,
                    text_content=cleaned,
                    raw_text=raw_text,
                    bbox=blk.bbox,
                    extraction_method=blk.extraction_method,
                    is_scanned_page=scanned_flag,
                    char_count=len(cleaned),
                )
            )
            seg_idx += 1

        # Preserve stripped header/footer raw text on the page's edge segments
        # so raw evidence remains completely faithful to the source PDF.
        page_segs = segments[page_segments_before:]
        if page_segs:
            if stripped_header_raw:
                prefix = "\n".join(stripped_header_raw)
                page_segs[0].raw_text = f"{prefix}\n{page_segs[0].raw_text}"
            if stripped_footer_raw:
                suffix = "\n".join(stripped_footer_raw)
                page_segs[-1].raw_text = f"{page_segs[-1].raw_text}\n{suffix}"

        if len(segments) == page_segments_before:
            empty_pages += 1
            segments.append(
                ExtractedSegment(
                    page_number=page_num,
                    segment_index=0,
                    section_heading=None,
                    text_content="",
                    raw_text="",
                    bbox=None,
                    extraction_method="empty",
                    is_scanned_page=scanned_flag,
                    char_count=0,
                )
            )

    if ocr_used and scanned_pages < page_count:
        overall_method = f"{base_method}+tesseract_ocr"
    elif ocr_used:
        overall_method = "tesseract_ocr"
    else:
        overall_method = base_method

    is_scanned = scanned_pages > 0 and (scanned_pages / page_count) >= 0.5
    latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)

    return PDFExtractionResult(
        page_count=page_count,
        segments=segments,
        is_scanned=is_scanned,
        scanned_pages=scanned_pages,
        empty_pages=empty_pages,
        headers_removed_count=headers_removed_count,
        ocr_used=ocr_used,
        ocr_available=ocr_available,
        extraction_method=overall_method,
        latency_ms=latency_ms,
        warnings=list(dict.fromkeys(warnings)),
    )


# ---------------------------------------------------------------------------
# Engine 1: PyMuPDF (fitz)
# ---------------------------------------------------------------------------

def _serialize_table_rows(raw_table: list) -> List[str]:
    """Convert a 2D table matrix into header-labeled row strings for clause extraction."""
    if not raw_table or len(raw_table) < 2:
        return []
    headers = [re.sub(r"\s+", " ", str(cell or "")).strip() for cell in raw_table[0]]
    rows_out: List[str] = []
    for row in raw_table[1:]:
        pairs: List[str] = []
        for idx, cell in enumerate(row):
            val = re.sub(r"\s+", " ", str(cell or "")).strip()
            if not val:
                continue
            hdr = headers[idx] if idx < len(headers) and headers[idx] else f"Column {idx + 1}"
            pairs.append(f"{hdr}: {val}")
        if pairs:
            rows_out.append("; ".join(pairs) + ".")
    return rows_out


def _extract_tables_fitz(page: object, page_number: int) -> List[_RawBlock]:
    out: List[_RawBlock] = []
    try:
        finder = page.find_tables()  # type: ignore[attr-defined]
        tables = getattr(finder, "tables", []) or []
    except Exception:
        return out
    for tbl in tables:
        try:
            data = tbl.extract()
            row_lines = _serialize_table_rows(data)
            if not row_lines:
                continue
            bbox = [round(float(v), 2) for v in tbl.bbox]
            out.append(
                _RawBlock(
                    page_number=page_number,
                    text="\n".join(row_lines),
                    bbox=bbox,
                    max_font_size=10.0,
                    is_bold=False,
                    extraction_method="pymupdf",
                )
            )
        except Exception:
            continue
    return out


def _extract_blocks_fitz(page: object, page_number: int) -> Tuple[List[_RawBlock], List[float], bool]:
    page_dict = page.get_text("dict")  # type: ignore[attr-defined]
    blocks_raw = page_dict.get("blocks", [])
    has_images = False
    font_sizes: List[float] = []
    parsed_blocks: List[_RawBlock] = []

    for blk in blocks_raw:
        btype = blk.get("type", 0)
        if btype == 1:
            has_images = True
            continue
        if btype != 0:
            continue

        lines_out: List[str] = []
        max_size = 0.0
        bold_chars = 0
        total_chars = 0

        for line in blk.get("lines", []):
            span_texts: List[str] = []
            for span in line.get("spans", []):
                stext = span.get("text", "")
                if not stext:
                    continue
                span_texts.append(stext)
                stripped_len = len(stext.strip())
                if stripped_len > 0:
                    size = float(span.get("size", 0.0))
                    if size > 0:
                        font_sizes.append(size)
                        if size > max_size:
                            max_size = size
                    flags = int(span.get("flags", 0))
                    font_name = str(span.get("font", "")).lower()
                    is_span_bold = bool(flags & 16) or ("bold" in font_name) or ("black" in font_name)
                    total_chars += stripped_len
                    if is_span_bold:
                        bold_chars += stripped_len
            joined_line = "".join(span_texts).strip()
            if joined_line:
                lines_out.append(joined_line)

        text = "\n".join(lines_out).strip()
        if not text:
            continue

        raw_bbox = blk.get("bbox", [0.0, 0.0, 0.0, 0.0])
        bbox = [round(float(v), 2) for v in raw_bbox]
        is_bold = total_chars > 0 and (bold_chars / total_chars) >= 0.7

        parsed_blocks.append(
            _RawBlock(
                page_number=page_number,
                text=text,
                bbox=bbox,
                max_font_size=max_size,
                is_bold=is_bold,
                extraction_method="pymupdf",
            )
        )

    parsed_blocks.sort(key=lambda b: (b.bbox[1], b.bbox[0]))
    return parsed_blocks, font_sizes, has_images


def _extract_with_fitz(
    fitz_mod: object,
    file_path: Path,
    ocr_enabled: bool,
    ocr_dpi: int,
    ocr_min_chars: int,
    ocr_available: bool,
    start_time: float,
) -> PDFExtractionResult:
    warnings: List[str] = []
    try:
        doc = fitz_mod.open(str(file_path))  # type: ignore[attr-defined]
    except Exception as exc:
        logger.warning("PyMuPDF failed to open PDF %s: %s", file_path.name, exc)
        raise CorruptedPDFError(
            "The uploaded file is corrupted or not a valid PDF document."
        ) from exc

    try:
        if doc.is_encrypted:
            raise PasswordProtectedPDFError(
                "Password-protected PDFs are not supported. Please upload an unlocked PDF."
            )
        page_count = len(doc)
        if page_count == 0:
            raise EmptyPDFError("The uploaded PDF document contains no pages.")

        pages_blocks: List[List[_RawBlock]] = []
        all_font_sizes: List[float] = []
        page_is_scanned: List[bool] = []
        ocr_used = False

        for page_idx in range(page_count):
            page_num = page_idx + 1
            page = doc.load_page(page_idx)
            blocks, sizes, has_images = _extract_blocks_fitz(page, page_num)
            table_blocks = _extract_tables_fitz(page, page_num)
            if table_blocks:
                blocks.extend(table_blocks)
            all_font_sizes.extend(sizes)
            total_chars = sum(len(b.text.strip()) for b in blocks)
            scanned_flag = has_images and total_chars < ocr_min_chars

            if scanned_flag and ocr_enabled:
                if ocr_available:
                    try:
                        ocr_text = _run_ocr_on_fitz_page(page, dpi=ocr_dpi).strip()
                        if ocr_text:
                            ocr_used = True
                            rect = page.rect
                            blocks = [
                                _RawBlock(
                                    page_number=page_num,
                                    text=ocr_text,
                                    bbox=[
                                        round(float(rect.x0), 2),
                                        round(float(rect.y0), 2),
                                        round(float(rect.x1), 2),
                                        round(float(rect.y1), 2),
                                    ],
                                    max_font_size=0.0,
                                    is_bold=False,
                                    extraction_method="tesseract_ocr",
                                    is_scanned_page=True,
                                )
                            ]
                    except Exception as ocr_exc:
                        logger.warning("OCR failed on page %d: %s", page_num, ocr_exc)
                        warnings.append(f"OCR fallback failed on page {page_num}.")
                else:
                    warnings.append(
                        "Scanned content detected, but Tesseract OCR is not installed on this system."
                    )

            page_is_scanned.append(scanned_flag)
            pages_blocks.append(blocks)

        return _finalize_segments(
            pages_blocks,
            all_font_sizes,
            page_is_scanned,
            page_count,
            "pymupdf",
            ocr_used,
            ocr_available,
            warnings,
            start_time,
        )
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Engine 2: Pure-Python pdfplumber + pypdf fallback
# ---------------------------------------------------------------------------

def _group_words_into_blocks(
    words: List[dict],
    page_number: int,
    line_tol: float = 4.0,
    block_gap_factor: float = 1.4,
) -> Tuple[List[_RawBlock], List[float]]:
    """Group pdfplumber word dicts into ordered paragraph/line blocks with bboxes."""
    if not words:
        return [], []

    font_sizes: List[float] = []
    for w in words:
        sz = float(w.get("size") or 0.0)
        if sz > 0:
            font_sizes.append(sz)

    sorted_words = sorted(words, key=lambda w: (round(float(w["top"]), 1), float(w["x0"])))

    # Step 1: group into visual lines
    lines: List[List[dict]] = []
    for w in sorted_words:
        w_top = float(w["top"])
        if not lines:
            lines.append([w])
            continue
        prev_top = float(lines[-1][0]["top"])
        if abs(w_top - prev_top) <= line_tol:
            lines[-1].append(w)
        else:
            lines.append([w])

    # Sort words left-to-right within each line
    line_meta = []
    for lw in lines:
        lw.sort(key=lambda w: float(w["x0"]))
        text = " ".join(str(w.get("text", "")).strip() for w in lw).strip()
        if not text:
            continue
        x0 = min(float(w["x0"]) for w in lw)
        y0 = min(float(w["top"]) for w in lw)
        x1 = max(float(w["x1"]) for w in lw)
        y1 = max(float(w["bottom"]) for w in lw)
        max_sz = max((float(w.get("size") or 0.0) for w in lw), default=0.0)
        bold_chars = 0
        total_chars = 0
        for w in lw:
            wt = str(w.get("text", "")).strip()
            fn = str(w.get("fontname", "")).lower()
            total_chars += len(wt)
            if "bold" in fn or "black" in fn or "heavy" in fn:
                bold_chars += len(wt)
        line_meta.append((text, [x0, y0, x1, y1], max_sz, bold_chars, total_chars))

    if not line_meta:
        return [], font_sizes

    # Step 2: merge adjacent lines of similar size/spacing into paragraph blocks
    blocks: List[_RawBlock] = []
    cur_texts = [line_meta[0][0]]
    cur_bbox = list(line_meta[0][1])
    cur_max_sz = line_meta[0][2]
    cur_bold = line_meta[0][3]
    cur_total = line_meta[0][4]

    def _flush() -> None:
        blocks.append(
            _RawBlock(
                page_number=page_number,
                text="\n".join(cur_texts),
                bbox=[round(v, 2) for v in cur_bbox],
                max_font_size=cur_max_sz,
                is_bold=cur_total > 0 and (cur_bold / cur_total) >= 0.7,
                extraction_method="pdfplumber",
            )
        )

    for text, bbox, max_sz, bchars, tchars in line_meta[1:]:
        line_height = max(cur_max_sz, max_sz, 10.0)
        gap = bbox[1] - cur_bbox[3]
        size_changed = abs(max_sz - cur_max_sz) >= 1.5
        if gap > line_height * (block_gap_factor - 0.5) or size_changed:
            _flush()
            cur_texts = [text]
            cur_bbox = list(bbox)
            cur_max_sz = max_sz
            cur_bold = bchars
            cur_total = tchars
        else:
            cur_texts.append(text)
            cur_bbox[0] = min(cur_bbox[0], bbox[0])
            cur_bbox[1] = min(cur_bbox[1], bbox[1])
            cur_bbox[2] = max(cur_bbox[2], bbox[2])
            cur_bbox[3] = max(cur_bbox[3], bbox[3])
            cur_max_sz = max(cur_max_sz, max_sz)
            cur_bold += bchars
            cur_total += tchars

    _flush()
    return blocks, font_sizes


def _extract_with_pdfplumber(
    file_path: Path,
    ocr_enabled: bool,
    ocr_dpi: int,
    ocr_min_chars: int,
    ocr_available: bool,
    start_time: float,
) -> PDFExtractionResult:
    try:
        import pdfplumber
        from pypdf import PdfReader
    except ImportError as exc:
        raise PDFExtractionError(
            "Neither PyMuPDF nor pdfplumber/pypdf is available. "
            "Install requirements: pip install -r requirements.txt"
        ) from exc

    warnings: List[str] = []

    # First check encryption & structural integrity using pypdf
    try:
        reader = PdfReader(str(file_path))
        if reader.is_encrypted:
            raise PasswordProtectedPDFError(
                "Password-protected PDFs are not supported. Please upload an unlocked PDF."
            )
        if len(reader.pages) == 0:
            raise EmptyPDFError("The uploaded PDF document contains no pages.")
    except (PasswordProtectedPDFError, EmptyPDFError):
        raise
    except Exception as exc:
        logger.warning("pypdf failed to parse PDF %s: %s", file_path.name, exc)
        raise CorruptedPDFError(
            "The uploaded file is corrupted or not a valid PDF document."
        ) from exc

    try:
        with pdfplumber.open(str(file_path)) as pdf:
            page_count = len(pdf.pages)
            if page_count == 0:
                raise EmptyPDFError("The uploaded PDF document contains no pages.")

            pages_blocks: List[List[_RawBlock]] = []
            all_font_sizes: List[float] = []
            page_is_scanned: List[bool] = []
            ocr_used = False

            for page_idx, page in enumerate(pdf.pages):
                page_num = page_idx + 1
                words = page.extract_words(
                    extra_attrs=["fontname", "size"],
                    keep_blank_chars=False,
                    use_text_flow=False,
                )
                blocks, sizes = _group_words_into_blocks(words, page_num)
                try:
                    for raw_tbl in page.extract_tables() or []:
                        row_lines = _serialize_table_rows(raw_tbl)
                        if row_lines:
                            blocks.append(
                                _RawBlock(
                                    page_number=page_num,
                                    text="\n".join(row_lines),
                                    bbox=[0.0, 0.0, round(float(page.width), 2), round(float(page.height), 2)],
                                    max_font_size=10.0,
                                    is_bold=False,
                                    extraction_method="pdfplumber",
                                )
                            )
                except Exception:
                    pass
                all_font_sizes.extend(sizes)
                has_images = len(page.images) > 0
                total_chars = sum(len(b.text.strip()) for b in blocks)
                scanned_flag = has_images and total_chars < ocr_min_chars

                if scanned_flag and ocr_enabled:
                    if ocr_available:
                        try:
                            ocr_text = _run_ocr_on_pdfplumber_page(page, dpi=ocr_dpi).strip()
                            if ocr_text:
                                ocr_used = True
                                blocks = [
                                    _RawBlock(
                                        page_number=page_num,
                                        text=ocr_text,
                                        bbox=[0.0, 0.0, round(float(page.width), 2), round(float(page.height), 2)],
                                        max_font_size=0.0,
                                        is_bold=False,
                                        extraction_method="tesseract_ocr",
                                        is_scanned_page=True,
                                    )
                                ]
                        except Exception as ocr_exc:
                            logger.warning("OCR failed on page %d: %s", page_num, ocr_exc)
                            warnings.append(f"OCR fallback failed on page {page_num}.")
                    else:
                        warnings.append(
                            "Scanned content detected, but Tesseract OCR is not installed on this system."
                        )

                page_is_scanned.append(scanned_flag)
                pages_blocks.append(blocks)

            return _finalize_segments(
                pages_blocks,
                all_font_sizes,
                page_is_scanned,
                page_count,
                "pdfplumber",
                ocr_used,
                ocr_available,
                warnings,
                start_time,
            )
    except (PasswordProtectedPDFError, EmptyPDFError, CorruptedPDFError):
        raise
    except Exception as exc:
        logger.warning("pdfplumber failed to extract PDF %s: %s", file_path.name, exc)
        raise CorruptedPDFError(
            "The uploaded file is corrupted or not a valid PDF document."
        ) from exc


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract_pdf_text(
    file_path: Path,
    *,
    ocr_enabled: bool = False,
    ocr_dpi: int = 200,
    ocr_min_chars: int = 40,
) -> PDFExtractionResult:
    """Extract structured page-by-page text segments from a PDF file.

    Uses PyMuPDF (fitz) when available, and automatically falls back to
    pure-Python pdfplumber + pypdf if PyMuPDF is blocked or missing.
    """
    start_time = time.perf_counter()
    ocr_available = is_tesseract_available()

    if not file_path.exists():
        raise CorruptedPDFError("Policy file could not be located on disk.")

    fitz_mod = _try_import_fitz()
    if fitz_mod is not None:
        return _extract_with_fitz(
            fitz_mod,
            file_path,
            ocr_enabled=ocr_enabled,
            ocr_dpi=ocr_dpi,
            ocr_min_chars=ocr_min_chars,
            ocr_available=ocr_available,
            start_time=start_time,
        )

    return _extract_with_pdfplumber(
        file_path,
        ocr_enabled=ocr_enabled,
        ocr_dpi=ocr_dpi,
        ocr_min_chars=ocr_min_chars,
        ocr_available=ocr_available,
        start_time=start_time,
    )


def has_pdf_magic_bytes(header: bytes) -> bool:
    """Verify the file starts with the %PDF- magic header."""
    return header.startswith(b"%PDF-")
