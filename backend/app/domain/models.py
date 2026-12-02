from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Point3 = tuple[float, float, float]
Point2 = tuple[float, float]
WeldKind = Literal['bw', 'sw', 'scw', 'olet', 'seton', 'so', 'boss', 'pad', 'tap']


@dataclass
class Record:
    code: int
    line: int
    text: str
    start: Point3 | None = None
    end: Point3 | None = None
    bore: float = 0
    material: int = 0
    skey: str = ''
    reference: str = ''
    flags: str = ''


@dataclass
class Component:
    id: str
    code: int
    kind: str
    line: int
    reference: str
    skey: str
    material: int
    ports: list[Point3]
    bore: float
    segments: list[tuple[Point3, Point3]] = field(default_factory=list)
    spec: str = ''
    run_ports: list[Point3] = field(default_factory=list)
    branch_ports: list[Point3] = field(default_factory=list)
    branch_ranges: list[tuple[int, int]] = field(default_factory=list)
    # Optional normalized native CKEY/PSKEY values keyed by AVEVA P-point.
    # Custom PCON strings must be resolved through their COCO table first.
    end_types: dict[int, str] = field(default_factory=dict)
    end_type_source: str = ''
    attributes: dict[str, str] = field(default_factory=dict)
    idf_flags: str = ''
    run_return_line: int | None = None
    record_lines: tuple[int, ...] = ()
    tapping_point: bool = False


@dataclass
class Pipeline:
    name: str
    exporter: str
    options: list[int]
    origin_mm: Point3
    bore_unit: str
    components: list[Component]
    materials: dict[int, dict[str, str]]
    locators: dict[str, Point3]
    records: list[Record]
    warnings: list[str] = field(default_factory=list)
    boundaries: list[dict] = field(default_factory=list)


@dataclass
class Plot:
    width_mm: float
    height_mm: float
    paths: list[list[Point2]]
    segments: list[tuple[Point2, Point2]]
    commands: int
    text_boxes: list[tuple[float, float, float, float]] = field(default_factory=list)


@dataclass
class Hit:
    reference: str
    name: str
    point: Point2


@dataclass
class Sheet:
    number: int
    stem: str
    plot: Plot
    hits: list[Hit]
    base_pdf: str = ''
    pdf_offset: Point2 = (0., 0.)
    pdf_page: int = 0
    plot_patch: PlotPatch | None = None


@dataclass
class PlotPatch:
    added: list[list[Point2]] = field(default_factory=list)
    removed: set[tuple[Point2, Point2]] = field(default_factory=set)
    text_masks: list[list[Point2]] = field(default_factory=list)
    text_boxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    weld_leader_directions: dict[Point2, Point2] = field(default_factory=dict)


class InputError(ValueError):
    """A source or configuration problem safe to present to an operator."""


class ConflictError(ValueError):
    """A stale edit or operation incompatible with a running job."""
