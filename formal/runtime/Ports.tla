---------------------------- MODULE Ports ----------------------------
EXTENDS Naturals, Observations
CONSTANT Mutant
VARIABLES run, killed
vars == <<run, killed>>
Clients == 1..2
Dynamic == {49152, 49153, 49154}
Done(r) == r.phase \in {"ready", "failed", "cancel"}
Init == /\ run = [i \in Clients |-> [phase |-> "pick", port |-> 0, previous |-> 0,
             gen |-> 1, published |-> 0, owner |-> "waiting", healthy |-> FALSE,
             dispatch |-> FALSE, cancelled |-> FALSE, ticks |-> 0]]
        /\ killed = FALSE

Pick(i, p) ==
  /\ run[i].phase = "pick"
  /\ p # run[i].previous
  /\ Mutant = 2 \/ p # run[3-i].port
  /\ run' = [run EXCEPT ![i].port = IF Mutant = 1 THEN 8080 ELSE p,
               ![i].dispatch = Mutant = 7, ![i].phase = "probe"]
  /\ UNCHANGED killed

\* Rows are observations of the production supervisor. A hanging probe
\* consumes a tick. Collision and restart can invalidate the whole generation.
Observe(i, row) ==
  LET r == run[i]
      retry == row[7] = "retry" /\ r.gen < 3
      ready == row[7] = "ready" \/ (Mutant = 3 /\ row[1] = "foreign")
      phase == IF ready THEN "ready" ELSE IF retry THEN "pick"
               ELSE IF row[7] = "waiting" THEN "probe"
               ELSE IF row[7] = "cancel" THEN "cancel" ELSE "failed"
  IN /\ r.phase = "probe"
     /\ row[5] = (r.ticks = 1)
     /\ run' = [run EXCEPT ![i].phase = phase,
           ![i].port = IF retry THEN 0 ELSE r.port,
           ![i].previous = IF retry THEN r.port ELSE r.previous,
           ![i].gen = IF retry THEN r.gen+1 ELSE r.gen,
           ![i].ticks = IF phase = "probe" THEN r.ticks+1 ELSE 0,
           ![i].owner = IF ready THEN row[1] ELSE "waiting",
           ![i].healthy = ready /\ row[2],
           ![i].cancelled = row[6] /\ ~ready,
           ![i].dispatch = ready \/ (Mutant = 6 /\ phase = "failed"),
           ![i].published = IF Mutant = 4 /\ retry THEN r.gen
                           ELSE IF ready THEN r.gen ELSE 0]
     /\ killed' = (Mutant = 5 /\ row[1] = "foreign" /\ retry)

Recover(i) ==
  LET r == run[i] IN
  /\ r.phase = "ready" /\ r.gen < 3
  /\ run' = [run EXCEPT ![i].phase = "pick", ![i].port = 0,
               ![i].previous = r.port, ![i].gen = r.gen+1, ![i].published = 0,
               ![i].dispatch = Mutant = 8, ![i].owner = "waiting", ![i].healthy = FALSE]
  /\ UNCHANGED killed

Late(i) ==
  /\ run[i].phase = "cancel" /\ Mutant = 9
  /\ run' = [run EXCEPT ![i].dispatch = TRUE]
  /\ UNCHANGED killed

Step(i) == (\E p \in Dynamic : Pick(i,p)) \/ (\E row \in Rows : Observe(i,row))
Next == (\E i \in Clients : Step(i) \/ Recover(i) \/ Late(i))
        \/ ((\A i \in Clients : Done(run[i])) /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ (\A i \in Clients : WF_vars(Step(i)))
Progress == \A i \in Clients : <>([]Done(run[i]))
NoWellKnownTestPort == \A i \in Clients : run[i].port \in Dynamic \cup {0}
UniqueClaims == run[1].port = 0 \/ run[1].port # run[2].port
ReadyImpliesOwnedHealthy == \A i \in Clients : run[i].phase = "ready" =>
            (run[i].owner = "owned" /\ run[i].healthy)
NoStaleEndpoints == \A i \in Clients : run[i].published \in {0,run[i].gen}
NoForeignTermination == ~killed
NoFalsePass == \A i \in Clients : run[i].phase = "failed" => ~run[i].dispatch
NoPrematureDispatch == \A i \in Clients : run[i].phase = "probe" => ~run[i].dispatch
RestartSafety == \A i \in Clients : run[i].phase = "pick" => ~run[i].dispatch
CancellationSafety == \A i \in Clients : run[i].cancelled => ~run[i].dispatch
=======================================================================
