---------------------------- MODULE QAExecution ----------------------------
EXTENDS QAPolicy
CONSTANT Fault
VARIABLES builds, slots
vars == <<builds, slots>>

\* Two independent execution keys for one prepared snapshot. A key includes
\* the version. A different version may finish before its predecessor.
Keys == {1, 2}
Callers == {"tester", "harness"}
Envelopes == [kind : {"pass", "assertion", "blocked", "untyped"},
              code : {0, 1, 69, 127}, bound : BOOLEAN, finished : BOOLEAN]
Decode(e) == CASE Fault = "exitOnly" /\ e.code = 1 -> "assertion"
               [] Fault = "ignoreBinding" /\ e.code = 0 -> "pass"
               [] Fault = "loseAssertion" /\ e.kind = "assertion" -> "unknown"
               [] OTHER -> Normalize(e)
Outcomes == {Decode(e) : e \in Envelopes}
Empty == [owner |-> "", starts |-> 0, log |-> <<>>]
Init == /\ builds = 0
        /\ slots = [k \in Keys |-> Empty]

\* Only key 1 has a predeclared confirmation policy. The execution slot
\* for a confirmation is distinct from the primary, and both keep receipts.
Confirm(k, s) == k = 1 /\ Len(s.log) = 1 /\ s.log[1].outcome = "assertion"
Needed(k, s) == Len(s.log) = 0 \/ Confirm(k, s)
Ready(k) ==
    /\ builds = 1
    /\ (slots[k].owner = "" \/ Fault = "race")
    /\ (Needed(k, slots[k]) \/ (Fault = "repeat" /\ slots[k].starts = 1))
    /\ (Fault # "barrier" \/ k = 1 \/ ~Needed(1, slots[1]))

Prepare == /\ builds = 0 \/ (Fault = "rebuild" /\ builds = 1)
           /\ builds' = builds + 1
           /\ UNCHANGED slots

Claim(k, who) ==
    /\ Ready(k)
    /\ slots' = [slots EXCEPT ![k].owner = who, ![k].starts = @ + 1]
    /\ UNCHANGED builds

\* The claim survives redelivery. If the worker disappears, recover the
\* durable result, or record unknown. Loss never proves the test passed.
Record(k, outcome) ==
    LET s == slots[k]
        entry == [key |-> IF Fault = "stale" THEN 3-k ELSE k, outcome |-> outcome]
    IN /\ s.owner # ""
       /\ slots' = [slots EXCEPT ![k].owner = "",
                       ![k].log = IF Fault = "overwrite" THEN <<entry>> ELSE Append(@, entry)]
       /\ UNCHANGED builds

Finished == \A k \in Keys : slots[k].owner = "" /\ ~Needed(k, slots[k])
Next == Prepare
     \/ (\E k \in Keys, who \in Callers : Claim(k, who))
     \/ (\E k \in Keys, r \in Outcomes : Record(k, r))
     \/ (Finished /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

TypedEvidence == builds = 1 => \A e \in Envelopes :
    /\ (Decode(e) = "pass") =
        (e = [kind |-> "pass", code |-> 0, bound |-> TRUE, finished |-> TRUE])
    /\ (Decode(e) = "assertion") =
        (e = [kind |-> "assertion", code |-> 1, bound |-> TRUE, finished |-> TRUE])
OnePreparation == builds \in 0..1 /\ (builds = 0 => slots = [k \in Keys |-> Empty])
OneOwner == \A k \in Keys :
    LET s == slots[k] IN s.starts = Len(s.log) + (IF s.owner = "" THEN 0 ELSE 1)
OnlyAuthorizedRepeat == \A k \in Keys :
    LET s == slots[k] IN s.starts <= 2 /\
        (s.starts = 2 => (k = 1 /\ Len(s.log) > 0 /\ s.log[1].outcome = "assertion"))
ExactVersion == \A k \in Keys : \A i \in DOMAIN slots[k].log : slots[k].log[i].key = k
IndependentReady == \A k \in Keys :
    (builds = 1 /\ slots[k].owner = "" /\ Needed(k, slots[k])) => Ready(k)
ConfirmationPreservesFailure == \A k \in Keys :
    LET log == slots[k].log
        evidence == [i \in DOMAIN log |-> log[i].outcome]
    IN Len(log) = 2 => Fact(evidence) =
        CASE log[2].outcome = "pass" -> "intermittent"
          [] log[2].outcome = "unknown" -> "partial"
          [] OTHER -> "confirmed"
Progress == <>Finished
=============================================================================
