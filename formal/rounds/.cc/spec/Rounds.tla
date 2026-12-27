------------------------------- MODULE Rounds -------------------------------
(***************************************************************************)
(* What a build round decides after its work is measured and its lead has  *)
(* reviewed it (workers/common/round_rules.py): delivered, the next round's *)
(* items, or a question to an approver. The world: each round's work costs *)
(* one unit and may leave any set of red checks (a fix fails, a change     *)
(* breaks something); the lead may name items, and which reds they fix; an *)
(* approver may add a round or money once, or say no.                     *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS Reds, MaxRounds, Ceiling, MaxGrants

VARIABLES phase,     \* "work" | "decide" | "asked" | "done"
          round,     \* rounds worked
          maxR,      \* the round limit, with every round an approver added
          ceil,      \* the ceiling, with every unit an approver added
          spent,
          reds,      \* the red checks after the last round's work
          green,     \* the last measurement is all green (no red, and nothing left unmeasured)
          items,     \* the next round's items: "lead" (the lead's), each red the harness hands out, "carried"
          carried,   \* planned items are still open after the round's work (left out for budget, never started)
          handed,    \* [Reds -> Nat]: in how many rounds each red was handed out
          batches,   \* repair assignments when all open checks share one prerequisite
          delivered, ask, denied, grants,
          ranEmpty,  \* a round ran with no item
          overspent, \* a round's work started at or past the ceiling
          unanswered, \* a decision left a red neither named by a lead item nor handed out
          needless   \* an approver was asked for rounds while the run had work and rounds left

vars == <<phase, round, maxR, ceil, spent, reds, green, items, carried, handed, batches, delivered, ask, denied, grants,
          ranEmpty, overspent, unanswered, needless>>

\* The rules never work past the round limit (MaxRounds plus the grants); the extra round lets a faulty mode show itself.
Bound == MaxRounds + MaxGrants + 1

Init ==
  /\ phase = "work" /\ round = 0 /\ maxR = MaxRounds /\ ceil = Ceiling /\ spent = 0
  /\ reds = {} /\ green = FALSE /\ items = {"plan"} /\ carried = FALSE /\ handed = [r \in Reds |-> 0]
  /\ batches = 0
  /\ delivered = FALSE /\ ask = "" /\ denied = FALSE /\ grants = 0
  /\ ranEmpty = FALSE /\ overspent = FALSE /\ unanswered = FALSE /\ needless = FALSE

\* A measurement may be incomplete (nothing red, nothing measured): not green either. A round's work may leave planned
\* items open (left): the budget reserved for fewer than were planned.
Work(nr, full, left) ==
  /\ phase = "work" /\ round < Bound
  /\ green' = (nr = {} /\ full)
  /\ ranEmpty' = (ranEmpty \/ items = {})
  /\ overspent' = (overspent \/ spent >= ceil)
  /\ spent' = spent + 1 /\ round' = round + 1 /\ reds' = nr /\ carried' = left /\ phase' = "decide"
  /\ UNCHANGED <<maxR, ceil, items, handed, batches, delivered, ask, denied, grants, unanswered, needless>>

\* mode "ok" is round_rules.decide; every other mode is a fault an invariant must catch.
Decide(mode, lead, named) ==
  /\ phase = "decide" /\ named \subseteq reds /\ (~lead => named = {})
  /\ LET dlv  == green /\ ~lead
         open == IF mode = "noHandout" /\ lead THEN {} ELSE reds \ named
         work == lead \/ open # {} \/ (carried /\ mode # "ignoreCarried")
         a    == IF dlv THEN "" ELSE IF ~work THEN "rounds"
                 ELSE IF spent >= ceil THEN "budget" ELSE IF round >= maxR THEN "rounds" ELSE ""
         d    == IF mode = "deliverOnLead" THEN dlv \/ ~lead ELSE dlv
         a2   == IF mode = "stopAtCap" /\ a = "rounds" THEN "cap"
                 ELSE IF mode = "emptyRound" /\ a = "rounds" /\ ~work THEN ""
                 ELSE IF mode = "overspend" /\ a = "budget" THEN "" ELSE a
     IN /\ delivered' = d
        /\ items' = IF d THEN {} ELSE (IF lead THEN {"lead"} ELSE {}) \cup open \cup (IF carried THEN {"carried"} ELSE {})
        /\ needless' = (needless \/ (~d /\ a2 = "rounds" /\ round < maxR /\ (lead \/ reds \ named # {} \/ carried)))
        /\ batches' = IF mode = "split" THEN Cardinality(open) ELSE IF open = {} THEN 0 ELSE 1
        /\ handed' = [r \in Reds |-> IF ~d /\ r \in open THEN handed[r] + 1 ELSE handed[r]]
        /\ unanswered' = (unanswered \/ (~d /\ \E r \in reds : r \notin named /\ r \notin open))
        /\ ask' = IF a2 = "cap" THEN "" ELSE a2
        /\ phase' = IF d \/ a2 = "cap" THEN "done" ELSE IF a2 # "" THEN "asked" ELSE "work"
  /\ UNCHANGED <<round, maxR, ceil, spent, reds, green, carried, denied, grants, ranEmpty, overspent>>

Approve ==
  /\ phase = "asked" /\ grants < MaxGrants
  /\ grants' = grants + 1
  /\ ceil' = IF ask = "budget" THEN ceil + 1 ELSE ceil
  /\ maxR' = IF ask = "rounds" THEN maxR + 1 ELSE maxR
  /\ ask' = ""
  /\ phase' = IF items = {} THEN "decide" ELSE "work"
  /\ UNCHANGED <<round, spent, reds, green, items, carried, handed, batches, delivered, denied, ranEmpty, overspent, unanswered,
                 needless>>

Deny ==
  /\ phase = "asked" /\ denied' = TRUE /\ phase' = "done" /\ ask' = ""
  /\ UNCHANGED <<round, maxR, ceil, spent, reds, green, items, carried, handed, batches, delivered, grants, ranEmpty, overspent,
                 unanswered, needless>>

\* Ended, or at the model's bound (only a faulty mode works past it): nothing more happens.
Rest == (phase = "done" \/ (phase = "work" /\ round >= Bound)) /\ UNCHANGED vars

World == Rest \/ (\E nr \in SUBSET Reds : \E full \in BOOLEAN : \E left \in BOOLEAN : Work(nr, full, left)) \/ Approve \/ Deny
Moves(mode) == World \/ \E lead \in BOOLEAN : \E named \in SUBSET Reds : Decide(mode, lead, named)

Next              == Moves("ok")
NextDeliverOnLead == Moves("deliverOnLead")
NextStopAtCap     == Moves("stopAtCap")
NextEmptyRound    == Moves("emptyRound")
NextOverspend     == Moves("overspend")
NextSplit         == Moves("split")
NextNoHandout     == Moves("noHandout")
NextIgnoreCarried == Moves("ignoreCarried")

TypeOK == phase \in {"work", "decide", "asked", "done"} /\ reds \subseteq Reds /\ handed \in [Reds -> Nat]

\* A delivered run has no red check.
DeliveredIsAllGreen == delivered => green /\ reds = {}
\* A run ends only delivered, or because an approver said no: never INCOMPLETE with work, rounds or money to ask for.
NeverIncompleteWithWork == phase = "done" => delivered \/ denied
\* No round runs with nothing to do.
NoEmptyRound == ~ranEmpty
\* No round's work starts at or past what was approved.
SpendWithinApproved == ~overspent
\* Every red is named by a lead item or handed out by the harness.
EveryRedAnswered == ~unanswered
SharedCauseOnce == batches <= 1
\* An approver is asked for rounds only at the round limit, or when there is nothing at all to do: never while planned
\* work waits and rounds are left.
AsksOnlyWhenStuck == ~needless
=============================================================================
