"""BM25-based policy retrieval with policy scoping, synonym handling, and fallback pass."""

from __future__ import annotations

import re
from typing import Optional

from rank_bm25 import BM25Okapi

from src.document_loader import normalize_for_retrieval
from src.schemas import PolicyChunk, RetrievedChunk

_STOPWORDS = frozenset(
    {
        "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
        "am", "do", "does", "did", "have", "has", "had", "will", "would",
        "shall", "should", "can", "could", "may", "might", "must",
        "i", "me", "my", "mine", "you", "your", "it", "its", "we", "our",
        "they", "their", "this", "that", "these", "those", "he", "she",
        "to", "of", "in", "on", "at", "for", "with", "by", "from", "as",
        "and", "or", "if", "so", "than", "then", "also", "just", "very",
        "hi", "hello", "hey", "please", "tell", "know", "want", "what",
        "which", "when", "where", "how", "there", "someone", "car", "vehicle",
        "plan", "policy", "insurance", "drive", "safe", "drivesafe",
    }
)

_TOKEN_RE = re.compile(r"[a-z0-9₹%]+(?:-[a-z0-9]+)*")


def tokenize(text: str) -> list[str]:
    """Normalize and tokenize text for BM25 scoring."""
    normalized = normalize_for_retrieval(text)
    raw_tokens = _TOKEN_RE.findall(normalized)
    tokens: list[str] = []
    for tok in raw_tokens:
        if tok in _STOPWORDS:
            continue
        if len(tok) == 1 and not tok.isdigit():
            continue
        tokens.append(tok)
        # Also index sub-parts of hyphenated terms (e.g. own-damage -> own, damage).
        if "-" in tok:
            for part in tok.split("-"):
                if part and part not in _STOPWORDS and len(part) > 1:
                    tokens.append(part)
    return tokens


