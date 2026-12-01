# EIP8453 -- Weak Subjectivity Guide

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Weak Subjectivity Checkpoint](#weak-subjectivity-checkpoint)
- [Weak Subjectivity Period](#weak-subjectivity-period)
- [Weak Subjectivity Sync](#weak-subjectivity-sync)
  - [Weak Subjectivity Sync Procedure](#weak-subjectivity-sync-procedure)
  - [Checking for Stale Weak Subjectivity Checkpoint](#checking-for-stale-weak-subjectivity-checkpoint)
    - [Modified `is_within_weak_subjectivity_period`](#modified-is_within_weak_subjectivity_period)

<!-- mdformat-toc end -->

## Introduction

This document is an extension of the
[Gloas -- Weak Subjectivity Guide](../../gloas/weak-subjectivity.md). All
behaviors and definitions defined in this document, and documents it extends,
carry over unless explicitly noted or overridden.

The finality gadget finalizes blocks at heights rather than at epoch
checkpoints, so a Weak Subjectivity Checkpoint names a finalized block by its
root and slot.

## Weak Subjectivity Checkpoint

A Weak Subjectivity Checkpoint is the root of a finalized block together with
the slot of that block. Every finalized block is the target of a height, so its
post-state is a valid anchor for `get_forkchoice_store`.

## Weak Subjectivity Period

`compute_weak_subjectivity_period` is unchanged.

*TODO*: Revisit the period. It bounds how far the validator set can change
through churn, and does not account for the voting weight that validators lose
with their inactivity scores.

## Weak Subjectivity Sync

### Weak Subjectivity Sync Procedure

1. Input a Weak Subjectivity Checkpoint as a CLI parameter in
   `block_root:slot_number` format, where `block_root` (an "0x" prefixed 32-byte
   hex string) and `slot_number` (an integer) name a finalized block. Example of
   the format:

   ```
   0x8584188b86a9296932785cc2827b925f9deebacce6d72ad8d53171fa046b43d9:305408
   ```

2. Check the weak subjectivity requirements, where `finalized_slot` is that of
   the post-state of the node's head:

   - *IF* `slot_number > finalized_slot`, then *ASSERT* during block sync that
     block with root `block_root` is in the sync path at slot `slot_number`.
     Emit descriptive critical error if this assert fails, then exit client
     process.
   - *IF* `slot_number <= finalized_slot`, then *ASSERT* that the block in the
     canonical chain at slot `slot_number` has root `block_root`. Emit
     descriptive critical error if this assert fails, then exit client process.

### Checking for Stale Weak Subjectivity Checkpoint

#### Modified `is_within_weak_subjectivity_period`

*Note*: `ws_state` is the post-state of the block of the Weak Subjectivity
Checkpoint.

```python
def is_within_weak_subjectivity_period(
    store: Store,
    ws_state: BeaconState,
    # [Modified in EIP8453]
    # Removed `ws_checkpoint`
    # [New in EIP8453]
    ws_checkpoint_root: Root,
) -> bool:
    # Clients may choose to validate the input state against the input Weak Subjectivity Checkpoint
    # [Modified in EIP8453]
    header = ws_state.latest_block_header.copy()
    if header.state_root == Root():
        header.state_root = hash_tree_root(ws_state)
    assert hash_tree_root(header) == ws_checkpoint_root

    ws_period = compute_weak_subjectivity_period(ws_state)
    ws_state_epoch = compute_epoch_at_slot(ws_state.slot)
    current_epoch = compute_epoch_at_slot(get_current_slot(store))
    return current_epoch <= ws_state_epoch + ws_period
```
