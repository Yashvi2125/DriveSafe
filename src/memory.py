"""Session-scoped conversational memory for DriveSafe AI."""

from __future__ import annotations

import re
from typing import Optional

from src.schemas import ConversationContext


# Patterns for extracting structured user facts from natural language turns.
_ENGINE_CC_PATTERN = re.compile(
    r"(?<!\d)(\d{1,2},?\d{3}|\d{3,4})\s*(?:cc|c\.c\.|cubic\s*centimet(?:er|re)s?)\b",
    re.IGNORECASE,
)

_VOLUNTARY_AMOUNT_PATTERN = re.compile(
    r"(?:₹|rs\.?|inr)?\s*(\d{1,2},?\d{3})\s*(?:rupees?\s*)?(?:additional\s+)?voluntary\s+(?:deductible|excess)",
    re.IGNORECASE,
)
_VOLUNTARY_ALT_PATTERN = re.compile(
    r"voluntary\s+(?:deductible|excess)(?:\s+of|\s+option)?\s*(?:₹|rs\.?|inr)?\s*(\d{1,2},?\d{3})",
    re.IGNORECASE,
)
_NO_VOLUNTARY_PATTERN = re.compile(
    r"\b(?:no|without|remove|skip|drop|cancel)\s+(?:the\s+)?voluntary\s+(?:deductible|excess)\b",
    re.IGNORECASE,
)

_TOPIC_KEYWORDS: list[tuple[str, list[str]]] = [
    ("loyalty_discount", ["loyalty", "consecutive years", "renewal discount", "no claim bonus", "ncb"]),
    ("zero_depreciation", ["zero dep", "zero depreciation", "nil dep", "bumper to bumper"]),
    ("engine_protect", ["engine protect", "hydrostatic", "waterlogging", "water ingression", "gearbox"]),
    ("roadside_assistance", ["roadside", "rsa", "jumpstart", "flat tire", "flat tyre", "fuel delivery", "flatbed"]),
    ("personal_belongings", ["laptop", "mobile", "phone", "bag", "luggage", "cash", "personal belonging", "personal item", "valuable", "electronics"]),
    ("deductible", ["deductible", "excess", "compulsory", "voluntary", "1500cc", "cc"]),
    ("premium_discount", ["reduce", "discount", "lower", "save", "annual premium", "cheaper"]),
    ("theft", ["theft", "steal", "stolen", "stole", "burglary", "housebreaking", "fir", "police"]),
    ("towing", ["towing", "tow", "removal"]),
    ("driving_license", ["license", "licence", "learner", "dl", "permanent driving"]),
    ("claims_process", ["claim", "report", "notify", "notification", "deadline", "hours", "network garage", "cashless", "reimbursement", "settlement", "working days", "gst", "helpline", "toll-free"]),
    ("depreciation", ["depreciation", "rubber", "nylon", "plastic", "fiberglass", "glass", "tire", "tyre"]),
    ("comparison", ["compare", "difference", "vs", "versus", "better", "upgrade", "switch", "both plans", "which plan"]),
    ("exclusion", ["exclude", "exclusion", "not covered", "reject", "intoxicat", "alcohol", "drug", "drunk", "commercial", "ride-hail", "taxi", "cab", "delivery", "wear and tear", "breakdown"]),
    ("coverage", ["cover", "coverage", "collision", "accident", "impact", "vandalism", "riot", "transit", "fire", "flood", "earthquake", "natural calamity", "third-party", "third party", "liability"]),
    ("add_ons", ["add-on", "addon", "add on", "optional"]),
]

