"""Dynamic PDF extraction and section/table chunking for Drive-Safe and uploaded policy PDFs."""

from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path
from typing import Any, Optional

import pdfplumber
import pymupdf

from src.schemas import DocumentRecord, PolicyChunk

# Validation limits for user-uploaded PDFs.
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB per PDF
MIN_EXTRACTED_TEXT_CHARS = 40

# Cache keyed by (resolved_dir, tuple of (filename, mtime_ns, size)).
_DOCUMENT_CACHE: dict[
    tuple[str, tuple[tuple[str, int, int], ...]],
    tuple[list[PolicyChunk], dict[str, Any]],
] = {}

_SECTION_HEADING_RE = re.compile(
    r"^((?:SECTION\s+\d+\s*:|[A-Z][A-Z0-9\s,&/\-()]{4,48}:)\s*.*)$",
    re.MULTILINE,
)
_STRICT_SECTION_RE = re.compile(r"^(SECTION\s+\d+\s*:\s*.+)$", re.MULTILINE)
_POLICY_CODE_RE = re.compile(r"Policy\s+Code:\s*([A-Z0-9-]+)", re.IGNORECASE)
_FOOTER_LINE_RE = re.compile(
    r"^\s*Drive-Safe\s+General\s+Insurance\s+Ltd\.\s*\|\s*Sample\s+Policy\s+Document.*$",
    re.IGNORECASE,
)
_BULLET_ONLY_RE = re.compile(r"^[\s•◦▪▫–—\-*]+$")
_CALLOUT_RE = re.compile(
    r"^(IMPORTANT\s+COVERAGE\s+LIMITATION:|STANDARD\s+DEPRECIATION\s+SCHEDULE)",
    re.IGNORECASE,
)

# Domain synonym expansions appended ONLY to normalized_text for BM25 recall.
_NORMALIZATION_SYNONYMS: dict[str, str] = {
    "deductible": "excess copay out of pocket",
    "voluntary": "optional discount lower premium reduce",
    "compulsory": "mandatory statutory standard",
    "1500cc": "1500 cc engine capacity cubic centimeter displacement",
    "laptop": "personal belongings electronics valuables items",
    "belongings": "laptop mobile phone bag luggage cash personal items electronics valuables",
    "zero depreciation": "zero dep nil dep bumper to bumper",
    "roadside assistance": "rsa emergency towing flatbed jumpstart tire tyre fuel",
    "engine protect": "hydrostatic lock waterlogging water ingression gearbox oil leakage",
    "theft": "steal stolen stole burglary housebreaking fir police",
    "collision": "accident accidental crash hit wall pole overturning external impact",
    "license": "licence dl driving permit learner",
    "towing": "tow removal flatbed allowance",
    "intoxication": "alcohol liquor drugs drunk dui",
    "commercial": "ride hailing cab taxi uber ola delivery hire reward",
    "add-on": "addon optional cover rider",
    "add-ons": "addons optional covers riders",
    "reimbursement": "non-network garage settlement invoice gst",
    "cashless": "authorized network garage",
}


def compute_sha256(data: bytes) -> str:
    """Return the hex SHA-256 digest for raw file bytes."""
    return hashlib.sha256(data).hexdigest()


def normalize_for_retrieval(text: str) -> str:
    """Create normalized, synonym-enriched text strictly for BM25 indexing."""
    lowered = text.lower()
    lowered = re.sub(r"(\d),(\d{3})", r"\1\2", lowered)
    lowered = re.sub(r"(\d+)\s*cc\b", r"\1cc \1 cc", lowered)
    lowered = lowered.replace("₹", " rupees rs ")
    lowered = re.sub(r"[^\w\s%\-./]", " ", lowered)
    lowered = re.sub(r"\s+", " ", lowered).strip()

    expansions: list[str] = []
    for key, extra in _NORMALIZATION_SYNONYMS.items():
        if key in lowered:
            expansions.append(extra)
    if expansions:
        lowered = f"{lowered} {' '.join(expansions)}"
    return lowered


def _clean_page_lines(raw_text: str) -> list[str]:
    """Remove trailing layout bullet artifacts and assessment footers while preserving text."""
    lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cleaned: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if _BULLET_ONLY_RE.match(stripped):
            continue
        if _FOOTER_LINE_RE.match(stripped):
            continue
        cleaned.append(stripped)
    return cleaned


