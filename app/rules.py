"""Rules are plain YAML: when an event matches every condition, its actions are queued.

- name: escalation-task
  when:
    source: request-desk
    event: SLA_ESCALATED
    payload.type: EXPENSE            # dotted path into the JSON body
    payload.amount: {gt: 1000}       # operators: eq (default), ne, gt, gte, lt, lte, in
  do:
    - create_task: {title: "Decide request #{requestId}", assignee: admin}
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ACTIONS = {"create_task", "notify", "report"}
OPERATORS = {"eq", "ne", "gt", "gte", "lt", "lte", "in"}


@dataclass(frozen=True)
class Action:
    name: str
    params: dict[str, Any]


@dataclass(frozen=True)
class Rule:
    name: str
    when: dict[str, Any]
    actions: list[Action] = field(default_factory=list)


class RuleError(ValueError):
    pass


def load_rules(path: Path) -> list[Rule]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return parse_rules(data)


def parse_rules(data: list[dict]) -> list[Rule]:
    rules = []
    for item in data:
        name = item.get("name") or "unnamed"
        actions = []
        for step in item.get("do", []):
            if not isinstance(step, dict) or len(step) != 1:
                raise RuleError(f"rule '{name}': each step needs exactly one action")
            action, params = next(iter(step.items()))
            if action not in ACTIONS:
                raise RuleError(f"rule '{name}': unknown action '{action}' (known: {', '.join(sorted(ACTIONS))})")
            actions.append(Action(action, params or {}))
        for key, cond in (item.get("when") or {}).items():
            if isinstance(cond, dict) and not set(cond) <= OPERATORS:
                raise RuleError(f"rule '{name}': unknown operator in '{key}': {sorted(set(cond) - OPERATORS)}")
        rules.append(Rule(name, item.get("when") or {}, actions))
    return rules


def _lookup(context: dict[str, Any], dotted: str) -> Any:
    value: Any = context
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _compare(op: str, actual: Any, expected: Any) -> bool:
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "in":
        return actual in expected
    a, b = float(actual), float(expected)
    return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]


def _check(actual: Any, cond: Any) -> bool:
    if actual is None:
        return False
    conditions = cond if isinstance(cond, dict) else {"eq": cond}
    try:
        return all(_compare(op, actual, expected) for op, expected in conditions.items())
    except (TypeError, ValueError):
        return False


def matching(rules: list[Rule], source: str, event_type: str, payload: dict[str, Any]) -> list[Rule]:
    context = {"source": source, "event": event_type, "payload": payload}
    return [r for r in rules if all(_check(_lookup(context, k), v) for k, v in r.when.items())]


def render(template: str, payload: dict[str, Any]) -> str:
    """Fill {field} placeholders from the payload. Missing fields stay visible instead of crashing."""

    class Missing(dict):
        def __missing__(self, key: str) -> str:
            return "{" + key + "}"

    return template.format_map(Missing(payload))
