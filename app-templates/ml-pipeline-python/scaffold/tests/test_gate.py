from mlpipeline.stages.gate import decide

THRESHOLDS = {"roc_auc": 0.80, "f1": 0.60}


def test_a_model_that_meets_every_threshold_is_registered_when_there_is_no_champion() -> None:
    decision = decide({"roc_auc": 0.91, "f1": 0.75}, THRESHOLDS, "roc_auc", champion=None)
    assert decision.register and decision.outcome == "register"


def test_a_model_below_a_threshold_is_refused_whatever_the_champion() -> None:
    decision = decide({"roc_auc": 0.91, "f1": 0.55}, THRESHOLDS, "roc_auc", champion=None)
    assert decision.outcome == "reject"
    assert decision.reasons == ("f1 0.5500 is below the threshold 0.6000",)


def test_a_model_worse_than_the_champion_is_refused() -> None:
    decision = decide({"roc_auc": 0.85, "f1": 0.70}, THRESHOLDS, "roc_auc", champion={"roc_auc": 0.90, "f1": 0.8})
    assert decision.outcome == "reject"
    assert decision.reasons == ("roc_auc 0.8500 does not beat the champion's 0.9000",)


def test_a_model_only_as_good_as_the_champion_is_refused() -> None:
    assert not decide({"roc_auc": 0.9, "f1": 0.7}, THRESHOLDS, "roc_auc", champion={"roc_auc": 0.9}).register


def test_a_model_must_beat_the_champion_by_the_minimum_improvement() -> None:
    champion = {"roc_auc": 0.90}
    assert not decide({"roc_auc": 0.905, "f1": 0.7}, THRESHOLDS, "roc_auc", champion, min_improvement=0.01).register
    assert decide({"roc_auc": 0.92, "f1": 0.7}, THRESHOLDS, "roc_auc", champion, min_improvement=0.01).register


def test_a_metric_that_was_not_measured_refuses_the_model() -> None:
    decision = decide({"roc_auc": 0.95}, THRESHOLDS, "roc_auc", champion=None)
    assert decision.reasons == ("f1 was not measured",)
