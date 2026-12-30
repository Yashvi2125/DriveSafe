"""Unit tests for dynamic PDF uploads, validation, deduplication, and KB switching."""

from pathlib import Path

import pymupdf

from src.document_loader import (
    MAX_UPLOAD_BYTES,
    compute_sha256,
    ingest_uploaded_pdf,
    load_policy_documents,
)
from src.memory import ConversationMemory
from src.retrieval import PolicyRetriever

DOCS_DIR = Path(__file__).resolve().parent.parent / "documents"


def _make_pdf_bytes(lines: list[str]) -> bytes:
    """Create a real text-based PDF in memory using PyMuPDF for isolated tests."""
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=11)
        y += 18
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def test_ingest_valid_uploaded_policy_pdf():
    pdf_bytes = _make_pdf_bytes([
        "APEX MOTOR SHIELD",
        "Policy Code: APX-2026 | Effective Year: 2026",
        "SECTION 1: SPECIAL BENEFITS",
        "Pet Injury Cover: Covers veterinary treatment up to Rs 15,000 for pets injured in an accident.",
        "Key Replacement Cover: Reimburses lost car key replacement up to Rs 10,000 once per policy year.",
    ])
    chunks, record = ingest_uploaded_pdf(pdf_bytes, "apex-motor-shield.pdf")

    assert record.status == "Indexed"
    assert record.is_default is False
    assert record.filename == "apex-motor-shield.pdf"
    assert record.policy_code == "APX-2026"
    assert record.page_count == 1
    assert record.chunk_count == len(chunks)
    assert len(chunks) >= 2
    assert all(c.source_file == "apex-motor-shield.pdf" for c in chunks)
    assert all(c.chunk_id.startswith("UPL-") for c in chunks)
    assert any("Pet Injury Cover" in c.original_text for c in chunks)


def test_rejects_invalid_empty_corrupted_and_non_pdf_files():
    # Non-PDF extension
    chunks, rec = ingest_uploaded_pdf(b"hello world", "notes.txt")
    assert not chunks and rec.status == "Rejected"

    # Empty 0-byte PDF
    chunks, rec = ingest_uploaded_pdf(b"", "empty.pdf")
    assert not chunks and rec.status == "Rejected"

    # Invalid PDF magic header
    chunks, rec = ingest_uploaded_pdf(b"not really a pdf file", "fake.pdf")
    assert not chunks and rec.status == "Rejected"

    # Corrupted PDF body after %PDF- header
    chunks, rec = ingest_uploaded_pdf(b"%PDF-1.7\n%%corrupted garbage bytes", "corrupt.pdf")
    assert not chunks and rec.status in {"Error", "Rejected"}

    # Oversized file (> 10 MB)
    oversized = b"%PDF-1.4\n" + (b"0" * (MAX_UPLOAD_BYTES + 1))
    chunks, rec = ingest_uploaded_pdf(oversized, "huge.pdf")
    assert not chunks and rec.status == "Rejected"
    assert "MB" in (rec.error or "")


def test_rejects_scanned_or_blank_pdf_and_assignment_instructions():
    # Blank page PDF with insufficient extractable text
    blank_pdf = _make_pdf_bytes(["   "])
    chunks, rec = ingest_uploaded_pdf(blank_pdf, "blank.pdf")
    assert not chunks and rec.status == "Rejected"
    assert "text" in (rec.error or "").lower()

    # Assignment instruction PDF must never be indexed
    assignment_pdf = _make_pdf_bytes([
        "AI Engineering Intern - Technical Assignment",
        "Mandatory Test Conversation",
        "Submit your assignment to the hiring team by Tuesday.",
    ])
    chunks, rec = ingest_uploaded_pdf(assignment_pdf, "AI-Assignment-Guide.pdf")
    assert not chunks and rec.status == "Rejected"
    assert "assignment" in (rec.error or "").lower()