_TOPIC_EXPANSIONS: dict[str, str] = {
    "deductible": "compulsory deductible voluntary deductible engine capacity 1500cc claim excess",
    "premium_discount": "voluntary deductible discount annual own-damage premium",
    "zero_depreciation": "zero depreciation cover add-on essential comprehensive claims per policy year",
    "engine_protect": "engine protect hydrostatic lock waterlogging add-on",
    "roadside_assistance": "roadside assistance RSA flatbed towing 50 km",
    "personal_belongings": "personal belongings laptops mobile phones luggage valuables exclusions",
    "theft": "theft burglary FIR police 24 hours notification",
    "towing": "towing allowance 1500 roadside assistance 50 km network garage",
    "driving_license": "invalid driving license learner permanent front passenger seat",
    "claims_process": "claim notification 48 hours 24 hours network garage 7 working days GST",
    "depreciation": "standard depreciation schedule rubber nylon plastic fiberglass glass",
    "loyalty_discount": "loyalty discount renewal consecutive years",
}

_FOLLOWUP_HINTS = re.compile(
    r"^\s*(?:and|what\s+if|what\s+about|how\s+about|then|instead|also|if\s+it|for\s+that|for\s+my)\b",
    re.IGNORECASE,
)


def _parse_int(raw: str) -> int:
    return int(raw.replace(",", "").strip())


def detect_mentioned_policies(text: str, known_policies: Optional[list[str]] = None) -> list[str]:
    """Return canonical policy names explicitly mentioned in text.

    Supports both the default Drive-Safe plans and any dynamically uploaded policy names.
    """
    lowered = text.lower()
    found: list[str] = []
    if re.search(r"\bessential\b", lowered):
        if known_policies is None or "Drive-Safe Essential" in known_policies:
            found.append("Drive-Safe Essential")
    if re.search(r"\bcomprehensive\b", lowered):
        if known_policies is None or "Drive-Safe Comprehensive" in known_policies:
            found.append("Drive-Safe Comprehensive")

    if known_policies:
        for policy_name in known_policies:
            if policy_name in found:
                continue
            p_lower = policy_name.lower()
            if p_lower in lowered:
                found.append(policy_name)
                continue
            # Also match a distinctive shortened name (e.g., "Drive-Safe Apex" -> "apex").
            short_tokens = [
                t for t in re.split(r"[\s\-_]+", p_lower)
                if len(t) >= 4 and t not in {"drive", "safe", "policy", "motor", "car", "auto", "plan", "insurance", "private", "wording"}
            ]
            if short_tokens and all(re.search(rf"\b{re.escape(tok)}\b", lowered) for tok in short_tokens):
                found.append(policy_name)
    return found


def detect_topic(text: str) -> Optional[str]:
    """Identify the primary insurance topic from a user question."""
    lowered = text.lower()
    for topic, keywords in _TOPIC_KEYWORDS:
        if any(kw in lowered for kw in keywords):
            return topic
    return None


def extract_engine_cc(text: str) -> Optional[int]:
    """Extract engine capacity in cc from text if present."""
    match = _ENGINE_CC_PATTERN.search(text)
    if not match:
        return None
    value = _parse_int(match.group(1))
    if 50 <= value <= 10000:
        return value
    return None


def extract_voluntary_deductible(text: str) -> tuple[bool, Optional[int]]:
    """Return (mentioned, amount) for voluntary deductible in text."""
    if _NO_VOLUNTARY_PATTERN.search(text):
        return True, None
    match = _VOLUNTARY_AMOUNT_PATTERN.search(text) or _VOLUNTARY_ALT_PATTERN.search(text)
    if match:
        return True, _parse_int(match.group(1))
    return False, None


