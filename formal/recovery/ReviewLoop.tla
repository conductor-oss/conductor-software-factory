---------------------------- MODULE ReviewLoop ----------------------------
EXTENDS Naturals, FiniteSets
CONSTANT Fault

\* One unresolved finding at a time. A and B are stable obligations, each
\* with one defect identity. The reviewer's language and revision ID can
\* change freely. Claims are shared with local repair, including on restart.
VARIABLES world, phase, issue, confirmed, used, actions, reviews, resolved, woke
vars == <<world, phase, issue, confirmed, used, actions, reviews, resolved, woke>>

Init ==
    /\ world \in {"open", "stuck", "cycle", "fixed", "unproven", "external"}
    /\ phase = "review" /\ issue = "none" /\ confirmed = FALSE
    /\ used = {} /\ actions = 0 /\ reviews = 0 /\ resolved = 0 /\ woke = FALSE

\* Review is reachable initially or after a verified resolution. A finding
\* can lack a witness. Only the harness can confirm the reported mismatch.
Reports ==
    CASE world = "open" -> {"A", "B", "none"}
      [] world = "cycle" /\ reviews = 1 -> {"B"}
      [] world \in {"fixed", "external"} /\ resolved > 0 -> {"none"}
      [] OTHER -> {"A"}
Review ==
    /\ phase = "review"
    /\ issue' \in Reports
    /\ confirmed' \in (IF issue' = "none" \/ world = "unproven" THEN {FALSE}
                        ELSE IF world = "open" THEN BOOLEAN ELSE {TRUE})
    /\ phase' = IF issue' = "none" THEN "handoff" ELSE "route"
    /\ reviews' = reviews + 1
    /\ UNCHANGED <<world, used, actions, resolved, woke>>

\* Project one unchanged set of defects. No reset on a new revision, a new
\* actor, a differently worded report, or an intervening finding.
NextAction ==
    IF (confirmed \/ Fault = "takeWord") /\
       (<<issue, "repair">> \notin used \/ Fault = "repeat" \/
        (Fault = "lastOnly" /\ world = "cycle" /\ reviews = 3))
    THEN "repair"
    ELSE IF <<issue, "diagnose">> \notin used THEN "diagnose"
    ELSE "hold"
Assign ==
    /\ phase = "route"
    /\ LET act == NextAction
           paid == act # "hold"
       IN /\ phase' = CASE paid -> "verify"
                        [] Fault = "emptyRound" -> "review"
                        [] Fault = "waive" -> "handoff"
                        [] OTHER -> "held"
          /\ used' = IF paid THEN used \cup {<<issue, act>>} ELSE used
          /\ actions' = IF paid THEN actions + 1 ELSE actions
    /\ UNCHANGED <<world, issue, confirmed, reviews, resolved, woke>>

\* A verified resolution means current evidence for the original obligation.
\* No change or a failed recheck retains the finding. A new observation can
\* substantiate a previously unproven claim without another full review.
Results ==
    CASE world = "open" -> {"pass", "fail", "gap"}
      [] world = "unproven" -> {"gap"}
      [] world = "fixed" \/ woke \/ (world = "cycle" /\ reviews < 3) -> {"pass"}
      [] OTHER -> {"fail"}
Verify ==
    /\ phase = "verify"
    /\ \E r \in Results :
         /\ phase' = IF r = "pass" THEN "review" ELSE "route"
         /\ issue' = IF r = "pass" THEN "none" ELSE issue
         /\ confirmed' = (r = "fail")
         /\ resolved' = IF r = "pass" THEN resolved + 1 ELSE resolved
    /\ UNCHANGED <<world, used, actions, reviews, woke>>

\* A single externally verified change is sufficient to exercise resumption.
Wake ==
    /\ phase = "held" /\ ~woke /\ world \in {"open", "external"}
    /\ phase' = "verify" /\ woke' = TRUE
    /\ UNCHANGED <<world, issue, confirmed, used, actions, reviews, resolved>>
Restart ==
    /\ used' = IF Fault = "forget" THEN {} ELSE used
    /\ UNCHANGED <<world, phase, issue, confirmed, actions, reviews, resolved, woke>>

Step == Review \/ Assign \/ Verify
Next == Step \/ Wake \/ Restart
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)
             /\ (world = "external" => WF_vars(Wake))

UniqueActions == actions = Cardinality(used)
ReviewNeedsProgress == reviews <= 1 + resolved
NoUnprovenRepair == world = "unproven" => <<"A", "repair">> \notin used
NoSilentWaiver == phase = "handoff" => issue = "none"
HeldAfterDiagnosis == phase = "held" => <<issue, "diagnose">> \in used
Settles == <>[](phase \in {"held", "handoff"})
PersistentStops == (world = "stuck") ~> (phase = "held" /\ actions = 2 /\ reviews = 1)
CycleStops == (world = "cycle") ~> (phase = "held" /\ actions = 3 /\ reviews = 3)
UnsupportedStops == (world = "unproven") ~> (phase = "held" /\ actions = 1)
FixShips == (world = "fixed") ~> (phase = "handoff" /\ actions = 1 /\ reviews = 2)
ChangeResumes == (world = "external") ~> (phase = "handoff" /\ woke /\ actions = 2)
=============================================================================
