----------------------------- MODULE Runtime -----------------------------
EXTENDS Naturals, Observations
CONSTANT Mutant
VARIABLES phase, remaining, safe, event
vars == <<phase, remaining, safe, event>>

\* A cycle starts a new measurement. Grant, search and supervisor events
\* can intervene between any two probes or before a retry.
Begin == /\ phase' = "waiting" /\ remaining' = 240
         /\ event' = <<"start">> /\ safe' = safe
Init == /\ phase = "waiting" /\ remaining = 240
        /\ event = <<"start">> /\ safe = TRUE

Observe(r) ==
  LET failed == r[2] \in {"crash", "signal", "spawn"}
      result == IF Mutant = 1 /\ r[2] = "clean" THEN "failed"
                ELSE IF Mutant = 2 /\ r[2] = "clean" THEN "ready"
                ELSE r[5]
  IN /\ phase = "waiting" /\ r[4] = (remaining = 1)
     /\ phase' = result
     /\ remaining' = remaining - 1
     /\ safe' = (safe /\ result = (IF failed THEN "failed"
                                   ELSE IF r[3] THEN "ready"
                                   ELSE IF remaining = 1 THEN "exhausted"
                                   ELSE "waiting"))

Other(r) ==
  /\ UNCHANGED <<phase, remaining>>
  /\ safe' = safe

Next == \/ (phase # "waiting" /\ Begin)
        \/ \E r \in Rows : /\ event' = r
                           /\ IF r[1] = "launch" THEN Observe(r) ELSE Other(r)

LaunchContract == safe /\ (phase = "waiting" => remaining > 0)

GrantContract ==
  IF event[1] # "grant" THEN TRUE ELSE
  LET missingCommand == event[2]
      authorized == event[3]
      attempted == event[4] \/ (Mutant = 3 /\ authorized)
      taught == event[5] \/ (Mutant = 4 /\ attempted)
  IN attempted = (missingCommand /\ authorized) /\ ~taught

DirectiveContract ==
  IF event[1] # "directive" THEN TRUE ELSE
  LET evidence == event[2]
      eligible == event[3]
      advisory == event[4]
      blocking == event[5]
      unsafe == event[6] \/ (Mutant = 5 /\ (advisory \/ blocking))
  IN advisory = evidence /\ blocking = eligible /\ ~unsafe

SearchContract ==
  IF event[1] # "search" THEN TRUE ELSE
  LET root == event[2]
      refused == event[3] /\ Mutant # 6
  IN root = refused
=========================================================================
