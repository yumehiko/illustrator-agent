import json
from dataclasses import dataclass

import pytest

from illustrator_agent import (
    Color,
    Document,
    Fill,
    Fixed,
    Hug,
    LayoutBox,
    LayoutConstraintError,
    LayoutSize,
    OverflowPolicy,
    Padding,
    RenderedComponent,
    Stack,
    StackItem,
    TextBlock,
    TextOverflowError,
    TextStyle,
    rectangle_path,
)


@dataclass(frozen=True)
class FlexibleBox:
    id: str
    width: float
    height: float

    def measure(self, *, box: LayoutBox | None = None) -> LayoutSize:
        return LayoutSize(
            self.width if box is None or box.width is None else box.width,
            self.height if box is None or box.height is None else box.height,
        )

    def render(
        self,
        *,
        x: float,
        top: float,
        box: LayoutBox | None = None,
    ) -> RenderedComponent:
        size = self.measure(box=box)
        return RenderedComponent(
            width=size.width,
            height=size.height,
            paths=[
                rectangle_path(
                    self.id,
                    x=x,
                    top=top,
                    width=size.width,
                    height=size.height,
                    fill=Color(0.2, 0.4, 0.6),
                )
            ],
        )


@dataclass(frozen=True)
class RigidBox(FlexibleBox):
    def measure(self, *, box: LayoutBox | None = None) -> LayoutSize:
        return LayoutSize(self.width, self.height)


def _bounds(component: RenderedComponent, item_id: str) -> tuple[float, float, float, float]:
    path = next(path for path in component.paths if path.id == item_id)
    xs = [point.x for point in path.points]
    ys = [point.y for point in path.points]
    return min(xs), max(xs), min(ys), max(ys)


def _width(component: RenderedComponent, item_id: str) -> float:
    left, right, _, _ = _bounds(component, item_id)
    return right - left


def test_fixed_and_fill_reserve_then_allocate_remaining_width() -> None:
    rendered = Stack(
        [
            StackItem(FlexibleBox("fixed", 10, 12), Fixed(30)),
            StackItem(FlexibleBox("fill", 10, 12), Fill()),
        ],
        direction="horizontal",
        width=120,
    ).render(x=0, top=20)

    assert (_width(rendered, "fixed"), _width(rendered, "fill")) == (30, 90)
    assert _bounds(rendered, "fill")[:2] == (30, 120)


def test_hug_and_fill_keep_intrinsic_reservation() -> None:
    rendered = Stack(
        [
            StackItem(FlexibleBox("hug", 25, 10), Hug()),
            StackItem(FlexibleBox("fill", 5, 10), Fill()),
        ],
        direction="horizontal",
        width=100,
    ).render(x=10, top=20)

    assert (_width(rendered, "hug"), _width(rendered, "fill")) == (25, 75)
    assert _bounds(rendered, "fill")[:2] == (35, 110)


def test_multiple_fill_weights_are_proportional() -> None:
    rendered = Stack(
        [
            StackItem(FlexibleBox("one", 1, 10), Fill(weight=1)),
            StackItem(FlexibleBox("three", 1, 10), Fill(weight=3)),
        ],
        direction="horizontal",
        width=120,
    ).render(x=0, top=20)

    assert (_width(rendered, "one"), _width(rendered, "three")) == (30, 90)


def test_fill_min_and_max_are_frozen_then_remaining_space_is_redistributed() -> None:
    rendered = Stack(
        [
            StackItem(FlexibleBox("maximum", 1, 10), Fill(max_size=20)),
            StackItem(FlexibleBox("minimum", 1, 10), Fill(min_size=50)),
            StackItem(FlexibleBox("rest", 1, 10), Fill()),
        ],
        direction="horizontal",
        width=120,
    ).render(x=0, top=20)

    assert [_width(rendered, item_id) for item_id in ("maximum", "minimum", "rest")] == [
        20,
        50,
        50,
    ]


