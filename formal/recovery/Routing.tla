------------------------------- MODULE Routing -----------------------------
EXTENDS RecoveryPolicy
CONSTANT Fault
VARIABLES e, seen, action

Init ==
    /\ e \in [rows : SUBSET Outcomes, accepted : BOOLEAN, again : BOOLEAN, done : BOOLEAN]
    /\ seen \in BOOLEAN
    /\ action = {"pending"}
Next ==
    /\ UNCHANGED <<e, seen>>
    /\ action' =
        CASE Fault = "legacy" -> Legacy(e)
          [] Fault = "exitMeansPass" /\ ~e.again -> {"accepted"}
          [] Fault = "ignoreSeen" -> Route(e)
          [] Fault = "dropOwner" /\ Cardinality(Owners(e.rows)) > 1 -> {"architect"}
          [] Fault = "noAction" -> {}
          [] Fault = "treatBlockerAsBug" /\ "UNRESOLVED" \in e.rows -> {"implementer"}
          [] Fault = "noRepair" /\ MayRepair(e) -> {"architect"}
          [] Fault = "noAccept" /\ MayRelease(e) -> {"architect"}
          [] OTHER -> Decide(e, seen)

Routed == action # {"pending"}
HasDestination == action # {}
NoUnauthorizedWork == Routed /\ "implementer" \in action => MayRepair(e) /\ ~seen
NoFalseRelease == Routed /\ "accepted" \in action => MayRelease(e) /\ ~seen
OneDecision == Routed => (seen = (action = {"hold"}))
ExactRecovery == Routed /\ ~seen /\ Blockers(e.rows) # {} => action = Owners(e.rows)
GenuineRepair == Routed /\ ~seen /\ MayRepair(e) => action = {"implementer"}
HealthyRelease == Routed /\ ~seen /\ MayRelease(e) => action = {"accepted"}
FailClosed == Routed /\ ~seen /\ Blockers(e.rows) = {} /\ ~MayRelease(e) /\ ~MayRepair(e)
              => action = {"architect"}
=============================================================================
