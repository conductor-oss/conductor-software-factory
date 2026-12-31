--------------------------- MODULE CheckEvidence ---------------------------
EXTENDS Naturals
CONSTANT Fault
VARIABLE obs

\* Proposal for one required test target. The adapter records execution phase,
\* case execution, comparison and process status separately. "mention" models
\* both a diagnostic containing AssertionError and a generic TAP failure line.
Readings == [binding : {"current", "missing", "conflict", "stale", "wrongTarget"},
             phase : {"discovery", "setup", "body", "teardown"},
             ran : BOOLEAN, comparison : {"equal", "different", "skip", "unknown"},
             exit : {0, 1, 137}, mention : BOOLEAN]

Judge(r) ==
    CASE Fault = "log" /\ r.mention /\ r.exit = 1 -> "defect"
      [] Fault = "skip" /\ r.comparison = "skip" /\ r.exit = 0 -> "pass"
      [] OTHER ->
          IF (r.binding # "current" /\ Fault # "stale") \/
             (r.phase # "body" /\ Fault # "hook") \/ ~r.ran
          THEN "recover"
          ELSE CASE r.comparison = "different" /\ r.exit = 1 -> "defect"
                 [] r.comparison = "equal" /\ r.exit = 0 -> "pass"
                 [] OTHER -> "recover"

\* Independent positive witnesses. Every field omitted here is irrelevant.
Witness(r, value, code) ==
    r \in {[binding |-> "current", phase |-> "body", ran |-> TRUE,
            comparison |-> value, exit |-> code, mention |-> m] : m \in BOOLEAN}

ReadInit == obs \in Readings
ReadNext == UNCHANGED obs
OnlyExecutedFailures == Judge(obs) = "defect" => Witness(obs, "different", 1)
OnlyExecutedPasses == Judge(obs) = "pass" => Witness(obs, "equal", 0)
RealEvidenceCounts ==
    /\ Witness(obs, "different", 1) => Judge(obs) = "defect"
    /\ Witness(obs, "equal", 0) => Judge(obs) = "pass"
LogsDoNotDecide == Judge(obs) = Judge([obs EXCEPT !.mention = ~@])
=============================================================================
