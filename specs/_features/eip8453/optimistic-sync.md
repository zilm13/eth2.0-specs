# EIP8453 -- Optimistic Sync

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Fork choice](#fork-choice)
- [Validator assignments](#validator-assignments)
  - [Head voting](#head-voting)
  - [Attesting](#attesting)
  - [Aggregating](#aggregating)

<!-- mdformat-toc end -->

## Introduction

This document extends the
[Gloas optimistic sync specification](../../gloas/optimistic-sync.md) for
EIP8453. Head votes and FG attestations replace beacon attestations, and the
available chain and the finality gadget replace LMD-GHOST and Casper FFG in fork
choice.

## Fork choice

A node is also an *optimistic node* if `INVALIDATED` payloads leave the block
tree without a branch that is viable with respect to the finality gadget.

The `full` node of an `INVALIDATED` payload and every node descending from it
are not part of the fork choice tree. `get_subtree` MUST leave them out, so that
they are in no FG frame, and a lock or confirmation on one of them is dropped
like one outside the frame. Head votes for them MUST be left out of every tally,
as if they had not been received. A block's `empty` node is not affected by the
invalidation of its own payload.

*Note*: Gossip validation already ignores a head vote for the `full` node of a
payload that is still `NOT_VALIDATED`, see
[`verify_head_vote_payload_status`](./p2p-interface.md#new-verify_head_vote_payload_status).

## Validator assignments

### Head voting

An optimistic validator MUST NOT cast head votes (i.e., sign across the
`DOMAIN_HEAD_VOTE` domain).

### Attesting

An optimistic validator MUST NOT cast FG attestations (i.e., sign across the
`DOMAIN_FINALITY_ATTESTER` domain).

### Aggregating

An optimistic validator MUST NOT aggregate head votes or FG attestations (i.e.,
sign across the `DOMAIN_HEAD_VOTE_AGGREGATE` or `DOMAIN_AGGREGATE_AND_PROOF`
domains).
