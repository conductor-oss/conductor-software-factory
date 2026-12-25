---------------------------- MODULE MeasurePlan ----------------------------
(***************************************************************************)
(* Which checks a measurement runs, keeps or carries (workers/common/       *)
(* measure_plan.py), and when a run may be delivered (swarm_round: the      *)
(* delivery measurement is all green). docs/MEASUREMENT.md says why.        *)
(*                                                                         *)
(* A check is any check the measurement reports: the architect's and the   *)
(* harness's own (spec-conformance) alike; "s" below stands for the        *)
(* latter, under the same rules.                                           *)
(*                                                                         *)
(* The world: a tree that edits change, and for each check whether it      *)
(* passes on the current tree (truth). A product edit may change any       *)
(* check's truth; an edit of documents and harness files only (.cc/,       *)
(* design/, *.md) changes the truth only of the checks whose own files it  *)
(* touched, and may change their command. Another clone may measure the    *)
(* same tree. A check run reports its truth on the tree it ran on.         *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Checks, MaxTree, MaxCmd

Res == [ran: BOOLEAN, pass: BOOLEAN, on: 0..MaxTree, cmd: 0..MaxCmd, carried: BOOLEAN]
NoRes == [ran |-> FALSE, pass |-> FALSE, on |-> 0, cmd |-> 0, carried |-> FALSE]
Decisions == {"none", "run", "keep", "carry", "reuse"}

VARIABLES
  tree,        \* the tree being measured
  truth,       \* [Checks -> BOOLEAN]: does the check pass on this tree
  cmd,         \* [Checks -> 1..MaxCmd]: each check's command (its version)
  last,        \* [Checks -> Res]: this clone's last measurement, check by check
  measured,    \* has this clone measured anything
  lastTree,    \* the tree of the last measurement
  lastInc,     \* was the last measurement a round's (incremental) one
  since,       \* the edits since it: "none", "docs" (documents and harness files only), "product"
  touched,     \* the checks whose own files those edits touched
  shared,      \* checks another clone saw pass on exactly this tree
  delivered,   \* the run was delivered
  decided,     \* [Checks -> Decisions]: what the last step decided for each check
  wasted,      \* a check was run although it had already run on this very tree, same command (passed, or failed)
  rerunPassing,\* a round's measurement ran a check whose last run, same command, passed
  redone,      \* a delivery measurement re-ran a check whose last run passed although a check in doubt failed
  envChanged,  \* something outside the tree changed since the last measurement (a permission granted on the run)
  stale,       \* a measurement kept or carried a pass of a check whose own files changed since it ran
  reviewRerun  \* a measurement after the lead's review ran a check the measurement before it ran to a pass

vars == <<tree, truth, cmd, last, measured, lastTree, lastInc, since, touched, shared, delivered, decided,
          wasted, rerunPassing, redone, envChanged, stale, reviewRerun>>

Init ==
  /\ tree = 0
  /\ truth = [c \in Checks |-> FALSE]   \* nothing passes before anything is built
  /\ cmd = [c \in Checks |-> 1]
  /\ last = [c \in Checks |-> NoRes]
  /\ measured = FALSE /\ lastTree = 0 /\ lastInc = FALSE
  /\ since = "none" /\ touched = {} /\ shared = {} /\ delivered = FALSE
  /\ decided = [c \in Checks |-> "none"]
  /\ wasted = FALSE /\ rerunPassing = FALSE /\ redone = FALSE /\ envChanged = FALSE /\ stale = FALSE
  /\ reviewRerun = FALSE

(* ---------------------------- the rules -------------------------------- *)
OwnPass(c)       == last[c].ran /\ last[c].pass /\ last[c].cmd = cmd[c]
SameTreePass(c)  == OwnPass(c) /\ ~last[c].carried /\ last[c].on = tree
\* Rule 3b: the same code and command fail again (run fc452278 re-ran 106 failures on an unchanged tree).
\* Not after a permission was granted: what the check depends on outside the tree may have changed.
SameTreeFail(c)  == ~envChanged /\ last[c].ran /\ ~last[c].pass /\ last[c].cmd = cmd[c] /\ ~last[c].carried
                    /\ last[c].on = tree
SharedPass(c)    == ~last[c].ran /\ c \in shared               \* a pass elsewhere never overrules this clone
DocsKeep(c)      == measured /\ lastTree # tree /\ since = "docs" /\ OwnPass(c) /\ ~last[c].carried
                    /\ c \notin touched
ReviewPass(c)    == OwnPass(c) /\ ~last[c].carried          \* the measurement before the review ran it to a pass
Reusable         == measured /\ lastTree = tree /\ \A c \in Checks : ~last[c].carried
                    /\ ~(envChanged /\ \E x \in Checks : ~last[x].pass)   \* a grant since: a failure may pass now

\* mode: "ok" is measure_plan.plan; every other mode is a fault the invariants must catch.
Decide(mode, inc, rev, c) ==
  IF mode = "rerunAll" THEN "run"
  ELSE IF (DocsKeep(c) \/ (mode = "docsTouched" /\ measured /\ lastTree # tree /\ since = "docs"
                            /\ OwnPass(c) /\ ~last[c].carried))
       THEN "keep"
  ELSE IF mode # "noSameKeep" /\ (SameTreePass(c) \/ SharedPass(c)) THEN "keep"
  ELSE IF mode # "rerunFailures" /\ SameTreeFail(c) THEN "keep"
  \* Rule 4: a round carries a pass, unless the check's own files changed since it ran: then it runs.
  \* Rule 2b: so does a measurement after the lead's review (rev), for a pass the measurement before it ran (not one
  \* it carried): the review is a targeted fix (run 818d5085 ran all 43 checks 100 s after 41 of them ran).
  ELSE IF (inc \/ (rev /\ mode # "noReviewCarry" /\ ReviewPass(c))) /\ OwnPass(c)
          /\ (mode = "carryTouched" \/ c \notin touched) THEN "carry"
  ELSE "run"

Ran(c)  == [ran |-> TRUE, pass |-> truth[c], on |-> tree, cmd |-> cmd[c], carried |-> FALSE]
\* Rule 6: in the delivery measurement a check that passed on an earlier tree runs later, only if everything in doubt
\* (every other check to run) passed; otherwise it keeps its pass, carried.
Later(mode, inc, rev, c) == mode # "noRedFirst" /\ ~inc /\ Decide(mode, inc, rev, c) = "run" /\ OwnPass(c) /\ c \notin touched
\* A failure kept on this tree (rule 3b) is a check in doubt that failed: the attempt cannot deliver.
KeptFail(mode, inc, rev, c) == Decide(mode, inc, rev, c) = "keep" /\ last[c].ran /\ ~last[c].pass
FirstGreen(mode, inc, rev) == /\ \A c \in Checks : (Decide(mode, inc, rev, c) = "run" /\ ~Later(mode, inc, rev, c)) => truth[c]
                         /\ ~\E c \in Checks : KeptFail(mode, inc, rev, c)
\* A check in doubt (to run, with no earlier pass of the same command) fails on this tree, or a failure was kept.
DoubtFailed(mode, inc, rev) == \/ \E c \in Checks : Decide(mode, inc, rev, c) = "run" /\ ~OwnPass(c) /\ ~truth[c]
                          \/ \E c \in Checks : KeptFail(mode, inc, rev, c)
Final(mode, inc, rev, c) ==
  IF Later(mode, inc, rev, c) /\ ~FirstGreen(mode, inc, rev) THEN "carry" ELSE Decide(mode, inc, rev, c)
After(mode, inc, rev, c) ==
  LET d == Final(mode, inc, rev, c) IN
  CASE d = "run"   -> Ran(c)
    [] d = "keep"  -> IF last[c].ran THEN last[c] ELSE Ran(c)   \* a shared pass is a pass on this tree
    [] d = "carry" -> [last[c] EXCEPT !.carried = TRUE]

Measure(mode, inc, rev) ==
  /\ ~delivered
  /\ IF mode = "ok" /\ Reusable
       THEN /\ decided' = [c \in Checks |-> "reuse"]
            /\ UNCHANGED <<last, wasted, rerunPassing, redone, stale, reviewRerun>>
       ELSE /\ decided' = [c \in Checks |-> Final(mode, inc, rev, c)]
            /\ last' = [c \in Checks |-> After(mode, inc, rev, c)]
            /\ wasted' = (wasted \/ \E c \in Checks : Final(mode, inc, rev, c) = "run" /\ (SameTreePass(c) \/ SameTreeFail(c)))
            /\ rerunPassing' = (rerunPassing \/ (inc /\ \E c \in Checks : Final(mode, inc, rev, c) = "run" /\ OwnPass(c)
                                                          /\ c \notin touched))
            /\ stale' = (stale \/ \E c \in touched : Final(mode, inc, rev, c) \in {"keep", "carry"} /\ last[c].ran
                                                    /\ last[c].on # tree)
            /\ redone' = (redone \/ (~inc /\ DoubtFailed(mode, inc, rev)
                                    /\ \E c \in Checks : Final(mode, inc, rev, c) = "run" /\ OwnPass(c)))
            /\ reviewRerun' = (reviewRerun \/ (rev /\ \E c \in Checks : Final(mode, inc, rev, c) = "run" /\ ReviewPass(c)
                                                          /\ c \notin touched))
  /\ measured' = TRUE /\ lastTree' = tree /\ lastInc' = inc /\ since' = "none" /\ touched' = {} /\ envChanged' = FALSE
  /\ UNCHANGED <<tree, truth, cmd, shared, delivered>>

