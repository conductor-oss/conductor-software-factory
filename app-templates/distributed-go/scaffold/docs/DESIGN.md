# Design

State, before the code: what this system stores and serves, and the guarantees it gives.

## Consistency model

(Linearizable, sequential, causal or eventual: which operations, under which conditions.)

## Replication

(How data is copied between nodes: leader and followers by Raft, quorum reads and writes, ...)

## Partitions and failover

(What a client on each side of a partition sees; how a new leader is chosen; what is lost, if anything.)

## Durability

(When a write is acknowledged: after the local fsync, after a quorum, ...)
