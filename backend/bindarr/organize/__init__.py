"""File organization & import.

Configurable folder-structure templates rendered against Book/Edition metadata.
v1 supports a single template scheme; the renderer is split out so multiple
named profiles can be added without rewiring callers.
"""

from .importer import ImportPlan, plan_import, render_path

__all__ = ["ImportPlan", "plan_import", "render_path"]
