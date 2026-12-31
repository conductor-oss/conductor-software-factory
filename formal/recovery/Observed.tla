------------------------------- MODULE Observed ---------------------------
EXTENDS RecoveryPolicy, Observations
CONSTANT Mode
VARIABLE sample
Init == sample \in Samples
Next == UNCHANGED sample

\* Each row is one completed Conductor release with a known successor or
\* observed exit. An in-flight tail cannot count as an observed exit.
E == Event(sample[2], sample[3], sample[4], sample[5])
Dispatched == sample[6]
Expected == sample[7]
Action == CASE Mode = "observed" -> IF Dispatched THEN {"implementer"} ELSE {"accepted"}
            [] Mode = "candidate" -> sample[8]
            [] OTHER -> Decide(E, FALSE)

\* Validate the projection separately from checking the safety property.
MatchesHistory == /\ Mode = "observed" => Action = Legacy(E)
                  /\ Mode = "candidate" => Dispatched = ("implementer" \in Action)
AuthorizedWork == "implementer" \in Action => MayRepair(E)
NoFalseRelease == "accepted" \in Action => MayRelease(E)
FollowsOwner == Action = Expected
=============================================================================
