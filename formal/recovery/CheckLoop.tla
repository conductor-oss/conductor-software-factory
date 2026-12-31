------------------------------ MODULE CheckLoop ------------------------------
EXTENDS CheckEvidence, FiniteSets

\* Two required targets, one completed work report, funding and access.
\* obs is the pair of runner receipts. A new checkout can change the results
\* but its identity never appears in the authorization for a paid action.
VARIABLES world, phase, source, issued, charges, signal
vars == <<world, phase, source, issued, charges, signal, obs>>

Good == [binding |-> "current", phase |-> "body", ran |-> TRUE,
         comparison |-> "equal", exit |-> 0, mention |-> FALSE]
Bad == [Good EXCEPT !.comparison = "different", !.exit = 1]
Offline == [Bad EXCEPT !.phase = "setup", !.ran = FALSE, !.mention = TRUE]
Skipped == [Good EXCEPT !.ran = FALSE, !.comparison = "skip"]
Stale == [Good EXCEPT !.binding = "stale"]
Green == <<Good, Good>>
Red == <<Bad, Bad>>
Partial == <<Good, Bad>>
Outage == <<Good, Offline>>
Mixed == <<Skipped, Bad>>
Unverified == <<Stale, Stale>>

\* Only the runner supplies observations. In "open", a changed candidate may
\* reproduce the same defect. The other two worlds describe sufficient
\* conditions for closure under fair scheduling, never a limit on attempts.
Possible ==
    CASE world = "correctable" -> {<<Red, Partial, Green>>[source + 1]}
      [] world = "outage" -> IF signal = "used" THEN {Green} ELSE {Outage}
      [] OTHER -> {Green, Red, Partial, Outage, Mixed}

Init ==
    /\ world \in {"open", "correctable", "outage"}
    /\ phase = "check" /\ source = 0 /\ signal = "quiet"
    /\ issued = {} /\ charges = 0 /\ obs = Unverified

Run ==
    /\ phase = "check"
    /\ obs' \in Possible /\ phase' = "route"
    /\ UNCHANGED <<world, source, issued, charges, signal>>

\* Fixed requirements and one possible defect per target. A smaller failing
\* set can authorize focused work. Returning to an old set reuses its claim.
Remaining == {i \in 1..2 : Judge(obs[i]) # "pass"}
Gap == {i \in 1..2 : Judge(obs[i]) = "recover"}
Key(role) == <<role, Remaining>>
Route ==
    IF Remaining = {} THEN "accepted"
    ELSE IF obs = Outage \/ Fault = "park" THEN "held"
    ELSE IF (Gap = {} \/ Fault = "ignoreGap") /\
            (Key("repair") \notin issued \/ (Fault = "tree" /\ source # 0))
         THEN "repair"
    ELSE IF Key("diagnose") \notin issued THEN "diagnose"
    ELSE "held"

Assign ==
    /\ phase = "route"
    /\ LET act == IF Fault = "drop" /\ obs = Red THEN "lost" ELSE Route
           paid == act \in {"repair", "diagnose"}
       IN /\ phase' = act
          /\ issued' = IF paid THEN issued \cup {Key(act)} ELSE issued
          /\ charges' = IF paid THEN charges + 1 ELSE charges
    /\ UNCHANGED <<world, source, signal, obs>>

\* No edit goes back to routing with the same evidence. Every changed input
\* must earn fresh evidence, even if the actor claimed success.
Respond ==
    /\ phase \in {"repair", "diagnose"}
    /\ source' \in (IF world = "correctable" THEN {source + 1} ELSE {0, 1})
    /\ IF source' = source
       THEN /\ phase' = "route" /\ obs' = obs
       ELSE /\ phase' = IF Fault = "trustReport" THEN "accepted" ELSE "check"
            /\ obs' = Unverified
    /\ UNCHANGED <<world, issued, charges, signal>>

\* A verified readiness transition survives callbacks. No file must change.
Restore ==
    /\ phase = "held" /\ signal = "quiet"
    /\ signal' = "ready"
    /\ UNCHANGED <<world, phase, source, issued, charges, obs>>
Wake ==
    /\ phase = "held" /\ signal = "ready" /\ Fault # "missWake"
    /\ phase' = "check" /\ signal' = "used" /\ obs' = Unverified
    /\ UNCHANGED <<world, source, issued, charges>>

\* One external change, either a recovery or invalidation before handoff.
Invalidate ==
    /\ world = "open" /\ phase = "accepted" /\ signal = "quiet"
    /\ signal' = "used" /\ obs' = Unverified
    /\ phase' = IF Fault = "publishStale" THEN "handoff" ELSE "check"
    /\ UNCHANGED <<world, source, issued, charges>>
Handoff ==
    /\ phase = "accepted" /\ phase' = "handoff"
    /\ UNCHANGED <<world, source, issued, charges, signal, obs>>

Step == Run \/ Assign \/ Respond \/ Wake \/ Handoff
Next == Step \/ Restore \/ Invalidate \/ UNCHANGED vars
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)
             /\ (world = "outage" => WF_vars(Restore))

Accounted == phase \in {"check", "route", "repair", "diagnose", "held", "accepted", "handoff"}
NoRepeatSpend == charges = Cardinality(issued)
RepairHasWitness == phase = "repair" => obs \in {Red, Partial}
FirstRepairRequired == phase \in {"diagnose", "held"} /\ obs \in {Red, Partial}
                       => Key("repair") \in issued
NoSilentHold == phase = "held" => obs = Outage \/ Key("diagnose") \in issued
HandoffHasProof == phase \in {"accepted", "handoff"} => obs = Green
WakeEnabled == phase = "held" /\ signal = "ready" => ENABLED Wake
FailureAssigned == (phase = "route" /\ obs # Green) ~> (phase \in {"repair", "diagnose", "held"})
ChangedGetsChecked == (phase = "check") ~> (phase = "route")
RecoveryRechecks == (phase = "held" /\ signal = "ready") ~> (phase = "check")
Settles == <>[](phase \in {"held", "handoff"})
CorrectableCloses == (world = "correctable") ~> (phase = "handoff" /\ charges = 2)
RestoredCloses == (world = "outage") ~> (phase = "handoff" /\ charges = 0)
=============================================================================