def _fix_wrapped_hyphens(text: str) -> str:
    """Repair PDF line-wrap hyphenation only for known Drive-Safe terms / word breaks."""
    text = re.sub(r"\bDrive-\s+Safe\b", "Drive-Safe", text)
    text = re.sub(r"\bthird-\s+party\b", "third-party", text, flags=re.IGNORECASE)
    text = re.sub(r"\bride-\s+hailing\b", "ride-hailing", text, flags=re.IGNORECASE)
    text = re.sub(r"\bown-\s+damage\b", "own-damage", text, flags=re.IGNORECASE)
    text = re.sub(r"\bnon-\s+network\b", "non-network", text, flags=re.IGNORECASE)
    text = re.sub(r"\bnon-\s+collision\b", "non-collision", text, flags=re.IGNORECASE)
    text = re.sub(r"\badd-\s+on\b", "add-on", text, flags=re.IGNORECASE)
    text = re.sub(r"\badd-\s+ons\b", "add-ons", text, flags=re.IGNORECASE)
    return text


def _join_clean_text(lines: list[str]) -> str:
    """Join lines cleanly into a readable verbatim block without losing words."""
    joined = " ".join(lines)
    joined = re.sub(r"\s+", " ", joined).strip()
    return _fix_wrapped_hyphens(joined)


def _clean_cell(value: Any) -> str:
    """Normalize internal PDF table cell line breaks into single spaces."""
    if value is None:
        return ""
    return _fix_wrapped_hyphens(re.sub(r"\s+", " ", str(value)).strip())


def _is_assignment_document(filename: str, first_page_text: str) -> bool:
    """Detect assignment/instruction PDFs so they are never indexed as policy knowledge."""
    fname = filename.lower()
    if "assignment" in fname or "instruction" in fname:
        return True
    lowered = first_page_text.lower()
    if "technical assignment" in lowered and "policy wording" not in lowered:
        return True
    if "mandatory test conversation" in lowered and "policy wording" not in lowered:
        return True
    return False


def _is_default_policy_pdf(pdf_path: Path, first_page_text: str) -> bool:
    """Ensure only Drive-Safe policy wording PDFs are loaded from the default documents/ folder."""
    if _is_assignment_document(pdf_path.name, first_page_text):
        return False
    fname = pdf_path.name.lower()
    lowered = first_page_text.lower()
    return "policy wording" in lowered or ("drive-safe" in fname and "policy" in fname)


def _infer_policy_identity(
    first_page_text: str,
    filename: str,
    is_default: bool = True,
    file_hash: str = "",
) -> tuple[str, str, str]:
    """Infer canonical policy name, unique short ID prefix, and policy code from PDF text."""
    header = first_page_text[:400].lower()
    fname = filename.lower()

    if is_default and ("drive-safe essential" in header or "essential" in fname):
        policy_name = "Drive-Safe Essential"
        prefix = "ESS"
    elif is_default and ("drive-safe comprehensive" in header or "comprehensive" in fname):
        policy_name = "Drive-Safe Comprehensive"
        prefix = "CMP"
    else:
        # Derive a clean readable name from first meaningful title line or filename.
        stem_name = re.sub(r"[_-]+", " ", Path(filename).stem).strip()
        stem_name = re.sub(r"\s+", " ", stem_name).title()
        policy_name = stem_name or "Uploaded Policy"

        # Use first title line when it looks like a short policy title.
        lines = _clean_page_lines(first_page_text)
        if lines:
            first_line = re.sub(r"\s*[—–-]\s*PRIVATE CAR.*$", "", lines[0], flags=re.IGNORECASE).strip()
            if 4 <= len(first_line) <= 64 and not first_line.lower().startswith(("policy code", "effective", "section ")):
                if first_line.isupper():
                    policy_name = first_line.title()
                else:
                    policy_name = first_line

        short_hash = (file_hash or compute_sha256(filename.encode("utf-8")))[:6].upper()
        prefix = f"UPL-{short_hash}"

    code_match = _POLICY_CODE_RE.search(first_page_text)
    policy_code = code_match.group(1) if code_match else ""
    return policy_name, prefix, policy_code


