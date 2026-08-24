"""Deterministic stack layout for editable, pre-render measured components."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from py_ai_illustrator.model import LayerItemRef

from .composition import LayerBuilder, RenderedComponent
from .flex_sizing import (
    Fill,
    Fixed,
    Hug,
    LayoutBox,
    LayoutChild,
    LayoutConstraintError,
    LayoutSize,
    MainAxisSize,
    _checked_sum,
    _finite_nonnegative,
    resolve_main_sizes,
)

StackDirection = Literal["horizontal", "vertical"]
CrossAxisAlignment = Literal["start", "center", "end"]
MainAxisDistribution = Literal["start", "center", "end", "space-between"]


class LayoutOverflowError(LayoutConstraintError):
    """Raised when measured children do not fit an explicit stack box."""


def _finite_coordinate(value: float, *, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise TypeError(f"{name} must be a finite number") from error
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


@dataclass(frozen=True, slots=True)
class Padding:
    """Top, right, bottom, and left inset values in points."""

    top: float = 0.0
    right: float = 0.0
    bottom: float = 0.0
    left: float = 0.0

    def __post_init__(self) -> None:
        for name in ("top", "right", "bottom", "left"):
            object.__setattr__(
                self,
                name,
                _finite_nonnegative(getattr(self, name), name=f"padding.{name}"),
            )


@dataclass(frozen=True, slots=True)
class StackItem:
    """A layout child paired with its main-axis size policy."""

    child: LayoutChild
    size: MainAxisSize = Hug()

    def __post_init__(self) -> None:
        if not isinstance(self.child, LayoutChild):
            raise TypeError("StackItem child must implement measure(box=...) and render(box=...)")
        if not isinstance(self.size, (Fixed, Hug, Fill)):
            raise TypeError("StackItem size must be Fixed, Hug, or Fill")


@dataclass(frozen=True, slots=True)
class _ChildSize:
    item: StackItem
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class _Placement:
    child: LayoutChild
    box: LayoutBox
    x_offset: float
    top_offset: float


@dataclass(frozen=True, slots=True)
class _ResolvedStack:
    width: float
    height: float
    placements: tuple[_Placement, ...]


def _remaining_space(available: float, required: float, *, axis: str) -> float:
    remaining = available - required
    if remaining >= 0:
        return remaining
    if math.isclose(available, required, rel_tol=1e-12, abs_tol=1e-9):
        return 0.0
    raise LayoutOverflowError(
        f"Stack children require {required:g}pt on the {axis} axis, "
        f"but only {available:g}pt is available"
    )


def _main_offsets(
    sizes: Sequence[float],
    *,
    gap: float,
    remaining: float,
    distribution: MainAxisDistribution,
) -> tuple[float, ...]:
    if distribution == "center":
        cursor = remaining / 2
        extra_gap = 0.0
    elif distribution == "end":
        cursor = remaining
        extra_gap = 0.0
    elif distribution == "space-between" and len(sizes) > 1:
        cursor = 0.0
        extra_gap = remaining / (len(sizes) - 1)
    else:
        cursor = 0.0
        extra_gap = 0.0

    offsets: list[float] = []
    for size in sizes:
        offsets.append(cursor)
        cursor += size + gap + extra_gap
    return tuple(offsets)


def _cross_offset(
    child_size: float,
    *,
    available: float,
    alignment: CrossAxisAlignment,
) -> float:
    remaining = _remaining_space(available, child_size, axis="cross")
    if alignment == "center":
        return remaining / 2
    if alignment == "end":
        return remaining
    return 0.0


def _validate_component(component: RenderedComponent, *, expected: LayoutBox) -> None:
    assert expected.width is not None and expected.height is not None
    actual_width = _finite_nonnegative(component.width, name="rendered child width")
    actual_height = _finite_nonnegative(component.height, name="rendered child height")
    if not math.isclose(actual_width, expected.width, rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError(
            f"Layout child measured {expected.width:g}pt wide but rendered "
            f"{actual_width:g}pt wide"
        )
    if not math.isclose(actual_height, expected.height, rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError(
            f"Layout child measured {expected.height:g}pt high but rendered "
            f"{actual_height:g}pt high"
        )

    references = list(component.item_order)
    actual_references = [
        *(LayerItemRef("path", path.id) for path in component.paths),
        *(LayerItemRef("text", text.id) for text in component.text_frames),
        *(LayerItemRef("image", image.id) for image in component.linked_images),
        *(LayerItemRef("group", group.id) for group in component.groups),
    ]
    actual_keys = [(reference.kind, reference.id) for reference in actual_references]
    reference_keys = [(reference.kind, reference.id) for reference in references]
    if len(set(actual_keys)) != len(actual_keys):
        raise ValueError("Rendered layout child must not contain duplicate items")
    if len(set(reference_keys)) != len(references):
        raise ValueError("Rendered layout child item_order must not contain duplicate items")
    if set(reference_keys) != set(actual_keys):
        raise ValueError("Rendered layout child item_order must reference every child item once")


def _resolved_outer(
    configured: float | None,
    allocated: float | None,
    *,
    axis: str,
) -> float | None:
    if configured is None:
        return allocated
    if allocated is not None and not math.isclose(
        configured, allocated, rel_tol=1e-12, abs_tol=1e-9
    ):
        raise LayoutConstraintError(
            f"Stack has a configured {axis} of {configured:g}pt but received "
            f"an allocated {axis} of {allocated:g}pt"
        )
    return configured


def _measure_child(item: StackItem, *, box: LayoutBox | None = None) -> _ChildSize:
    measured = item.child.measure(box=box)
    if not isinstance(measured, LayoutSize):
        raise TypeError("Layout child measure() must return a LayoutSize")
    if box is not None:
        for axis in ("width", "height"):
            allocated = getattr(box, axis)
            actual = getattr(measured, axis)
            if allocated is not None and not math.isclose(
                allocated, actual, rel_tol=1e-12, abs_tol=1e-9
            ):
                raise LayoutConstraintError(
                    f"Layout child cannot satisfy allocated {axis} {allocated:g}pt; "
                    f"it measured {actual:g}pt"
                )
    return _ChildSize(item, measured.width, measured.height)


@dataclass(frozen=True, slots=True, init=False)
class Stack:
    """Allocate, measure, and position children before rendering editable items."""

    children: tuple[StackItem, ...]
    direction: StackDirection
    gap: float
    padding: Padding
    align: CrossAxisAlignment
    distribute: MainAxisDistribution
    _outer_width: float | None
    _outer_height: float | None

    def __init__(
        self,
        children: Sequence[LayoutChild | StackItem] = (),
        *,
        direction: StackDirection = "vertical",
        gap: float = 0.0,
        padding: Padding | None = None,
        align: CrossAxisAlignment = "start",
        distribute: MainAxisDistribution = "start",
        width: float | None = None,
        height: float | None = None,
    ) -> None:
        object.__setattr__(
            self,
            "children",
            tuple(
                child if isinstance(child, StackItem) else StackItem(child)
                for child in children
            ),
        )
        object.__setattr__(self, "direction", direction)
        object.__setattr__(self, "gap", gap)
        object.__setattr__(self, "padding", Padding() if padding is None else padding)
        object.__setattr__(self, "align", align)
        object.__setattr__(self, "distribute", distribute)
        object.__setattr__(self, "_outer_width", width)
        object.__setattr__(self, "_outer_height", height)
        self.__post_init__()

    def __post_init__(self) -> None:
        if self.direction not in {"horizontal", "vertical"}:
            raise ValueError("direction must be 'horizontal' or 'vertical'")
        if self.align not in {"start", "center", "end"}:
            raise ValueError("align must be 'start', 'center', or 'end'")
        if self.distribute not in {"start", "center", "end", "space-between"}:
            raise ValueError(
                "distribute must be 'start', 'center', 'end', or 'space-between'"
            )
        if not isinstance(self.padding, Padding):
            raise TypeError("padding must be a Padding")
        object.__setattr__(self, "gap", _finite_nonnegative(self.gap, name="gap"))
        if self._outer_width is not None:
            object.__setattr__(
                self,
                "_outer_width",
                _finite_nonnegative(self._outer_width, name="stack width"),
            )
        if self._outer_height is not None:
            object.__setattr__(
                self,
                "_outer_height",
                _finite_nonnegative(self._outer_height, name="stack height"),
            )

    def _resolve(self, box: LayoutBox | None = None) -> _ResolvedStack:
        allocated = LayoutBox() if box is None else box
        if not isinstance(allocated, LayoutBox):
            raise TypeError("box must be a LayoutBox")
        outer_width = _resolved_outer(self._outer_width, allocated.width, axis="width")
        outer_height = _resolved_outer(self._outer_height, allocated.height, axis="height")
        horizontal = self.direction == "horizontal"
        policies = [item.size for item in self.children]
        intrinsic_main: list[float] = []
        for item in self.children:
            if isinstance(item.size, Hug):
                intrinsic = _measure_child(item)
                intrinsic_main.append(intrinsic.width if horizontal else intrinsic.height)
            else:
                intrinsic_main.append(0.0)
        gap_total = self.gap * max(len(self.children) - 1, 0)
        if not math.isfinite(gap_total):
            raise ValueError("Stack gaps must resolve to a finite size")
        horizontal_padding = _checked_sum(
            [self.padding.left, self.padding.right], name="horizontal padding"
        )
        vertical_padding = _checked_sum(
            [self.padding.top, self.padding.bottom], name="vertical padding"
        )
        main_padding = horizontal_padding if horizontal else vertical_padding
        configured_main = outer_width if horizontal else outer_height
        available_children: float | None = None
        if configured_main is not None:
            after_padding = _remaining_space(configured_main, main_padding, axis="main padding")
            available_children = _remaining_space(after_padding, gap_total, axis="main gaps")
        try:
            main_sizes = resolve_main_sizes(
                intrinsic_main,
                policies,
                available=available_children,
            )
        except LayoutConstraintError as error:
            if not any(isinstance(policy, Fill) for policy in policies):
                raise LayoutOverflowError(f"Stack main-axis overflow: {error}") from error
            raise

        measured: list[_ChildSize] = []
        for item, main_size in zip(self.children, main_sizes, strict=True):
            main_box = LayoutBox(width=main_size) if horizontal else LayoutBox(height=main_size)
            measured.append(_measure_child(item, box=main_box))

        cross_sizes = [child.height if horizontal else child.width for child in measured]
        content_cross = max(cross_sizes, default=0.0)
        content_main = _checked_sum([*main_sizes, gap_total], name="stack main content")
        hug_width = _checked_sum(
            [horizontal_padding, content_main if horizontal else content_cross],
            name="stack width",
        )
        hug_height = _checked_sum(
            [vertical_padding, content_cross if horizontal else content_main],
            name="stack height",
        )
        resolved_width = hug_width if outer_width is None else outer_width
        resolved_height = hug_height if outer_height is None else outer_height
        inner_width = _remaining_space(resolved_width, horizontal_padding, axis="horizontal")
        inner_height = _remaining_space(resolved_height, vertical_padding, axis="vertical")
        available_main = inner_width if horizontal else inner_height
        available_cross = inner_height if horizontal else inner_width
        remaining_main = _remaining_space(available_main, content_main, axis="main")
        main_offsets = _main_offsets(
            main_sizes,
            gap=self.gap,
            remaining=remaining_main,
            distribution=self.distribute,
        )

        placements: list[_Placement] = []
        for child, main_offset, cross_size in zip(
            measured, main_offsets, cross_sizes, strict=True
        ):
            cross_offset = _cross_offset(
                cross_size,
                available=available_cross,
                alignment=self.align,
            )
            child_box = LayoutBox(width=child.width, height=child.height)
            if horizontal:
                x_offset = self.padding.left + main_offset
                top_offset = self.padding.top + cross_offset
            else:
                x_offset = self.padding.left + cross_offset
                top_offset = self.padding.top + main_offset
            _finite_coordinate(x_offset, name="resolved child x offset")
            _finite_coordinate(top_offset, name="resolved child top offset")
            placements.append(_Placement(child.item.child, child_box, x_offset, top_offset))
        return _ResolvedStack(resolved_width, resolved_height, tuple(placements))

    def measure(self, *, box: LayoutBox | None = None) -> LayoutSize:
        """Measure intrinsic or allocated size without rendering child items."""

        resolved = self._resolve(box)
        return LayoutSize(resolved.width, resolved.height)

    @property
    def width(self) -> float:
        return self.measure().width

    @property
    def height(self) -> float:
        return self.measure().height

    def render(
        self,
        *,
        x: float,
        top: float,
        box: LayoutBox | None = None,
    ) -> RenderedComponent:
        """Render each child into its measured box at its final coordinates."""

        origin_x = _finite_coordinate(x, name="stack x")
        origin_top = _finite_coordinate(top, name="stack top")
        resolved = self._resolve(box)
        builder = LayerBuilder(id="stack", name="Stack")
        for placement in resolved.placements:
            child_x = _finite_coordinate(
                origin_x + placement.x_offset, name="resolved child x"
            )
            child_top = _finite_coordinate(
                origin_top - placement.top_offset, name="resolved child top"
            )
            component = placement.child.render(
                x=child_x,
                top=child_top,
                box=placement.box,
            )
            if not isinstance(component, RenderedComponent):
                raise TypeError("Layout child render() must return a RenderedComponent")
            _validate_component(component, expected=placement.box)
            builder.add(component)
        layer = builder.build()
        return RenderedComponent(
            width=resolved.width,
            height=resolved.height,
            paths=layer.paths,
            text_frames=layer.text_frames,
            linked_images=layer.linked_images,
            groups=layer.groups,
            item_order=layer.item_order,
        )
