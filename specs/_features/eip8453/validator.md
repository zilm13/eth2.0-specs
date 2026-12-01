# EIP8453 -- Honest Validator

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Constants](#constants)
  - [Misc](#misc)
- [Configs](#configs)
  - [Time parameters](#time-parameters)
- [Containers](#containers)
  - [New containers](#new-containers)
    - [`HeadVoteAggregateAndProof`](#headvoteaggregateandproof)
    - [`SignedHeadVoteAggregateAndProof`](#signedheadvoteaggregateandproof)
- [Helpers](#helpers)
  - [Modified `get_attestation_due_ms`](#modified-get_attestation_due_ms)
  - [Modified `get_aggregation_cutoff_ms`](#modified-get_aggregation_cutoff_ms)
  - [Modified `get_aggregate_due_ms`](#modified-get_aggregate_due_ms)
  - [New `get_head_vote_aggregation_cutoff_ms`](#new-get_head_vote_aggregation_cutoff_ms)
  - [New `get_head_vote_aggregate_due_ms`](#new-get_head_vote_aggregate_due_ms)
  - [New `compute_network_aggregate_slot`](#new-compute_network_aggregate_slot)
  - [New `FinalitySigningRecord`](#new-finalitysigningrecord)
- [Validator assignments](#validator-assignments)
  - [Attestation committees](#attestation-committees)
  - [Head vote committees](#head-vote-committees)
  - [Lookahead](#lookahead)
- [Beacon chain responsibilities](#beacon-chain-responsibilities)
  - [Block and sidecar proposal](#block-and-sidecar-proposal)
    - [Preparing for a `BeaconBlock`](#preparing-for-a-beaconblock)
      - [Modified `prepare_execution_payload`](#modified-prepare_execution_payload)
    - [Constructing the `BeaconBlockBody`](#constructing-the-beaconblockbody)
      - [Head votes](#head-votes)
      - [Attestations](#attestations)
      - [Attester slashings](#attester-slashings)
      - [Proof](#proof)
  - [Head voting](#head-voting)
    - [Head vote data](#head-vote-data)
    - [Construct head vote](#construct-head-vote)
    - [Broadcast head vote](#broadcast-head-vote)
  - [Attesting](#attesting)
    - [Attestation data](#attestation-data)
      - [Finality pair](#finality-pair)
      - [Height pair](#height-pair)
      - [Construct data](#construct-data)
      - [Record attestation](#record-attestation)
    - [Construct attestation](#construct-attestation)
    - [Broadcast attestation](#broadcast-attestation)
  - [Attestation aggregation](#attestation-aggregation)
    - [Aggregation selection](#aggregation-selection)
    - [Construct aggregate](#construct-aggregate)
      - [Head votes](#head-votes-1)
      - [FG attestations](#fg-attestations)
      - [Aggregation bits](#aggregation-bits)
    - [Broadcast aggregate](#broadcast-aggregate)
      - [Head votes](#head-votes-2)
      - [FG attestations](#fg-attestations-1)
- [Protection best practices](#protection-best-practices)

<!-- mdformat-toc end -->

## Introduction

This document represents the changes to be made in the code of an "honest
validator" to implement EIP8453.

Validators sign with leanXMSS instead of BLS. Every message is signed at the
leaf that `compute_xmss_leaf_index` assigns to its slot and type, except an
attestation, which is signed at the leaf that
`compute_xmss_attestation_leaf_index` assigns to its round, and a message
without a leaf of its own, such as a voluntary exit, which is signed at a
reserved leaf, see [Protection best practices](#protection-best-practices).

## Constants

### Misc

*[New in PQ]*

| Name                | Value           |
| ------------------- | --------------- |
| `VRF_SECRET_DOMAIN` | `b"VRF_SECRET"` |

EIP8453 replaces the combined LMD-GHOST and Casper FFG attestation with separate
head votes for the available chain (AC) and attestations for the finality gadget
(FG). Every validator sits on the attestation committee given by its index, and
an active validator casts its FG attestation in that committee's slot in every
round. In every slot, a head vote committee casts head votes.

The duties of a slot are due at these times into the slot, in order. The
fork-choice interfaces they use are defined in the
[fork choice](./fork-choice.md).

| Due                                        | Duty                                             |
| ------------------------------------------ | ------------------------------------------------ |
| The start of the slot                      | Block proposal, on the head of `get_ac_proposal` |
| `get_head_vote_due_ms()`                   | Head votes, for the head of `get_ac_vote_head`   |
| `get_attestation_due_ms()`                 | FG attestations, on the source of `get_ac_frame` |
| `get_head_vote_aggregate_due_ms(position)` | Head vote aggregates                             |
| `get_payload_attestation_due_ms()`         | Payload attestations                             |
| `get_aggregate_due_ms(position)`           | Aggregates of FG attestations                    |

## Configs

### Time parameters

| Name                               | Value          | Duration                  |
| ---------------------------------- | -------------- | ------------------------- |
| `HEAD_VOTE_AGGREGATION_CUTOFF_BPS` | `Uint64(4000)` | 40% of `SLOT_DURATION_MS` |
| `HEAD_VOTE_AGGREGATE_DUE_BPS`      | `Uint64(6000)` | 60% of `SLOT_DURATION_MS` |
| `AGGREGATION_CUTOFF_BPS_EIP8453`   | `Uint64(6000)` | 60% of `SLOT_DURATION_MS` |
| `AGGREGATE_DUE_BPS_EIP8453`        | `Uint64(8000)` | 80% of `SLOT_DURATION_MS` |

*Note*: The aggregators of a committee are staggered by `AGGREGATOR_DELAY_BPS`,
as in PQ. Head votes are due where PQ attestations were, so head vote
aggregation keeps the PQ timings. FG attestations are due later in the slot, and
so are their aggregates.

## Containers

*Note*: An aggregate of FG attestations is carried by the `AggregateAndProof`
and `SignedAggregateAndProof` of [PQ](../pq/validator.md#containers). Its
`aggregate` is the EIP8453 `Attestation` of one attestation committee, and its
`proof` proves the statement of that committee.

### New containers

#### `HeadVoteAggregateAndProof`

```python
class HeadVoteAggregateAndProof(Container):
    aggregator_index: ValidatorIndex
    aggregate: HeadVote
    proof: AttestationProof
```

#### `SignedHeadVoteAggregateAndProof`

```python
class SignedHeadVoteAggregateAndProof(Container):
    message: HeadVoteAggregateAndProof
    signature: XMSSSignature
```

## Helpers

### Modified `get_attestation_due_ms`

*Note*: FG attestations are due at the support cutoff. `on_tick` then updates
the confirmation and the locks from the head votes of the previous slot, which
the FG source of the slot is read from.

```python
def get_attestation_due_ms() -> Uint64:
    # [Modified in EIP8453]
    return get_support_cutoff_ms()
```

### Modified `get_aggregation_cutoff_ms`

```python
def get_aggregation_cutoff_ms(position: Uint64) -> Uint64:
    """
    Return how many milliseconds into the slot the aggregator at ``position``
    in its aggregation committee stops collecting attestations.
    """
    delay_ms = position * get_slot_component_duration_ms(AGGREGATOR_DELAY_BPS)
    # [Modified in EIP8453]
    return get_slot_component_duration_ms(AGGREGATION_CUTOFF_BPS_EIP8453) + delay_ms
```

### Modified `get_aggregate_due_ms`

```python
def get_aggregate_due_ms(position: Uint64) -> Uint64:
    """
    Return how many milliseconds into the slot the aggregator at ``position``
    in its aggregation committee broadcasts its aggregate.
    """
    delay_ms = position * get_slot_component_duration_ms(AGGREGATOR_DELAY_BPS)
    # [Modified in EIP8453]
    return get_slot_component_duration_ms(AGGREGATE_DUE_BPS_EIP8453) + delay_ms
```

### New `get_head_vote_aggregation_cutoff_ms`

```python
def get_head_vote_aggregation_cutoff_ms(position: Uint64) -> Uint64:
    """
    Return how many milliseconds into the slot the aggregator at ``position``
    in the head vote aggregation committee stops collecting head votes.
    """
    delay_ms = position * get_slot_component_duration_ms(AGGREGATOR_DELAY_BPS)
    return get_slot_component_duration_ms(HEAD_VOTE_AGGREGATION_CUTOFF_BPS) + delay_ms
```

### New `get_head_vote_aggregate_due_ms`

```python
def get_head_vote_aggregate_due_ms(position: Uint64) -> Uint64:
    """
    Return how many milliseconds into the slot the aggregator at ``position``
    in the head vote aggregation committee broadcasts its aggregate.
    """
    delay_ms = position * get_slot_component_duration_ms(AGGREGATOR_DELAY_BPS)
    return get_slot_component_duration_ms(HEAD_VOTE_AGGREGATE_DUE_BPS) + delay_ms
```

### New `compute_network_aggregate_slot`

*Note*: FG attestations carry no slot. An aggregate on the wire is of one
attestation committee, whose slot in the round of the aggregate is the slot of
its aggregators' duty.

```python
def compute_network_aggregate_slot(aggregate: Attestation) -> Slot:
    """
    Return the slot in which the attestation committee of ``aggregate``
    attests in its round.
    """
    committee_indices = get_committee_indices(aggregate.committee_bits)
    assert len(committee_indices) == 1
    return compute_attestation_committee_slot(aggregate.round, committee_indices[0])
```

### New `FinalitySigningRecord`

The `FinalitySigningRecord` tracks a validator's FG signing history. A separate
record is maintained for each validator key, independently of whether its
attestations are included on chain.

Height votes are deduplicated using the target and timeout roots, as in the
[verified-consensus validator client](https://github.com/ethlabs-org/verified-consensus/commit/1b251cbe89f0e0187c25f50ef30a4f914a2ade6a),
except that a vote the chain does not hold is cast again, see
[Height pair](#height-pair).

```python
@dataclass
class FinalitySigningRecord:
    targets: dict[Height, Root]
    timeouts: dict[Height, set[Root]]
    finality_locks: dict[Height, Root]
    # [New in PQ]
    rounds: set[Round]
```

The fields are initialized empty for a validator with no prior FG signing
history:

- `targets[h]`: the first target voted for at height `h`.
- `timeouts[h]`: the targets named by timeouts signed at height `h`.
- `finality_locks[h]`: the block named by a finality vote at height `h`.
- `rounds`: rounds in which an attestation was signed. An attestation is signed
  at the XMSS leaf of its round, so a second attestation in a round would reuse
  the leaf.

*Note*: Finality signing locks do not expire and are distinct from the temporary
AC locks maintained by fork choice.

## Validator assignments

### Attestation committees

To determine its attestation committee for `epoch`, a validator calls
`get_attestation_committee_assignment(state, epoch, validator_index)`.

```python
def get_attestation_committee_assignment(
    state: BeaconState, epoch: Epoch, validator_index: ValidatorIndex
) -> CommitteeIndex | None:
    """
    Return the index of the validator's attestation committee in ``epoch``, if
    it is active in ``epoch``.
    """
    # [Modified in EIP8453]
    # The committee index is fixed by the validator index
    if not is_active_validator(state.validators[validator_index], epoch):
        return None
    return CommitteeIndex(validator_index % ATTESTATION_COMMITTEES_PER_ROUND)
```

A validator's committee index is fixed by its validator index, and so is its
subnet. An active validator attests in each round, in the slot
`compute_attestation_committee_slot(round, committee_index)`, which moves by at
most one slot from round to round. Round numbering is defined by
`compute_round_at_slot` and does not restart at the EIP8453 fork.

*Note*: The committees of an epoch also contain validators that are eligible for
activation but not yet active, and validators that exit after that epoch. A
validator that is not active has no attestation duty.

### Head vote committees

For each slot, a validator evaluates its Merkle opening against the voted head's
post-state with `get_head_vote_weight`. It casts one head vote if it wins any
tickets, regardless of the number it wins.

### Lookahead

A validator's attestation committee index is fixed by its validator index, and
its slot in each round by `compute_attestation_committee_slot`. Its FG duties
are therefore known for every future round in which it is active, and have no
dependent root. The chain state determines whether it is active.

The aggregation committees of an epoch, for attestations and for head votes, are
in `aggregation_committee_window` from the start of the epoch
`MIN_SEED_LOOKAHEAD` epochs before it, like the proposer lookahead and the
payload timeliness committees. At the start of each epoch, a validator reads its
aggregation duties of the next epoch with `get_aggregation_committee` and
`get_head_vote_aggregation_committee`. Their dependent root is
`get_shuffling_dependent_root(store, head_root, epoch)`.

Head vote duties have no lookahead. A validator learns in the slot itself, from
the post-state of the head it votes for, whether its opening wins tickets. It
can evaluate its own openings in advance for a given pair of snapshots and
snapshot boundary index.

## Beacon chain responsibilities

All validator responsibilities remain unchanged other than those noted below.

A validator serves the duties below only while its node is joined, see
[`is_joined`](./fork-choice/local-store.md#new-is_joined). On a node that is not
joined, a validator makes no proposal and sends no payload attestation, and
`get_ac_vote_head` and `get_ac_frame` return `None`, so that it casts no head
vote and no FG attestation and aggregates no head votes. Its signing records are
kept across the restart, see
[Protection best practices](#protection-best-practices).

### Block and sidecar proposal

#### Preparing for a `BeaconBlock`

At the start of its slot, the proposer of a joined node calls
[`get_ac_proposal(store)`](./fork-choice.md#new-get_ac_proposal), which returns
the head to build on with the head vote declarations and support bits of the
previous slot. Let `head` be that node. It replaces `get_head(store)` in the
inherited instructions. Proposer re-orgs do not apply, and `get_proposer_head`
is deprecated.

Let `state` be the post-state of `head.root`, read with `get_block_state` and
advanced to the slot of the proposal with `process_slots`.

The proposer builds on the full payload of `head` if
`should_build_on_full(store, head, state.slot)` returns `True`, and on its empty
payload otherwise. `head` is never pending, since `get_ac_proposal` returns a
pending head as empty. The parent block hash of the bid and the payload
preparation below both follow this choice.

*Note*: The head depends on the head votes of the previous slot that the
proposer has received by the start of its slot, so it is not known earlier. A
proposer MAY prepare payloads on the heads it expects.

##### Modified `prepare_execution_payload`

The PQ parent and EIP8453 use the same execution requests and payload envelope.

```python
def prepare_execution_payload(
    # [New in Gloas:EIP7732]
    store: Store,
    # [New in Gloas:EIP7732]
    head: ForkChoiceNode,
    state: BeaconState,
    safe_block_hash: Hash32,
    finalized_block_hash: Hash32,
    suggested_fee_recipient: ExecutionAddress,
    # [New in Gloas]
    target_gas_limit: Uint64,
    execution_engine: ExecutionEngine,
) -> PayloadId | None:
    # [New in Gloas:EIP7732]
    parent_bid = state.latest_execution_payload_bid
    if should_build_on_full(store, head, state.slot):
        envelope = store.payloads[head.root]
        # [New in EIP8453]
        # The full payload of the parent is a PQ payload
        assert isinstance(envelope, ExecutionPayloadEnvelope)
        # Make a copy of the state to avoid mutability issues
        state = state.copy()
        # Apply parent payload before computing withdrawals
        apply_parent_execution_payload(state, envelope.execution_requests)
        withdrawals = get_expected_withdrawals(state).withdrawals
        head_block_hash = parent_bid.block_hash
    else:
        withdrawals = state.payload_expected_withdrawals
        head_block_hash = parent_bid.parent_block_hash

    # Set the forkchoice head and initiate the payload build process
    payload_attributes = PayloadAttributes(
        timestamp=compute_time_at_slot(state.genesis_time, state.slot),
        prev_randao=get_randao_mix(state, get_current_epoch(state)),
        suggested_fee_recipient=suggested_fee_recipient,
        # [Modified in Gloas:EIP7732]
        withdrawals=withdrawals,
        parent_beacon_block_root=hash_tree_root(state.latest_block_header),
        # [New in Gloas:EIP7843]
        slot_number=state.slot,
        # [New in Gloas]
        target_gas_limit=target_gas_limit,
    )
    return execution_engine.notify_forkchoice_updated(
        # [Modified in Gloas:EIP7732]
        head_block_hash=head_block_hash,
        safe_block_hash=safe_block_hash,
        finalized_block_hash=finalized_block_hash,
        payload_attributes=payload_attributes,
        # [New in Gloas:EIP8070]
        custody_columns=None,
    )
```

#### Constructing the `BeaconBlockBody`

##### Head votes

Set `block.body.head_vote_declarations` and `block.body.head_vote_support_bits`
to the declarations and support bits returned by
[`get_ac_proposal`](./fork-choice.md#new-get_ac_proposal). The vote slot is
`block.slot - 1`.

Independently select up to `MAX_HEAD_VOTES` aggregates that satisfy
[`process_head_vote`](./beacon-chain.md#new-process_head_vote). They come from
the `head_vote_aggregate` [topic](./p2p-interface.md#new-head_vote_aggregate),
or the proposer builds them from the head votes it holds, with
`get_aggregate_head_vote` and `get_aggregate_head_vote_stark`. Include votes
that add uncredited voters for the canonical block of their slot. The duty slot
must be in the entering state's current or previous dynasty and in the current
or previous epoch for payment accounting. Under fast finality, the dynasty rule
can end eligibility after just a few slots, well before the epoch window closes.
Proposers may retain these aggregates beyond the lifetime of the fork-choice
message pool. They need not match any declaration.

Include at most `2 * HEAD_VOTE_COMMITTEE_SIZE` credentials across all aggregates
in the block. Recheck each credential against the including chain's duty-slot
dynasty and lotteries. A vote with positive weight on its voted head can have
zero weight for inclusion when the two chains have different duty-slot
dynasties.

Each distinct timely voter earns the proposer an inclusion reward per winning
ticket, regardless of the declaration support bits.

##### Attestations

Set `block.body.attestations` to aggregates selected from the FG attestation
pool, up to `MAX_ATTESTATIONS_PQ`. Each aggregate must satisfy the verification
conditions in
[`process_attestation`](./beacon-chain.md#modified-process_attestation),
including its round and committee encoding. Attestations with the same data
signed in different rounds are in different aggregates, since an aggregate holds
the signatures of one round.

The proposer takes aggregates from the `attestation_aggregate`
[topic](./p2p-interface.md#new-attestation_aggregate), at most one for each
attestation committee, data and round. It combines those with the same data,
round and epoch into one aggregate with `compute_on_chain_aggregate`. It MAY
also aggregate attestations that it holds itself, with
`get_aggregate_attestation` and `get_aggregate_stark`.

```python
def compute_on_chain_aggregate(network_aggregates: Sequence[Attestation]) -> Attestation:
    """
    Combine network aggregates of distinct attestation committees that have the
    same data, round and epoch.
    """
    aggregates = sorted(
        network_aggregates, key=lambda a: get_committee_indices(a.committee_bits)[0]
    )

    data = aggregates[0].data
    # [New in EIP8453]
    round = aggregates[0].round
    # [New in EIP8453]
    epoch = aggregates[0].epoch
    aggregation_bits = AggregationBits()
    # [Modified in EIP8453]
    committee_bits = AttestationCommitteeBits()
    for aggregate in aggregates:
        assert aggregate.data == data
        assert aggregate.round == round
        assert aggregate.epoch == epoch
        committee_index = get_committee_indices(aggregate.committee_bits)[0]
        assert not committee_bits[committee_index]
        committee_bits[committee_index] = Boolean(True)
        for bit in aggregate.aggregation_bits:
            aggregation_bits.append(bit)
    # [New in EIP8453]
    assert len(aggregation_bits) <= MAX_VALIDATORS_PER_AGGREGATE

    return Attestation(
        aggregation_bits=aggregation_bits,
        data=data,
        committee_bits=committee_bits,
        # [New in EIP8453]
        round=round,
        # [New in EIP8453]
        epoch=epoch,
    )
```

A proposer should prefer aggregates that add target, progress or
pending-finality participation.

Use remaining capacity for valid aggregates that pay an outstanding reward or
record activity for an assigned target. This applies even after the height
advances or the checkpoint finalizes. Keep signed votes while the duty is
pending or its inclusion window is open. A vote included before its first
assigned opportunity can be included again once it becomes payable. Check the
duties against the state at the proposed inclusion slot.

A node keeps an aggregate in its pool for as long as a chain it holds could
still include it, also after a block has included it, and keeps the pool across
restarts. The proof of a block cannot be split into the proofs of its
aggregates, so an aggregate that a node dropped when a block included it cannot
be included again if that block leaves the chain. Its attesters then cast their
votes again only in their next round, see [Height pair](#height-pair).

##### Attester slashings

Set `block.body.attester_slashings` to valid attester slashing evidence, up to
`MAX_ATTESTER_SLASHINGS_ELECTRA` items.

The evidence must satisfy `process_attester_slashing` against the state at its
position in block processing.

##### Proof

The proposer sets `body.proof` to `stark_merge_proofs(proofs, statements)`,
where `proofs` holds the proofs of the aggregates behind `body.attestations`,
ordered as the attestations are and, within each, by committee index, followed
by the proofs of the aggregates behind `body.head_votes`, ordered as the head
votes are. `statements` holds the statements that each of them proves, from
`get_attestation_statements` and `get_head_vote_statement`. The merged proof
then proves the statements that `process_stark` checks.

*Note*: A proof is of a set of claims, so a proposer can merge the proofs as
they arrive and merge the result again, rather than all of them at the start of
its slot.

### Head voting

A validator on the head vote committee of `slot` creates, signs and broadcasts a
`HeadVoteMessage` for that slot.

Every node attempts `get_ac_vote_head(store)` after block, payload and head-vote
receipts and at `get_head_vote_due_ms()` into the slot, even if none of its
validators belongs to the head vote committee. Early preparation requires all
eligible declarations across current-slot proposals in the FG tree to be held,
and all marked eligible heads of at least one such proposal to be usable (see
[`get_declared_votes_and_readiness`](./fork-choice/available-chain.md#new-get_declared_votes_and_readiness)).
At the deadline the node prepares with the held declarations, omitting the rest.
Preparation caches one head per slot and unlocks using the frozen local view
merged with current proposals. When a new prepared head becomes available,
assigned validators immediately sign, process locally and broadcast their vote
once. Unselected validators do not sign, self-admit or emit a vote. Repeated
requests in the same slot return the prepared head without unlocking again. A
`None` result means preparation is not ready yet or the deadline was missed. A
validator must never sign two different head votes for one slot.

#### Head vote data

First, the validator constructs `head_vote_data`, a
[`HeadVoteData`](./beacon-chain.md#headvotedata) object:

- Let `head` be the head selected by the AC voting procedure for `slot`.
- Set `head_vote_data.slot = slot`.
- Set `head_vote_data.beacon_block_root = head.root`.
- Set `head_vote_data.payload_status = head.payload_status`. The prepared node
  uses `PAYLOAD_STATUS_PENDING` for a current-slot block, and
  `PAYLOAD_STATUS_FULL` or `PAYLOAD_STATUS_EMPTY` for an earlier block.

The AC voting procedure applies view merge, AC locks and FG restrictions using
its voting view.

#### Construct head vote

The validator creates `head_vote_message` as a
[`HeadVoteMessage`](./beacon-chain.md#headvotemessage):

- Set `head_vote_message.proof` to `compute_vrf_proof(vrf_seed, slot)` for the
  registered VRF tree. Check for positive weight against the voted head before
  signing.
- Set `head_vote_message.validator_index = validator_index`.
- Set `head_vote_message.data = head_vote_data`.
- Set `head_vote_message.signature` to
  `get_head_vote_signature(state, head_vote_data, privkey)`.

```python
def get_head_vote_signature(
    state: BeaconState, data: HeadVoteData, privkey: Bytes32
) -> XMSSSignature:
    domain = get_domain(state, DOMAIN_HEAD_VOTE, compute_epoch_at_slot(data.slot))
    signing_root = compute_signing_root(data, domain)
    leaf_index = compute_xmss_leaf_index(data.slot, LEAF_OFFSET_HEAD_VOTE)
    return xmss_sign(privkey, leaf_index, signing_root)
```

The validator must record the selected root before signing and must not sign
another head for the same slot.

#### Broadcast head vote

The validator broadcasts `head_vote_message` on the global `head_vote`
[topic](./p2p-interface.md#new-head_vote) and processes it locally.

### Attesting

A validator attempts to create an FG attestation in the slot of its attestation
committee, `get_attestation_due_ms()` milliseconds into the slot, using the
rules below. It sends no new attestation if there is no FG source or if its
signing history suppresses the vote.

A validator that has no FG source at that time MAY attest later, until the next
slot of its committee starts. Its attestation is then signed at the leaf of the
same round, and can still be included in a later block.

#### Attestation data

First, obtain `source` from
[`get_ac_frame(store)`](./fork-choice.md#new-get_ac_frame) at or after the
support cutoff. If `source` is `None`, the validator does not attest.

Let `source_state` be the state after processing `source`:

- Let `target` be a copy of `source_state.target_checkpoint`.
- Let `recorded` be `source_state.progress_participation[validator_index]`,
  whether the chain of `source` holds a vote of the validator for that target.

If `target.root == Root()` because `source` advanced the height, set
`target.root = source.root`.

Let `entry_state = get_block_state(store, target.root)`, the state after
processing the block `target.root`, in which the chain of `source` entered the
height of `target`. At height 1 the target is the last block before the fork,
whose stored state is a PQ state that `get_block_state` reads through the
upgrade.

*Note*: Both the height pair and the finality pair come from the chain of the
source. The candidate finality pairs are read from `entry_state`, so they do not
change while the source stays at the same height; which candidate is offered
still depends on the signing record.

##### Finality pair

The validator selects the finality pair using `get_finality_vote`. When the
previous height is justified, it offers that justification, also when a later
state has finalized it. Otherwise it offers the newest pending justification of
`entry_state` that its record permits.

```python
def is_finality_pair_permitted(record: FinalitySigningRecord, checkpoint: HeightCheckpoint) -> bool:
    height, root = checkpoint.height, checkpoint.root
    previous_target = record.targets.get(height)
    if previous_target is not None and previous_target != root:
        return False
    if record.timeouts.get(height):
        return False
    lock = record.finality_locks.get(height)
    return lock is None or lock == root
```

```python
def get_finality_vote(record: FinalitySigningRecord, entry_state: BeaconState) -> HeightCheckpoint:
    if is_previous_height_justified(entry_state):
        justified = entry_state.justified_checkpoint
        if is_finality_pair_permitted(record, justified):
            return justified.copy()
        return HeightCheckpoint.empty()
    for pending in reversed(entry_state.pending_finality):
        if is_finality_pair_permitted(record, pending.checkpoint):
            return pending.checkpoint.copy()
    return HeightCheckpoint.empty()
```

*Note*: Every pending justification of `entry_state` and its justified
checkpoint are below the height of `target`.

##### Height pair

The validator selects the height pair using `get_height_vote`. It casts a vote
once, and casts it again in a later round only while the chain of the source
does not hold it.

*Note*: A vote is lost when the block that carried it leaves the chain and no
node kept its aggregate. The chain then counts the validator as absent for that
target, although its record holds the vote. Attestations with the same height
pair are not slashable, and the repeated one is signed at the leaf of its own
round. Casting a vote again is provisional. It departs from the
verified-consensus validator client, which casts each vote once.

```python
def get_height_vote(
    record: FinalitySigningRecord,
    target: HeightCheckpoint,
    recorded: bool,
) -> tuple[HeightCheckpoint, bool] | None:
    height, root = target.height, target.root
    if height == 0 or root == Root():
        return None
    lock = record.finality_locks.get(height)
    if lock is not None and lock != root:
        return None
    previous_target = record.targets.get(height)
    # A vote that the chain of the source holds is not cast again
    if recorded:
        if previous_target is not None and previous_target == root:
            return None
        if root in record.timeouts.get(height, set()):
            return None
    return target.copy(), previous_target is not None and previous_target != root
```

##### Construct data

Set `attestation_data` to
`get_finality_attestation_data(record, target, entry_state, recorded)`. If it
returns `None`, the validator sends no new attestation.

*Note*: The duplicate-vote checks suppress the entire attestation, including any
new finality pair.

```python
def get_finality_attestation_data(
    record: FinalitySigningRecord,
    target: HeightCheckpoint,
    entry_state: BeaconState,
    recorded: bool,
) -> AttestationData | None:
    assert entry_state.target_checkpoint.height == target.height
    vote = get_height_vote(record, target, recorded)
    if vote is None:
        return None
    target, timeout = vote
    finality = get_finality_vote(record, entry_state)
    return AttestationData(target=target, timeout=Boolean(timeout), finality=finality)
```

##### Record attestation

Before signing, the validator records the selected `attestation_data` and the
round of its assigned slot. If it has already signed an attestation in that
round, it sends no new attestation:

```python
def record_finality_attestation(
    record: FinalitySigningRecord,
    data: AttestationData,
    # [New in PQ]
    round: Round,
) -> None:
    # [New in PQ]
    assert round not in record.rounds
    record.rounds.add(round)
    height, root = data.target.height, data.target.root
    if data.finality != HeightCheckpoint.empty():
        record.finality_locks[data.finality.height] = data.finality.root
    if data.timeout:
        if height not in record.timeouts:
            record.timeouts[height] = set()
        record.timeouts[height].add(root)
    elif height not in record.targets:
        record.targets[height] = root
```

Selecting and recording the data must be serialized per validator key. The
record and selected data must be persisted before signing. See
[Protection best practices](#protection-best-practices) for interrupted duties.

#### Construct attestation

The validator creates `attestation` as a
[`SingleAttestation`](./beacon-chain.md#singleattestation) with the following
fields:

- Set `attestation.committee_index` to the assigned committee index.
- Set `attestation.attester_index = validator_index`.
- Set `attestation.data = attestation_data`.
- Set `attestation.round` to the round of the assigned slot.
- Set `attestation.signature` to
  `get_attestation_signature(source_state, attestation_data, epoch, attestation.round, privkey)`,
  where `epoch = get_attestation_epoch(source_state, attestation_data)`, the
  epoch of the target.

```python
def get_attestation_signature(
    state: BeaconState,
    attestation_data: AttestationData,
    # [New in EIP8453]
    epoch: Epoch,
    # [New in PQ]
    round: Round,
    # [Modified in PQ]
    privkey: Bytes32,
) -> XMSSSignature:
    # [Modified in EIP8453]
    domain = get_domain(state, DOMAIN_FINALITY_ATTESTER, epoch)
    signing_root = compute_signing_root(attestation_data, domain)
    # [Modified in PQ]
    leaf_index = compute_xmss_attestation_leaf_index(round)
    return xmss_sign(privkey, leaf_index, signing_root)
```

The signature covers `attestation.data`, but not `attestation.round` or
`attestation.committee_index`. It is signed at the leaf of `attestation.round`,
so a validator MUST NOT sign two different attestations in the same round (see
`FinalitySigningRecord.rounds`).

*Note*: `source_state.target_slot` is the slot of the target block, so every
validator signing for the same target uses the same epoch. The target is current
in the state of every chain that can include the attestation, and that state has
the same target slot.

#### Broadcast attestation

The validator broadcasts `attestation` on the `attestation_{subnet_id}`
[topic](./p2p-interface.md#new-attestation_subnet_id) and processes it locally,
where `subnet_id = compute_subnet_for_attestation(attestation.committee_index)`.

```python
def compute_subnet_for_attestation(
    # [Modified in EIP8453]
    # Removed `committees_per_slot`
    # [Modified in EIP8453]
    # Removed `slot`
    committee_index: CommitteeIndex,
) -> SubnetID:
    """
    Return the subnet of the attestation committee at ``committee_index``.
    """
    # [Modified in EIP8453]
    return SubnetID(committee_index % ATTESTATION_SUBNET_COUNT_PQ)
```

### Attestation aggregation

Validators aggregate head votes and FG attestations separately. The messages
passed to the helpers below must have valid signatures under the same domain and
leaf, and valid committee assignments for `state`.

*Note*: The helpers aggregate individual messages, and prove their signatures
with an `AttestationProof` in place of an aggregate signature.

#### Aggregation selection

For FG attestations, the aggregators for committee `index` at its scheduled
`slot` are the validators in `get_aggregation_committee(state, slot, index)`, as
`is_aggregator` checks.

For head votes, the aggregators of `slot` are the validators in
`get_head_vote_aggregation_committee(state, slot)`. An aggregator need not be on
the head vote committee of the slot.

```python
def is_head_vote_aggregator(
    state: BeaconState,
    slot: Slot,
    validator_index: ValidatorIndex,
) -> bool:
    return validator_index in get_head_vote_aggregation_committee(state, slot)
```

The aggregators of a committee are staggered in its order. Let `position` be the
aggregator's index in its aggregation committee.

*Note*: A node proves one aggregate at a time. A validator that aggregates head
votes and FG attestations in the same slot proves the head votes first.

#### Construct aggregate

##### Head votes

The aggregator collects the head votes of its slot from the `head_vote` topic
until `get_head_vote_aggregation_cutoff_ms(position)` milliseconds into the
slot. It aggregates those that vote for the head its node prepared for the slot,
`get_ac_vote_head(store)`, with the payload status of that node, and whose
opening wins tickets on the post-state of that head. If its node prepared no
head, it does not aggregate.

Construct `aggregate_vote` using `get_aggregate_head_vote` with head vote
messages for the same slot, block root and payload status, where `state` is the
post-state of the head they vote for. A validator holding several seats in the
committee contributes one signature and one voter toward the builder payment
target.

```python
def get_aggregate_head_vote(state: BeaconState, messages: Sequence[HeadVoteMessage]) -> HeadVote:
    """
    Aggregate head vote messages with identical data and distinct signers.
    """
    assert len(messages) > 0
    data = messages[0].data
    assert all(message.data == data for message in messages)
    ordered = sorted(messages, key=lambda message: message.validator_index)
    assert len({message.validator_index for message in ordered}) == len(ordered)
    for message in ordered:
        assert get_head_vote_weight(state, data.slot, message.validator_index, message.proof) > 0
    return HeadVote(
        credentials=HeadVoteCredentials(
            data=[
                HeadVoteCredential(validator_index=message.validator_index, proof=message.proof)
                for message in ordered
            ]
        ),
        data=data,
    )
```

The aggregator proves the signatures of the messages it aggregates, in the order
of the aggregate's `credentials`:

```python
def get_aggregate_head_vote_stark(
    state: BeaconState, aggregate_vote: HeadVote, signatures: Sequence[XMSSSignature]
) -> AttestationProof:
    statement = get_head_vote_statement(state, aggregate_vote)
    return stark_prove_aggregates([statement], [signatures])
```

##### FG attestations

The aggregator collects the attestations of its committee from its attestation
subnet until `get_aggregation_cutoff_ms(position)` milliseconds into the slot.
Of those signed in the round of the slot, it aggregates the ones with the `data`
that most of them carry, its own attestation included. On a tie, it takes the
`data` with the lowest `hash_tree_root(data)`.

Construct `aggregate_attestation` using `get_aggregate_attestation` with
individual attestations for the same data and round, where `state` is a state
whose target is the target of that data, such as the aggregator's source state.
Attestations cast in different epochs can be aggregated together, but
attestations cast in different rounds cannot, since their signers sign at
different XMSS leaves. They are aggregated per round.

```python
def get_aggregate_attestation(
    state: BeaconState, attestations: Sequence[SingleAttestation]
) -> Attestation:
    """
    Aggregate attestations with identical data and round, and distinct signers.
    """
    assert len(attestations) > 0
    data = attestations[0].data
    round = attestations[0].round
    assert all(a.data == data and a.round == round for a in attestations)
    participants = {a.attester_index for a in attestations}
    assert len(participants) == len(attestations)

    # [Modified in EIP8453]
    # Each signer's committee is fixed by its index
    committee_bits = AttestationCommitteeBits()
    for validator_index in participants:
        committee_bits[validator_index % ATTESTATION_COMMITTEES_PER_ROUND] = Boolean(True)

    epoch = get_attestation_epoch(state, data)
    aggregation_bits = get_attestation_aggregation_bits(state, epoch, committee_bits, participants)
    return Attestation(
        aggregation_bits=aggregation_bits,
        data=data,
        committee_bits=committee_bits,
        epoch=epoch,
        round=round,
    )
```

The aggregator proves the signatures of the attestations it aggregates. It
passes, for each committee of the aggregate in order, the signatures of that
committee's attesters in the order of the committee:

```python
def get_aggregate_stark(
    state: BeaconState, aggregate: Attestation, signatures: Sequence[Sequence[XMSSSignature]]
) -> AttestationProof:
    statements = get_attestation_statements(state, aggregate)
    return stark_prove_aggregates(statements, signatures)
```

##### Aggregation bits

`get_attestation_aggregation_bits` encodes signers in committee-index order,
matching `get_aggregate_participants` in the beacon-chain specification. The
size bound applies to all members of the represented committees, not only the
signers. Split messages into separate aggregates when the bound would be
exceeded.

```python
def get_attestation_aggregation_bits(
    state: BeaconState,
    epoch: Epoch,
    committee_bits: AttestationCommitteeBits,
    participants: set[ValidatorIndex],
) -> AggregationBits:
    """
    Encode participants in the concatenation of the selected attestation
    committees.
    """
    aggregation_bits = AggregationBits()
    represented_participants: set[ValidatorIndex] = set()
    for committee_index in get_committee_indices(committee_bits):
        committee = get_attestation_committee(state, epoch, committee_index)
        assert len(aggregation_bits) + len(committee) <= MAX_VALIDATORS_PER_AGGREGATE
        for validator_index in committee:
            is_participant = validator_index in participants
            aggregation_bits.append(Boolean(is_participant))
            if is_participant:
                represented_participants.add(validator_index)
    assert represented_participants == participants
    return aggregation_bits
```

#### Broadcast aggregate

The aggregator broadcasts its aggregate and its proof for block inclusion at its
due time, but only if no aggregate that it has received includes all of its
signers. Otherwise, gossip would ignore it, as it does any aggregate whose
signers are all in an aggregate already seen. An aggregator signs at most one
aggregate of head votes for a slot, and one of FG attestations for a round.

##### Head votes

The aggregator broadcasts `signed_aggregate_and_proof` on the
`head_vote_aggregate` [topic](./p2p-interface.md#new-head_vote_aggregate)
`get_head_vote_aggregate_due_ms(position)` milliseconds into the slot, if
`should_broadcast_head_vote_aggregate(aggregate_vote, received_aggregates)`
returns `True`.

```python
def should_broadcast_head_vote_aggregate(
    aggregate: HeadVote,
    received_aggregates: Sequence[HeadVote],
) -> bool:
    """
    Return whether no aggregate in ``received_aggregates`` with the same data
    as ``aggregate`` includes all of its voters.
    """
    voters = [credential.validator_index for credential in aggregate.credentials]
    for received in received_aggregates:
        if received.data != aggregate.data:
            continue
        received_voters = {credential.validator_index for credential in received.credentials}
        if all(voter in received_voters for voter in voters):
            return False
    return True
```

`signed_aggregate_and_proof` is a `SignedHeadVoteAggregateAndProof` whose
`message` holds the aggregator's index, `aggregate_vote` and its proof, and
whose `signature` is obtained from:

```python
def get_head_vote_aggregate_and_proof_signature(
    state: BeaconState,
    aggregate_and_proof: HeadVoteAggregateAndProof,
    privkey: Bytes32,
) -> XMSSSignature:
    slot = aggregate_and_proof.aggregate.data.slot
    domain = get_domain(state, DOMAIN_HEAD_VOTE_AGGREGATE, compute_epoch_at_slot(slot))
    signing_root = compute_signing_root(aggregate_and_proof, domain)
    leaf_index = compute_xmss_leaf_index(slot, LEAF_OFFSET_HEAD_VOTE_AGGREGATE)
    return xmss_sign(privkey, leaf_index, signing_root)
```

##### FG attestations

The aggregator broadcasts `signed_aggregate_and_proof` on the
`attestation_aggregate` [topic](./p2p-interface.md#new-attestation_aggregate)
`get_aggregate_due_ms(position)` milliseconds into the slot, if
`should_broadcast_aggregate(aggregate_attestation, received_aggregates)` returns
`True`.

```python
def should_broadcast_aggregate(
    aggregate: Attestation,
    received_aggregates: Sequence[Attestation],
) -> bool:
    """
    Return whether no aggregate in ``received_aggregates`` with the same data,
    round and committee as ``aggregate`` includes all of its attesters.
    """
    received_bits: set[tuple[bool, ...]] = set()
    for received in received_aggregates:
        if received.data != aggregate.data:
            continue
        # [New in EIP8453]
        if received.round != aggregate.round:
            continue
        if received.committee_bits != aggregate.committee_bits:
            continue
        received_bits.add(tuple(bool(bit) for bit in received.aggregation_bits))
    aggregate_bits = tuple(bool(bit) for bit in aggregate.aggregation_bits)
    return not is_non_strict_superset(received_bits, aggregate_bits)
```

`signed_aggregate_and_proof` is a `SignedAggregateAndProof` whose `message` is
`get_aggregate_and_proof(aggregator_index, aggregate_attestation, proof)`, and
whose `signature` is obtained from:

```python
def get_aggregate_and_proof_signature(
    state: BeaconState,
    aggregate_and_proof: AggregateAndProof,
    privkey: Bytes32,
) -> XMSSSignature:
    # [Modified in EIP8453]
    slot = compute_network_aggregate_slot(aggregate_and_proof.aggregate)
    domain = get_domain(state, DOMAIN_AGGREGATE_AND_PROOF, compute_epoch_at_slot(slot))
    signing_root = compute_signing_root(aggregate_and_proof, domain)
    leaf_index = compute_xmss_leaf_index(slot, LEAF_OFFSET_AGGREGATE_AND_PROOF)
    return xmss_sign(privkey, leaf_index, signing_root)
```

*Note*: See
[`process_attestation`](./beacon-chain.md#modified-process_attestation) for the
inclusion rules for live votes and recent duties.

## Protection best practices

An XMSS key MUST NOT sign two different messages at the same leaf, because that
exposes the leaf and lets others forge signatures at it. A validator client
SHOULD therefore extend its slashing protection to every message it signs. It
keeps a local record of the signing root signed at each leaf, refuses to sign a
different signing root at a recorded leaf, and records each new signing root
before signing it. Like the slashing protection database, this record must
survive restarts and move with the key.

An attestation is signed at the leaf of its round, and a head vote at a leaf of
its slot. The finality signing record and the selected head must be persisted
before signing, so that an interrupted duty is not signed again with different
data.

A message without a leaf of its own, such as a voluntary exit, is signed at a
reserved leaf, one of the first `XMSS_RESERVED_LEAVES` leaves. The signer MUST
use each reserved leaf at most once, for example by allocating them in
increasing order. The record must include the leaf of the key's preregistration,
which is signed before the validator exists.
