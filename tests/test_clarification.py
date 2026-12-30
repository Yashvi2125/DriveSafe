"""Regression tests for missing-context clarification, rollback on errors, and session isolation."""

import json
from pathlib import Path

import pymupdf

from src.chatbot import DriveSafeChatbot
from src.document_loader import ingest_uploaded_pdf, load_policy_documents
from src.memory import ConversationMemory
from src.retrieval import PolicyRetriever

DOCS_DIR = Path(__file__).resolve().parent.parent / "documents"


def _make_retriever() -> PolicyRetriever:
    chunks, _ = load_policy_documents(DOCS_DIR)
    return PolicyRetriever(chunks)


def _mock_combined_deductible_llm(retriever: PolicyRetriever, expected_comp_band: str, expected_total: int, expected_comp: int):
    def _fn(_sys: str, user_prompt: str) -> str:
        assert f"₹{expected_total:,}" in user_prompt
        comp_row = next(
            c for c in retriever.chunks
            if c.chunk_type == "table_row"
            and c.policy_name == "Drive-Safe Essential"
            and c.metadata.get("engine_band") == expected_comp_band
        )
        vol_row = next(
            c for c in retriever.chunks
            if c.chunk_type == "table_row"
            and c.policy_name == "Drive-Safe Essential"
            and c.metadata.get("deductible_kind") == "voluntary"
        )
        return json.dumps({
            "reply": (
                f"Your total deductible is ₹{expected_comp:,} (compulsory) + ₹2,500 (voluntary) = "
                f"₹{expected_total:,} per admissible own-damage claim."
            ),
            "source_quote": vol_row.original_text,
            "is_supported": True,
            "answer_type": "supported_calculation",
            "references": [
                {
                    "policy_name": comp_row.policy_name,
                    "page_number": comp_row.page_number,
                    "section_heading": comp_row.section_heading,
                    "chunk_id": comp_row.chunk_id,
                    "source_quote": comp_row.original_text,
                },
                {
                    "policy_name": vol_row.policy_name,
                    "page_number": vol_row.page_number,
                    "section_heading": vol_row.section_heading,
                    "chunk_id": vol_row.chunk_id,
                    "source_quote": vol_row.original_text,
                },
            ],
        })
    return _fn


def test_missing_engine_capacity_asks_clarification_then_resolves_1600cc():
    retriever = _make_retriever()
    memory = ConversationMemory()
    bot = DriveSafeChatbot(
        retriever=retriever,
        api_key="mock-key",
        generate_fn=_mock_combined_deductible_llm(retriever, "above_1500cc", 4500, 2000),
    )

    q1 = "If I choose the ₹2,500 voluntary deductible, what will my total deductible be?"
    r1 = bot.answer(q1, memory)
    assert r1.needs_clarification is True
    assert r1.answer_type == "needs_clarification"
    assert r1.is_supported is False
    assert "engine capacity" in r1.reply.lower()
    assert r1.references  # Policy table basis attached
    assert memory.has_pending_clarification() is True
    assert memory.context.pending_clarification_question == q1
    assert memory.context.voluntary_deductible_selected == 2500

    # Follow-up with ONLY "1600cc" completes the original calculation.
    r2 = bot.answer("1600cc", memory)
    assert r2.needs_clarification is False
    assert r2.is_supported is True
    assert "4,500" in r2.reply
    assert memory.context.engine_capacity_cc == 1600
    assert memory.has_pending_clarification() is False
    assert len(r2.references) == 2


def test_clarification_handles_1499_1500_and_1501cc_boundaries():
    retriever = _make_retriever()

    # 1499cc -> ₹1,000 + ₹2,500 = ₹3,500
    mem_1499 = ConversationMemory()
    bot_1499 = DriveSafeChatbot(
        retriever=retriever,
        api_key="mock-key",
        generate_fn=_mock_combined_deductible_llm(retriever, "below_1500cc", 3500, 1000),
    )
    assert bot_1499.answer("If I choose the ₹2,500 voluntary deductible, what will my total deductible be?", mem_1499).needs_clarification is True
    r_1499 = bot_1499.answer("1499cc", mem_1499)
    assert r_1499.is_supported is True and "3,500" in r_1499.reply

    # 1500cc -> ambiguous_boundary (NEVER guessed even if LLM tries to guess ₹4,500!)
    mem_1500 = ConversationMemory()
    bot_1500 = DriveSafeChatbot(
        retriever=retriever,
        api_key="mock-key",
        generate_fn=lambda _s, _u: json.dumps({
            "reply": "Your total deductible is ₹4,500.",
            "source_quote": "",
            "is_supported": True,
            "answer_type": "supported_calculation",
            "references": [],
        }),
    )
    assert bot_1500.answer("If I choose the ₹2,500 voluntary deductible, what will my total deductible be?", mem_1500).needs_clarification is True
    r_1500 = bot_1500.answer("1500cc", mem_1500)
    assert r_1500.is_supported is False
    assert r_1500.answer_type == "ambiguous_boundary"
    assert r_1500.source_quote == ""
    assert mem_1500.has_pending_clarification() is False

    # 1501cc -> ₹2,000 + ₹2,500 = ₹4,500
    mem_1501 = ConversationMemory()
    bot_1501 = DriveSafeChatbot(
        retriever=retriever,
        api_key="mock-key",
        generate_fn=_mock_combined_deductible_llm(retriever, "above_1500cc", 4500, 2000),
    )
    assert bot_1501.answer("If I choose the ₹2,500 voluntary deductible, what will my total deductible be?", mem_1501).needs_clarification is True
    r_1501 = bot_1501.answer("1501cc", mem_1501)
    assert r_1501.is_supported is True and "4,500" in r_1501.reply


