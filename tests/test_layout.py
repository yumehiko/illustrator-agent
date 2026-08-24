import json
from dataclasses import dataclass

import pytest
from py_ai_illustrator.model import Group, LayerItemRef, LinkedImage, TextFrame

from illustrator_agent import (
    Color,
    Document,
    LayoutBox,
    LayoutOverflowError,
    LayoutSize,
    Padding,
    RenderedComponent,
    Stack,
    Table,
    TableColumn,
    TextBlock,
    rectangle_path,
)


@dataclass(frozen=True)
class Box:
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
        measured = self.measure(box=box)
        return RenderedComponent(
            width=measured.width,
            height=measured.height,
            paths=[
                rectangle_path(
                    self.id,
                    x=x,
                    top=top,
                    width=measured.width,
                    height=measured.height,
                    fill=Color(0.2, 0.4, 0.6),
                )
            ],
        )


def _left(component: RenderedComponent, item_id: str) -> float:
    path = next(path for path in component.paths if path.id == item_id)
    return min(point.x for point in path.points)


def _top(component: RenderedComponent, item_id: str) -> float:
    path = next(path for path in component.paths if path.id == item_id)
    return max(point.y for point in path.points)


def test_vertical_and_horizontal_stacks_resolve_padding_and_gap() -> None:
    children = [Box("a", 20, 10), Box("b", 30, 20)]
    padding = Padding(top=2, right=3, bottom=4, left=5)

    vertical = Stack(children, gap=6, padding=padding).render(x=100, top=200)
    horizontal = Stack(
        children, direction="horizontal", gap=6, padding=padding
    ).render(x=100, top=200)

    assert (vertical.width, vertical.height) == (38, 42)
    assert (_left(vertical, "a"), _top(vertical, "a")) == (105, 198)
    assert (_left(vertical, "b"), _top(vertical, "b")) == (105, 182)
    assert (horizontal.width, horizontal.height) == (64, 26)
    assert (_left(horizontal, "a"), _top(horizontal, "a")) == (105, 198)
    assert (_left(horizontal, "b"), _top(horizontal, "b")) == (131, 198)


@pytest.mark.parametrize(
    ("alignment", "expected_x"),
    [("start", 110), ("center", 135), ("end", 160)],
)
def test_vertical_stack_cross_axis_alignment(alignment: str, expected_x: float) -> None:
    rendered = Stack(
        [Box("child", 20, 10)],
        width=100,
        padding=Padding(left=10, right=20),
        align=alignment,
    ).render(x=100, top=200)

    assert _left(rendered, "child") == expected_x


@pytest.mark.parametrize(
    ("alignment", "expected_top"),
    [("start", 190), ("center", 165), ("end", 140)],
)
def test_horizontal_stack_cross_axis_alignment(
    alignment: str, expected_top: float
) -> None:
    rendered = Stack(
        [Box("child", 20, 20)],
        direction="horizontal",
        height=100,
        padding=Padding(top=10, bottom=20),
        align=alignment,
    ).render(x=100, top=200)

    assert _top(rendered, "child") == expected_top


@pytest.mark.parametrize(
    ("distribution", "expected_lefts"),
    [
        ("start", (0, 15)),
        ("center", (32.5, 47.5)),
        ("end", (65, 80)),
        ("space-between", (0, 80)),
    ],
)
def test_main_axis_distribution(
    distribution: str, expected_lefts: tuple[float, float]
) -> None:
    rendered = Stack(
        [Box("a", 10, 10), Box("b", 20, 10)],
        direction="horizontal",
        width=100,
        gap=5,
        distribute=distribution,
    ).render(x=0, top=100)

    assert (_left(rendered, "a"), _left(rendered, "b")) == expected_lefts


def test_empty_stack_and_single_child_space_between_are_defined() -> None:
    empty = Stack([], padding=Padding(1, 2, 3, 4)).render(x=20, top=30)
    single = Stack(
        [Box("only", 10, 10)],
        direction="horizontal",
        width=100,
        distribute="space-between",
    ).render(x=20, top=30)

    assert (empty.width, empty.height, empty.item_order) == (6, 4, [])
    assert _left(single, "only") == 20


