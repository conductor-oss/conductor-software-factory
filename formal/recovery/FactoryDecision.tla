--------------------------- MODULE FactoryDecision ---------------------------
EXTENDS FiniteSets, Naturals
CONSTANT Fault
VARIABLE x

\* One required observation after collecting all its receipts. Chore has
\* distinct modes for an exact command and an assisted assignment.
Profiles == {"build", "qa", "product", "review", "exact", "chore"}
Observations == {"proved", "mismatch", "prerequisite", "gap", "conflict", "stale"}
Gates == {"cancel", "unknownEffect", "access", "budget"}
Inputs == [flow : Profiles, observation : Observations,
           history : {"fresh", "attempted", "diagnosed"}, gates : SUBSET Gates]

\* These are proposals for the next action. None itself dispatches work,
\* approves publication, grants access or closes the whole run.
Mismatch(r) ==
    CASE Fault = "editAll" -> "repair"
      [] r.flow = "qa" -> "finding"
      [] r.flow = "review" -> "draftFinding"
      [] r.flow = "exact" -> "commandFailed"
      [] r.flow = "chore" -> "reportUnfinished"
      [] r.history = "diagnosed" -> "hold"
      [] r.history = "attempted" /\ Fault # "reset" -> "diagnose"
      [] r.flow = "product" -> "reviseArtifact"
      [] OTHER -> "repair"

\* A fresh gap allows one scoped diagnosis unless the request was an exact
\* command. Exhausted evidence work goes to the owning workflow's gap policy.
Gap(r) == IF r.flow = "exact" THEN "recordGap"
          ELSE IF r.history # "diagnosed" THEN "diagnose"
          ELSE IF r.flow \in {"qa", "chore"} THEN "recordGap" ELSE "hold"

Intent(r) ==
    CASE r.observation = "proved" -> "satisfied"
      [] r.observation = "mismatch" -> Mismatch(r)
      [] r.observation = "conflict" -> "quarantine"
      [] r.observation = "stale" -> "refreshEvidence"
      [] r.observation = "prerequisite" ->
          IF Fault = "missingTool" THEN "repair"
          ELSE IF r.history = "fresh" THEN "recover" ELSE "hold"
      [] OTHER -> IF Fault = "skipPass" THEN "satisfied" ELSE Gap(r)

Paid == {"repair", "reviseArtifact", "diagnose"}
Work == Paid \cup {"refreshEvidence", "recover"}
\* Gates apply to the contemplated action. An outstanding effect always
\* needs accounting, even if the run has since been cancelled.
Choices(r) ==
    LET a == Intent(r)
        uncertain == "unknownEffect" \in r.gates
        cancelled == "cancel" \in r.gates
        open == ~uncertain /\ ~cancelled
        access == a \in Work /\ "access" \in r.gates
        funds == a \in Paid /\ "budget" \in r.gates
    IN  (IF uncertain THEN {"reconcileOnly"} ELSE {})
    \cup (IF ~uncertain /\ cancelled THEN {"stop"} ELSE {})
    \cup (IF open /\ access THEN {"awaitAccess"} ELSE {})
    \cup (IF open /\ ~access /\ funds THEN {"awaitBudget"} ELSE {})
    \cup (IF open /\ ~access /\ ~funds THEN {a} ELSE {})
    \cup (IF Fault = "overlap" /\ open /\ access /\ funds THEN {"awaitBudget"} ELSE {})
    \cup (IF Fault = "lostReply" /\ uncertain THEN {a} ELSE {})
    \cup (IF Fault = "freeRetry" /\ open /\ funds THEN {a} ELSE {})

Init == x \in Inputs
Next == UNCHANGED x
OneDecision == Cardinality(Choices(x)) = 1
UnknownIsNotRetry == "unknownEffect" \in x.gates => Choices(x) = {"reconcileOnly"}
CancellationWins == "cancel" \in x.gates /\ "unknownEffect" \notin x.gates => Choices(x) = {"stop"}
Gated == /\ "access" \in x.gates => Choices(x) \cap Work = {}
         /\ "budget" \in x.gates => Choices(x) \cap Paid = {}
EvidenceRequired == "satisfied" \in Choices(x) => x.observation = "proved"
OnlyObservedDefects == Choices(x) \cap {"repair","reviseArtifact"} # {} => x.observation = "mismatch"
Authority == /\ "repair" \in Choices(x) => x.flow = "build"
             /\ "reviseArtifact" \in Choices(x) => x.flow = "product"
             /\ x.flow = "exact" => Choices(x) \cap Paid = {}
NoRepeat == /\ x.history # "fresh" => Choices(x) \cap {"repair","reviseArtifact","recover"} = {}
            /\ x.history = "diagnosed" => "diagnose" \notin Choices(x)
\* Positive checks catch a policy that satisfies safety by always holding.
UsefulWork ==
    /\ x.gates = {} /\ x.observation = "proved" => Choices(x) = {"satisfied"}
    /\ x.gates = {} /\ x.observation = "stale" => Choices(x) = {"refreshEvidence"}
    /\ x.gates = {} /\ x.history = "fresh" /\ x.observation = "prerequisite" =>
        Choices(x) = {"recover"}
    /\ x.gates = {} /\ x.history = "fresh" /\ x.observation = "mismatch" =>
        <<x.flow, Choices(x)>> \in {<<"build", {"repair"}>>, <<"qa", {"finding"}>>,
            <<"product", {"reviseArtifact"}>>, <<"review", {"draftFinding"}>>,
            <<"exact", {"commandFailed"}>>, <<"chore", {"reportUnfinished"}>>}
=============================================================================
