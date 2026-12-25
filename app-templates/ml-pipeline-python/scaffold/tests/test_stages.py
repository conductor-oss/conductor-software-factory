import numpy as np
import polars as pl
import pytest

from mlpipeline.config import PipelineConfig
from mlpipeline.errors import DataError
from mlpipeline.stages.evaluate import evaluate
from mlpipeline.stages.features import build_features, feature_names, matrix
from mlpipeline.stages.prepare import prepare, read_csv
from mlpipeline.stages.train import train
from tests.conftest import with_model


def _prepared(cfg: PipelineConfig) -> pl.DataFrame:
    return prepare(read_csv(cfg.data.source.read_bytes()), cfg)


def test_the_split_is_a_stable_hash_of_the_id_whatever_the_row_order(cfg: PipelineConfig) -> None:
    raw = read_csv(cfg.data.source.read_bytes())
    forward = prepare(raw, cfg).select("customer_id", "split").sort("customer_id")
    backward = prepare(raw.reverse(), cfg).select("customer_id", "split").sort("customer_id")
    assert forward.equals(backward)
    counts = dict(forward.group_by("split").len().iter_rows())
    assert counts["test"] > 0 and counts["train"] > counts["test"]


def test_prepare_keeps_one_row_per_id_and_drops_incomplete_rows(cfg: PipelineConfig) -> None:
    raw = read_csv(cfg.data.source.read_bytes())
    broken = pl.concat([raw, raw.head(3), raw.head(1).with_columns(pl.lit(None, dtype=pl.Int64).alias("churned"))])
    assert prepare(broken, cfg).height == raw.height


def test_prepare_refuses_a_source_without_a_feature_column_or_with_a_label_that_is_not_binary(
    cfg: PipelineConfig,
) -> None:
    raw = read_csv(cfg.data.source.read_bytes())
    with pytest.raises(DataError, match="support_tickets"):
        prepare(raw.drop("support_tickets"), cfg)
    with pytest.raises(DataError, match="must be 0 or 1"):
        prepare(raw.with_columns(pl.lit(2, dtype=pl.Int64).alias("churned")), cfg)


def test_features_are_the_same_columns_at_training_and_scoring_and_an_unknown_category_is_all_zeros(
    cfg: PipelineConfig,
) -> None:
    scoring = prepare(read_csv(cfg.data.score_source.read_bytes()), cfg, labelled=False)
    scoring = scoring.with_columns(
        pl.when(pl.int_range(pl.len()) == 0).then(pl.lit("trial")).otherwise("plan").alias("plan")
    )
    built = build_features(scoring, cfg)
    names = feature_names(cfg.features)
    assert [c for c in built.columns if c in names] == names
    one_hot = built.select([n for n in names if n.startswith("plan=")]).row(0)
    assert one_hot == (0.0, 0.0, 0.0)


def test_training_is_deterministic_under_the_fixed_seed(cfg: PipelineConfig) -> None:
    features = build_features(_prepared(cfg), cfg)
    test = matrix(features.filter(pl.col("split") == "test"), cfg.features)
    first = train(features, cfg).predict_proba(test)
    second = train(features, cfg).predict_proba(test)
    np.testing.assert_array_equal(first, second)
    reseeded = train(features, with_model(cfg, seed=cfg.model.seed + 1)).predict_proba(test)
    assert not np.array_equal(first, reseeded), "the seed is what makes it repeatable"


def test_the_default_model_meets_its_thresholds_on_the_held_out_fixture(cfg: PipelineConfig) -> None:
    features = build_features(_prepared(cfg), cfg)
    metrics = evaluate(train(features, cfg), features, cfg)
    for name, floor in cfg.gate.thresholds.items():
        assert metrics[name] >= floor, (name, metrics)
    assert metrics["test_rows"] == features.filter(pl.col("split") == "test").height
