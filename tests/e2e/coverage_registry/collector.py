"""Diff the registry (denominator) against the @pytest.mark.covers markers on the
live tests (numerator) and report coverage per module.

Coverage here is static: it reads the markers via a collect-only pass, so it runs
no test and needs no live proxy. Whether a covered cell currently passes or fails
(covered_pass vs covered_fail) is a separate, live concern layered on top later.

    cd tests/e2e && PYTHONPATH=. python -m coverage_registry.collector
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from argparse import ArgumentParser
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

import pytest

from .registry import load_registry
from .schema import (
    MODULE_ORDER,
    Cell,
    Tier,
    coverage_endpoint,
    coverage_parameter,
    coverage_provider,
    dashboard_module,
    loki_module_label,
)

E2E_DIR = Path(__file__).resolve().parent.parent


class _CoversSink:
    """Pytest plugin: after collection, capture every cell id declared via
    @pytest.mark.covers(...), plus any nodes that failed to import."""

    def __init__(self) -> None:
        self.covered_ids: frozenset[str] = frozenset()
        self.nodeids_by_marker: dict[str, frozenset[str]] = {}
        self.unmarked_nodeids: tuple[str, ...] = ()
        self.collection_errors: tuple[str, ...] = ()

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        nodeids_by_marker: dict[str, set[str]] = {}
        unmarked_nodeids: list[str] = []
        for item in session.items:
            marker_ids = tuple(
                arg
                for marker in item.iter_markers(name="covers")
                for arg in marker.args
                if isinstance(arg, str)
            )
            if not marker_ids:
                unmarked_nodeids.append(item.nodeid)
                continue
            for marker_id in marker_ids:
                nodeids_by_marker.setdefault(marker_id, set()).add(item.nodeid)
        self.covered_ids = frozenset(nodeids_by_marker)
        self.nodeids_by_marker = {
            marker_id: frozenset(nodeids)
            for marker_id, nodeids in nodeids_by_marker.items()
        }
        self.unmarked_nodeids = tuple(sorted(unmarked_nodeids))

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.failed:
            self.collection_errors = (*self.collection_errors, report.nodeid)


@dataclass(frozen=True, slots=True)
class CoverageMarkers:
    covered_ids: frozenset[str]
    nodeids_by_marker: Mapping[str, frozenset[str]]
    unmarked_nodeids: tuple[str, ...]
    collection_errors: tuple[str, ...]


def collect_coverage_markers(
    e2e_dir: Path = E2E_DIR,
) -> CoverageMarkers:
    """Return coverage markers, node ids, and nodes that failed to import."""
    sink = _CoversSink()
    with contextlib.redirect_stdout(io.StringIO()):
        pytest.main(
            [
                "--collect-only",
                "-qq",
                "--continue-on-collection-errors",
                "-p",
                "no:cacheprovider",
                str(e2e_dir),
            ],
            plugins=[sink],
        )
    return CoverageMarkers(
        covered_ids=sink.covered_ids,
        nodeids_by_marker=sink.nodeids_by_marker,
        unmarked_nodeids=sink.unmarked_nodeids,
        collection_errors=sink.collection_errors,
    )


def collect_covered_ids(
    e2e_dir: Path = E2E_DIR,
) -> tuple[frozenset[str], tuple[str, ...]]:
    """Return (covered cell ids, nodeids that failed to import)."""
    markers = collect_coverage_markers(e2e_dir)
    return markers.covered_ids, markers.collection_errors


@dataclass(frozen=True, slots=True)
class ModuleCoverage:
    module: str
    total: int
    covered: int
    p0_total: int
    p0_covered: int
    test_count: int

    @property
    def coverage_percent(self) -> float:
        return _percent(self.covered, self.total)


@dataclass(frozen=True, slots=True)
class EndpointCoverage:
    module: str
    endpoint: str
    total: int
    covered: int
    test_count: int

    @property
    def coverage_percent(self) -> float:
        return _percent(self.covered, self.total)


@dataclass(frozen=True, slots=True)
class CoverageReport:
    cells: tuple[Cell, ...]
    covered_ids: frozenset[str]
    modules: tuple[ModuleCoverage, ...]
    endpoints: tuple[EndpointCoverage, ...]
    total: int
    covered: int
    p0_total: int
    p0_covered: int
    test_count: int
    unmarked_test_count: int
    p0_gaps: tuple[str, ...]
    orphan_markers: tuple[str, ...]
    collection_errors: tuple[str, ...]

    @property
    def coverage_percent(self) -> float:
        return _percent(self.covered, self.total)


def _percent(covered: int, total: int) -> float:
    return (100.0 * covered / total) if total else 0.0


def _module_coverage(
    module: str,
    cells: tuple[Cell, ...],
    covered: frozenset[str],
    nodeids_by_marker: Mapping[str, frozenset[str]],
) -> ModuleCoverage:
    in_module = tuple(c for c in cells if dashboard_module(c) == module)
    p0 = tuple(c for c in in_module if c.tier is Tier.P0)
    test_nodeids = frozenset(
        nodeid for c in in_module for nodeid in nodeids_by_marker.get(c.id, ())
    )
    return ModuleCoverage(
        module=module,
        total=len(in_module),
        covered=sum(1 for c in in_module if c.id in covered),
        p0_total=len(p0),
        p0_covered=sum(1 for c in p0 if c.id in covered),
        test_count=len(test_nodeids),
    )


def _endpoint_coverage(
    cells: tuple[Cell, ...],
    covered: frozenset[str],
    nodeids_by_marker: Mapping[str, frozenset[str]],
) -> tuple[EndpointCoverage, ...]:
    keys = sorted({(dashboard_module(c), coverage_endpoint(c)) for c in cells})
    rows: list[EndpointCoverage] = []
    for module, endpoint in keys:
        in_endpoint = tuple(
            c
            for c in cells
            if dashboard_module(c) == module and coverage_endpoint(c) == endpoint
        )
        test_nodeids = frozenset(
            nodeid for c in in_endpoint for nodeid in nodeids_by_marker.get(c.id, ())
        )
        rows.append(
            EndpointCoverage(
                module=module,
                endpoint=endpoint,
                total=len(in_endpoint),
                covered=sum(1 for c in in_endpoint if c.id in covered),
                test_count=len(test_nodeids),
            )
        )
    return tuple(rows)


def compute_coverage(
    cells: tuple[Cell, ...],
    covered: frozenset[str],
    collection_errors: tuple[str, ...] = (),
    nodeids_by_marker: Mapping[str, frozenset[str]] | None = None,
    unmarked_nodeids: tuple[str, ...] = (),
) -> CoverageReport:
    nodeids_by_marker = nodeids_by_marker or {}
    p0_cells = tuple(c for c in cells if c.tier is Tier.P0)
    registry_ids = frozenset(c.id for c in cells)
    known_test_nodeids = frozenset(
        nodeid
        for marker_id, nodeids in nodeids_by_marker.items()
        if marker_id in registry_ids
        for nodeid in nodeids
    )
    return CoverageReport(
        cells=cells,
        covered_ids=covered,
        modules=tuple(
            _module_coverage(m, cells, covered, nodeids_by_marker) for m in MODULE_ORDER
        ),
        endpoints=_endpoint_coverage(cells, covered, nodeids_by_marker),
        total=len(cells),
        covered=sum(1 for c in cells if c.id in covered),
        p0_total=len(p0_cells),
        p0_covered=sum(1 for c in p0_cells if c.id in covered),
        test_count=len(known_test_nodeids),
        unmarked_test_count=len(unmarked_nodeids),
        p0_gaps=tuple(sorted(c.id for c in p0_cells if c.id not in covered)),
        orphan_markers=tuple(sorted(covered - registry_ids)),
        collection_errors=collection_errors,
    )


def _row(label: str, covered: int, total: int, test_count: int) -> str:
    frac = f"{covered}/{total}"
    return f"{label:30}{frac:>12}{_percent(covered, total):>11.1f}%{test_count:>9}"


def render(report: CoverageReport) -> str:
    rows = tuple(
        _row(m.module, m.covered, m.total, m.test_count) for m in report.modules
    )
    lines = (
        f"{'MODULE':30}{'COVERED':>12}{'COVERAGE':>12}{'TESTS':>9}",
        *rows,
        "-" * 63,
        _row("ALL", report.covered, report.total, report.test_count),
        "",
        f"Headline coverage: {report.covered}/{report.total}  ({report.coverage_percent:.1f}%)",
        f"Marked tests counted in coverage: {report.test_count}",
        f"Unmarked collected tests: {report.unmarked_test_count}",
    )
    orphans = (
        (
            f"\n{len(report.orphan_markers)} marker(s) point at ids not in the registry "
            f"(reconcile: fix the marker or add the cell):\n  "
            + "\n  ".join(report.orphan_markers),
        )
        if report.orphan_markers
        else ()
    )
    warning = (
        (
            f"\nWARNING: {len(report.collection_errors)} node(s) failed to import during "
            f"collection, so coverage may undercount:\n  "
            + "\n  ".join(report.collection_errors),
        )
        if report.collection_errors
        else ()
    )
    return "\n".join((*lines, *orphans, *warning))


def _report_dict(report: CoverageReport) -> dict[str, object]:
    return {
        "covered": report.covered,
        "total": report.total,
        "coverage_percent": report.coverage_percent,
        "test_count": report.test_count,
        "unmarked_test_count": report.unmarked_test_count,
        "modules": [
            {
                "module": m.module,
                "covered": m.covered,
                "total": m.total,
                "coverage_percent": m.coverage_percent,
                "p0_covered": m.p0_covered,
                "p0_total": m.p0_total,
                "test_count": m.test_count,
            }
            for m in report.modules
        ],
        "endpoints": [
            {
                "module": e.module,
                "endpoint": e.endpoint,
                "covered": e.covered,
                "total": e.total,
                "coverage_percent": e.coverage_percent,
                "test_count": e.test_count,
            }
            for e in report.endpoints
        ],
        "cells": [
            {
                "id": c.id,
                "module": dashboard_module(c),
                "endpoint": coverage_endpoint(c),
                "parameter": coverage_parameter(c),
                "provider": coverage_provider(c),
                "covered": c.id in report.covered_ids,
                "tier": c.tier.value,
            }
            for c in report.cells
        ],
        "orphan_markers": list(report.orphan_markers),
        "collection_errors": list(report.collection_errors),
    }


def render_json(report: CoverageReport) -> str:
    return json.dumps(_report_dict(report), indent=2, sort_keys=True)


def _label_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render_prometheus(report: CoverageReport) -> str:
    lines = [
        "# HELP litellm_e2e_coverage_cells E2E coverage registry cells by module and state.",
        "# TYPE litellm_e2e_coverage_cells gauge",
    ]
    for module in report.modules:
        label = _label_value(module.module)
        lines.append(
            f'litellm_e2e_coverage_cells{{module="{label}",state="covered"}} {module.covered}'
        )
        lines.append(
            f'litellm_e2e_coverage_cells{{module="{label}",state="total"}} {module.total}'
        )
    lines.extend(
        [
            f'litellm_e2e_coverage_cells{{module="ALL",state="covered"}} {report.covered}',
            f'litellm_e2e_coverage_cells{{module="ALL",state="total"}} {report.total}',
            "# HELP litellm_e2e_coverage_percent E2E coverage percent by module.",
            "# TYPE litellm_e2e_coverage_percent gauge",
        ]
    )
    for module in report.modules:
        label = _label_value(module.module)
        lines.append(
            f'litellm_e2e_coverage_percent{{module="{label}"}} {module.coverage_percent:.6f}'
        )
    lines.extend(
        [
            "# HELP litellm_e2e_coverage_tests E2E pytest test count by module.",
            "# TYPE litellm_e2e_coverage_tests gauge",
        ]
    )
    for module in report.modules:
        label = _label_value(module.module)
        lines.append(
            f'litellm_e2e_coverage_tests{{module="{label}"}} {module.test_count}'
        )
    lines.extend(
        [
            "# HELP litellm_e2e_coverage_endpoint_percent E2E coverage percent by module and endpoint.",
            "# TYPE litellm_e2e_coverage_endpoint_percent gauge",
        ]
    )
    for endpoint in report.endpoints:
        module = _label_value(endpoint.module)
        endpoint_label = _label_value(endpoint.endpoint)
        lines.append(
            f'litellm_e2e_coverage_endpoint_percent{{module="{module}",endpoint="{endpoint_label}"}} '
            f"{endpoint.coverage_percent:.6f}"
        )
    lines.extend(
        [
            f'litellm_e2e_coverage_percent{{module="ALL"}} {report.coverage_percent:.6f}',
            f'litellm_e2e_coverage_tests{{module="ALL"}} {report.test_count}',
            "# HELP litellm_e2e_coverage_unmarked_tests E2E collected tests without a coverage marker.",
            "# TYPE litellm_e2e_coverage_unmarked_tests gauge",
            f"litellm_e2e_coverage_unmarked_tests {report.unmarked_test_count}",
            "# HELP litellm_e2e_coverage_orphan_markers Coverage markers not found in the registry.",
            "# TYPE litellm_e2e_coverage_orphan_markers gauge",
            f"litellm_e2e_coverage_orphan_markers {len(report.orphan_markers)}",
            "# HELP litellm_e2e_coverage_collection_errors Pytest nodes that failed during collection.",
            "# TYPE litellm_e2e_coverage_collection_errors gauge",
            f"litellm_e2e_coverage_collection_errors {len(report.collection_errors)}",
        ]
    )
    return "\n".join(lines)


def render_loki(report: CoverageReport) -> str:
    lines = [
        (
            f"COVERAGE_TOTAL percent={report.coverage_percent:.1f} "
            f"covered={report.covered} total={report.total} tests={report.test_count} "
            f"unmarked_tests={report.unmarked_test_count}"
        )
    ]
    lines.extend(
        (
            f"COVERAGE_MODULE module={loki_module_label(module.module)} "
            f"percent={module.coverage_percent:.1f} "
            f"covered={module.covered} total={module.total} tests={module.test_count}"
        )
        for module in report.modules
    )
    return "\n".join(lines)


def main() -> int:
    parser = ArgumentParser()
    parser.add_argument(
        "--format",
        choices=("text", "json", "prometheus", "loki"),
        default="text",
        help="Output format. Use loki for structured stdout lines in the e2e job.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if markers outside the registry are found.",
    )
    parser.add_argument(
        "--fail-on-collection-errors",
        action="store_true",
        help="Exit non-zero if pytest collection errors are found.",
    )
    args = parser.parse_args()
    cells = load_registry()
    markers = collect_coverage_markers()
    report = compute_coverage(
        cells,
        markers.covered_ids,
        markers.collection_errors,
        markers.nodeids_by_marker,
        markers.unmarked_nodeids,
    )
    output = {
        "text": render,
        "json": render_json,
        "prometheus": render_prometheus,
        "loki": render_loki,
    }[args.format](report)
    print(output)  # noqa: T201  # CLI entrypoint output
    if args.strict and report.orphan_markers:
        return 1
    if args.fail_on_collection_errors and report.collection_errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