class PolicyRetriever:
    """Keyword-based BM25 retriever over dynamically extracted policy chunks."""

    def __init__(self, chunks: list[PolicyChunk]) -> None:
        if not chunks:
            raise ValueError("PolicyRetriever requires at least one PolicyChunk.")
        self.chunks = list(chunks)
        self.chunks_by_id: dict[str, PolicyChunk] = {c.chunk_id: c for c in self.chunks}
        self._tokenized_corpus = [tokenize(c.normalized_text) for c in self.chunks]
        self._bm25 = BM25Okapi(self._tokenized_corpus)
        self.policy_names: list[str] = sorted({c.policy_name for c in self.chunks})

    def retrieve(
        self,
        query: str,
        policy_scope: Optional[str] = None,
        top_k: int = 8,
        max_total_chunks: int = 12,
        enable_fallback: bool = True,
    ) -> list[RetrievedChunk]:
        """Retrieve the most relevant policy chunks for a query.

        Args:
            query: Contextualized customer query string.
            policy_scope: Canonical policy name to prioritize, or None to search both.
            top_k: Number of primary chunks to return.
            max_total_chunks: Upper bound including fallback pass chunks.
            enable_fallback: Whether to run a secondary pass when evidence may be incomplete.

        Note:
            A high BM25 score does NOT prove that a question is answerable from the policies.
        """
        query_tokens = tokenize(query)
        if not query_tokens:
            return []

        raw_scores = self._bm25.get_scores(query_tokens)
        scored_indices = sorted(
            range(len(self.chunks)),
            key=lambda idx: float(raw_scores[idx]),
            reverse=True,
        )

        selected: list[RetrievedChunk] = []
        seen_ids: set[str] = set()

        def _add(idx: int, pass_name: str) -> None:
            chunk = self.chunks[idx]
            if chunk.chunk_id in seen_ids:
                return
            seen_ids.add(chunk.chunk_id)
            selected.append(
                RetrievedChunk(
                    chunk=chunk,
                    score=round(float(raw_scores[idx]), 4),
                    pass_name=pass_name,
                )
            )

        if policy_scope:
            # Prioritize explicitly requested policy first.
            scoped_added = 0
            for idx in scored_indices:
                if self.chunks[idx].policy_name == policy_scope and raw_scores[idx] > 0:
                    _add(idx, "primary")
                    scoped_added += 1
                    if scoped_added >= max(top_k - 1, 5):
                        break
            # If the user asked about an exclusion/add-on that might redirect to the other plan,
            # allow top 1 cross-policy chunk as helpful secondary context.
            for idx in scored_indices:
                if self.chunks[idx].policy_name != policy_scope and raw_scores[idx] > 0:
                    _add(idx, "primary_cross_policy")
                    break
        else:
            # Unscoped / comparison query: balance top results across ALL active policies.
            num_policies = max(len(self.policy_names), 1)
            per_policy_target = max(top_k // num_policies, 2)
            per_policy_counts = {name: 0 for name in self.policy_names}
            for idx in scored_indices:
                p_name = self.chunks[idx].policy_name
                if raw_scores[idx] <= 0:
                    continue
                if per_policy_counts[p_name] < per_policy_target:
                    _add(idx, "primary")
                    per_policy_counts[p_name] += 1
                if len(selected) >= max(top_k, num_policies * 2):
                    break

            # Fill remaining primary slots by global score.
            if len(selected) < top_k:
                for idx in scored_indices:
                    if raw_scores[idx] <= 0:
                        continue
                    _add(idx, "primary")
                    if len(selected) >= top_k:
                        break

        if enable_fallback and len(selected) < max_total_chunks:
            self._run_fallback_pass(
                query=query,
                policy_scope=policy_scope,
                raw_scores=raw_scores,
                scored_indices=scored_indices,
                selected=selected,
                seen_ids=seen_ids,
                max_total_chunks=max_total_chunks,
            )

        return selected[:max_total_chunks]

    def _run_fallback_pass(
        self,
        query: str,
        policy_scope: Optional[str],
        raw_scores: list[float],
        scored_indices: list[int],
        selected: list[RetrievedChunk],
        seen_ids: set[str],
        max_total_chunks: int,
    ) -> None:
        """Pull complementary sections when multi-rule questions or weak hits occur."""
        lowered = query.lower()

        def _append_chunk(chunk: PolicyChunk, idx: int, label: str = "fallback") -> None:
            if chunk.chunk_id in seen_ids or len(selected) >= max_total_chunks:
                return
            seen_ids.add(chunk.chunk_id)
            selected.append(
                RetrievedChunk(
                    chunk=chunk,
                    score=round(float(raw_scores[idx]), 4),
                    pass_name=label,
                )
            )

        # Multi-rule deductible questions benefit from having all table rows + summary.
        if any(kw in lowered for kw in ["deductible", "excess", "cc", "premium", "discount", "reduce"]):
            for idx, chunk in enumerate(self.chunks):
                if chunk.chunk_type in {"table_row", "table_summary"}:
                    if policy_scope is None or chunk.policy_name == policy_scope:
                        _append_chunk(chunk, idx, "fallback_table")

        # Add-on questions need both Essential eligibility and Comprehensive add-on details.
        if any(kw in lowered for kw in ["zero dep", "zero depreciation", "engine protect", "roadside", "rsa", "add-on", "addon"]):
            for idx, chunk in enumerate(self.chunks):
                if "SECTION 3" in chunk.section_heading.upper() and chunk.chunk_id.endswith("-FULL"):
                    _append_chunk(chunk, idx, "fallback_addon")

        # Collision / coverage comparison needs both Scope of Coverage and Essential exclusion.
        if any(kw in lowered for kw in ["collision", "accident", "vandalism", "transit", "compare", "difference"]):
            for idx, chunk in enumerate(self.chunks):
                if chunk.chunk_type == "callout" or (
                    "SECTION 1" in chunk.section_heading.upper() and chunk.chunk_id.endswith("-FULL")
                ):
                    _append_chunk(chunk, idx, "fallback_coverage")

        # Personal belongings / exclusion fallback.
        if any(kw in lowered for kw in ["laptop", "mobile", "phone", "bag", "luggage", "cash", "personal", "exclude", "license", "licence", "intoxicat"]):
            for idx, chunk in enumerate(self.chunks):
                if "SECTION 4" in chunk.section_heading.upper() and chunk.chunk_id.endswith("-FULL"):
                    if policy_scope is None or chunk.policy_name == policy_scope:
                        _append_chunk(chunk, idx, "fallback_exclusion")

        # Towing questions interact with both Section 3 (RSA) and Section 5 (Standard Towing).
        if any(kw in lowered for kw in ["tow", "towing", "flatbed"]):
            for idx, chunk in enumerate(self.chunks):
                if "roadside" in chunk.original_text.lower() or "towing" in chunk.original_text.lower():
                    _append_chunk(chunk, idx, "fallback_towing")

        # If still very sparse (weak primary retrieval), add top unscoped remaining chunks.
        if len(selected) < 4:
            for idx in scored_indices:
                if raw_scores[idx] > 0:
                    _append_chunk(self.chunks[idx], idx, "fallback_top")
                if len(selected) >= min(6, max_total_chunks):
                    break

    def get_deductible_rules(self, policy_scope: Optional[str] = None) -> dict[str, int]:
        """Extract deterministic deductible figures directly from indexed PDF table rows.

        If multiple active policies define conflicting values for the same rule key,
        that key is omitted so deterministic math never silently favors one policy over another.
        """
        collected: dict[str, set[int]] = {}
        for chunk in self.chunks:
            if chunk.chunk_type != "table_row":
                continue
            if policy_scope and chunk.policy_name != policy_scope:
                continue
            meta = chunk.metadata
            if meta.get("deductible_kind") == "compulsory":
                band = meta.get("engine_band")
                amt = meta.get("deductible_amount_inr")
                if band and isinstance(amt, int):
                    collected.setdefault(band, set()).add(amt)
            elif meta.get("deductible_kind") == "voluntary":
                amt = meta.get("deductible_amount_inr")
                pct = meta.get("discount_percent")
                if isinstance(amt, int):
                    collected.setdefault("voluntary_amount", set()).add(amt)
                if isinstance(pct, int):
                    collected.setdefault("voluntary_discount_pct", set()).add(pct)
        return {k: next(iter(vals)) for k, vals in collected.items() if len(vals) == 1}
