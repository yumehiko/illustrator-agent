import json
from pathlib import Path

import pytest

from examples.quarterly_kpi_report.cli import PRODUCTION_CONTRACT
from examples.quarterly_kpi_report.components import METRIC_CARD_WIDTH, MetricCard
from examples.quarterly_kpi_report.document import (
    CONTENT_LEFT,
    DOCUMENT_SOURCE,
    METRIC_CARD_GAP,
    REPORT_CONTEXT,
    build_document,
    build_metric_card_row,
)
from examples.quarterly_kpi_report.input import DEFAULT_INPUT, load_report_input
from illustrator_agent import (
    InputValidationError,
    LayoutBox,
    LayoutConstraintError,
    production_verification,
)
from illustrator_agent.layer1_compatibility import Layer1CompatibilityError
from illustrator_agent.production import verify_reference_document


def test_input_builds_the_expected_semantic_document() -> None:
    report_input = load_report_input()
    document = build_document(report_input)

    assert (document.width, document.height) == (612, 420)
    assert [layer.name for layer in document.layers] == ["Quarterly KPI report"]
    assert document.metadata["business_case"] == "quarterly-kpi-report"
    assert report_input.metrics[2].positive is False


def test_input_rejects_a_non_boolean_variant(tmp_path: Path) -> None:
    raw = json.loads(DEFAULT_INPUT.read_text(encoding="utf-8"))
    raw["metrics"][0]["positive"] = "yes"
    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(InputValidationError) as caught:
        load_report_input(invalid)

    assert caught.value.path == "$.metrics[0].positive"


def test_input_rejects_a_cross_field_chart_mismatch(tmp_path: Path) -> None:
    raw = json.loads(DEFAULT_INPUT.read_text(encoding="utf-8"))
    raw["chart"]["values"].pop()
    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(InputValidationError) as caught:
        load_report_input(invalid)

    assert caught.value.path == "$.chart"


def test_input_rejects_the_wrong_metric_count(tmp_path: Path) -> None:
    raw = json.loads(DEFAULT_INPUT.read_text(encoding="utf-8"))
    raw["metrics"].pop()
    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(InputValidationError) as caught:
        load_report_input(invalid)

    assert caught.value.path == "$.metrics"


def test_input_rejects_duplicate_or_invalid_metric_semantic_keys(tmp_path: Path) -> None:
    raw = json.loads(DEFAULT_INPUT.read_text(encoding="utf-8"))
    raw["metrics"][1]["key"] = raw["metrics"][0]["key"]
    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(InputValidationError) as caught:
        load_report_input(duplicate)

    assert caught.value.path == "$.metrics"

    raw["metrics"][1]["key"] = "Metric 2"
    invalid = tmp_path / "invalid-key.json"
    invalid.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(InputValidationError) as caught:
        load_report_input(invalid)

    assert caught.value.path == "$.metrics[1]"


def _metric_row_geometry(metrics):
    rendered = build_metric_card_row(metrics, theme=REPORT_CONTEXT.theme).render(
        x=CONTENT_LEFT,
        top=332,
    )
    geometry = {}
    for group in rendered.groups:
        background = next(path for path in group.paths if path.id.endswith(".background"))
        xs = [point.x for point in background.points]
        geometry[group.id] = (min(xs), max(xs) - min(xs))
        key = group.id.removesuffix(".group")
        assert [reference.id for reference in group.item_order] == [
            f"{key}.background",
            f"{key}.label.line-0",
            f"{key}.value.line-0",
            f"{key}.change.line-0",
        ]
    return rendered, geometry


def test_metric_card_rejects_unsafe_width_and_accepts_visual_minimum_or_more() -> None:
    metric = load_report_input().metrics[0]
    card = MetricCard(id=metric.key, metric=metric, theme=REPORT_CONTEXT.theme)

    with pytest.raises(LayoutConstraintError, match="at least 164pt"):
        card.render(
            x=CONTENT_LEFT,
            top=332,
            box=LayoutBox(width=METRIC_CARD_WIDTH - 1),
        )

    minimum = card.render(
        x=CONTENT_LEFT,
        top=332,
        box=LayoutBox(width=METRIC_CARD_WIDTH),
    )
    expanded = card.render(
        x=CONTENT_LEFT,
        top=332,
        box=LayoutBox(width=257),
    )

    assert (minimum.width, minimum.height) == (164, 70)
    assert (expanded.width, expanded.height) == (257, 70)


