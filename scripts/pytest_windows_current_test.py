"""Bound PYTEST_CURRENT_TEST so Windows can execute oversized node ids.

This plugin does not change Decimal cases, skip tests, or hide failures.
Load it only as an approved Windows execution procedure:

    py -3 -m pytest -p scripts.pytest_windows_current_test
"""

from __future__ import annotations

import os

_LIMIT = 30000


def pytest_configure() -> None:
    """Install the bound before test node ids are written to the environment."""

    environ_type = type(os.environ)
    original = environ_type.__setitem__
    if getattr(original, "_lane2_bounded", False):
        return

    def bounded(self: object, key: str, value: str) -> None:
        if key == "PYTEST_CURRENT_TEST" and isinstance(value, str) and len(value) > _LIMIT:
            value = value[:_LIMIT] + "...[truncated]"
        original(self, key, value)

    bounded._lane2_bounded = True  # type: ignore[attr-defined]
    environ_type.__setitem__ = bounded  # type: ignore[method-assign]
