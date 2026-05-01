"""Prompt Optimizer package.

Public surface kept small on purpose:
    from optimizer import optimize, OptimizerOutput, get_history, get_templates
"""

from optimizer.llm_client import optimize
from optimizer.output_schema import OptimizerOutput
from optimizer.history import get_history, append_history, clear_history
from optimizer.templates import (
    Template,
    get_templates,
    get_template,
    save_template,
    delete_template,
)

__all__ = [
    "optimize",
    "OptimizerOutput",
    "get_history",
    "append_history",
    "clear_history",
    "Template",
    "get_templates",
    "get_template",
    "save_template",
    "delete_template",
]
