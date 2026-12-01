"""
STARK proofs of XMSS signatures: a concatenation stand-in, which the tests use,
and leanVM aggregates, which networks use.
"""

import py_lean_pq as leanpq

from eth_consensus_specs.utils import xmss

STUB_PROOF = b""

# The most proofs that leanVM merges at a time
LEANVM_MAX_CHILDREN = 16

# Flag to prove and verify with leanVM instead of the concatenation stand-in.
# A leanVM proof shows that each public key signed its statement's message, but
# not at which leaf. Proving is far slower than concatenation, so the tests
# leave it off. It has no effect while XMSS is inactive.
leanvm_active = False


def _claims(statements):
    """
    The leanVM claims of ``statements``, one for each public key: the key and
    the statement's message. leanVM proves a set of claims, so they are returned
    sorted and without repetition.
    """
    return sorted(
        {
            (bytes(pubkey), bytes(statement.message))
            for statement in statements
            for pubkey in statement.pubkeys
        }
    )


def ProveAggregates(statements, signatures):
    """
    Prove ``signatures``, for each of ``statements`` the signatures of its
    public keys in order. The stand-in concatenates them. When XMSS is inactive,
    a stub proof is returned.
    """
    if not xmss.xmss_active:
        return STUB_PROOF
    assert len(statements) == len(signatures)
    for statement, statement_signatures in zip(statements, signatures, strict=True):
        assert len(statement.pubkeys) == len(statement_signatures)
    if leanvm_active:
        signed = {}
        for statement, statement_signatures in zip(statements, signatures, strict=True):
            for pubkey, signature in zip(statement.pubkeys, statement_signatures, strict=True):
                signed[(bytes(pubkey), bytes(statement.message))] = bytes(signature)
        if len(signed) == 0:
            return STUB_PROOF
        return leanpq.aggregate(
            xmss=[(pubkey, message, signature) for (pubkey, message), signature in signed.items()]
        ).to_bytes()
    return b"".join(
        bytes(signature)
        for statement_signatures in signatures
        for signature in statement_signatures
    )


def MergeProofs(proofs, statements=None):
    """
    Merge ``proofs`` of lists of statements into one proof of their
    concatenation. ``statements`` holds the statements that each proof proves,
    which leanVM needs and the stand-in, which concatenates the proofs, does
    not. When XMSS is inactive, a stub proof is returned.
    """
    if not xmss.xmss_active:
        return STUB_PROOF
    if leanvm_active:
        assert statements is not None
        level = []
        for proof, proof_statements in zip(proofs, statements, strict=True):
            claims = _claims(proof_statements)
            if len(claims) == 0:
                # A proof of no claims is empty
                assert len(bytes(proof)) == 0
                continue
            level.append(leanpq.Aggregate.from_bytes(bytes(proof), claims))
        if len(level) == 0:
            return STUB_PROOF
        while len(level) > 1:
            next_level = []
            for start in range(0, len(level), LEANVM_MAX_CHILDREN):
                children = level[start : start + LEANVM_MAX_CHILDREN]
                if len(children) == 1:
                    next_level.append(children[0])
                else:
                    next_level.append(leanpq.aggregate(children=children))
            level = next_level
        return level[0].to_bytes()
    return b"".join(bytes(proof) for proof in proofs)


def VerifyAggregates(statements, proof):
    """
    Check that ``proof`` proves ``statements``. The stand-in checks that it
    holds, for each of ``statements`` in turn and each of its public keys in
    order, a signature that ``xmss.Verify`` accepts. When XMSS is inactive,
    every proof is accepted.
    """
    if not xmss.xmss_active:
        return True
    proof = bytes(proof)
    if leanvm_active:
        claims = _claims(statements)
        if len(claims) == 0:
            return len(proof) == 0
        try:
            leanpq.Aggregate.from_bytes(proof, claims)
        except (ValueError, leanpq.LeanPqError):
            return False
        return True
    offset = 0
    for statement in statements:
        for pubkey in statement.pubkeys:
            signature = proof[offset : offset + xmss.SIGNATURE_SIZE]
            if len(signature) != xmss.SIGNATURE_SIZE:
                return False
            if not xmss.Verify(pubkey, statement.leaf_index, statement.message, signature):
                return False
            offset += xmss.SIGNATURE_SIZE
    return offset == len(proof)