def test_positive_total_violation_freezes_only_min_constraints() -> None:
    rendered = Stack(
        [
            StackItem(FlexibleBox("minimum", 1, 10), Fill(weight=1, min_size=90)),
            StackItem(FlexibleBox("maximum", 1, 10), Fill(weight=100, max_size=80)),
            StackItem(FlexibleBox("rest", 1, 10), Fill(weight=1)),
        ],
        direction="horizontal",
        width=100,
    ).render(x=0, top=20)

    assert _width(rendered, "minimum") == 90
    assert _width(rendered, "maximum") == pytest.approx(1000 / 101)
    assert _width(rendered, "rest") == pytest.approx(10 / 101)


def test_negative_total_violation_freezes_only_max_constraints() -> None:
    rendered = Stack(
        [
            StackItem(FlexibleBox("left", 1, 10), Fill(weight=1, min_size=10)),
            StackItem(FlexibleBox("maximum", 1, 10), Fill(weight=100, max_size=1)),
            StackItem(FlexibleBox("right", 1, 10), Fill(weight=1)),
        ],
        direction="horizontal",
        width=100,
    ).render(x=0, top=20)

    assert _width(rendered, "left") == pytest.approx(49.5)
    assert _width(rendered, "maximum") == 1
    assert _width(rendered, "right") == pytest.approx(49.5)


def test_padding_gaps_fixed_hug_and_fill_allocate_exact_outer_width() -> None:
    rendered = Stack(
        [
            StackItem(FlexibleBox("fixed", 5, 10), Fixed(30)),
            FlexibleBox("hug", 20, 10),
            StackItem(FlexibleBox("fill.a", 5, 10), Fill()),
            StackItem(FlexibleBox("fill.b", 5, 10), Fill()),
        ],
        direction="horizontal",
        width=200,
        gap=5,
        padding=Padding(left=10, right=20),
    ).render(x=0, top=20)

    assert [_width(rendered, item_id) for item_id in ("fixed", "hug", "fill.a", "fill.b")] == [
        30,
        20,
        52.5,
        52.5,
    ]
    assert [_bounds(rendered, item_id)[0] for item_id in ("fixed", "hug", "fill.a", "fill.b")] == [
        10,
        45,
        70,
        127.5,
    ]
    assert _bounds(rendered, "fill.b")[1] == 180


def test_text_block_rewraps_and_preserves_provisional_measurement_evidence() -> None:
    text = TextBlock(
        id="summary",
        text="Reusable semantic text wraps deterministically",
        width=180,
        style=TextStyle(font_size=10, line_height_ratio=1.4),
    )
    intrinsic = text.measure()
    allocated = LayoutBox(width=50)
    measured = text.measure(box=allocated)
    report = text.layout_report(box=allocated)
    rendered = Stack(
        [StackItem(text, Fill())],
        direction="horizontal",
        width=50,
    ).render(x=0, top=100)

    assert measured.width == 50
    assert measured.height > intrinsic.height
    assert rendered.height == measured.height
    assert len(rendered.text_frames) == len(report["lines"])
    assert report["status"] == "provisional"
    assert all(line["max_width"] == 50 for line in report["lines"])
    assert all(
        line["measurement"]["provenance"]["font_aware"] is False
        for line in report["lines"]
    )


def test_allocated_text_width_does_not_promote_approximation_to_verified() -> None:
    text = TextBlock(
        id="strict",
        text="Needs font-aware evidence",
        width=160,
        overflow_policy=OverflowPolicy.FAIL_CLOSED,
    )

    result = text.layout_result_for(box=LayoutBox(width=80))

    assert result.status == "rejected-unverified"
    with pytest.raises(TextOverflowError, match="rejected-unverified"):
        text.measure(box=LayoutBox(width=80))


def test_nested_stack_resolves_its_own_fill_children() -> None:
    inner = Stack(
        [
            StackItem(FlexibleBox("inner.a", 10, 10), Fill(weight=1)),
            StackItem(FlexibleBox("inner.b", 10, 10), Fill(weight=2)),
        ],
        direction="horizontal",
    )
    rendered = Stack(
        [StackItem(inner, Fill())],
        direction="horizontal",
        width=90,
    ).render(x=0, top=100)

    assert (rendered.width, rendered.height) == (90, 10)
    assert (_width(rendered, "inner.a"), _width(rendered, "inner.b")) == (30, 60)
    assert _bounds(rendered, "inner.a")[3] == 100