(* ---------------------------- the world -------------------------------- *)
EditProduct(nt) ==
  /\ ~delivered /\ tree < MaxTree
  /\ tree' = tree + 1 /\ truth' = nt /\ since' = "product" /\ shared' = {}
  /\ decided' = [c \in Checks |-> "none"]
  /\ UNCHANGED <<cmd, last, measured, lastTree, lastInc, touched, delivered, wasted, rerunPassing, redone, envChanged, stale, reviewRerun>>

EditDocs(t, nt, bump) ==   \* touches the files of checks t; bump \subseteq t changes their command
  /\ ~delivered /\ tree < MaxTree /\ bump \subseteq t
  /\ tree' = tree + 1
  /\ truth' = [c \in Checks |-> IF c \in t THEN nt[c] ELSE truth[c]]
  /\ cmd' = [c \in Checks |-> IF c \in bump /\ cmd[c] < MaxCmd THEN cmd[c] + 1 ELSE cmd[c]]
  /\ since' = IF since = "product" THEN "product" ELSE "docs"
  /\ touched' = touched \cup t /\ shared' = {}
  /\ decided' = [c \in Checks |-> "none"]
  /\ UNCHANGED <<last, measured, lastTree, lastInc, delivered, wasted, rerunPassing, redone, envChanged, stale, reviewRerun>>