def _split_bullet_items(lines: list[str]) -> list[str]:
    """Extract distinct labeled sub-clauses (e.g., 'Personal Belongings: ...') from a section."""
    items: list[str] = []
    current: list[str] = []
    label_re = re.compile(r"^[A-Z][A-Za-z0-9 &/'\-()]+:\s+\S")

    for line in lines:
        if label_re.match(line):
            if current:
                items.append(_join_clean_text(current))
            current = [line]
        elif current:
            current.append(line)

    if current:
        items.append(_join_clean_text(current))

    return [item for item in items if len(item) >= 35]


def _extract_section_from_page_lines(lines: list[str]) -> list[tuple[str, list[str]]]:
    """Split a page's cleaned lines into (section_heading, body_lines) tuples."""
    sections: list[tuple[str, list[str]]] = []
    current_heading = "POLICY OVERVIEW"
    current_lines: list[str] = []

    for line in lines:
        if _STRICT_SECTION_RE.match(line):
            if current_lines:
                sections.append((current_heading, current_lines))
            current_heading = line
            current_lines = []
        else:
            current_lines.append(line)

    if current_lines:
        sections.append((current_heading, current_lines))

    return sections


def _extract_tables_from_pdf(
    pdf_bytes: bytes,
    page_number: int,
    filename: str,
    policy_name: str,
    policy_code: str,
    prefix: str,
    section_heading: str,
    is_default: bool,
) -> list[PolicyChunk]:
    """Extract structured tables with pdfplumber preserving row/column relationships."""
    chunks: list[PolicyChunk] = []
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            if page_number > len(pdf.pages):
                return chunks
            page = pdf.pages[page_number - 1]
            tables = page.extract_tables() or []
    except Exception:
        return chunks

    for t_idx, table in enumerate(tables, start=1):
        if not table or len(table) < 2:
            continue
        headers = [_clean_cell(h) for h in table[0]]
        if not any(headers):
            continue

        row_texts: list[str] = []
        for r_idx, raw_row in enumerate(table[1:], start=1):
            cells = [_clean_cell(c) for c in raw_row]
            if not any(cells):
                continue
            while len(cells) < len(headers):
                cells.append("")
            table_data = {headers[i]: cells[i] for i in range(len(headers))}
            row_verbatim = " | ".join(cells)
            row_texts.append(row_verbatim)

            meta: dict[str, Any] = {
                "table_index": t_idx,
                "row_index": r_idx,
                "is_default": is_default,
            }
            ded_type = cells[0].lower()
            category = cells[1].lower() if len(cells) > 1 else ""
            amount_str = cells[2] if len(cells) > 2 else ""
            impact_str = cells[3] if len(cells) > 3 else ""

            amt_match = re.search(r"₹\s*([\d,]+)", amount_str)
            if amt_match:
                meta["deductible_amount_inr"] = int(amt_match.group(1).replace(",", ""))
            pct_match = re.search(r"(\d+)\s*%", impact_str)
            if pct_match:
                meta["discount_percent"] = int(pct_match.group(1))
            if "compulsory" in ded_type:
                meta["deductible_kind"] = "compulsory"
                if "below" in category and "1500" in category:
                    meta["engine_band"] = "below_1500cc"
                elif "above" in category and "1500" in category:
                    meta["engine_band"] = "above_1500cc"
            elif "voluntary" in ded_type:
                meta["deductible_kind"] = "voluntary"

            chunks.append(
                PolicyChunk(
                    chunk_id=f"{prefix}-P{page_number}-T{t_idx}-R{r_idx}",
                    policy_name=policy_name,
                    policy_code=policy_code,
                    source_file=filename,
                    page_number=page_number,
                    section_heading=section_heading,
                    chunk_type="table_row",
                    original_text=row_verbatim,
                    normalized_text=normalize_for_retrieval(
                        " ".join(f"{k} {v}" for k, v in table_data.items())
                    ),
                    table_data=table_data,
                    metadata=meta,
                )
            )

        if row_texts:
            header_line = " | ".join(headers)
            summary_verbatim = f"{header_line}\n" + "\n".join(row_texts)
            chunks.append(
                PolicyChunk(
                    chunk_id=f"{prefix}-P{page_number}-T{t_idx}-ALL",
                    policy_name=policy_name,
                    policy_code=policy_code,
                    source_file=filename,
                    page_number=page_number,
                    section_heading=section_heading,
                    chunk_type="table_summary",
                    original_text=summary_verbatim,
                    normalized_text=normalize_for_retrieval(summary_verbatim),
                    table_data=None,
                    metadata={
                        "table_index": t_idx,
                        "row_count": len(row_texts),
                        "headers": headers,
                        "is_default": is_default,
                    },
                )
            )

    return chunks


