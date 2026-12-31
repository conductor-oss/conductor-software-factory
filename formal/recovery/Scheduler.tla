---------------------------- MODULE Scheduler ----------------------------
EXTENDS RecoveryPolicy
CONSTANT Fault
VARIABLES phase, evidence, key, tested, attempts, issued, sibling, consumer
vars == <<phase, evidence, key, tested, attempts, issued, sibling, consumer>>

\* Each key denotes a distinct effective input to the same obligation.  A return
\* to a previous version has the previous key.  Three is a model size only.
Keys == 1..3
Good == Event({"PASS"}, TRUE, FALSE, TRUE)
Bug == Event({"ASSERTION_FAILED"}, FALSE, TRUE, TRUE)
Events == {Good, Bug, Event({"ASSERTION_FAILED"}, FALSE, FALSE, TRUE),
           Event({"ASSERTION_FAILED","DEPENDENCY_BLOCKED"}, FALSE, FALSE, TRUE),
           Event({"UNRESOLVED"}, FALSE, FALSE, TRUE),
           Event({"PERMISSION_BLOCKED"}, FALSE, FALSE, TRUE)}

\* A -> C.  B is independent of A and C. Only A needs recovery in this model.
\* A's original implementation and first test were already issued.
Init ==
    /\ phase = "decide" /\ evidence \in Events
    /\ key = 1 /\ tested = {1}
    /\ attempts = 1 /\ issued = {}
    /\ sibling = "ready" /\ consumer = "pending"

Target ==
    CASE Fault = "releaseOnExit" /\ ~evidence.again -> "accepted"
      [] Decide(evidence, FALSE) = {"accepted"} -> "accepted"
      [] Decide(evidence, key \in issued) = {"implementer"} -> "repair"
      [] OTHER -> "recover"

Dispatch ==
    /\ phase = "decide"
    /\ phase' = Target
    /\ issued' = IF Target = "repair" THEN issued \cup {key} ELSE issued
    /\ attempts' = IF Target # "repair" THEN attempts
                    ELSE IF Fault = "reset" THEN 1 ELSE attempts + 1
    /\ UNCHANGED <<key, tested, evidence, sibling, consumer>>

\* The owner is outside this scheduler. A response either has no material
\* effect, revisits a tested version, or authorizes one check of a new key.
\* Until a response arrives the owner may remain pending. A hold can wake
\* on a later external change. The scheduler cannot generate that change.
Resolve(k) ==
    /\ phase \in {"recover", "repair"}
    /\ phase' = IF k \in tested /\ Fault # "retest" THEN "held" ELSE "check"
    /\ key' = k
    /\ UNCHANGED <<tested, attempts, issued, evidence, sibling, consumer>>

Wake(k) ==
    /\ phase = "held" /\ k \notin tested /\ Fault # "ignoreRecovery"
    /\ phase' = "check" /\ key' = k
    /\ UNCHANGED <<tested, attempts, issued, evidence, sibling, consumer>>

Observe ==
    /\ phase = "check"
    /\ evidence' \in Events
    /\ tested' = tested \cup {key}
    /\ phase' = "decide"
    /\ UNCHANGED <<key, attempts, issued, sibling, consumer>>

\* A duplicate completion of an old dispatch or a restart changes nothing.
\* Credit for an attempt is persistent, even across an outer revision.
Replay ==
    /\ phase = "repair"
    /\ attempts' = IF Fault = "redeliver" THEN attempts + 1 ELSE attempts
    /\ UNCHANGED <<phase, evidence, key, tested, issued, sibling, consumer>>

B ==
    /\ sibling = "ready"
    /\ (Fault # "barrier" \/ phase = "accepted")
    /\ sibling' = "complete"
    /\ UNCHANGED <<phase, evidence, key, tested, attempts, issued, consumer>>
C ==
    /\ consumer = "pending"
    /\ (phase = "accepted" \/ (Fault = "leak" /\ phase = "recover"))
    /\ consumer' = "complete"
    /\ UNCHANGED <<phase, evidence, key, tested, attempts, issued, sibling>>

Step == Dispatch \/ Observe \/ (\E k \in Keys : Resolve(k))
Next == Step \/ B \/ C \/ Replay \/ (\E k \in Keys : Wake(k)) \/ UNCHANGED vars
Spec == Init /\ [][Next]_vars /\ WF_vars(Step) /\ WF_vars(B) /\ WF_vars(C)

AttemptAccounting == attempts = 1 + Cardinality(issued)
ChangedBeforeRerun == phase = "check" => key \notin tested
OnlyAuthorizedEdit == phase = "repair" => MayRepair(evidence)
GreenOnly == phase = "accepted" => MayRelease(evidence) /\ key \in tested
DependencySafety == consumer = "complete" => phase = "accepted"
NoGlobalBarrier == sibling = "ready" => ENABLED B
LocalRecovery == phase = "recover" => ~MayRepair(evidence) /\ ~MayRelease(evidence)
CanResume == phase = "held" => \A k \in Keys \ tested : ENABLED Wake(k)

\* Under eventual owner responses, finite effective inputs imply quiescence.
\* A hold preserves the unmet obligation. It never counts as delivery.
Quiescence == <>[](phase \in {"held","accepted"})
SiblingProgress == <>(sibling = "complete")
ConsumerProgress == (phase = "accepted") ~> (consumer = "complete")
RecoveredPass == (phase = "decide" /\ evidence = Good) ~> (phase = "accepted")
=============================================================================