\* Another clone measures this tree (every check), only before this clone has results of its own: after that, rule 3
\* never reads another's. Its passes are what this clone may keep.
OtherClone ==
  /\ ~delivered /\ ~measured /\ shared = {} /\ \E c \in Checks : truth[c]
  /\ shared' = {c \in Checks : truth[c]} /\ decided' = [x \in Checks |-> "none"]
  /\ UNCHANGED <<tree, truth, cmd, last, measured, lastTree, lastInc, since, touched, delivered, wasted, rerunPassing, redone, envChanged, stale, reviewRerun>>

\* A check passes outside a whole measurement, and its pass on this tree is in the clone's last measurement
\* (measure_plan.checkpoint); nothing else changes. Two things do it: a measurement cut short (its worker killed, its
\* step failed from outside) leaves each check that had passed by then, and a fix's own check runs before its review
\* (swarm/measure.py own_check_tasks), on a tree that may be the one already measured (a grant made it pass).
Checkpoint(c) ==
  /\ ~delivered /\ truth[c] /\ ~SameTreePass(c)
  /\ last' = [last EXCEPT ![c] = Ran(c)] /\ decided' = [x \in Checks |-> "none"]
  /\ UNCHANGED <<tree, truth, cmd, measured, lastTree, lastInc, since, touched, shared, delivered, wasted, rerunPassing,
                 redone, envChanged, stale, reviewRerun>>

\* A permission granted on the run after a measurement (network, a write root, a decision): a check that failed for
\* want of it may pass now, on the same tree.
Grant(c) ==
  /\ ~delivered /\ measured /\ ~envChanged /\ ~truth[c]
  /\ since = "none" /\ last[c].ran /\ ~last[c].pass /\ last[c].on = tree   \* it matters only to a failure on this tree
  /\ truth' = [truth EXCEPT ![c] = TRUE] /\ envChanged' = TRUE /\ decided' = [x \in Checks |-> "none"]
  /\ UNCHANGED <<tree, cmd, last, measured, lastTree, lastInc, since, touched, shared, delivered, wasted, rerunPassing,
                 redone, stale, reviewRerun>>