def test_duplicate_detection_against_default_and_uploaded_hashes():
    default_pdf = DOCS_DIR / "Drive-Safe-Essential-Policy.pdf"
    default_bytes = default_pdf.read_bytes()
    default_hash = compute_sha256(default_bytes)

    chunks, rec = ingest_uploaded_pdf(
        default_bytes,
        "essential-copy.pdf",
        existing_hashes={default_hash},
    )
    assert not chunks
    assert rec.status == "Rejected"
    assert "duplicate" in (rec.error or "").lower()

    # Upload duplicate of another uploaded file
    custom_pdf = _make_pdf_bytes([
        "NOVA AUTO PROTECT",
        "SECTION 1: OVERVIEW",
        "Windshield Cover: Full replacement for accidental windshield cracks with zero waiting period.",
    ])
    chunks_1, rec_1 = ingest_uploaded_pdf(custom_pdf, "nova-1.pdf", existing_hashes=set())
    assert chunks_1 and rec_1.status == "Indexed"

    chunks_2, rec_2 = ingest_uploaded_pdf(custom_pdf, "nova-2.pdf", existing_hashes={rec_1.sha256})
    assert not chunks_2
    assert rec_2.status == "Rejected"
    assert "duplicate" in (rec_2.error or "").lower()


def test_kb_switching_index_refresh_and_removal():
    default_chunks, _ = load_policy_documents(DOCS_DIR)
    custom_pdf = _make_pdf_bytes([
        "APEX MOTOR SHIELD",
        "Policy Code: APX-2026",
        "SECTION 1: EXCLUSIVE ADD-ONS",
        "Solar Canopy Cover: Reimburses hail damage to rooftop solar panels up to Rs 25,000.",
    ])
    uploaded_chunks, uploaded_rec = ingest_uploaded_pdf(custom_pdf, "apex-shield.pdf")
    assert uploaded_chunks

    # 1. Default scope does NOT contain uploaded content.
    default_retriever = PolicyRetriever(default_chunks)
    assert not any("solar canopy" in r.chunk.original_text.lower() for r in default_retriever.retrieve("solar canopy rooftop panels"))
    assert len(default_retriever.policy_names) == 2

    # 2. Expanded scope (default + uploaded) retrieves uploaded policy dynamically.
    expanded_retriever = PolicyRetriever(default_chunks + uploaded_chunks)
    assert len(expanded_retriever.policy_names) == 3
    assert uploaded_rec.policy_name in expanded_retriever.policy_names

    mem = ConversationMemory()
    mem.update_from_user_message(
        f"Does {uploaded_rec.policy_name} include solar canopy cover?",
        known_policies=expanded_retriever.policy_names,
    )
    scope = mem.resolve_policy_scope(
        f"Does {uploaded_rec.policy_name} include solar canopy cover?",
        known_policies=expanded_retriever.policy_names,
    )
    assert scope == uploaded_rec.policy_name

    hits = expanded_retriever.retrieve("solar canopy rooftop panels", policy_scope=scope)
    assert hits and "solar canopy" in hits[0].chunk.original_text.lower()
    assert hits[0].chunk.source_file == "apex-shield.pdf"

    # 3. After removing uploaded document (back to default chunks), content is gone and memory reconciles.
    restored_retriever = PolicyRetriever(default_chunks)
    assert uploaded_rec.policy_name not in restored_retriever.policy_names
    assert not any("solar canopy" in r.chunk.original_text.lower() for r in restored_retriever.retrieve("solar canopy rooftop panels"))
    assert mem.resolve_policy_scope("What about its deductible?", known_policies=restored_retriever.policy_names) is None


def test_deductible_rules_omit_conflicting_uploaded_values():
    default_chunks, _ = load_policy_documents(DOCS_DIR)
    # Create a synthetic conflicting table_row chunk (as if from an uploaded policy with ₹3,500 deductible).
    conflict_chunk = default_chunks[0].model_copy(
        update={
            "chunk_id": "UPL-CONFLICT-R1",
            "policy_name": "Other Insurer Plan",
            "chunk_type": "table_row",
            "metadata": {
                "deductible_kind": "compulsory",
                "engine_band": "above_1500cc",
                "deductible_amount_inr": 3500,
            },
        }
    )
    retriever = PolicyRetriever(default_chunks + [conflict_chunk])
    rules = retriever.get_deductible_rules(policy_scope=None)
    # Conflicting above_1500cc rule (2000 vs 3500) must be omitted when unscoped.
    assert "above_1500cc" not in rules
    # Non-conflicting below_1500cc rule (1000) remains intact.
    assert rules["below_1500cc"] == 1000
    # Scoped to Drive-Safe Essential still yields exact ₹2,000.
    assert retriever.get_deductible_rules(policy_scope="Drive-Safe Essential")["above_1500cc"] == 2000
