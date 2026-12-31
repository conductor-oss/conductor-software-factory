------------------------------ MODULE QAReport ------------------------------
EXTENDS QAPolicy
CONSTANT Fault
VARIABLES emptyDiff, raw, pending, rulings, reviewed, verdict, kept, learned, published
vars == <<emptyDiff, raw, pending, rulings, reviewed, verdict, kept, learned, published>>

\* A sealed plan. IDs 1 and 2 belong to one suite, even if a worker omitted
\* a required check. A missing receipt is different from an empty Git range.
IDs == DOMAIN raw
Samples == {"pass", "assertion", "mixed", "partial", "missing", "blocked",
            "unsupported", "contested"}
Sinks == {"workflow", "board", "console", "export", "report", "retrospective"}
Init ==
    /\ emptyDiff \in BOOLEAN
    /\ raw \in IF emptyDiff THEN {[k \in {} |-> "missing"]}
               ELSE [1..2 -> Samples] \cup {[k \in {} |-> "missing"]}
    /\ pending = {}
    /\ rulings = [k \in IDs |-> ""]
    /\ reviewed = [k \in {} |-> ""]
    /\ verdict = ""
    /\ kept = {} /\ learned = {} /\ published = [s \in {} |-> ""]

ReadEvidence(k) ==
    CASE raw[k] = "missing" -> <<>>
      [] raw[k] = "blocked" -> <<"unknown">>
      [] raw[k] = "pass" -> <<"pass">>
      [] raw[k] = "partial" -> <<"assertion", "unknown">>
      [] raw[k] = "mixed" -> <<"assertion", "pass">>
      [] OTHER -> <<"assertion">>

Ambiguous == {k \in IDs : raw[k] \in {"unsupported", "contested"}}
Bulk ==
    /\ verdict = "" /\ DOMAIN reviewed = {} /\ IDs # {}
    /\ pending' = IF Fault = "reviewAll" THEN IDs ELSE Ambiguous
    /\ reviewed' = [k \in IDs |->
         IF Fault = "dropFailure" /\ raw[k] = "assertion" THEN "gap"
         ELSE IF Fault = "hypothesis" /\ raw[k] = "unsupported" THEN "confirmed"
         ELSE IF k \in Ambiguous THEN "disputed" ELSE Fact(ReadEvidence(k))]
    /\ UNCHANGED <<emptyDiff, raw, rulings, verdict, kept, learned, published>>

\* "stands" requires independent contract support. A refutation requires a
\* replacement test before this obligation can pass, even on a green sibling.
Investigate(k, ruling) ==
    /\ k \in pending
    /\ ruling \in IF raw[k] = "unsupported" THEN {"unsure", "refuted"}
                  ELSE {"stands", "unsure", "refuted"}
    /\ pending' = pending \ {k}
    /\ rulings' = [rulings EXCEPT ![k] = ruling]
    /\ reviewed' = IF Fault = "lostID" THEN reviewed
       ELSE [reviewed EXCEPT ![IF Fault = "wrongID" /\ ruling # "unsure" THEN 3-k ELSE k] =
           CASE ruling = "stands" -> "confirmed"
             [] ruling = "refuted" -> "gap"
             [] OTHER -> "disputed"]
    /\ UNCHANGED <<emptyDiff, raw, verdict, kept, learned, published>>

VerifiedIDs == {k \in IDs : reviewed[k] \in Verified}
Complete == IDs # {} /\ VerifiedIDs = IDs
Snapshot(v) == [verdict |-> v, complete |-> emptyDiff \/ Complete \/ Fault = "premature",
                results |-> reviewed, decisions |-> rulings]
Publish ==
    /\ verdict = "" /\ DOMAIN reviewed = IDs /\ pending = {}
    /\ verdict' = CASE Fault = "anyPass" /\ (\E k \in IDs : reviewed[k] = "passed") -> "QA_PASSED"
                    [] Fault = "hide" /\ (\E k \in IDs : reviewed[k] = "confirmed") -> "QA_INCOMPLETE"
                    [] Fault = "empty" /\ IDs = {} -> "NO_CHANGES"
                    [] OTHER -> Verdict(emptyDiff, reviewed)
    /\ kept' = IF Fault = "keepOnlyPass" THEN {k \in IDs : reviewed[k] = "passed"}
               ELSE VerifiedIDs
    /\ learned' = IF Complete \/ Fault = "learnGap" THEN IDs ELSE {}
    /\ published' = [s \in Sinks |-> Snapshot(
           IF s = "console" /\ Fault = "split" THEN "QA_PASSED" ELSE verdict')]
    /\ UNCHANGED <<emptyDiff, raw, pending, rulings, reviewed>>

Done == verdict # ""
Next == Bulk
     \/ (\E k \in pending, r \in {"stands", "unsure", "refuted"} : Investigate(k, r))
     \/ Publish
     \/ (Done /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

OnlyAmbiguityInvestigated == pending \subseteq Ambiguous
RulingBoundToID == \A k \in DOMAIN reviewed :
    /\ (rulings[k] # "") = (k \in Ambiguous \ pending)
    /\ (rulings[k] = "stands" => reviewed[k] = "confirmed")
    /\ (rulings[k] = "refuted" => reviewed[k] = "gap")
    /\ (rulings[k] = "unsure" => reviewed[k] = "disputed")
NoInventedRequirement == \A k \in DOMAIN reviewed :
    raw[k] = "unsupported" => reviewed[k] \in {"gap", "disputed"}
ExactEvidence == \A k \in DOMAIN reviewed :
    CASE raw[k] = "pass" -> reviewed[k] = "passed"
      [] raw[k] = "assertion" -> reviewed[k] = "confirmed"
      [] raw[k] = "mixed" -> reviewed[k] = "intermittent"
      [] raw[k] = "partial" -> reviewed[k] = "partial"
      [] raw[k] \in {"blocked", "missing"} -> reviewed[k] = "gap"
      [] OTHER -> reviewed[k] \in {"confirmed", "disputed", "gap"}
NoFalsePass == Done => ((verdict = "QA_PASSED") =
    (IDs # {} /\ (\A k \in IDs : raw[k] = "pass")))
NoSilentLoss == Done => ((verdict = "QA_FINDINGS") =
    (\E k \in IDs : reviewed[k] \in {"confirmed", "intermittent", "partial", "disputed"}))
NoEmptyPass == Done => ((verdict = "NO_CHANGES") = emptyDiff /\
    (verdict = "QA_INCOMPLETE") = (~emptyDiff /\ (IDs = {} \/ (\E k \in IDs : reviewed[k] = "gap"))
                                  /\ ~(\E k \in IDs : reviewed[k] \in Failures)))
KeepReproducible == Done => kept = {k \in IDs : reviewed[k] \in {"passed", "confirmed", "intermittent"}}
NoUnverifiedLearning == learned # {} => Done /\ learned = IDs /\ (\A k \in IDs : reviewed[k] \notin Gaps)
ConsistentPublication == Done => DOMAIN reviewed = IDs /\ pending = {} /\
    DOMAIN published = Sinks /\ (\A s \in Sinks : published[s] = Snapshot(verdict))
CompleteCoverage == Done => published["workflow"].complete =
    (emptyDiff \/ (IDs # {} /\ (\A k \in IDs : reviewed[k] \notin Gaps)))
Progress == <>Done
=============================================================================
