from datetime import datetime, timezone

from ogk.agent.budgets import CategoryBudgets
from ogk.agent.store import LocalStore
from ogk.common.policy import Policy, default_policy_body


def make_policy(**overrides) -> Policy:
    return Policy(
        child_id=1,
        version=1,
        issued_at=datetime(2026, 11, 27, tzinfo=timezone.utc),
        **{**default_policy_body().model_dump(), **overrides},
    )


def test_step_accumulates_only_when_counting_and_positive(tmp_path):
    store = LocalStore(tmp_path / "b.db")
    budgets = CategoryBudgets(store)
    day = "2026-11-27"

    budgets.step(day, 10.0, False, {"games"})
    budgets.step(day, 0.0, True, {"games"})
    assert budgets.used(day) == {}

    budgets.step(day, 0.4, True, {"games", "entertainment"})
    budgets.step(day, 0.6, True, {"games"})
    assert budgets.used(day) == {"games": 1, "entertainment": 0}


def test_exhausted_respects_limit_action_and_budget(tmp_path):
    store = LocalStore(tmp_path / "b.db")
    budgets = CategoryBudgets(store)
    day = "2026-11-27"
    policy = make_policy(
        category_actions={
            "education": "allow",
            "entertainment": "limit",
            "social": "block",
            "games": "limit",
            "inappropriate": "block",
            "uncategorized": "limit",
        },
        category_budgets_min={"games": 1, "entertainment": 60, "education": 1},
    )

    budgets.step(day, 59.0, True, {"games", "education", "uncategorized"})
    assert budgets.exhausted(policy, day) == set()

    budgets.step(day, 1.0, True, {"games", "education", "uncategorized"})
    # education là allow nên không bị cạn; uncategorized không có ngân sách nên không bị cạn
    assert budgets.exhausted(policy, day) == {"games"}


def test_budgets_persist_across_reopen_and_days(tmp_path):
    db_path = tmp_path / "b.db"
    b1 = CategoryBudgets(LocalStore(db_path))
    b1.step("2026-11-27", 65.0, True, {"games"})
    b1.step("2026-11-28", 12.0, True, {"entertainment"})

    b2 = CategoryBudgets(LocalStore(db_path))
    assert b2.used("2026-11-27") == {"games": 65}
    assert b2.used("2026-11-28") == {"entertainment": 12}

    policy = make_policy(category_budgets_min={"games": 1, "entertainment": 60})
    assert b2.exhausted(policy, "2026-11-27") == {"games"}
    assert b2.exhausted(policy, "2026-11-28") == set()
