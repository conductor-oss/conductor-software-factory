"""The stages, in the order the workflow runs them: prepare, features, train, evaluate, gate, predict.

Each is imported from its own module (``from mlpipeline.stages.gate import decide``): the gate needs no model
library, so importing it loads none.
"""
