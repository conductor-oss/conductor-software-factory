"""The stages: pure functions from Polars frames to Polars frames, in the order the workflow runs them."""

from pipeline.stages.extract import extract
from pipeline.stages.load import load
from pipeline.stages.transform import transform
from pipeline.stages.validate import validate

__all__ = ["extract", "load", "transform", "validate"]
