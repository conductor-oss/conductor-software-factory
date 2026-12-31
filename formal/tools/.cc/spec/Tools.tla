----------------------------- MODULE Tools -----------------------------
EXTENDS Naturals
VARIABLES phase, authorized, present, failed, decision, denied, missing, assessment
vars == <<phase, authorized, present, failed, decision, denied, missing, assessment>>
Init == /\ phase = "start" /\ decision = ""
        /\ authorized = FALSE /\ present = FALSE /\ failed = FALSE /\ denied = FALSE /\ missing = FALSE /\ assessment = FALSE

\* A contender takes the package lock. A changed host/provider has no matching failure.
Probe(mode, grant, found, prior) ==
    /\ phase \in {"start", "retry"}
    /\ phase' = "probed" /\ authorized' = grant /\ present' = found /\ failed' = prior
    /\ decision' = IF ~grant THEN (IF mode = "grant" THEN "install" ELSE "refuse")
                   ELSE IF found THEN (IF mode = "stale" THEN "blocked" ELSE "ready")
                   ELSE IF prior THEN (IF mode = "repeat" THEN "install" ELSE "blocked")
                   ELSE IF mode = "skip" THEN "ready" ELSE "install"
    /\ UNCHANGED <<denied, missing, assessment>>

\* The next caller reads durable evidence. A restart can occur before or after publication.
Restart == /\ phase = "probed" /\ phase' = "retry"
           /\ UNCHANGED <<authorized, present, failed, decision, denied, missing, assessment>>

\* At session completion recheck all failed requests. No result is an acceptance verdict.
Finish(mode, hard, absent, review) ==
    /\ phase = "probed" /\ phase' = "done"
    /\ denied' = hard /\ missing' = absent /\ assessment' = review
    /\ decision' = IF hard THEN (IF mode = "deny" THEN "preserve" ELSE "block")
                   ELSE IF ~absent THEN (IF mode = "lose" THEN "block" ELSE "preserve")
                   ELSE IF review THEN (IF mode = "discard" THEN "block" ELSE "report")
                   ELSE IF mode = "pass" THEN "preserve" ELSE "block"
    /\ UNCHANGED <<authorized, present, failed>>

Rest == phase = "done" /\ UNCHANGED vars
Moves(mode) == Restart \/ Rest
    \/ (\E a, b, c \in BOOLEAN : Probe(mode, a, b, c))
    \/ (\E a, b, c \in BOOLEAN : Finish(mode, a, b, c))
Next == Moves("ok")
NextGrant == Moves("grant")
NextStale == Moves("stale")
NextRepeat == Moves("repeat")
NextSkip == Moves("skip")
NextDeny == Moves("deny")
NextLose == Moves("lose")
NextDiscard == Moves("discard")
NextPass == Moves("pass")
NoUnauthorizedInstall == phase = "probed" /\ ~authorized => decision = "refuse"
RecoveryWins == phase = "probed" /\ authorized /\ present => decision = "ready"
NoDuplicateAttempt == phase = "probed" /\ authorized /\ ~present /\ failed => decision = "blocked"
MissingNeedsInstall == phase = "probed" /\ authorized /\ ~present /\ ~failed => decision = "install"
DenialBinds == phase = "done" /\ denied => decision = "block"
PreserveExisting == phase = "done" /\ ~denied /\ ~missing => decision = "preserve"
KeepAssessment == phase = "done" /\ ~denied /\ missing /\ assessment => decision = "report"
NoUncheckedSuccess == phase = "done" /\ ~denied /\ missing /\ ~assessment => decision = "block"
=============================================================================
