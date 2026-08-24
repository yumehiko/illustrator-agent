"""Deterministic intrinsic-size stack layout for editable components."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from py_ai_illustrator.model import LayerItemRef

from .composition import LayerBuilder, RenderedComponent

StackDirection = Literal["horizontal", "vertical"]
CrossAxisAlignment = Literal["start", "center", "end"]
MainAxisDistribution = Literal["start", "center", "end", "space-between"]


class LayoutOverflowError(ValueError):
    """Raised when intrinsic children do not fit an explicit stack box."""


@runtime_checkable
class LayoutChild(Protocol):
    """An intrinsic-size child that renders directly at a resolved top-left position."""

    @property
    def width(self) -> float: ...

    @property
    def height(self) -> float: ...

    def render(self, *, x: float, top: float) -> RenderedComponent: ...


def _finite_nonnegative(value: float, *, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise TypeError(f"{name} must be a finite number") from error
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    if number < 0:
        raise ValueError(f"{name} must not be negative")
    return number


def _finite_coordinate(value: float, *, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise TypeError(f"{name} must be a finite number") from error
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def _checked_sum(values: Sequence[float], *, name: str) -> float:
    try:
        result = math.fsum(values)
    except OverflowError as error:
        raise ValueError(f"{name} must be finite") from error
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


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
class _ChildSize:
    child: LayoutChild
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class _Placement:
    child: LayoutChild
    width: float
    height: float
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


def _validate_component(
    component: RenderedComponent,
    *,
    expected_width: float,
    expected_height: float,
) -> None:
    actual_width = _finite_nonnegative(component.width, name="rendered child width")
    actual_height = _finite_nonnegative(component.height, name="rendered child height")
    if not math.isclose(actual_width, expected_width, rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError(
            f"Layout child measured {expected_width:g}pt wide but rendered "
            f"{actual_width:g}pt wide"
        )
    if not math.isclose(actual_height, expected_height, rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError(
            f"Layout child measured {expected_height:g}pt high but rendered "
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
    if len(set(actual_keys)) != len(actual_keys):
        raise ValueError("Rendered layout child must not contain duplicate items")
    if len(set((reference.kind, reference.id) for reference in references)) != len(references):
        raise ValueError("Rendered layout child item_order must not contain duplicate items")
    if set((reference.kind, reference.id) for reference in references) != set(
        actual_keys
    ):
        raise ValueError("Rendered layout child item_order must reference every child item once")


@dataclass(frozen=True, slots=True, init=False)
class Stack:
    """Lay out intrinsic-size children along one axis before they render."""

    children: tuple[LayoutChild, ...]
    direction: StackDirection
    gap: float
    padding: Padding
    align: CrossAxisAlignment
    distribute: MainAxisDistribution
    _outer_width: float | None
    _outer_height: float | None

    def __init__(
        self,
        children: Sequence[LayoutChild] = (),
        *,
        direction: StackDirection = "vertical",
        gap: float = 0.0,
        padding: Padding | None = None,
        align: CrossAxisAlignment = "start",
        distribute: MainAxisDistribution = "start",
        width: float | None = None,
        height: float | None = None,
    ) -> None:
        object.__setattr__(self, "children", tuple(children))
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
        for child in self.children:
            if not isinstance(child, LayoutChild):
                raise TypeError(
                    "Every stack child must expose width, height, and render(x=..., top=...)"
                )

    def _child_sizes(self) -> tuple[_ChildSize, ...]:
        return tuple(
            _ChildSize(
                child,
                _finite_nonnegative(child.width, name="layout child width"),
                _finite_nonnegative(child.height, name="layout child height"),
            )
            for child in self.children
        )

    def _resolve(self) -> _ResolvedStack:
        children = self._child_sizes()
        horizontal = self.direction == "horizontal"
        main_sizes = [child.width if horizontal else child.height for child in children]
        cross_sizes = [child.height if horizontal else child.width for child in children]
        gaps = self.gap * max(len(children) - 1, 0)
        if not math.isfinite(gaps):
            raise ValueError("Stack gaps must resolve to a finite size")
        content_main = _checked_sum([*main_sizes, gaps], name="stack main-axis content")
        content_cross = max(cross_sizes, default=0.0)

        horizontal_padding = _checked_sum(
            [self.padding.left, self.padding.right], name="horizontal padding"
        )
        vertical_padding = _checked_sum(
            [self.padding.top, self.padding.bottom], name="vertical padding"
        )
        hug_width = _checked_sum(
            [horizontal_padding, content_main if horizontal else content_cross],
            name="stack width",
        )
        hug_height = _checked_sum(
            [vertical_padding, content_cross if horizontal else content_main],
            name="stack height",
        )
        outer_width = hug_width if self._outer_width is None else self._outer_width
        outer_height = hug_height if self._outer_height is None else self._outer_height
        assert outer_width is not None and outer_height is not None
        inner_width = _remaining_space(outer_width, horizontal_padding, axis="horizontal")
        inner_height = _remaining_space(outer_height, vertical_padding, axis="vertical")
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
            children, main_offsets, cross_sizes, strict=True
        ):
            cross_offset = _cross_offset(
                cross_size,
                available=available_cross,
                alignment=self.align,
            )
            if horizontal:
                x_offset = self.padding.left + main_offset
                top_offset = self.padding.top + cross_offset
            else:
                x_offset = self.padding.left + cross_offset
                top_offset = self.padding.top + main_offset
            _finite_coordinate(x_offset, name="resolved child x offset")
            _finite_coordinate(top_offset, name="resolved child top offset")
            placements.append(
                _Placement(child.child, child.width, child.height, x_offset, top_offset)
            )
        return _ResolvedStack(outer_width, outer_height, tuple(placements))

    @property
    def width(self) -> float:
        """Return the resolved outer width, including an explicit width when supplied."""

        return self._resolve().width

    @property
    def height(self) -> float:
        """Return the resolved outer height, including an explicit height when supplied."""

        return self._resolve().height

    def render(self, *, x: float, top: float) -> RenderedComponent:
        """Resolve positions, then render each child once at its final coordinates."""

        origin_x = _finite_coordinate(x, name="stack x")
        origin_top = _finite_coordinate(top, name="stack top")
        resolved = self._resolve()
        builder = LayerBuilder(id="stack", name="Stack")
        for placement in resolved.placements:
            child_x = _finite_coordinate(
                origin_x + placement.x_offset, name="resolved child x"
            )
            child_top = _finite_coordinate(
                origin_top - placement.top_offset, name="resolved child top"
            )
            component = placement.child.render(x=child_x, top=child_top)
            if not isinstance(component, RenderedComponent):
                raise TypeError("Layout child render() must return a RenderedComponent")
            _validate_component(
                component,
                expected_width=placement.width,
                expected_height=placement.height,
            )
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