class ConversationMemory:
    """Tracks session-specific entities, topic, and recent chat history."""

    def __init__(self, max_history_turns: int = 10) -> None:
        self.max_history_turns = max_history_turns
        self.context = ConversationContext()

    def reset(self) -> None:
        """Clear all conversation history and tracked contextual memory."""
        self.context = ConversationContext()

    def set_pending_clarification(self, original_question: str, slot: str) -> None:
        """Store an unanswered question while awaiting missing customer information."""
        self.context.pending_clarification_question = original_question.strip()
        self.context.pending_clarification_slot = slot

    def clear_pending_clarification(self) -> None:
        """Clear any pending clarification state once resolved or superseded."""
        self.context.pending_clarification_question = None
        self.context.pending_clarification_slot = None

    def has_pending_clarification(self) -> bool:
        """Return True if the assistant is awaiting a missing customer detail."""
        return bool(self.context.pending_clarification_question and self.context.pending_clarification_slot)

    def update_from_user_message(
        self,
        user_message: str,
        known_policies: Optional[list[str]] = None,
    ) -> dict[str, bool]:
        """Extract and update contextual slots from a user message.

        Returns a dict summarizing which slots were updated on this turn.
        """
        updated = {
            "engine_capacity_cc": False,
            "selected_policy": False,
            "voluntary_deductible_selected": False,
            "topic": False,
            "comparison_turn": False,
        }

        new_cc = extract_engine_cc(user_message)
        if new_cc is not None:
            self.context.engine_capacity_cc = new_cc
            updated["engine_capacity_cc"] = True

        mentioned_policies = detect_mentioned_policies(user_message, known_policies=known_policies)
        if len(mentioned_policies) == 1:
            # Explicit single policy mention updates active plan.
            self.context.selected_policy = mentioned_policies[0]
            updated["selected_policy"] = True
        elif len(mentioned_policies) > 1:
            # Comparison turn references both plans; do not lock to one.
            updated["comparison_turn"] = True

        vol_mentioned, vol_amount = extract_voluntary_deductible(user_message)
        if vol_mentioned:
            self.context.voluntary_deductible_selected = vol_amount
            updated["voluntary_deductible_selected"] = True

        new_topic = detect_topic(user_message)
        # Note: a follow-up like "And what if it were a 2200cc car?" matches "cc" -> "deductible",
        # or might not match anything if phrased differently (e.g., "And what if it were 2.2L?").
        if new_topic is not None:
            # Preserve prior deductible topic when only engine cc is mentioned in follow-up.
            if (
                new_topic == "deductible"
                and self.context.previous_topic == "premium_discount"
                and "deductible" not in user_message.lower()
                and "excess" not in user_message.lower()
            ):
                pass
            else:
                self.context.previous_topic = new_topic
                updated["topic"] = True

        return updated

    def is_followup_question(self, user_message: str) -> bool:
        """Heuristic check for elliptical follow-up turns."""
        words = user_message.strip().split()
        if not words or self.context.turn_count == 0:
            return False
        if _FOLLOWUP_HINTS.search(user_message):
            return True
        if len(words) <= 9 and any(
            pronoun in user_message.lower()
            for pronoun in ["it", "that", "this", "same", "above", "those", "them"]
        ):
            return True
        return False

    def resolve_policy_scope(
        self,
        user_message: str,
        known_policies: Optional[list[str]] = None,
    ) -> Optional[str]:
        """Determine whether retrieval should prioritize a specific policy or search all active.

        Returns:
            Canonical policy name when uniquely specified, or None (search all active policies).
        """
        lowered = user_message.lower()
        mentioned = detect_mentioned_policies(user_message, known_policies=known_policies)

        # Always search all active policies for comparisons, upgrades, or cross-plan questions.
        if len(mentioned) >= 2:
            return None
        if any(
            kw in lowered
            for kw in ["compare", "difference", "instead", "upgrade", "versus", "vs", "both", "which plan", "either"]
        ):
            return None
        if len(mentioned) == 1:
            return mentioned[0]
        # Follow-up question with previously explicitly stated policy (only if still active).
        if self.is_followup_question(user_message) and self.context.selected_policy:
            if known_policies is None or self.context.selected_policy in known_policies:
                return self.context.selected_policy
        return None

    def build_contextual_query(self, user_message: str) -> str:
        """Construct an enriched BM25 query incorporating relevant conversation context.

        NOTE: Context is used strictly to disambiguate what the user is asking,
        never as an authoritative source of policy facts.
        """
        parts = [user_message.strip()]
        lowered = user_message.lower()

        is_followup = self.is_followup_question(user_message)
        topic = detect_topic(user_message) or self.context.previous_topic

        if is_followup and self.context.previous_topic:
            expansion = _TOPIC_EXPANSIONS.get(self.context.previous_topic, "")
            if expansion:
                parts.append(expansion)
        elif topic == "deductible" and "compulsory" not in lowered and "voluntary" not in lowered:
            parts.append("compulsory deductible voluntary deductible engine capacity 1500cc")

        # Include engine capacity hint when asking about deductibles or follow-up.
        if self.context.engine_capacity_cc and (
            is_followup or topic in {"deductible", "premium_discount"}
        ):
            cc = self.context.engine_capacity_cc
            parts.append(f"{cc}cc")
            if cc < 1500:
                parts.append("below 1500cc")
            elif cc > 1500:
                parts.append("above 1500cc")
            else:
                parts.append("1500cc below above")

        # Include voluntary deductible context when discussing deductible addition.
        if self.context.voluntary_deductible_selected and (
            "voluntary" in lowered or (is_followup and topic == "deductible")
        ):
            parts.append("voluntary deductible compulsory deductible additional")

        return " ".join(parts)

    def add_turn(self, user_message: str, assistant_reply: str) -> None:
        """Record a completed conversation turn, keeping history bounded."""
        self.context.recent_history.append({"role": "user", "content": user_message})
        self.context.recent_history.append({"role": "assistant", "content": assistant_reply})
        max_messages = self.max_history_turns * 2
        if len(self.context.recent_history) > max_messages:
            self.context.recent_history = self.context.recent_history[-max_messages:]
        self.context.turn_count += 1

    def format_context_for_prompt(self) -> str:
        """Format tracked memory and recent turns for the LLM prompt."""
        lines = [
            "Tracked customer context (for understanding follow-up questions ONLY — NOT policy facts):"
        ]
        lines.append(
            f"- Current vehicle engine capacity: "
            f"{f'{self.context.engine_capacity_cc}cc' if self.context.engine_capacity_cc is not None else 'Not specified'}"
        )
        lines.append(
            f"- Explicitly selected policy: "
            f"{self.context.selected_policy if self.context.selected_policy else 'Not specified'}"
        )
        lines.append(
            f"- Voluntary deductible mentioned: "
            f"{f'₹{self.context.voluntary_deductible_selected:,}' if self.context.voluntary_deductible_selected is not None else 'Not specified'}"
        )
        lines.append(
            f"- Previous topic: {self.context.previous_topic if self.context.previous_topic else 'None'}"
        )

        if self.context.recent_history:
            lines.append("\nRecent conversation history (last turns):")
            for msg in self.context.recent_history[-8:]:
                role_label = "Customer" if msg["role"] == "user" else "Assistant"
                content = msg["content"]
                if len(content) > 350:
                    content = content[:347] + "..."
                lines.append(f"{role_label}: {content}")

        return "\n".join(lines)

    def get_display_context(self) -> dict[str, str]:
        """Return human-readable context items for the Streamlit sidebar."""
        items = {
            "Engine Capacity": (
                f"{self.context.engine_capacity_cc:,}cc"
                if self.context.engine_capacity_cc is not None
                else "Not set"
            ),
            "Selected Plan": self.context.selected_policy or "Both / Not set",
            "Voluntary Deductible": (
                f"₹{self.context.voluntary_deductible_selected:,}"
                if self.context.voluntary_deductible_selected is not None
                else "Not set"
            ),
            "Previous Topic": (
                self.context.previous_topic.replace("_", " ").title()
                if self.context.previous_topic
                else "None"
            ),
        }
        if self.has_pending_clarification():
            slot_label = (self.context.pending_clarification_slot or "detail").replace("_", " ")
            items["Awaiting"] = slot_label.title()
        return items