def test_stack_can_be_nested_without_transforming_rendered_children() -> None:
    nested = Stack(
        [Box("inner.a", 20, 10), Box("inner.b", 10, 10)],
        gap=5,
        align="end",
    )
    rendered = Stack(
        [Box("outer", 10, 10), nested],
        direction="horizontal",
        gap=4,
        align="center",
    ).render(x=50, top=100)

    assert (nested.width, nested.height) == (20, 25)
    assert (rendered.width, rendered.height) == (34, 25)
    assert (_left(rendered, "outer"), _top(rendered, "outer")) == (50, 92.5)
    assert (_left(rendered, "inner.a"), _top(rendered, "inner.a")) == (64, 100)
    assert (_left(rendered, "inner.b"), _top(rendered, "inner.b")) == (74, 85)


def test_deleting_and_reordering_children_only_recomputes_positions() -> None:
    children = [Box("a", 10, 10), Box("b", 10, 10), Box("c", 10, 10)]
    initial = Stack(children, gap=5).render(x=0, top=100)
    deleted = Stack([children[0], children[2]], gap=5).render(x=0, top=100)
    reordered = Stack([children[2], children[0]], gap=5).render(x=0, top=100)

    assert [_top(initial, item_id) for item_id in ("a", "b", "c")] == [100, 85, 70]
    assert [reference.id for reference in deleted.item_order] == ["a", "c"]
    assert [_top(deleted, item_id) for item_id in ("a", "c")] == [100, 85]
    assert [reference.id for reference in reordered.item_order] == ["c", "a"]
    assert [_top(reordered, item_id) for item_id in ("c", "a")] == [100, 85]


def test_inserting_a_child_recomputes_only_it_and_following_positions() -> None:
    before = Stack([Box("a", 10, 10), Box("c", 10, 10)], gap=5).render(
        x=0, top=100
    )
    after = Stack(
        [Box("a", 10, 10), Box("b", 10, 20), Box("c", 10, 10)], gap=5
    ).render(x=0, top=100)

    assert (_top(before, "a"), _top(after, "a")) == (100, 100)
    assert (_top(before, "c"), _top(after, "c")) == (85, 60)
    assert [reference.id for reference in after.item_order] == ["a", "b", "c"]


@dataclass(frozen=True)
class MixedItems:
    width: float = 40
    height: float = 20

    def measure(self, *, box: LayoutBox | None = None) -> LayoutSize:
        return LayoutSize(self.width, self.height)

    def render(
        self,
        *,
        x: float,
        top: float,
        box: LayoutBox | None = None,
    ) -> RenderedComponent:
        path = rectangle_path(
            "mixed.path", x=x, top=top, width=10, height=10, fill=Color(1, 1, 1)
        )
        text = TextFrame(
            id="mixed.text",
            text="Editable",
            x=x + 10,
            y=top - 8,
            font_size=10,
        )
        image = LinkedImage(
            id="mixed.image",
            source="photo.png",
            x=x + 20,
            y=top,
            width=10,
            height=10,
        )
        group = Group(
            id="mixed.group",
            paths=[
                rectangle_path(
                    "mixed.group.path",
                    x=x + 30,
                    top=top,
                    width=10,
                    height=10,
                    fill=Color(0, 0, 0),
                )
            ],
        )
        return RenderedComponent(
            width=self.width,
            height=self.height,
            paths=[path],
            text_frames=[text],
            linked_images=[image],
            groups=[group],
            item_order=[
                LayerItemRef("image", image.id),
                LayerItemRef("path", path.id),
                LayerItemRef("group", group.id),
                LayerItemRef("text", text.id),
            ],
        )


def test_stack_preserves_editable_item_kinds_and_item_order() -> None:
    rendered = Stack([MixedItems()], padding=Padding(top=3, left=4)).render(
        x=10, top=100
    )

    assert [item.id for item in rendered.paths] == ["mixed.path"]
    assert [item.id for item in rendered.text_frames] == ["mixed.text"]
    assert [item.id for item in rendered.linked_images] == ["mixed.image"]
    assert [item.id for item in rendered.groups] == ["mixed.group"]
    assert [(item.kind, item.id) for item in rendered.item_order] == [
        ("image", "mixed.image"),
        ("path", "mixed.path"),
        ("group", "mixed.group"),
        ("text", "mixed.text"),
    ]
    assert (rendered.text_frames[0].x, rendered.linked_images[0].x) == (24, 34)


