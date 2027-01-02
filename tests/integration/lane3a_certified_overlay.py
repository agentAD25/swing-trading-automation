"""Load certified Lane 4A v8 and Lane 2A beside this Lane 3A candidate.

The overlay never writes operational PostgreSQL and never imports uncertified
specialist trees. It is an isolated compatibility check only.
"""

from __future__ import annotations

import importlib.abc
import importlib.util
import os
import sys
from importlib.machinery import ModuleSpec
from pathlib import Path

LANE4A_V8_SRC = Path(
    os.environ.get(
        "LANE4A_CERTIFIED_SRC",
        r"D:\SwingTrade\lane4a-b63e698-readonly\src",
    )
)
LANE2A_SRC = Path(
    os.environ.get(
        "LANE2A_CERTIFIED_SRC",
        r"D:\SwingTrade\lane2a-e55fd6e-verify\src",
    )
)


class _CertifiedFinder(importlib.abc.MetaPathFinder):
    """Resolve Lane 4A and Lane 2A from certified trees only."""

    def find_spec(
        self,
        fullname: str,
        path: object,
        target: object = None,
    ) -> ModuleSpec | None:
        del path, target
        root: Path | None = None
        if fullname == "swingtrade.lane4a" or fullname.startswith("swingtrade.lane4a."):
            root = LANE4A_V8_SRC
        elif fullname == "swingtrade.lane2a" or fullname.startswith("swingtrade.lane2a."):
            root = LANE2A_SRC
        if root is None:
            return None
        relative = Path(*fullname.split("."))
        package_dir = root / relative
        init_py = package_dir / "__init__.py"
        module_py = root / relative.with_suffix(".py")
        if init_py.is_file():
            return importlib.util.spec_from_file_location(
                fullname,
                init_py,
                submodule_search_locations=[str(package_dir)],
            )
        if module_py.is_file():
            return importlib.util.spec_from_file_location(fullname, module_py)
        return None


def install_certified_overlay() -> None:
    """Prefer certified downstream packages while keeping this Lane 3A source."""

    if not (LANE4A_V8_SRC / "swingtrade" / "lane4a").is_dir():
        raise AssertionError("LANE4A_CERTIFIED_SOURCE_UNAVAILABLE")
    if not (LANE2A_SRC / "swingtrade" / "lane2a").is_dir():
        raise AssertionError("LANE2A_CERTIFIED_SOURCE_UNAVAILABLE")
    for name in list(sys.modules):
        if name == "swingtrade.lane4a" or name.startswith("swingtrade.lane4a."):
            del sys.modules[name]
        if name == "swingtrade.lane2a" or name.startswith("swingtrade.lane2a."):
            del sys.modules[name]
    sys.meta_path.insert(0, _CertifiedFinder())