def test_metric_card_auto_layout_reflows_two_three_delete_and_reorder() -> None:
    metrics = load_report_input().metrics
    two, two_geometry = _metric_row_geometry(metrics[:2])
    three, three_geometry = _metric_row_geometry(metrics)
    deleted, deleted_geometry = _metric_row_geometry((metrics[0], metrics[2]))
    reordered, reordered_geometry = _metric_row_geometry((metrics[2], metrics[0]))

    assert [reference.id for reference in two.item_order] == [
        "metric-1.group",
        "metric-2.group",
    ]
    assert [reference.id for reference in three.item_order] == [
        "metric-1.group",
        "metric-2.group",
        "metric-3.group",
    ]
    assert two_geometry == {
        "metric-1.group": (38, 257),
        "metric-2.group": (38 + 257 + METRIC_CARD_GAP, 257),
    }
    assert three_geometry == {
        "metric-1.group": (38, 164),
        "metric-2.group": (38 + 164 + METRIC_CARD_GAP, 164),
        "metric-3.group": (38 + 2 * (164 + METRIC_CARD_GAP), 164),
    }
    assert [reference.id for reference in deleted.item_order] == [
        "metric-1.group",
        "metric-3.group",
    ]
    assert deleted_geometry == {
        "metric-1.group": (38, 257),
        "metric-3.group": (38 + 257 + METRIC_CARD_GAP, 257),
    }
    assert [reference.id for reference in reordered.item_order] == [
        "metric-3.group",
        "metric-1.group",
    ]
    assert reordered_geometry == {
        "metric-3.group": (38, 257),
        "metric-1.group": (38 + 257 + METRIC_CARD_GAP, 257),
    }


def test_quarterly_composition_has_no_sibling_metric_x_coordinate_list() -> None:
    source = DOCUMENT_SOURCE.read_text(encoding="utf-8")

    assert "zip(report.metrics" not in source
    assert "(38, 224, 410)" not in source


def test_pure_gate_validates_determinism_ir_and_contract() -> None:
    report_input = load_report_input()
    evidence = verify_reference_document(
        lambda: build_document(report_input), contract=PRODUCTION_CONTRACT
    )

    assert evidence["status"] == "passed"
    assert all(evidence["checks"].values())
    assert evidence["document_evidence"]["path_count"] == 17
    assert evidence["document_evidence"]["text_count"] == 24


def test_pure_gate_report_schema_remains_stable() -> None:
    report_input = load_report_input()
    evidence = verify_reference_document(
        lambda: build_document(report_input), contract=PRODUCTION_CONTRACT
    )

    assert set(evidence) == {
        "status",
        "checks",
        "document_evidence",
        "source_determinism",
        "ir_json_roundtrip",
        "text_layout",
        "layer1",
    }
    assert set(evidence["checks"]) == {
        "source_is_deterministic",
        "ir_json_roundtrip",
        "canvas_dimensions",
        "layer_names",
        "path_count",
        "text_count",
        "group_count",
        "linked_images",
        "area_texts",
        "artboards",
        "artboard_content",
        "artboard_variant_correspondence",
        "required_ids",
        "required_group_names",
        "required_fonts_declared",
        "text_layout_verified",
    }


def test_pure_gate_fails_on_nondeterministic_document_build() -> None:
    report_input = load_report_input()
    calls = 0

    def build_nondeterministically():
        nonlocal calls
        document = build_document(report_input)
        calls += 1
        document.width += calls - 1
        return document

    evidence = verify_reference_document(
        build_nondeterministically, contract=PRODUCTION_CONTRACT
    )

    assert evidence["status"] == "failed"
    assert evidence["checks"]["source_is_deterministic"] is False
    assert evidence["checks"]["ir_json_roundtrip"] is True


def test_pure_gate_rejects_an_unidentified_layer1_before_rendering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rendered = False

    def unexpected_render() -> None:
        nonlocal rendered
        rendered = True

    def reject_layer1() -> None:
        raise Layer1CompatibilityError("wrong commit")

    monkeypatch.setattr(
        production_verification,
        "require_layer1_compatibility",
        reject_layer1,
    )

    with pytest.raises(Layer1CompatibilityError, match="wrong commit"):
        verify_reference_document(unexpected_render, contract=PRODUCTION_CONTRACT)

    assert rendered is False
