------------------------------- MODULE Claims ------------------------------
EXTENDS Naturals
CONSTANT Fault
VARIABLES claimed, cached, valid, issued, stale
vars == <<claimed, cached, valid, issued, stale>>

\* Project any one action key. Other keys stutter on this projection.
\* A cached read may outlive a racing worker, restart or revised plan.
Init ==
    /\ claimed = FALSE /\ cached = FALSE /\ valid = TRUE
    /\ issued = 0 /\ stale = FALSE

Read ==
    /\ valid /\ ~claimed /\ ~cached
    /\ cached' = TRUE
    /\ UNCHANGED <<claimed, valid, issued, stale>>

\* Any delivery can obtain the claim. Its eligibility and uniqueness must
\* both be checked in the atomic commit, even if a prior read succeeded.
Commit ==
    /\ \/ valid /\ ~claimed
       \/ Fault = "staleRead" /\ cached
       \/ (Fault = "invalidated" /\ cached /\ ~claimed)
    /\ claimed' = TRUE
    /\ issued' = issued + 1
    /\ stale' = ~valid
    /\ UNCHANGED <<valid, cached>>

Invalidate ==
    /\ valid /\ valid' = FALSE
    /\ UNCHANGED <<claimed, cached, issued, stale>>
Restart ==
    /\ claimed' = IF Fault = "forget" THEN FALSE ELSE claimed
    /\ UNCHANGED <<valid, cached, issued, stale>>

Next == Read \/ Commit \/ Invalidate \/ Restart
Unique == issued <= 1
Durable == claimed = (issued > 0)
Current == ~stale
Available == (valid /\ ~claimed) => ENABLED Commit
=============================================================================