def _extract_chunks_from_bytes(
    pdf_bytes: bytes,
    filename: str,
    is_default: bool,
    existing_hashes: Optional[set[str]] = None,
) -> tuple[list[PolicyChunk], DocumentRecord]:
    """Validate and extract PolicyChunks from raw PDF bytes using the core pipeline."""
    file_hash = compute_sha256(pdf_bytes)
    doc_id = file_hash[:10]

    # Basic upload safety validations.
    if not filename.lower().endswith(".pdf"):
        return [], DocumentRecord(
            doc_id=doc_id,
            sha256=file_hash,
            filename=filename,
            policy_name=Path(filename).stem,
            is_default=is_default,
            status="Rejected",
            error="Unsupported file type. Only .pdf files are allowed.",
        )

    if not pdf_bytes:
        return [], DocumentRecord(
            doc_id=doc_id,
            sha256=file_hash,
            filename=filename,
            policy_name=Path(filename).stem,
            is_default=is_default,
            status="Rejected",
            error="The uploaded PDF file is empty (0 bytes).",
        )

    if len(pdf_bytes) > MAX_UPLOAD_BYTES:
        mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        return [], DocumentRecord(
            doc_id=doc_id,
            sha256=file_hash,
            filename=filename,
            policy_name=Path(filename).stem,
            is_default=is_default,
            status="Rejected",
            error=f"File exceeds the {mb} MB upload limit.",
        )

    if not pdf_bytes.lstrip().startswith(b"%PDF-"):
        return [], DocumentRecord(
            doc_id=doc_id,
            sha256=file_hash,
            filename=filename,
            policy_name=Path(filename).stem,
            is_default=is_default,
            status="Rejected",
            error="Invalid PDF file header. The file may be corrupted or not a real PDF.",
        )

    if existing_hashes and file_hash in existing_hashes:
        return [], DocumentRecord(
            doc_id=doc_id,
            sha256=file_hash,
            filename=filename,
            policy_name=Path(filename).stem,
            is_default=is_default,
            status="Rejected",
            error="Duplicate document detected (identical file content is already loaded).",
        )

    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return [], DocumentRecord(
            doc_id=doc_id,
            sha256=file_hash,
            filename=filename,
            policy_name=Path(filename).stem,
            is_default=is_default,
            status="Error",
            error="Could not open PDF. The file appears to be corrupted or unreadable.",
        )

    try:
        if doc.needs_pass:
            return [], DocumentRecord(
                doc_id=doc_id,
                sha256=file_hash,
                filename=filename,
                policy_name=Path(filename).stem,
                is_default=is_default,
                status="Rejected",
                error="Password-protected PDFs are not supported. Please upload an unlocked PDF.",
            )

        if len(doc) == 0:
            return [], DocumentRecord(
                doc_id=doc_id,
                sha256=file_hash,
                filename=filename,
                policy_name=Path(filename).stem,
                is_default=is_default,
                status="Rejected",
                error="The PDF contains zero pages.",
            )

        first_page_text = doc[0].get_text("text") or ""
        if _is_assignment_document(filename, first_page_text):
            return [], DocumentRecord(
                doc_id=doc_id,
                sha256=file_hash,
                filename=filename,
                policy_name=Path(filename).stem,
                is_default=is_default,
                status="Rejected",
                error="Assignment instruction documents cannot be indexed as policy knowledge.",
            )

        # Ensure the document contains meaningful extractable text.
        total_raw_text = "\n".join((doc[i].get_text("text") or "").strip() for i in range(len(doc))).strip()
        if len(total_raw_text) < MIN_EXTRACTED_TEXT_CHARS:
            return [], DocumentRecord(
                doc_id=doc_id,
                sha256=file_hash,
                filename=filename,
                policy_name=Path(filename).stem,
                page_count=len(doc),
                is_default=is_default,
                status="Rejected",
                error="No sufficient extractable text found (scanned/image-only PDFs are unsupported).",
            )

        policy_name, prefix, policy_code = _infer_policy_identity(
            first_page_text, filename, is_default=is_default, file_hash=file_hash
        )
        chunks: list[PolicyChunk] = []
        table_row_count = 0

        for page_index in range(len(doc)):
            page_number = page_index + 1
            raw_text = doc[page_index].get_text("text") or ""
            lines = _clean_page_lines(raw_text)
            if not lines:
                continue
            sections = _extract_section_from_page_lines(lines)

            for s_idx, (heading, body_lines) in enumerate(sections, start=1):
                if not body_lines:
                    continue
                sec_num_match = re.search(r"SECTION\s+(\d+)", heading, re.IGNORECASE)
                sec_tag = f"S{sec_num_match.group(1)}" if sec_num_match else f"OV{s_idx}"

                full_text = _join_clean_text(body_lines)
                chunk_type = "overview" if heading == "POLICY OVERVIEW" else "section"

                # Extract tables via pdfplumber on deductible sections (or any uploaded page table).
                is_table_section = "DEDUCTIBLE" in heading.upper()
                if is_table_section:
                    table_chunks = _extract_tables_from_pdf(
                        pdf_bytes=pdf_bytes,
                        page_number=page_number,
                        filename=filename,
                        policy_name=policy_name,
                        policy_code=policy_code,
                        prefix=prefix,
                        section_heading=heading,
                        is_default=is_default,
                    )
                    if table_chunks:
                        intro_lines = []
                        for ln in body_lines:
                            if ln.lower().startswith("deductible type"):
                                break
                            intro_lines.append(ln)
                        if intro_lines:
                            intro_text = _join_clean_text(intro_lines)
                            chunks.append(
                                PolicyChunk(
                                    chunk_id=f"{prefix}-P{page_number}-{sec_tag}-INTRO",
                                    policy_name=policy_name,
                                    policy_code=policy_code,
                                    source_file=filename,
                                    page_number=page_number,
                                    section_heading=heading,
                                    chunk_type="section",
                                    original_text=intro_text,
                                    normalized_text=normalize_for_retrieval(f"{heading} {intro_text}"),
                                    metadata={"is_default": is_default},
                                )
                            )
                        chunks.extend(table_chunks)
                        table_row_count += sum(1 for c in table_chunks if c.chunk_type == "table_row")
                        continue

                chunks.append(
                    PolicyChunk(
                        chunk_id=f"{prefix}-P{page_number}-{sec_tag}-FULL",
                        policy_name=policy_name,
                        policy_code=policy_code,
                        source_file=filename,
                        page_number=page_number,
                        section_heading=heading,
                        chunk_type=chunk_type,
                        original_text=full_text,
                        normalized_text=normalize_for_retrieval(f"{heading} {full_text}"),
                        metadata={"is_default": is_default},
                    )
                )

                for ln_idx, ln in enumerate(body_lines):
                    if _CALLOUT_RE.match(ln):
                        callout_lines = body_lines[ln_idx:]
                        callout_text = _join_clean_text(callout_lines)
                        chunks.append(
                            PolicyChunk(
                                chunk_id=f"{prefix}-P{page_number}-{sec_tag}-CALLOUT",
                                policy_name=policy_name,
                                policy_code=policy_code,
                                source_file=filename,
                                page_number=page_number,
                                section_heading=heading,
                                chunk_type="callout",
                                original_text=callout_text,
                                normalized_text=normalize_for_retrieval(f"{heading} {callout_text}"),
                                metadata={"is_default": is_default},
                            )
                        )
                        break

                if sec_tag in {"S3", "S4", "S5"} or not is_default:
                    sub_items = _split_bullet_items(body_lines)
                    if len(sub_items) >= 2:
                        for item_idx, item_text in enumerate(sub_items, start=1):
                            chunks.append(
                                PolicyChunk(
                                    chunk_id=f"{prefix}-P{page_number}-{sec_tag}-I{item_idx}",
                                    policy_name=policy_name,
                                    policy_code=policy_code,
                                    source_file=filename,
                                    page_number=page_number,
                                    section_heading=heading,
                                    chunk_type="section",
                                    original_text=item_text,
                                    normalized_text=normalize_for_retrieval(f"{heading} {item_text}"),
                                    metadata={"sub_clause_index": item_idx, "is_default": is_default},
                                )
                            )

            # For uploaded PDFs, also capture any non-deductible tables once per page.
            if not is_default and not any(c.page_number == page_number and c.chunk_type == "table_row" for c in chunks):
                extra_tables = _extract_tables_from_pdf(
                    pdf_bytes=pdf_bytes,
                    page_number=page_number,
                    filename=filename,
                    policy_name=policy_name,
                    policy_code=policy_code,
                    prefix=prefix,
                    section_heading=f"PAGE {page_number} TABLE",
                    is_default=False,
                )
                if extra_tables:
                    chunks.extend(extra_tables)
                    table_row_count += sum(1 for c in extra_tables if c.chunk_type == "table_row")

        if not chunks:
            return [], DocumentRecord(
                doc_id=doc_id,
                sha256=file_hash,
                filename=filename,
                policy_name=policy_name,
                page_count=len(doc),
                is_default=is_default,
                status="Rejected",
                error="No readable policy sections could be extracted from this PDF.",
            )

        record = DocumentRecord(
            doc_id=doc_id,
            sha256=file_hash,
            filename=filename,
            policy_name=policy_name,
            policy_code=policy_code,
            page_count=len(doc),
            chunk_count=len(chunks),
            table_row_count=table_row_count,
            is_default=is_default,
            status="Indexed",
        )
        return chunks, record
    finally:
        doc.close()