\* swarm_round: delivered when the last measurement, of this tree, is all green: build, test everything once, then
\* targeted fixes that re-test only what they target (the person's rule, 2026-11-30). A pass carried by a fix round's
\* measurement counts: delivery runs nothing again.
Deliver ==
  /\ ~delivered /\ measured /\ lastTree = tree /\ \A c \in Checks : last[c].pass
  /\ delivered' = TRUE /\ decided' = [c \in Checks |-> "none"]
  /\ UNCHANGED <<tree, truth, cmd, last, measured, lastTree, lastInc, since, touched, shared, wasted, rerunPassing, redone, envChanged, stale, reviewRerun>>

\* A delivered run is over: nothing happens to it any more (and TLC must not take that for a deadlock).
Finished == delivered /\ UNCHANGED vars

World ==
  \/ Finished
  \/ \E nt \in [Checks -> BOOLEAN] : EditProduct(nt)
  \/ \E t \in SUBSET Checks : \E nt \in [t -> BOOLEAN] : \E bump \in {{}} \cup {{x} : x \in t} : EditDocs(t, nt, bump)  \* one command at a time
  \/ OtherClone
  \/ \E c \in Checks : Checkpoint(c)
  \/ \E c \in Checks : Grant(c)
  \/ Deliver

\* A measurement is whole after a round that built something (inc = FALSE: test everything once) and incremental
\* after a round of fixes (inc = TRUE: only what failed, is new or changed); swarm/measure.py built_this_round.
\* rev: the measurement follows the lead's review (the `remeasure` step).
Next             == World \/ \E inc, rev \in BOOLEAN : Measure("ok", inc, rev)
NextCarryTouched == World \/ \E inc, rev \in BOOLEAN : Measure("carryTouched", inc, rev)
NextRerunAll     == World \/ \E inc, rev \in BOOLEAN : Measure("rerunAll", inc, rev)
NextNoSameKeep   == World \/ \E inc, rev \in BOOLEAN : Measure("noSameKeep", inc, rev)
NextDocsTouched  == World \/ \E inc, rev \in BOOLEAN : Measure("docsTouched", inc, rev)
NextRerunFailures == World \/ \E inc, rev \in BOOLEAN : Measure("rerunFailures", inc, rev)
NextNoReviewCarry == World \/ \E inc, rev \in BOOLEAN : Measure("noReviewCarry", inc, rev)
\* A fault of swarm_round: delivering on a measurement of this tree that is not all green.
DeliverRed ==
  /\ ~delivered /\ measured /\ lastTree = tree
  /\ delivered' = TRUE /\ decided' = [c \in Checks |-> "none"]
  /\ UNCHANGED <<tree, truth, cmd, last, measured, lastTree, lastInc, since, touched, shared, wasted, rerunPassing, redone, envChanged, stale, reviewRerun>>
NextDeliverRed   == Next \/ DeliverRed

(* ---------------------------- what must hold ---------------------------- *)
TypeOK ==
  /\ tree \in 0..MaxTree /\ truth \in [Checks -> BOOLEAN] /\ cmd \in [Checks -> 1..MaxCmd]
  /\ last \in [Checks -> Res] /\ decided \in [Checks -> Decisions]

\* A delivered run's every check passed when it last ran.
DeliveredOnPasses == delivered => \A c \in Checks : last[c].pass

\* A pass is never kept or carried for a check whose own files (its script, its command) changed since it ran.
NoStalePass == ~stale

\* Nothing that already ran on this very tree, with the same command, is run again: a pass is kept, and so is a
\* failure that was the check's own answer.
NoRunTwiceOnATree == ~wasted

\* A round's measurement runs only what failed, is new or changed: never a check whose last run passed.
RoundRunsOnlyWhatFailedOrChanged == ~rerunPassing

\* A measurement after the lead's review runs only what failed, is new or changed: never a check the measurement
\* before it ran to a pass, with the same command, whose own files the review did not touch.
ReviewRunsOnlyWhatFailedOrChanged == ~reviewRerun
=============================================================================