def test_no_unnecessary_clarification_when_context_exists_or_general():
    retriever = _make_retriever()
    memory = ConversationMemory()
    memory.update_from_user_message("I have a 1600cc car.")

    bot = DriveSafeChatbot(
        retriever=retriever,
        api_key="mock-key",
        generate_fn=_mock_combined_deductible_llm(retriever, "above_1500cc", 4500, 2000),
    )
    r = bot.answer("If I choose the ₹2,500 voluntary deductible, what will my total deductible be?", memory)
    assert r.needs_clarification is False
    assert r.is_supported is True
    assert "4,500" in r.reply

    # General band question without memory should not ask for clarification.
    empty_mem = ConversationMemory()
    called = {"count": 0}

    def _mock_general(_s, _u):
        called["count"] += 1
        return json.dumps({
            "reply": "I'm sorry, this information is not available in the provided Drive-Safe policy documents.",
            "source_quote": "",
            "is_supported": False,
            "answer_type": "unsupported",
            "references": [],
        })

    bot_gen = DriveSafeChatbot(retriever=retriever, api_key="mock-key", generate_fn=_mock_general)
    r_gen = bot_gen.answer("Is there an option to reduce my annual premium?", empty_mem)
    assert r_gen.needs_clarification is False
    assert called["count"] == 1


def test_reset_and_topic_change_clear_pending_clarification():
    retriever = _make_retriever()
    memory = ConversationMemory()
    bot = DriveSafeChatbot(
        retriever=retriever,
        api_key="mock-key",
        generate_fn=lambda _s, _u: json.dumps({
            "reply": "No, laptops are excluded.",
            "source_quote": "",
            "is_supported": False,
            "answer_type": "unsupported",
            "references": [],
        }),
    )

    bot.answer("If I choose the ₹2,500 voluntary deductible, what will my total deductible be?", memory)
    assert memory.has_pending_clarification() is True

    memory.reset()
    assert memory.has_pending_clarification() is False
    assert memory.context.pending_clarification_question is None
    assert memory.context.pending_clarification_slot is None
    assert memory.context.voluntary_deductible_selected is None

    # Topic change clears stale pending clarification.
    bot.answer("If I choose the ₹2,500 voluntary deductible, what will my total deductible be?", memory)
    assert memory.has_pending_clarification() is True
    bot.answer("Does Comprehensive cover my laptop?", memory)
    assert memory.has_pending_clarification() is False


def test_api_timeout_and_network_errors_rollback_memory_safely():
    retriever = _make_retriever()
    memory = ConversationMemory()
    memory.set_pending_clarification("If I choose the ₹2,500 voluntary deductible, what will my total deductible be?", "engine_capacity_cc")
    memory.context.voluntary_deductible_selected = 2500

    # Timeout failure must NOT lose pending clarification or corrupt memory.
    bot_timeout = DriveSafeChatbot(
        retriever=retriever,
        api_key="mock-key",
        generate_fn=lambda _s, _u: (_ for _ in ()).throw(TimeoutError("Request timed out")),
    )
    r_to = bot_timeout.answer("1600cc", memory)
    assert r_to.is_supported is False
    assert r_to.error is not None and "TIMEOUT" in r_to.error
    assert memory.has_pending_clarification() is True
    assert memory.context.engine_capacity_cc is None

    # Network failure also rolls back cleanly.
    bot_net = DriveSafeChatbot(
        retriever=retriever,
        api_key="mock-key",
        generate_fn=lambda _s, _u: (_ for _ in ()).throw(ConnectionError("Network unreachable")),
    )
    r_net = bot_net.answer("1600cc", memory)
    assert r_net.is_supported is False
    assert r_net.error is not None and "NETWORK_ERROR" in r_net.error
    assert memory.has_pending_clarification() is True
    assert memory.context.engine_capacity_cc is None

    # Retry succeeds once service recovers!
    bot_ok = DriveSafeChatbot(
        retriever=retriever,
        api_key="mock-key",
        generate_fn=_mock_combined_deductible_llm(retriever, "above_1500cc", 4500, 2000),
    )
    r_ok = bot_ok.answer("1600cc", memory)
    assert r_ok.is_supported is True and "4,500" in r_ok.reply
    assert memory.has_pending_clarification() is False


def test_uploaded_pdf_isolation_between_sessions():
    default_chunks, _ = load_policy_documents(DOCS_DIR)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "ZENITH AUTO POLICY", fontsize=11)
    page.insert_text((72, 92), "SECTION 1: SPECIAL COVER", fontsize=11)
    page.insert_text((72, 112), "Bicycle Rack Cover: Reimburses damaged bicycle racks up to Rs 8,000.", fontsize=11)
    pdf_bytes = doc.tobytes()
    doc.close()

    upl_chunks, upl_rec = ingest_uploaded_pdf(pdf_bytes, "zenith-auto.pdf")
    assert upl_chunks and upl_rec.status == "Indexed"

    # Session A includes uploaded policy; Session B only has defaults.
    retriever_a = PolicyRetriever(default_chunks + upl_chunks)
    retriever_b = PolicyRetriever(default_chunks)

    assert any("bicycle rack" in r.chunk.original_text.lower() for r in retriever_a.retrieve("bicycle rack"))
    assert not any("bicycle rack" in r.chunk.original_text.lower() for r in retriever_b.retrieve("bicycle rack"))
