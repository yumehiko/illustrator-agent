"""Main-axis size policies and deterministic constrained fill allocation."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, TypeAlias, runtime_checkable

from .composition import RenderedComponent


class LayoutConstraintError(ValueError):
    """Raised when layout constraints are invalid or cannot be satisfied."""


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


def _finite_positive(value: float, *, name: str) -> float:
    number = _finite_nonnegative(value, name=name)
    if number == 0:
        raise ValueError(f"{name} must be positive")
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
class LayoutBox:
    """Exact width and/or height allocated to a child before it renders."""

    width: float | None = None
    height: float | None = None

    def __post_init__(self) -> None:
        for name in ("width", "height"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(
                    self,
                    name,
                    _finite_nonnegative(value, name=f"layout box {name}"),
                )


@dataclass(frozen=True, slots=True)
class LayoutSize:
    """A child's measured size for a specific allocated box."""

    width: float
    height: float

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "width", _finite_nonnegative(self.width, name="layout size width")
        )
        object.__setattr__(
            self, "height", _finite_nonnegative(self.height, name="layout size height")
        )


@runtime_checkable
class LayoutChild(Protocol):
    """A child that measures and renders from the same pre-render allocation."""

    def measure(self, *, box: LayoutBox | None = None) -> LayoutSize: ...

    def render(
        self,
        *,
        x: float,
        top: float,
        box: LayoutBox | None = None,
    ) -> RenderedComponent: ...


@dataclass(frozen=True, slots=True)
class Fixed:
    """Use an exact main-axis size."""

    size: float

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "size", _finite_nonnegative(self.size, name="fixed size")
        )


@dataclass(frozen=True, slots=True)
class Hug:
    """Use intrinsic main-axis size, clamped by optional bounds."""

    min_size: float = 0.0
    max_size: float | None = None

    def __post_init__(self) -> None:
        _validate_bounds(self, name="hug")


@dataclass(frozen=True, slots=True)
class Fill:
    """Share remaining main-axis space by a positive weight and optional bounds."""

    weight: float = 1.0
    min_size: float = 0.0
    max_size: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "weight", _finite_positive(self.weight, name="fill weight")
        )
        _validate_bounds(self, name="fill")


MainAxisSize: TypeAlias = Fixed | Hug | Fill


def _validate_bounds(policy: Hug | Fill, *, name: str) -> None:
    minimum = _finite_nonnegative(policy.min_size, name=f"{name} min_size")
    maximum = policy.max_size
    if maximum is not None:
        maximum = _finite_nonnegative(maximum, name=f"{name} max_size")
        if minimum > maximum:
            raise ValueError(f"{name} min_size must not exceed max_size")
    object.__setattr__(policy, "min_size", minimum)
    object.__setattr__(policy, "max_size", maximum)


def _bounded(value: float, policy: Hug | Fill) -> float:
    result = max(value, policy.min_size)
    if policy.max_size is not None:
        result = min(result, policy.max_size)
    return result


def _fill_sizes(fill_policies: Sequence[Fill], *, available: float) -> tuple[float, ...]:
    minimum_required = _checked_sum(
        [policy.min_size for policy in fill_policies],
        name="fill minimum sizes",
    )
    if minimum_required > available and not math.isclose(
        minimum_required, available, rel_tol=1e-12, abs_tol=1e-9
    ):
        raise LayoutConstraintError(
            f"Fill children require at least {minimum_required:g}pt, "
            f"but only {available:g}pt remains"
        )

    allocations: list[float | None] = [None] * len(fill_policies)
    unresolved = list(range(len(fill_policies)))
    remaining = available
    while unresolved:
        total_weight = _checked_sum(
            [fill_policies[index].weight for index in unresolved],
            name="fill weights",
        )
        candidates: dict[int, float] = {}
        violations: list[tuple[int, float, float]] = []
        for index in unresolved:
            candidate = remaining * fill_policies[index].weight / total_weight
            if not math.isfinite(candidate):
                raise LayoutConstraintError("Weighted fill allocation must be finite")
            candidates[index] = candidate
            clamped = _bounded(candidate, fill_policies[index])
            if not math.isclose(
                candidate,
                clamped,
                rel_tol=1e-12,
                abs_tol=1e-9,
            ):
                violations.append((index, clamped, clamped - candidate))
        if not violations:
            for index in unresolved:
                allocations[index] = candidates[index]
            remaining = 0.0
            break

        total_violation = _checked_sum(
            [violation for _, _, violation in violations],
            name="fill constraint violations",
        )
        if math.isclose(total_violation, 0.0, rel_tol=1e-12, abs_tol=1e-9):
            frozen = violations
        elif total_violation > 0:
            frozen = [entry for entry in violations if entry[2] > 0]
        else:
            frozen = [entry for entry in violations if entry[2] < 0]

        for index, size, _ in frozen:
            allocations[index] = size
        frozen_indices = [index for index, _, _ in frozen]
        unresolved = [index for index in unresolved if index not in frozen_indices]
        remaining -= _checked_sum(
            [size for _, size, _ in frozen], name="bounded fill sizes"
        )
        if remaining < 0:
            if math.isclose(remaining, 0.0, rel_tol=1e-12, abs_tol=1e-9):
                remaining = 0.0
            else:
                raise LayoutConstraintError("Fill minimum sizes exceed remaining space")

    return tuple(float(size) for size in allocations if size is not None)


def resolve_main_sizes(
    intrinsic_sizes: Sequence[float],
    policies: Sequence[MainAxisSize],
    *,
    available: float | None,
) -> tuple[float, ...]:
    """Resolve fixed/hug reservations and redistribute constrained weighted fill."""

    if len(intrinsic_sizes) != len(policies):
        raise ValueError("Every intrinsic size must have one main-axis policy")
    intrinsic = tuple(
        _finite_nonnegative(size, name="intrinsic main-axis size")
        for size in intrinsic_sizes
    )
    if available is not None:
        available = _finite_nonnegative(available, name="available main-axis size")

    sizes: list[float | None] = []
    fill_indices: list[int] = []
    fill_policies: list[Fill] = []
    for index, (size, policy) in enumerate(zip(intrinsic, policies, strict=True)):
        if isinstance(policy, Fixed):
            sizes.append(policy.size)
        elif isinstance(policy, Hug):
            sizes.append(_bounded(size, policy))
        elif isinstance(policy, Fill):
            sizes.append(None)
            fill_indices.append(index)
            fill_policies.append(policy)
        else:
            raise TypeError("main-axis policy must be Fixed, Hug, or Fill")

    reserved = _checked_sum(
        [size for size in sizes if size is not None],
        name="fixed and hug sizes",
    )
    if not fill_indices:
        if available is not None and reserved > available and not math.isclose(
            reserved, available, rel_tol=1e-12, abs_tol=1e-9
        ):
            raise LayoutConstraintError(
                f"Fixed and hug children require {reserved:g}pt, "
                f"but only {available:g}pt is available"
            )
        return tuple(float(size) for size in sizes if size is not None)

    if available is None:
        raise LayoutConstraintError("A fill child requires an explicit outer main-axis size")
    remaining = available - reserved
    if remaining < 0:
        if math.isclose(remaining, 0.0, rel_tol=1e-12, abs_tol=1e-9):
            remaining = 0.0
        else:
            raise LayoutConstraintError(
                f"Fixed and hug children require {reserved:g}pt before fill, "
                f"but only {available:g}pt is available"
            )
    for index, size in zip(
        fill_indices,
        _fill_sizes(fill_policies, available=remaining),
        strict=True,
    ):
        sizes[index] = size
    return tuple(float(size) for size in sizes if size is not None)
