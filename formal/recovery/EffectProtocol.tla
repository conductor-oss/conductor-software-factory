--------------------------- MODULE EffectProtocol ---------------------------
EXTENDS Naturals
CONSTANT Fault
\* One authorized, non-idempotent action. The ledger key is fixed even if
\* a new worker takes over. Reality is hidden from the decision until a
\* receipt or an authoritative reconciliation is available.
VARIABLES phase, fence, validity, other, funds, sends, reality, violation
vars == <<phase, fence, validity, other, funds, sends, reality, violation>>

Finished == {"published", "recordOnly", "withdrawn", "refused"}
Active == phase \notin Finished
Valid == validity = "current"
Init ==
    /\ phase = "open" /\ fence = 1 /\ validity = "current"
    /\ other \in 0..1 /\ funds = "free" /\ sends = 0
    /\ reality = "unissued" /\ violation = "none"

\* One remaining budget unit. Another assignment may already own it.
Reserve ==
    /\ phase = "open" /\ Valid /\ (other = 0 \/ Fault = "overspend")
    /\ phase' = "reserved" /\ funds' = "reserved"
    /\ UNCHANGED <<other, fence, validity, sends, reality, violation>>
ReleaseOther ==
    /\ other = 1 /\ other' = 0
    /\ UNCHANGED <<phase, fence, validity, funds, sends, reality, violation>>

\* Dispatch linearizes at the durable send claim. A crash after this point
\* cannot distinguish "provider applied" from "request never arrived".
Send(by) ==
    /\ phase = "reserved" /\ (by = fence \/ Fault = "oldWorker")
    /\ (Valid \/ Fault = "staleSend")
    /\ sends' = sends + 1 /\ phase' = "inFlight"
    /\ reality' \in {"applied", "absent"}
    /\ violation' = IF by # fence THEN "lease" ELSE IF ~Valid THEN "authority" ELSE violation
    /\ UNCHANGED <<fence, validity, other, funds>>

Withdraw ==
    /\ ~Valid /\ phase \in {"open","reserved"}
    /\ phase' = "withdrawn" /\ funds' = "free"
    /\ UNCHANGED <<fence, validity, other, sends, reality, violation>>
Invalidate ==
    /\ Active /\ Valid /\ validity' \in {"headChanged","revoked","cancelled"}
    /\ UNCHANGED <<phase, fence, other, funds, sends, reality, violation>>
Restart ==
    /\ Active /\ fence = 1 /\ fence' = 2
    /\ phase' = IF phase = "inFlight" THEN "unknown" ELSE phase
    /\ UNCHANGED <<validity, other, funds, sends, reality, violation>>
LoseReply ==
    /\ phase = "inFlight" /\ phase' = "unknown"
    /\ UNCHANGED <<fence, validity, other, funds, sends, reality, violation>>

\* No authorized lookup or an inconclusive answer. No further paid work.
Park ==
    /\ phase = "unknown" /\ phase' = "held"
    /\ funds' = IF Fault = "refundUnknown" THEN "free" ELSE funds
    /\ UNCHANGED <<fence, validity, other, sends, reality, violation>>
BlindRetry ==
    /\ Fault = "resend" /\ phase = "unknown" /\ Valid /\ sends = 1
    /\ phase' = "reserved"
    /\ UNCHANGED <<fence, validity, other, funds, sends, reality, violation>>

\* Definitive provider evidence can arrive even after cancellation or a
\* hold. "absent" means the provider proves nonexecution and no charge.
Receipt ==
    /\ phase \in {"inFlight","unknown","held"}
    /\ phase' = IF reality = "applied" \/ Fault = "invent" THEN "confirmed" ELSE "refused"
    /\ funds' = IF reality = "applied" THEN "spent" ELSE "free"
    /\ UNCHANGED <<fence, validity, other, sends, reality, violation>>
Project ==
    /\ phase = "confirmed"
    /\ phase' = IF Valid \/ Fault = "publishStale" THEN "published" ELSE "recordOnly"
    /\ UNCHANGED <<fence, validity, other, funds, sends, reality, violation>>

Drive == Reserve \/ Send(fence) \/ Withdraw \/ Project \/ Park \/
         (phase = "inFlight" /\ (Receipt \/ LoseReply))
Next == Drive \/ Restart \/ ReleaseOther \/ Invalidate \/ Receipt \/ BlindRetry \/
        (\E by \in 1..fence : Send(by)) \/ UNCHANGED vars
Spec == Init /\ [][Next]_vars /\ WF_vars(Drive)

UniqueSend == sends <= 1
CurrentOwner == violation # "lease"
AuthorityAtSend == violation # "authority"
WithinBudget == other + (IF funds = "free" THEN 0 ELSE 1) <= 1
RetainExposure == phase \in {"reserved","inFlight","unknown","held"} => funds = "reserved"
Truthful == /\ phase \in {"confirmed","published","recordOnly"} =>
               (reality = "applied" /\ funds = "spent" /\ sends = 1)
            /\ phase = "refused" => (reality = "absent" /\ funds = "free")
            /\ phase = "withdrawn" => (sends = 0 /\ funds = "free")
CurrentPublication == phase = "published" => Valid
LateEvidenceWorks == phase = "held" => ENABLED Receipt
\* Holding with no available unit or no definitive remote evidence is safe.
\* We assume neither that the sibling finishes nor that an answer arrives.
Quiescent == <>[](~Active \/ phase = "held" \/ (phase = "open" /\ other = 1 /\ Valid))
Progress == (phase = "open" /\ other = 0 /\ Valid) ~> (sends = 1 \/ ~Valid)
SealCurrent == (phase = "confirmed" /\ Valid) ~> (phase = "published" \/ ~Valid)
=============================================================================
