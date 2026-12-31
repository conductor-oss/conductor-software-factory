---------------------------- MODULE ReceiptFold ----------------------------
EXTENDS FiniteSets, Naturals
CONSTANT Fault
\* Two mandatory cases, one authorized attempt each, one candidate.
\* "old" and "untrusted" have plausible payloads but fail the envelope check.
Cases == {"A", "B"}
Values == {"pass", "fail", "gap"}
Valid == Cases \X Values
Events == Valid \cup {<<"old","pass">>, <<"untrusted","pass">>}

VARIABLES log, byCase
Init == /\ log = {} /\ byCase = [k \in Cases |-> {}]
Receive(e) ==
    /\ e \in Events
    /\ log' = log \cup {e}
    /\ byCase' =
        IF e \notin Valid
        THEN IF e[1] = Fault THEN [byCase EXCEPT !["A"] = @ \cup {"pass"}] ELSE byCase
        ELSE [byCase EXCEPT ![e[1]] =
                IF Fault = "lastWins" THEN {e[2]} ELSE @ \cup {e[2]}]
Next == \E e \in Events : Receive(e)

\* Independent batch interpretation of all arrivals, including duplicates.
Batch == [k \in Cases |-> {v \in Values : <<k,v>> \in log}]
Canonical == byCase = Batch
Disputed == {k \in Cases : Cardinality(byCase[k]) > 1}
Failed == {k \in Cases : byCase[k] = {"fail"}}
Missing == {k \in Cases : byCase[k] \in {{},{"gap"}}}
Credited == {k \in Cases : byCase[k] = {"pass"} \/
                         (Fault = "conflictPass" /\ "pass" \in byCase[k])}
Complete == IF Fault = "anyPass" THEN Credited # {} ELSE Credited = Cases
AllRequired == Complete <=> log \cap Valid = (Cases \X {"pass"})
Quarantine == Disputed \cap (Credited \cup Failed) = {}
NoLostCase == Cases = Credited \cup Disputed \cup Failed \cup Missing
NoLostFailure == \A k \in Cases : <<k,"fail">> \in log => k \in Failed \cup Disputed
=============================================================================
