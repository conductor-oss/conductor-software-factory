---------------------------- MODULE QAObserved ----------------------------
EXTENDS QAPolicy
CONSTANTS Count, Missing
VARIABLE observed
Init == observed = [i \in 1..Count |-> IF i \in Missing THEN "gap" ELSE "passed"]
Next == UNCHANGED observed
ObservedPass == Verdict(FALSE, observed) = "QA_PASSED"
=============================================================================
