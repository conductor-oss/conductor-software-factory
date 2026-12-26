--------------------------- MODULE Verification ---------------------------
EXTENDS Naturals, Observations
CONSTANT Mutant
VARIABLE event

\* Each event is an observation from the production policy, including its
\* answer for a retry on a changed tree, a changed selector or a grant.
Init == event = <<>>
Next == event' \in Rows
Outcome == event[1]
Blocked == Outcome \notin {"PASS", "ASSERTION_FAILED"}
Owners == [PASS |-> "reviewer", ASSERTION_FAILED |-> "implementer",
           INVALID_CHECK |-> "check author", DEPENDENCY_BLOCKED |-> "harness",
           PERMISSION_BLOCKED |-> "permission system", INFRA_FAILURE |-> "harness",
           UNRESOLVED |-> "architect"]
NoRepairWithoutEvidence ==
  event = <<>> \/ ((event[5] \/ Mutant = 1) = (Outcome = "ASSERTION_FAILED"))
NoFalseGreen ==
  event = <<>> \/ ((event[6] \/ Mutant = 2) = (Outcome = "PASS" /\ event[2]))
CorrectFailureOwnership ==
  event = <<>> \/ (IF Mutant = 3 THEN "implementer" ELSE event[7]) = Owners[Outcome]
NoUnchangedRetry ==
  event = <<>> \/ ((event[8] /\ Mutant # 4) =
    (Outcome \in {"INVALID_CHECK", "PERMISSION_BLOCKED"} /\ event[3] = "same" /\ ~event[4]))
PreserveCompletedWork ==
  event = <<>> \/ ((event[9] /\ Mutant # 5) = Blocked)
=============================================================================
