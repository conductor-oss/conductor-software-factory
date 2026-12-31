----------------------------- MODULE QAPolicy -----------------------------
EXTENDS Naturals, Sequences

\* bound means a trusted runner matched the exact test, attempt, contract
\* and snapshot. A process exit and arbitrary text cannot authenticate it.
Normalize(e) ==
    CASE ~e.bound \/ ~e.finished -> "unknown"
      [] OTHER -> CASE e.kind = "pass" /\ e.code = 0 -> "pass"
                    [] e.kind = "assertion" /\ e.code = 1 -> "assertion"
                    [] OTHER -> "unknown"

\* Only authenticated observations about this exact key and attempt enter
\* the log. Unknown includes missing, malformed and non-execution evidence.
Fact(log) ==
    LET seen == {log[i] : i \in DOMAIN log}
    IN CASE "assertion" \in seen ->
             IF "unknown" \in seen THEN "partial"
             ELSE IF "pass" \in seen THEN "intermittent" ELSE "confirmed"
          [] seen = {"pass"} -> "passed"
          [] OTHER -> "gap"

Failures == {"confirmed", "intermittent", "partial", "disputed"}
Gaps == {"gap", "partial", "disputed"}
Verified == {"passed", "confirmed", "intermittent"}

\* One entry per required obligation. Uncovered obligations stay in the domain.
Verdict(emptyDiff, decisions) ==
    LET ids == DOMAIN decisions
    IN CASE emptyDiff /\ ids = {} -> "NO_CHANGES"
          [] \E k \in ids : decisions[k] \in Failures -> "QA_FINDINGS"
          [] ids # {} /\ (\A k \in ids : decisions[k] = "passed") -> "QA_PASSED"
          [] OTHER -> "QA_INCOMPLETE"
=============================================================================