def ingest_uploaded_pdf(
    pdf_bytes: bytes,
    filename: str,
    existing_hashes: Optional[set[str]] = None,
) -> tuple[list[PolicyChunk], DocumentRecord]:
    """Validate, extract, and chunk a user-uploaded policy PDF strictly in memory."""
    return _extract_chunks_from_bytes(
        pdf_bytes=pdf_bytes,
        filename=filename,
        is_default=False,
        existing_hashes=existing_hashes,
    )


def _extract_single_policy(pdf_path: Path) -> tuple[list[PolicyChunk], dict[str, Any]]:
    """Extract all chunks from a built-in default policy PDF on disk."""
    pdf_bytes = pdf_path.read_bytes()
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        if len(doc) == 0:
            return [], {}
        first_page_text = doc[0].get_text("text") or ""
        if not _is_default_policy_pdf(pdf_path, first_page_text):
            return [], {}
    finally:
        doc.close()

    chunks, record = _extract_chunks_from_bytes(
        pdf_bytes=pdf_bytes,
        filename=pdf_path.name,
        is_default=True,
    )
    if not chunks:
        return [], {}

    info = {
        "doc_id": record.doc_id,
        "sha256": record.sha256,
        "policy_name": record.policy_name,
        "policy_code": record.policy_code,
        "source_file": record.filename,
        "filename": record.filename,
        "page_count": record.page_count,
        "chunk_count": record.chunk_count,
        "table_row_count": record.table_row_count,
        "is_default": True,
        "status": record.status,
    }
    return chunks, info


