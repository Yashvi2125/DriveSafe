"""Unit tests for session-scoped conversational memory."""

from src.memory import ConversationMemory


def test_updates_engine_capacity_without_retaining_stale_value():
    mem = ConversationMemory()
    mem.update_from_user_message("Hi, I have a 1600cc car. What will my compulsory deductible be?")
    assert mem.context.engine_capacity_cc == 1600
    assert mem.context.previous_topic == "deductible"
    assert mem.context.selected_policy is None  # Must NOT assume a policy.

    mem.add_turn("Hi, I have a 1600cc car. What will my compulsory deductible be?", "₹2,000.")

    mem.update_from_user_message("And what if it were a 2200cc car?")
    assert mem.context.engine_capacity_cc == 2200
    assert mem.context.previous_topic == "deductible"
    assert mem.context.selected_policy is None


def test_contextual_query_enriches_short_followup():
    mem = ConversationMemory()
    mem.update_from_user_message("Hi, I have a 1600cc car. What will my compulsory deductible be?")
    mem.add_turn("Hi, I have a 1600cc car. What will my compulsory deductible be?", "₹2,000.")
    mem.update_from_user_message("And what if it were a 2200cc car?")

    q = mem.build_contextual_query("And what if it were a 2200cc car?")
    assert "2200cc" in q
    assert "above 1500cc" in q
    assert "deductible" in q.lower()


def test_voluntary_deductible_tracking_and_clearing():
    mem = ConversationMemory()
    mem.update_from_user_message(
        "If I choose the ₹2,500 voluntary deductible, would that be in addition to compulsory?"
    )
    assert mem.context.voluntary_deductible_selected == 2500

    mem.update_from_user_message("Actually, skip the voluntary deductible.")
    assert mem.context.voluntary_deductible_selected is None


def test_policy_switching_and_comparison_scope():
    mem = ConversationMemory()
    assert mem.resolve_policy_scope("What is my deductible?") is None

    mem.update_from_user_message("Does the Comprehensive plan cover my laptop?")
    assert mem.context.selected_policy == "Drive-Safe Comprehensive"
    assert mem.resolve_policy_scope("Does the Comprehensive plan cover my laptop?") == "Drive-Safe Comprehensive"

    # Switching / cross-plan question searches both policies.
    assert mem.resolve_policy_scope("Can I add Zero Depreciation to the Essential plan instead?") is None

    mem.update_from_user_message("Can I add Zero Depreciation to the Essential plan instead?")
    assert mem.context.selected_policy == "Drive-Safe Essential"

    # Explicit comparison keeps both plans in scope.
    assert mem.resolve_policy_scope("Compare Essential and Comprehensive collision coverage.") is None


def test_reset_clears_all_memory():
    mem = ConversationMemory()
    mem.update_from_user_message("I have a 2200cc car on Comprehensive with ₹2,500 voluntary deductible.")
    mem.add_turn("msg", "reply")
    assert mem.context.turn_count == 1

    mem.reset()
    assert mem.context.engine_capacity_cc is None
    assert mem.context.selected_policy is None
    assert mem.context.voluntary_deductible_selected is None
    assert mem.context.previous_topic is None
    assert mem.context.turn_count == 0
    assert mem.context.recent_history == []