def test_adding_and_deleting_fill_children_reallocates_without_changing_ids() -> None:
    boxes = [FlexibleBox(item_id, 10, 10) for item_id in ("a", "b", "c")]
    two = Stack(
        [StackItem(box, Fill()) for box in boxes[:2]],
        direction="horizontal",
        width=90,
    ).render(x=0, top=20)
    three = Stack(
        [StackItem(box, Fill()) for box in boxes],
        direction="horizontal",
        width=90,
    ).render(x=0, top=20)
    deleted = Stack(
        [StackItem(boxes[0], Fill()), StackItem(boxes[2], Fill())],
        direction="horizontal",
        width=90,
    ).render(x=0, top=20)

    assert [_width(two, item_id) for item_id in ("a", "b")] == [45, 45]
    assert [_width(three, item_id) for item_id in ("a", "b", "c")] == [30, 30, 30]
    assert [reference.id for reference in deleted.item_order] == ["a", "c"]
    assert [_width(deleted, item_id) for item_id in ("a", "c")] == [45, 45]


@pytest.mark.parametrize(
    "factory",
    [
        lambda: Fill(weight=0),
        lambda: Fill(weight=float("nan")),
        lambda: Fill(min_size=-1),
        lambda: Fill(min_size=2, max_size=1),
        lambda: Hug(min_size=-1),
        lambda: Hug(min_size=2, max_size=1),
        lambda: Fixed(float("inf")),
        lambda: LayoutBox(width=float("nan")),
    ],
)
def test_invalid_policy_and_constraint_values_fail_closed(factory) -> None:
    with pytest.raises((TypeError, ValueError)):
        factory()


def test_unsatisfiable_or_missing_allocations_fail_closed() -> None:
    with pytest.raises(LayoutConstraintError, match="explicit outer"):
        Stack([StackItem(FlexibleBox("fill", 10, 10), Fill())]).measure()
    with pytest.raises(LayoutConstraintError, match="before fill"):
        Stack(
            [
                StackItem(FlexibleBox("fixed", 10, 10), Fixed(80)),
                StackItem(FlexibleBox("fill", 10, 10), Fill()),
            ],
            direction="horizontal",
            width=70,
        ).measure()
    with pytest.raises(LayoutConstraintError, match="at least"):
        Stack(
            [
                StackItem(FlexibleBox("a", 10, 10), Fill(min_size=40)),
                StackItem(FlexibleBox("b", 10, 10), Fill(min_size=40)),
            ],
            direction="horizontal",
            width=70,
        ).measure()
    with pytest.raises(LayoutConstraintError, match="cannot satisfy allocated width"):
        Stack(
            [StackItem(RigidBox("rigid", 10, 10), Fill())],
            direction="horizontal",
            width=70,
        ).measure()


def test_flexible_stack_is_deterministic_and_document_json_roundtrips() -> None:
    stack = Stack(
        [
            StackItem(FlexibleBox("fixed", 10, 12), Fixed(24)),
            StackItem(FlexibleBox("fill.a", 10, 16), Fill(weight=1, min_size=20)),
            StackItem(FlexibleBox("fill.b", 10, 10), Fill(weight=2, max_size=80)),
        ],
        direction="horizontal",
        width=160,
        gap=7,
        padding=Padding(2, 3, 4, 5),
        align="center",
    )

    first = stack.render(x=10, top=100)
    second = stack.render(x=10, top=100)
    document = Document(
        width=180,
        height=120,
        layers=[first.as_layer(layer_id="page", layer_name="Page")],
    )
    repeated = Document(
        width=180,
        height=120,
        layers=[second.as_layer(layer_id="page", layer_name="Page")],
    )
    reconstructed = Document.from_dict(json.loads(json.dumps(document.to_dict())))

    assert repeated.to_dict() == document.to_dict()
    assert reconstructed.to_dict() == document.to_dict()
