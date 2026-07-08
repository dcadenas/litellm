"""Load and validate the registry: the denominator, built from coverage YAMLs."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import yaml

from .schema import CELL_ADAPTER, Cell

REGISTRY_DIR = Path(__file__).resolve().parent
E2E_DIR = REGISTRY_DIR.parent


def _registry_paths(registry_dir: Path) -> tuple[Path, ...]:
    """Return central and module-owned coverage registry files.

    The historical registry lives in tests/e2e/coverage_registry/*.yaml. New
    module-owned denominator files live next to their suites as
    tests/e2e/<module>/<module>_coverage.yaml.
    """
    if registry_dir == REGISTRY_DIR:
        return tuple(
            sorted(
                (
                    *registry_dir.glob("*.yaml"),
                    *E2E_DIR.glob("**/*_coverage.yaml"),
                )
            )
        )
    return tuple(sorted(registry_dir.rglob("*.yaml")))


def load_registry(registry_dir: Path = REGISTRY_DIR) -> tuple[Cell, ...]:
    """Every cell across every coverage YAML, validated. Raises on a schema violation or
    a duplicate id, since either would corrupt the coverage denominator."""
    cells = tuple(
        CELL_ADAPTER.validate_python(row)
        for path in _registry_paths(registry_dir)
        for row in (yaml.safe_load(path.read_text()) or ())
    )
    duplicates = sorted(cid for cid, n in Counter(c.id for c in cells).items() if n > 1)
    if duplicates:
        raise ValueError(f"duplicate cell ids in registry: {duplicates}")
    return cells
