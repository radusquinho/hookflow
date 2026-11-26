import pytest

from app.rules import RuleError, matching, parse_rules, render

RULES = parse_rules(
    [
        {
            "name": "big-expense",
            "when": {"source": "desk", "event": "RULE_ESCALATED", "payload.amount": {"gt": 1000}},
            "do": [{"notify": {"text": "x"}}],
        },
        {
            "name": "any-purchase-rejection",
            "when": {"event": {"in": ["REJECTED", "RULE_AUTO_REJECTED"]}, "payload.type": "PURCHASE"},
            "do": [{"create_task": {"title": "t"}}],
        },
        {"name": "everything-from-desk", "when": {"source": "desk"}, "do": [{"report": {}}]},
    ]
)


def names(source, event, payload):
    return [r.name for r in matching(RULES, source, event, payload)]


def test_numeric_operator_and_nested_path():
    assert names("desk", "RULE_ESCALATED", {"amount": 1500}) == ["big-expense", "everything-from-desk"]
    assert names("desk", "RULE_ESCALATED", {"amount": 900}) == ["everything-from-desk"]


def test_in_operator():
    assert "any-purchase-rejection" in names("other", "RULE_AUTO_REJECTED", {"type": "PURCHASE"})
    assert "any-purchase-rejection" not in names("other", "APPROVED", {"type": "PURCHASE"})


def test_missing_field_never_matches_instead_of_crashing():
    assert names("desk", "RULE_ESCALATED", {}) == ["everything-from-desk"]
    assert names("desk", "RULE_ESCALATED", {"amount": "not a number"}) == ["everything-from-desk"]


def test_unknown_action_or_operator_is_rejected_when_loading():
    with pytest.raises(RuleError, match="unknown action"):
        parse_rules([{"name": "bad", "do": [{"send_email": {}}]}])
    with pytest.raises(RuleError, match="unknown operator"):
        parse_rules([{"name": "bad", "when": {"payload.x": {"between": [1, 2]}}, "do": []}])


def test_render_keeps_missing_placeholders_visible():
    assert render("Request #{requestId} by {who}", {"requestId": 7}) == "Request #7 by {who}"