def test_existing_text_and_table_components_satisfy_the_layout_contract() -> None:
    rendered = Stack(
        [
            TextBlock(id="heading", text="Heading", width=100, wrap=False),
            Table(
                id="table",
                columns=[TableColumn("name", "Name", 100)],
                rows=[{"name": "One"}],
            ),
        ],
        gap=8,
    ).render(x=20, top=200)

    assert rendered.item_order[0] == LayerItemRef("text", "heading.line-0")
    assert any(reference.id == "table.background.header" for reference in rendered.item_order)


@pytest.mark.parametrize(
    "factory",
    [
        lambda: Stack([], gap=-1),
        lambda: Stack([], gap=float("nan")),
        lambda: Stack([], width=float("inf")),
        lambda: Stack([], direction="diagonal"),
        lambda: Stack([], align="stretch"),
        lambda: Stack([], distribute="around"),
        lambda: Padding(left=-1),
        lambda: Padding(top=float("nan")),
        lambda: Stack([Box("bad", -1, 10)]).render(x=0, top=0),
        lambda: Stack([Box("bad", float("inf"), 10)]).render(x=0, top=0),
        lambda: Stack([]).render(x=float("nan"), top=0),
    ],
)
def test_non_finite_and_negative_layout_values_fail_closed(factory) -> None:
    with pytest.raises((TypeError, ValueError)):
        factory()


def test_explicit_boxes_reject_main_and_cross_axis_overflow() -> None:
    with pytest.raises(LayoutOverflowError, match="main"):
        Stack([Box("child", 20, 10)], height=9).render(x=0, top=0)
    with pytest.raises(LayoutOverflowError, match="cross"):
        Stack([Box("child", 20, 10)], width=19).render(x=0, top=0)
    with pytest.raises(LayoutOverflowError, match="horizontal"):
        Stack([], width=5, padding=Padding(left=3, right=3)).render(x=0, top=0)


@dataclass(frozen=True)
class WrongRenderedSize:
    width: float = 10
    height: float = 10

    def measure(self, *, box: LayoutBox | None = None) -> LayoutSize:
        return LayoutSize(self.width, self.height)

    def render(
        self,
        *,
        x: float,
        top: float,
        box: LayoutBox | None = None,
    ) -> RenderedComponent:
        return RenderedComponent(width=11, height=10)


def test_child_contract_rejects_rendered_size_mismatch() -> None:
    with pytest.raises(ValueError, match="measured 10pt wide"):
        Stack([WrongRenderedSize()]).render(x=0, top=0)


def test_duplicate_stable_ids_fail_before_items_can_be_lost() -> None:
    with pytest.raises(ValueError, match="Duplicate item id"):
        Stack([Box("same", 10, 10), Box("same", 10, 10)]).render(x=0, top=0)


@dataclass(frozen=True)
class DuplicateRenderedItems:
    width: float = 10
    height: float = 10

    def measure(self, *, box: LayoutBox | None = None) -> LayoutSize:
        return LayoutSize(self.width, self.height)

    def render(
        self,
        *,
        x: float,
        top: float,
        box: LayoutBox | None = None,
    ) -> RenderedComponent:
        path = rectangle_path(
            "duplicate", x=x, top=top, width=10, height=10, fill=Color(1, 1, 1)
        )
        return RenderedComponent(
            width=self.width,
            height=self.height,
            paths=[path, path],
            item_order=[LayerItemRef("path", path.id)],
        )


def test_malformed_child_item_order_fails_before_items_can_be_lost() -> None:
    with pytest.raises(ValueError, match="duplicate items"):
        Stack([DuplicateRenderedItems()]).render(x=0, top=0)


def test_stack_render_is_deterministic_and_document_json_roundtrips() -> None:
    stack = Stack(
        [Box("a", 20, 10), Box("b", 30, 15)],
        direction="horizontal",
        gap=7,
        padding=Padding(2, 3, 4, 5),
        width=100,
        align="center",
        distribute="space-between",
    )

    first = stack.render(x=10, top=100)
    second = stack.render(x=10, top=100)
    document = Document(
        width=120,
        height=120,
        layers=[first.as_layer(layer_id="page", layer_name="Page")],
    )
    repeated = Document(
        width=120,
        height=120,
        layers=[second.as_layer(layer_id="page", layer_name="Page")],
    )
    reconstructed = Document.from_dict(json.loads(json.dumps(document.to_dict())))

    assert repeated.to_dict() == document.to_dict()
    assert reconstructed.to_dict() == document.to_dict()
