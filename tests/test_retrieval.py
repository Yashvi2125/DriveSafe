"""Unit tests for dynamic PDF extraction and BM25 policy retrieval."""

from pathlib import Path

from src.document_loader import clear_document_cache, load_policy_documents
from src.retrieval import PolicyRetriever

DOCS_DIR = Path(__file__).resolve().parent.parent / "documents"


def test_loads_both_policies_dynamically_with_cache():
    clear_document_cache()
    chunks_1, summary_1 = load_policy_documents(DOCS_DIR, use_cache=True)
    chunks_2, summary_2 = load_policy_documents(DOCS_DIR, use_cache=True)

    # Cached call returns identical objects.
    assert chunks_1 is chunks_2
    assert summary_1 is summary_2

    policy_names = {p["policy_name"] for p in summary_1["policies"]}
    assert policy_names == {"Drive-Safe Essential", "Drive-Safe Comprehensive"}
    assert summary_1["total_chunks"] == len(chunks_1)
    assert all("assignment" not in c.source_file.lower() for c in chunks_1)


def test_deductible_table_extraction_preserves_relationships():
    chunks, _ = load_policy_documents(DOCS_DIR)
    table_rows = [c for c in chunks if c.chunk_type == "table_row"]
    # 3 deductible rows per policy x 2 policies = 6 rows.
    assert len(table_rows) == 6

    for policy_name in ("Drive-Safe Essential", "Drive-Safe Comprehensive"):
        p_rows = [r for r in table_rows if r.policy_name == policy_name]
        assert len(p_rows) == 3

        below = next(r for r in p_rows if r.metadata.get("engine_band") == "below_1500cc")
        assert below.table_data is not None
        assert "₹1,000" in below.table_data["Deductible Amount"]
        assert "Mandatory" in below.table_data["Premium Impact"]

        above = next(r for r in p_rows if r.metadata.get("engine_band") == "above_1500cc")
        assert "₹2,000" in above.table_data["Deductible Amount"]

        voluntary = next(r for r in p_rows if r.metadata.get("deductible_kind") == "voluntary")
        assert "₹2,500" in voluntary.table_data["Deductible Amount"]
        assert "10% discount" in voluntary.table_data["Premium Impact"]
        assert "own-damage premium" in voluntary.table_data["Premium Impact"].lower()


def test_original_text_kept_separate_from_normalized_text():
    chunks, _ = load_policy_documents(DOCS_DIR)
    laptop_chunks = [c for c in chunks if "laptop" in c.original_text.lower()]
    assert len(laptop_chunks) >= 2
    for chunk in laptop_chunks:
        assert "₹" not in chunk.normalized_text
        assert chunk.normalized_text == chunk.normalized_text.lower()
        assert chunk.original_text != chunk.normalized_text


def test_retrieval_policy_scoping_and_comparison():
    chunks, _ = load_policy_documents(DOCS_DIR)
    retriever = PolicyRetriever(chunks)

    # Scoped to Comprehensive should prioritize Comprehensive chunks.
    comp_results = retriever.retrieve(
        "personal belongings laptop stolen inside vehicle",
        policy_scope="Drive-Safe Comprehensive",
        top_k=6,
    )
    assert comp_results
    assert comp_results[0].chunk.policy_name == "Drive-Safe Comprehensive"
    assert any("laptop" in r.chunk.original_text.lower() for r in comp_results)

    # Unscoped query retrieves from BOTH policies.
    both_results = retriever.retrieve(
        "accidental collision coverage essential comprehensive",
        policy_scope=None,
        top_k=8,
    )
    policies_returned = {r.chunk.policy_name for r in both_results}
    assert policies_returned == {"Drive-Safe Essential", "Drive-Safe Comprehensive"}


def test_retrieval_synonym_excess_and_cc_and_addons():
    chunks, _ = load_policy_documents(DOCS_DIR)
    retriever = PolicyRetriever(chunks)

    excess_hits = retriever.retrieve("What is my excess for a 2200 cc car?", top_k=6)
    assert any(r.chunk.chunk_type == "table_row" and "2,000" in r.chunk.original_text for r in excess_hits)

    addon_hits = retriever.retrieve("Can I add Zero Depreciation to Essential?", top_k=8)
    policies = {r.chunk.policy_name for r in addon_hits}
    assert "Drive-Safe Essential" in policies
    assert "Drive-Safe Comprehensive" in policies
    assert any("zero depreciation" in r.chunk.original_text.lower() for r in addon_hits)

    towing_hits = retriever.retrieve("roadside assistance towing distance", top_k=8)
    assert any("50 km" in r.chunk.original_text.lower() for r in towing_hits)
