"""Gemini integration, deterministic calculations, and multi-layer grounding validator."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Callable, Optional

from google import genai
from google.genai import types
from pydantic import ValidationError

from src.memory import ConversationMemory
from src.prompts import SYSTEM_PROMPT, UNSUPPORTED_FALLBACK_REPLY, build_user_prompt
from src.retrieval import PolicyRetriever
from src.schemas import (
    ChatbotLLMResponse,
    ChatbotResponse,
    PolicyReference,
    RetrievedChunk,
)

DEFAULT_MODEL = "gemini-3.5-flash-lite"

# Regex to extract numeric policy values (₹ amounts, percentages, hours, km, working days).
_CURRENCY_RE = re.compile(r"₹\s*([\d,]+)")
_PERCENT_RE = re.compile(r"(\d+)\s*%")
_BOUNDARY_1500_RE = re.compile(
    r"\b(?:exactly\s+)?1,?500\s*(?:cc|c\.c\.)\b",
    re.IGNORECASE,
)
_BELOW_OR_ABOVE_RE = re.compile(
    r"\b(?:below|under|less\s+than|above|over|more\s+than|exceeding)\s+1,?500\s*(?:cc|c\.c\.)",
    re.IGNORECASE,
)
_UNSUPPORTED_ABSENCE_TERMS: list[tuple[str, list[str]]] = [
    ("loyalty discount", ["loyalty", "consecutive years", "5 consecutive", "five consecutive"]),
    ("no claim bonus", ["no claim bonus", "ncb"]),
]


def _normalize_whitespace(text: str) -> str:
    """Harmless whitespace normalization allowed for exact quote verification."""
    return re.sub(r"\s+", " ", text).strip()


def _extract_currency_ints(text: str) -> set[int]:
    return {int(m.replace(",", "")) for m in _CURRENCY_RE.findall(text)}


def _extract_percent_ints(text: str) -> set[int]:
    return {int(m) for m in _PERCENT_RE.findall(text)}


def is_exact_1500cc_query(user_message: str) -> bool:
    """Detect whether the user is asking about an engine capacity of exactly 1500cc."""
    if not _BOUNDARY_1500_RE.search(user_message):
        return False
    # If the user explicitly asks about "below 1500cc" or "above 1500cc", it is NOT ambiguous.
    if _BELOW_OR_ABOVE_RE.search(user_message):
        return False
    return True


def build_deterministic_notes(
    user_message: str,
    memory: ConversationMemory,
    retriever: PolicyRetriever,
    policy_scope: Optional[str],
) -> tuple[str, set[int]]:
    """Compute deterministic deductible notes directly from extracted PDF table values.

    Returns:
        (notes_text, allowed_derived_currency_ints)
    """
    rules = retriever.get_deductible_rules(policy_scope)
    if not rules:
        return "", set()

    cc = memory.context.engine_capacity_cc
    vol = memory.context.voluntary_deductible_selected
    lowered = user_message.lower()
    allowed_numbers: set[int] = set()
    lines: list[str] = []

    relevant_to_deductible = any(
        kw in lowered
        for kw in ["deductible", "excess", "cc", "voluntary", "compulsory", "total", "addition", "discount", "premium"]
    )
    if not relevant_to_deductible:
        return "", set()

    compulsory: Optional[int] = None
    if cc is not None:
        if cc < 1500 and "below_1500cc" in rules:
            compulsory = rules["below_1500cc"]
            lines.append(
                f"Engine capacity {cc}cc is below 1500cc -> retrieved compulsory deductible: ₹{compulsory:,} per admissible own-damage claim."
            )
            allowed_numbers.add(compulsory)
        elif cc > 1500 and "above_1500cc" in rules:
            compulsory = rules["above_1500cc"]
            lines.append(
                f"Engine capacity {cc}cc is above 1500cc -> retrieved compulsory deductible: ₹{compulsory:,} per admissible own-damage claim."
            )
            allowed_numbers.add(compulsory)
        elif cc == 1500:
            lines.append(
                "BOUNDARY CHECK: Engine capacity is exactly 1500cc. The retrieved policy table only specifies "
                "'below 1500cc' and 'above 1500cc'. Do NOT assume or guess a deductible for exactly 1500cc; "
                "mark is_supported=false and answer_type='ambiguous_boundary'."
            )

    if compulsory is not None and vol is not None and rules.get("voluntary_amount") == vol:
        total = compulsory + vol
        lines.append(
            f"Combined deductible calculation: ₹{compulsory:,} (compulsory) + ₹{vol:,} (voluntary) = ₹{total:,} "
            "total deductible per admissible own-damage claim. You MUST state the explicit total "
            f"₹{total:,} in your reply and cite BOTH the compulsory deductible row and the voluntary deductible row in references."
        )
        allowed_numbers.update({compulsory, vol, total})

    if "voluntary_discount_pct" in rules and any(
        kw in lowered for kw in ["discount", "reduce", "annual premium", "voluntary"]
    ):
        pct = rules["voluntary_discount_pct"]
        vol_amt = rules.get("voluntary_amount")
        amt_note = f" (additional ₹{vol_amt:,} per claim)" if vol_amt is not None else ""
        lines.append(
            f"Retrieved voluntary deductible option{amt_note}: {pct}% discount strictly on the annual own-damage premium "
            "(not necessarily the entire insurance premium). Mention both the deductible amount and discount percentage in your reply."
        )

    return "\n".join(lines), allowed_numbers


def is_missing_engine_capacity_deductible_query(
    user_message: str,
    memory: ConversationMemory,
    retriever: PolicyRetriever,
    policy_scope: Optional[str],
) -> bool:
    """Detect deductible questions that require the customer's engine capacity to answer.

    Returns True only when:
    - engine_capacity_cc is missing from both the current turn and memory,
    - the active policy tables define both below/above 1500cc tiers, AND
    - the customer is asking for a compulsory or total/combined deductible amount.
    """
    if memory.context.engine_capacity_cc is not None:
        return False

    rules = retriever.get_deductible_rules(policy_scope)
    if "below_1500cc" not in rules or "above_1500cc" not in rules:
        return False

    lowered = user_message.lower()
    # Explicitly general/band questions (e.g., "below 1500cc" or "above 1500cc") don't need clarification.
    if re.search(r"\b(?:below|under|less\s+than|above|over|more\s+than|exceeding)\s+1,?500\b", lowered):
        return False

    asks_specific_amount = bool(
        re.search(
            r"\b(?:total|combined|overall|final|compulsory|mandatory|my)\s+(?:deductible|excess)\b"
            r"|\bhow\s+much\b.*\b(?:deductible|excess)\b"
            r"|\b(?:in\s+addition|added|altogether)\b.*\b(?:deductible|excess)\b",
            lowered,
        )
    )
    if not asks_specific_amount:
        return False

    return True


def _build_engine_capacity_clarification(
    original_question: str,
    memory: ConversationMemory,
    retriever: PolicyRetriever,
    policy_scope: Optional[str],
    model_used: str,
) -> ChatbotResponse:
    """Build a policy-grounded clarifying question while retaining the original question."""
    rules = retriever.get_deductible_rules(policy_scope)
    below_amt = rules["below_1500cc"]
    above_amt = rules["above_1500cc"]
    vol_amt = memory.context.voluntary_deductible_selected

    # Gather verified table-row references explaining why engine capacity is required.
    refs: list[PolicyReference] = []
    for chunk in retriever.chunks:
        if chunk.chunk_type != "table_row":
            continue
        if policy_scope and chunk.policy_name != policy_scope:
            continue
        kind = chunk.metadata.get("deductible_kind")
        if kind == "compulsory" or (kind == "voluntary" and vol_amt is not None):
            refs.append(
                PolicyReference(
                    policy_name=chunk.policy_name,
                    page_number=chunk.page_number,
                    section_heading=chunk.section_heading,
                    chunk_id=chunk.chunk_id,
                    source_quote=chunk.original_text,
                    source_file=chunk.source_file,
                )
            )

    policy_label = policy_scope or "the active Drive-Safe policies"
    if vol_amt is not None and rules.get("voluntary_amount") == vol_amt:
        reply = (
            f"I can calculate your total deductible, but I need your car's engine capacity first. "
            f"Under {policy_label}, the compulsory deductible is ₹{below_amt:,} per claim for engines "
            f"below 1500cc and ₹{above_amt:,} per claim for engines above 1500cc, and the optional "
            f"₹{vol_amt:,} voluntary deductible is added to that. "
            "Could you tell me your car's engine capacity (for example, 1200cc or 1600cc)? "
            "(Note: the policies do not explicitly define the deductible for exactly 1500cc.)"
        )
    else:
        reply = (
            f"I can calculate your compulsory deductible, but I need your car's engine capacity first. "
            f"Under {policy_label}, it is ₹{below_amt:,} per claim for private cars below 1500cc and "
            f"₹{above_amt:,} per claim for cars above 1500cc. "
            "Could you share your car's engine capacity? "
            "(Note: the policies do not explicitly define the deductible for exactly 1500cc.)"
        )

    memory.set_pending_clarification(original_question, slot="engine_capacity_cc")
    memory.add_turn(original_question, reply)

    return ChatbotResponse(
        reply=reply,
        source_quote=refs[0].source_quote if refs else "",
        is_supported=False,
        needs_clarification=True,
        references=refs,
        answer_type="needs_clarification",
        retrieved_chunk_ids=[r.chunk_id for r in refs],
        model_used=model_used,
    )


def validate_and_ground_response(
    llm_response: ChatbotLLMResponse,
    retrieved_chunks: list[RetrievedChunk],
    user_message: str,
    memory: ConversationMemory,
    allowed_derived_numbers: Optional[set[int]] = None,
    model_used: str = "",
) -> ChatbotResponse:
    """Apply multi-layer grounding, citation, quote, and numerical checks to LLM output."""
    warnings: list[str] = []
    retrieved_map = {rc.chunk.chunk_id: rc.chunk for rc in retrieved_chunks}
    retrieved_ids = list(retrieved_map.keys())
    derived_nums = allowed_derived_numbers or set()

    # Check 1: Explicit 1500cc boundary guard (never allow guessed tier).
    if is_exact_1500cc_query(user_message):
        combined_text = " ".join(rc.chunk.original_text.lower() for rc in retrieved_chunks)
        explicitly_defined = bool(
            re.search(r"\b(?:exactly|up\s+to|equal\s+to)\s+1,?500\s*cc\b", combined_text)
        )
        if not explicitly_defined:
            return ChatbotResponse(
                reply=(
                    "I'm sorry, the provided Drive-Safe policy documents specify compulsory deductibles "
                    "for private cars with engine capacity below 1500cc and above 1500cc, but they do not "
                    "explicitly state the deductible for exactly 1500cc. I cannot assume which tier applies."
                ),
                source_quote="",
                is_supported=False,
                references=[],
                answer_type="ambiguous_boundary",
                validation_warnings=["Exact 1500cc boundary is undefined in policy documents."],
                retrieved_chunk_ids=retrieved_ids,
                model_used=model_used,
            )

    # Check 2: Absent-concept guard (prevent twisting unrelated text into an unsupported benefit).
    lowered_msg = user_message.lower()
    all_evidence_lower = " ".join(rc.chunk.original_text.lower() for rc in retrieved_chunks)
    for concept_name, terms in _UNSUPPORTED_ABSENCE_TERMS:
        if any(t in lowered_msg for t in terms) and not any(t in all_evidence_lower for t in terms):
            if llm_response.is_supported:
                warnings.append(
                    f"Downgraded to unsupported: concept '{concept_name}' does not appear in retrieved policies."
                )
            return ChatbotResponse(
                reply=UNSUPPORTED_FALLBACK_REPLY,
                source_quote="",
                is_supported=False,
                references=[],
                answer_type="unsupported",
                validation_warnings=warnings,
                retrieved_chunk_ids=retrieved_ids,
                model_used=model_used,
            )

    # Check 3: Respect unsupported LLM decisions cleanly.
    if not llm_response.is_supported:
        reply_text = llm_response.reply.strip() if llm_response.reply.strip() else UNSUPPORTED_FALLBACK_REPLY
        # Ensure we don't leak stray quotes on unsupported answers.
        return ChatbotResponse(
            reply=reply_text,
            source_quote="",
            is_supported=False,
            references=[],
            answer_type=llm_response.answer_type if llm_response.answer_type in {"unsupported", "ambiguous_boundary"} else "unsupported",
            validation_warnings=warnings,
            retrieved_chunk_ids=retrieved_ids,
            model_used=model_used,
        )

    # Check 4: Verify every citation's chunk_id, metadata, and exact verbatim quote.
    verified_refs: list[PolicyReference] = []
    seen_ref_keys: set[tuple[str, str]] = set()

    for ref in llm_response.references:
        chunk = retrieved_map.get(ref.chunk_id)
        if chunk is None:
            warnings.append(f"Rejected fabricated/unretrieved chunk_id: {ref.chunk_id}")
            continue

        # Validate policy name and page number against retrieved metadata.
        if ref.policy_name.strip().lower() != chunk.policy_name.lower():
            warnings.append(
                f"Rejected citation {ref.chunk_id}: policy_name '{ref.policy_name}' != '{chunk.policy_name}'"
            )
            continue
        if ref.page_number != chunk.page_number:
            warnings.append(
                f"Rejected citation {ref.chunk_id}: page_number {ref.page_number} != {chunk.page_number}"
            )
            continue

        quote_norm = _normalize_whitespace(ref.source_quote)
        orig_norm = _normalize_whitespace(chunk.original_text)
        if not quote_norm or quote_norm not in orig_norm:
            warnings.append(
                f"Rejected non-verbatim source_quote for {ref.chunk_id}: '{ref.source_quote[:80]}'"
            )
            continue

        ref_key = (chunk.chunk_id, quote_norm)
        if ref_key in seen_ref_keys:
            continue
        seen_ref_keys.add(ref_key)

        verified_refs.append(
            PolicyReference(
                policy_name=chunk.policy_name,
                page_number=chunk.page_number,
                section_heading=chunk.section_heading,
                chunk_id=chunk.chunk_id,
                source_quote=ref.source_quote.strip(),
                source_file=chunk.source_file,
            )
        )

    # Check 5: Verify top-level source_quote exists verbatim in retrieved evidence.
    top_quote = llm_response.source_quote.strip()
    top_quote_norm = _normalize_whitespace(top_quote)
    top_quote_verified = False
    if top_quote_norm:
        for chunk in retrieved_map.values():
            if top_quote_norm in _normalize_whitespace(chunk.original_text):
                top_quote_verified = True
                # Backfill a verified reference if the LLM provided top-level quote only.
                if not verified_refs:
                    verified_refs.append(
                        PolicyReference(
                            policy_name=chunk.policy_name,
                            page_number=chunk.page_number,
                            section_heading=chunk.section_heading,
                            chunk_id=chunk.chunk_id,
                            source_quote=top_quote,
                            source_file=chunk.source_file,
                        )
                    )
                break
        if not top_quote_verified:
            warnings.append("Top-level source_quote did not match any retrieved chunk verbatim.")

    # Check 6: Reject supported answer if ZERO citations survived verification.
    if not verified_refs:
        warnings.append("No valid verbatim policy references survived grounding validation.")
        return ChatbotResponse(
            reply=UNSUPPORTED_FALLBACK_REPLY,
            source_quote="",
            is_supported=False,
            references=[],
            answer_type="unsupported",
            validation_warnings=warnings,
            retrieved_chunk_ids=retrieved_ids,
            model_used=model_used,
        )

    final_top_quote = top_quote if top_quote_verified else verified_refs[0].source_quote

    # Check 7: Validate numerical claims (currency & percentages) in reply against cited evidence.
    cited_evidence_text = " ".join(
        retrieved_map[r.chunk_id].original_text for r in verified_refs if r.chunk_id in retrieved_map
    )
    evidence_currencies = _extract_currency_ints(cited_evidence_text) | derived_nums
    # Also allow currency figures that appear anywhere in the user's message (e.g., echoing ₹2,500)
    # ONLY if also grounded in retrieved evidence or deterministic notes.
    reply_currencies = _extract_currency_ints(llm_response.reply)
    unsupported_currencies = reply_currencies - evidence_currencies
    if unsupported_currencies:
        warnings.append(
            f"Unsupported currency figure(s) in reply not found in cited evidence: {sorted(unsupported_currencies)}"
        )
        return ChatbotResponse(
            reply=UNSUPPORTED_FALLBACK_REPLY,
            source_quote="",
            is_supported=False,
            references=[],
            answer_type="unsupported",
            validation_warnings=warnings,
            retrieved_chunk_ids=retrieved_ids,
            model_used=model_used,
        )

    evidence_percents = _extract_percent_ints(cited_evidence_text)
    reply_percents = _extract_percent_ints(llm_response.reply)
    unsupported_percents = reply_percents - evidence_percents
    if unsupported_percents:
        warnings.append(
            f"Unsupported percentage(s) in reply not found in cited evidence: {sorted(unsupported_percents)}"
        )
        return ChatbotResponse(
            reply=UNSUPPORTED_FALLBACK_REPLY,
            source_quote="",
            is_supported=False,
            references=[],
            answer_type="unsupported",
            validation_warnings=warnings,
            retrieved_chunk_ids=retrieved_ids,
            model_used=model_used,
        )

    return ChatbotResponse(
        reply=llm_response.reply.strip(),
        source_quote=final_top_quote,
        is_supported=True,
        references=verified_refs,
        answer_type=llm_response.answer_type,
        validation_warnings=warnings,
        retrieved_chunk_ids=retrieved_ids,
        model_used=model_used,
    )


class DriveSafeChatbot:
    """Orchestrates memory, BM25 retrieval, Gemini generation, and grounding validation."""

    def __init__(
        self,
        retriever: PolicyRetriever,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
        generate_fn: Optional[Callable[[str, str], str]] = None,
    ) -> None:
        self.retriever = retriever
        self.api_key = (api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")).strip()
        self.model_name = (model_name or os.getenv("GEMINI_MODEL", DEFAULT_MODEL)).strip() or DEFAULT_MODEL
        self._generate_fn = generate_fn
        self._client: Optional[genai.Client] = None

    def _get_client(self) -> genai.Client:
        if self._client is None:
            if not self.api_key:
                raise RuntimeError("Missing GEMINI_API_KEY")
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    def _call_gemini(self, system_prompt: str, user_prompt: str) -> str:
        if self._generate_fn is not None:
            return self._generate_fn(system_prompt, user_prompt)

        client = self._get_client()
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            try:
                response = client.models.generate_content(
                    model=self.model_name,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.0,
                        response_mime_type="application/json",
                        response_schema=ChatbotLLMResponse,
                    ),
                )
                return response.text or ""
            except Exception as exc:
                err_name = type(exc).__name__.lower()
                err_str = str(exc).lower()
                is_transient = (
                    "servererror" in err_name
                    or "503" in err_str
                    or "500" in err_str
                    or "504" in err_str
                    or "unavailable" in err_str
                    or "overloaded" in err_str
                )
                if is_transient and attempt < max_attempts:
                    time.sleep(1.5 * attempt)
                    continue
                raise

    def _parse_llm_output(self, raw_text: str) -> ChatbotLLMResponse:
        """Parse and validate JSON returned by Gemini against ChatbotLLMResponse."""
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        data = json.loads(cleaned)
        return ChatbotLLMResponse.model_validate(data)

    def answer(self, user_message: str, memory: ConversationMemory) -> ChatbotResponse:
        """Process a customer turn end-to-end with retrieval, memory, Gemini, and validation."""
        cleaned_message = (user_message or "").strip()
        if not cleaned_message:
            return ChatbotResponse(
                reply="Please enter a question about Drive-Safe Essential or Drive-Safe Comprehensive.",
                source_quote="",
                is_supported=False,
                references=[],
                answer_type="unsupported",
                model_used=self.model_name,
            )

        # Fail fast with a clear setup error when API credentials are missing and no mock is injected.
        if not self.api_key and self._generate_fn is None:
            return ChatbotResponse(
                reply=(
                    "Gemini API key is missing. Please configure GEMINI_API_KEY and GEMINI_MODEL "
                    "in your local `.env` file (see `.env.example`) and restart the app."
                ),
                source_quote="",
                is_supported=False,
                references=[],
                answer_type="unsupported",
                model_used=self.model_name,
                error="MISSING_API_KEY",
            )

        # Snapshot context so failed API/validation attempts never corrupt conversational memory.
        prev_context = memory.context.model_copy(deep=True)

        # Check if this turn resolves a pending missing-information clarification.
        pending_question = memory.context.pending_clarification_question
        pending_slot = memory.context.pending_clarification_slot
        active_policies = self.retriever.policy_names

        # 1. Update conversational memory with entities from this turn (aware of active policies).
        updated_slots = memory.update_from_user_message(cleaned_message, known_policies=active_policies)
        policy_scope = memory.resolve_policy_scope(cleaned_message, known_policies=active_policies)

        effective_message = cleaned_message
        if pending_question and pending_slot == "engine_capacity_cc":
            if updated_slots["engine_capacity_cc"] and memory.context.engine_capacity_cc is not None:
                cc_val = memory.context.engine_capacity_cc
                effective_message = f"{pending_question} (My car's engine capacity is {cc_val}cc.)"
                memory.clear_pending_clarification()
            else:
                # User moved on to a different topic/question; drop stale clarification.
                memory.clear_pending_clarification()

        # 1b. Distinguish missing customer context from missing policy information.
        if is_missing_engine_capacity_deductible_query(effective_message, memory, self.retriever, policy_scope):
            return _build_engine_capacity_clarification(
                original_question=cleaned_message,
                memory=memory,
                retriever=self.retriever,
                policy_scope=policy_scope,
                model_used=self.model_name,
            )

        contextual_query = memory.build_contextual_query(effective_message)

        # 2. Retrieve relevant policy chunks (primary + fallback pass).
        retrieved_chunks = self.retriever.retrieve(
            query=contextual_query,
            policy_scope=policy_scope,
            top_k=8,
            max_total_chunks=12,
            enable_fallback=True,
        )
        fallback_used = any(rc.pass_name != "primary" for rc in retrieved_chunks)

        # 3. Deterministic arithmetic helper from extracted PDF table rows.
        det_notes, allowed_derived = build_deterministic_notes(
            user_message=effective_message,
            memory=memory,
            retriever=self.retriever,
            policy_scope=policy_scope,
        )

        # 4. Build grounded prompt and invoke Gemini.
        context_text = memory.format_context_for_prompt()
        user_prompt = build_user_prompt(
            user_message=effective_message,
            context_text=context_text,
            retrieved_chunks=retrieved_chunks,
            deterministic_notes=det_notes,
        )

        try:
            raw_output = self._call_gemini(SYSTEM_PROMPT, user_prompt)
        except Exception as exc:
            # Roll back memory so the user can retry cleanly without losing/corrupting state.
            memory.context = prev_context
            err_msg = str(exc)
            lowered_err = err_msg.lower()
            if "429" in lowered_err or "rate" in lowered_err or "quota" in lowered_err or "resource_exhausted" in lowered_err:
                friendly = "The Gemini API rate limit or quota was reached. Please wait a moment and try again."
                err_code = "RATE_LIMIT"
            elif "timeout" in lowered_err or "timed out" in lowered_err or "deadline" in lowered_err:
                friendly = "The request to the Gemini service timed out. Please try again."
                err_code = "TIMEOUT"
            elif "401" in lowered_err or "403" in lowered_err or "api key" in lowered_err or "permission" in lowered_err:
                friendly = "Authentication with the Gemini API failed. Please verify your GEMINI_API_KEY configuration."
                err_code = "AUTH_ERROR"
            elif any(k in lowered_err for k in ["connection", "network", "unreachable", "dns", "ssl"]):
                friendly = "Unable to connect to the Gemini service right now. Please check your connection and retry."
                err_code = "NETWORK_ERROR"
            else:
                friendly = "I could not reach the Gemini service right now. Please try again shortly."
                err_code = "API_ERROR"

            return ChatbotResponse(
                reply=friendly,
                source_quote="",
                is_supported=False,
                references=[],
                answer_type="unsupported",
                retrieved_chunk_ids=[rc.chunk.chunk_id for rc in retrieved_chunks],
                model_used=self.model_name,
                error=f"{err_code}: {type(exc).__name__}",
                fallback_used=fallback_used,
            )

        # 5. Parse and validate structured JSON output.
        try:
            llm_response = self._parse_llm_output(raw_output)
        except (json.JSONDecodeError, ValidationError, TypeError) as exc:
            memory.context = prev_context
            return ChatbotResponse(
                reply="I received an unexpected malformed response from the AI service and could not verify it against the policy documents. Please try asking again.",
                source_quote="",
                is_supported=False,
                references=[],
                answer_type="unsupported",
                validation_warnings=[f"Schema/JSON validation failed: {type(exc).__name__}"],
                retrieved_chunk_ids=[rc.chunk.chunk_id for rc in retrieved_chunks],
                model_used=self.model_name,
                error="INVALID_RESPONSE_SCHEMA",
                fallback_used=fallback_used,
            )

        # 6. Multi-layer grounding & citation verification.
        final_response = validate_and_ground_response(
            llm_response=llm_response,
            retrieved_chunks=retrieved_chunks,
            user_message=effective_message,
            memory=memory,
            allowed_derived_numbers=allowed_derived,
            model_used=self.model_name,
        )
        final_response.fallback_used = fallback_used

        # 7. Store completed turn in conversation history.
        memory.add_turn(cleaned_message, final_response.reply)
        return final_response
