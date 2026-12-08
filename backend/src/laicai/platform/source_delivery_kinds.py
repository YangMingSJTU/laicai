"""Journal-owned subjects cannot be overwritten by mutable sampling or absence."""

from laicai.platform.task_transition_contract import TASK_SOURCE_KINDS

DURABLE_SOURCE_KINDS = TASK_SOURCE_KINDS | {
    "account_valuation",
    "corporate_action",
    "account_comparison",
    "decision_window",
}