def load_policy_documents(
    documents_dir: str | Path,
    use_cache: bool = True,
) -> tuple[list[PolicyChunk], dict[str, Any]]:
    """Load, parse, and cache all built-in Drive-Safe policy PDFs from documents_dir.

    Assignment specification PDFs are explicitly excluded from indexing.
    """
    doc_path = Path(documents_dir).resolve()
    if not doc_path.exists():
        raise FileNotFoundError(f"Documents directory not found: {doc_path}")

    pdf_files = sorted(doc_path.glob("*.pdf"))
    fingerprint = tuple(
        (p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in pdf_files
    )
    cache_key = (str(doc_path), fingerprint)

    if use_cache and cache_key in _DOCUMENT_CACHE:
        return _DOCUMENT_CACHE[cache_key]

    all_chunks: list[PolicyChunk] = []
    policies_meta: list[dict[str, Any]] = []

    for pdf_file in pdf_files:
        chunks, info = _extract_single_policy(pdf_file)
        if chunks:
            all_chunks.extend(chunks)
            policies_meta.append(info)

    if not all_chunks:
        raise ValueError(f"No valid Drive-Safe policy PDFs found in {doc_path}")

    summary = {
        "documents_dir": str(doc_path),
        "total_chunks": len(all_chunks),
        "policies": policies_meta,
    }
    if use_cache:
        _DOCUMENT_CACHE[cache_key] = (all_chunks, summary)
    return all_chunks, summary


def clear_document_cache() -> None:
    """Clear the in-memory PDF extraction cache."""
    _DOCUMENT_CACHE.clear()
