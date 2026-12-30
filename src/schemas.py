"""Pydantic schemas for DriveSafe AI chunks, memory, and structured responses."""

from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class PolicyChunk(BaseModel):
    """A single traceable chunk extracted dynamically from a policy PDF."""

    chunk_id: str = Field(..., description="Unique stable identifier for the chunk.")
    policy_name: str = Field(..., description="Canonical policy name.")
    policy_code: str = Field(default="", description="Policy code extracted from PDF.")
    source_file: str = Field(..., description="Source PDF filename.")
    page_number: int = Field(..., ge=1, description="1-based page number in the PDF.")
    section_heading: str = Field(..., description="Section heading containing this text.")
    chunk_type: Literal["overview", "section", "table_row", "table_summary", "callout"] = Field(
        default="section", description="Structural type of the extracted chunk."
    )
    original_text: str = Field(
        ..., description="Exact verbatim source text extracted from the PDF."
    )
    normalized_text: str = Field(
        ..., description="Normalized and synonym-expanded text used only for BM25 indexing."
    )
    table_data: Optional[dict[str, str]] = Field(
        default=None, description="Structured column-to-value mapping for table rows."
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Additional metadata for traceability."
    )


class RetrievedChunk(BaseModel):
    """A chunk paired with its BM25 retrieval score."""

    chunk: PolicyChunk
    score: float = Field(..., description="BM25 retrieval score.")
    pass_name: str = Field(default="primary", description="primary or fallback retrieval pass.")


class PolicyReference(BaseModel):
    """A verified verbatim citation pointing back to a policy document chunk."""

    policy_name: str = Field(..., description="Policy name exactly matching the source PDF.")
    page_number: int = Field(..., ge=1, description="1-based page number.")
    section_heading: str = Field(..., description="Exact section heading from the source PDF.")
    chunk_id: str = Field(..., description="Chunk/evidence ID from the retrieved context.")
    source_quote: str = Field(
        ..., description="Exact verbatim extract copied from the chunk's original_text."
    )
    source_file: str = Field(
        default="",
        description="Source PDF filename populated during grounding verification.",
    )


class DocumentRecord(BaseModel):
    """Metadata and indexing status for a default or user-uploaded policy PDF."""

    doc_id: str = Field(..., description="Short stable identifier derived from file hash.")
    sha256: str = Field(..., description="SHA-256 hex digest for duplicate detection.")
    filename: str = Field(..., description="Original PDF filename.")
    policy_name: str = Field(..., description="Extracted or inferred policy name.")
    policy_code: str = Field(default="", description="Extracted policy code, if present.")
    page_count: int = Field(default=0, ge=0)
    chunk_count: int = Field(default=0, ge=0)
    table_row_count: int = Field(default=0, ge=0)
    is_default: bool = Field(default=False, description="True for built-in assessment policies.")
    status: Literal["Indexed", "Rejected", "Error"] = Field(default="Indexed")
    error: Optional[str] = Field(default=None)


AnswerType = Literal[
    "supported_fact",
    "supported_exclusion",
    "supported_calculation",
    "comparison",
    "ambiguous_boundary",
    "needs_clarification",
    "unsupported",
]


class ChatbotLLMResponse(BaseModel):
    """Structured JSON schema requested directly from Gemini."""

    reply: str = Field(..., description="Simple, customer-friendly answer.")
    source_quote: str = Field(
        default="",
        description="Exact verbatim policy extract supporting the main claim. Empty if unsupported.",
    )
    is_supported: bool = Field(
        ...,
        description=(
            "True if supported by retrieved policy text (including explicit exclusions). "
            "False if the information is missing or not explicitly defined in the policies."
        ),
    )
    references: list[PolicyReference] = Field(
        default_factory=list,
        description="List of exact verbatim policy references supporting every claim.",
    )
    answer_type: AnswerType = Field(
        default="supported_fact",
        description="Classification of how the answer relates to the policy text.",
    )


class ChatbotResponse(BaseModel):
    """Final validated response returned to the Streamlit UI and automated tests."""

    reply: str
    source_quote: str = ""
    is_supported: bool
    needs_clarification: bool = False
    references: list[PolicyReference] = Field(default_factory=list)
    answer_type: AnswerType = "supported_fact"
    validation_warnings: list[str] = Field(default_factory=list)
    retrieved_chunk_ids: list[str] = Field(default_factory=list)
    model_used: str = ""
    error: Optional[str] = None
    fallback_used: bool = False


class ConversationContext(BaseModel):
    """Structured session-scoped conversational memory."""

    engine_capacity_cc: Optional[int] = None
    selected_policy: Optional[str] = None
    previous_topic: Optional[str] = None
    voluntary_deductible_selected: Optional[int] = None
    pending_clarification_question: Optional[str] = None
    pending_clarification_slot: Optional[str] = None
    turn_count: int = 0
    recent_history: list[dict[str, str]] = Field(default_factory=list)
