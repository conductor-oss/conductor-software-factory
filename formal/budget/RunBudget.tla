---- MODULE RunBudget ----
EXTENDS Integers, Observations
CONSTANT Fault
VARIABLES report, settled, spent, cap, denied
Agents == 1..2
Init == /\ report = <<0, 0>> /\ settled = <<FALSE, FALSE>>
        /\ spent = 0 /\ cap \in {0,2} /\ denied = FALSE

Read(i,x,final) ==
    LET old == report[i]
        row == CHOOSE r \in Charges : <<r[1],r[2],r[3],r[4]>> = <<old, settled[i], x, final>>
        new == IF settled[i] THEN old ELSE IF final \/ x > old THEN x ELSE old
    IN /\ report' = [report EXCEPT ![i] = new]
       /\ settled' = [settled EXCEPT ![i] = @ \/ final]
       /\ spent' = spent + (IF Fault = 1 THEN x ELSE row[5])
       /\ UNCHANGED <<cap, denied>>
Grant == /\ cap = 2 /\ ~denied /\ cap' = 4 /\ UNCHANGED <<report, settled, spent, denied>>
Deny == /\ cap > 0 /\ spent >= cap /\ denied' = TRUE /\ UNCHANGED <<report, settled, spent, cap>>
Next == Grant \/ Deny \/ (\E i \in Agents, x \in 0..3, f \in BOOLEAN : Read(i,x,f))

Policy == (CHOOSE r \in Answers : <<r[1],r[2],r[3]>> = <<spent,cap,denied>>)[4]
Action(i) == IF Fault = 2 /\ report[i] >= 1 /\ cap = 0 THEN "wait"
             ELSE IF Fault = 3 /\ spent = cap /\ ~denied THEN "go"
             ELSE IF Fault = 4 /\ denied THEN "wait"
             ELSE Policy
AccountedOnce == spent = report[1] + report[2]
NoSessionCap == (cap = 0 \/ spent < cap) => (\A i \in Agents : Action(i) = "go")
WaitAtTotal == (cap > 0 /\ spent >= cap /\ ~denied) => (\A i \in Agents : Action(i) = "wait")
HonorDenial == (cap > 0 /\ spent >= cap /\ denied) => (\A i \in Agents : Action(i) = "no")
====
