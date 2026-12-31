-------------------------- MODULE RecoveryPolicy --------------------------
EXTENDS Naturals, FiniteSets

\* Inputs are sealed results, including a synthetic UNRESOLVED for each gap.
\* Action names describe where work goes. "accepted" is a dependency release.
Owner == [INVALID_CHECK |-> "check author", DEPENDENCY_BLOCKED |-> "harness",
          PERMISSION_BLOCKED |-> "permission system", INFRA_FAILURE |-> "harness",
          UNRESOLVED |-> "architect"]
Outcomes == DOMAIN Owner \cup {"PASS", "ASSERTION_FAILED"}
Blockers(rows) == rows \cap DOMAIN Owner
Owners(rows) == {Owner[r] : r \in Blockers(rows)}

Event(rows, accepted, again, done) ==
    [rows |-> rows, accepted |-> accepted, again |-> again, done |-> done]

\* Collect every blocker first. Keep the actual IDs and sibling evidence
\* outside this projection. A contradictory release cannot grant a retry.
Route(e) ==
    CASE Blockers(e.rows) # {} -> Owners(e.rows)
      [] ~e.done \/ e.rows = {} \/ e.accepted = e.again -> {"architect"}
      [] e.accepted /\ e.rows = {"PASS"} -> {"accepted"}
      [] e.again /\ "ASSERTION_FAILED" \in e.rows -> {"implementer"}
      [] OTHER -> {"architect"}

\* Both models and the historical comparison use this same authorization.
\* A retry key identifies the substantive inputs and unresolved obligation.
\* An already issued action is joined or reported stalled, never spent twice.
Decide(e, seen) == IF seen THEN {"hold"} ELSE Route(e)
Legacy(e) == IF e.accepted THEN {"accepted"} ELSE {"implementer"}

\* Independent contract for checking a transition, including positive cases.
MayRepair(e) ==
    /\ e.again /\ ~e.accepted /\ e.done
    /\ "ASSERTION_FAILED" \in e.rows
    /\ e.rows \subseteq {"PASS", "ASSERTION_FAILED"}
MayRelease(e) == e.done /\ e.accepted /\ ~e.again /\ e.rows = {"PASS"}
=============================================================================
