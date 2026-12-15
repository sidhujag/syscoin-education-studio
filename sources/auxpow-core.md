# Syscoin Core, merge mining, NEVM and finality

Pinned upstream source: https://github.com/syscoin/sys-docs/blob/8d4a8b462efdf5ef48b07eba6265ca186db896d1/docs/architecture/core.mdx

Syscoin Core validates SYS payments, data publications, and the proof of work that orders them. Sentry Nodes sign ChainLocks that finalize Core history. NEVM is Syscoin’s Ethereum-compatible execution layer. It executes smart contracts and follows the block order established by Core. Each layer has its own transaction records, block hashes, and RPC interface.

## What Bitcoin merge-mining contributes

A mining pool adds a commitment to its Syscoin block candidate in the Bitcoin-compatible mining job. Auxiliary proof of work (AuxPoW) links that candidate to the parent header through the parent coinbase transaction and two Merkle proofs. Core checks the proofs and tests the parent header’s hash against the **Syscoin** target. A pool that also meets Bitcoin’s target can submit the parent block to Bitcoin. Match the parent header hash to a block on Bitcoin’s active chain to verify that this happened. AuxPoW verification · Block validation

| Commitment | What it binds | Where to find it |
| --- | --- | --- |
| Merged-mining root | The candidate Syscoin block, through its auxiliary-chain Merkle proof. | Parent coinbase input script. |
| `sys` reference | A recent Syscoin ancestor and its height. | Parent coinbase output script, supplied as `coinbasescript` by `createauxblock`. |

For a Syscoin parent at height `p`, Core expects a reference to the largest multiple of ten at or below `p − 5`. For example, a template extending height 12,348 references height 12,340. Several successive templates can reference the same ancestor. Qualifying references published in Bitcoin also provide evidence for proposed Bitcoin-anchored fork detection. Mining RPC

## Why Bitcoin and Syscoin fit together

Pools can reuse the same SHA-256 work on both networks. Bitcoin applies its own validation, difficulty, and fork choice rules to determine which blocks pay BTC. Syscoin applies its own rules to determine which blocks pay SYS. The rollup data and contract calls published on Syscoin are validated on Syscoin. Each network can accept blocks independently. Bitcoin proof of work · Syscoin validation · Miner and beneficiary payments

## Why Core synchronizes headers first

A new node checks a candidate history’s proof of work before downloading its block bodies. Each Syscoin block header is 80 bytes. For a merge-mined block, the peer also sends the AuxPoW wrapper with the parent coinbase, Merkle proofs, and parent header. This is enough for a node to check header continuity, the difficulty required at each height, and the work and commitments in the AuxPoW proof. A header message can carry up to 2,000 headers, with a 6 MiB serialized-size limit for peers that negotiate it. Wire format · Header processing

During initial sync, Core may ask for headers in two passes. The first pass establishes sufficient cumulative work while storing only sparse commitments in memory. The second checks headers against those commitments before processing them normally. Core then downloads or reconstructs blocks and validates the transactions and ChainLocks. Header presynchronization

Near the tip, a peer can send a compact block with six-byte short transaction IDs. The receiver fills in transactions it already knows and requests missing positions. A recent blob publication still requires the full data. Compact block reconstruction · Blob relay

## Proof of work and finality

Proof of work gives Core the basis for choosing among valid candidate histories. Once a node accepts and enforces a ChainLock, it also requires new blocks to descend from the locked block. A node can therefore follow a growing tip while blocks above the last ChainLock are still awaiting finality. To check whether a deposit is covered, verify that its block is the locked block itself or one of its ancestors. ChainLock implementation · Core commands

## What survives a finality outage

| Condition | Core behavior |
| --- | --- |
| The node has no accepted ChainLock | It selects the valid chain with the most work. |
| New ChainLocks stall | It can accept valid descendants of the last locked block. Confirmation by a fresh ChainLock waits for Sentry voting to recover. |
| A candidate conflicts with an enforced ChainLock | It rejects the candidate regardless of its accumulated work. |

## Which competing branch can a new lock select?

The post-quantum ChainLock rules limit what a **new live certificate** can select on a synchronized node. An accepted lock continues to protect its history as the signing window moves forward.

1. Derive the latest eligible target height `H` from the active tip and signing schedule. The candidate must be at exactly `H`. A late certificate for an older round fails live admission.
2. Let `L` be the signing lag. At height `H − L`, the candidate and the active chain must contain the **same block hash**. This boundary is measured from the target, even when the tip has advanced beyond the first signing height.
3. Check the certificate’s authority and preserve the last durably accepted lock. The candidate chain must independently pass the difficulty, proof of work, AuxPoW where used, and block validation rules, including required live sidecar checks.

For example, suppose the latest eligible target is 1,000 and the lag is five. A branch that shares block 995 and diverges at 996 passes the ancestry test. One with a different block at 995 fails it. The first branch can still fail another check, including a conflict with an accepted lock.

The window limits certificate admission. It places no fixed depth limit on work-based reorganizations **above** the last lock during an outage. A smaller miner can win a short race by chance. Even a majority of the work cannot make an enforcing node accept a branch that removes its locked block. Proof-of-work probabilities

`IsLiveChainLockCandidateAdmissible` checks the height and shared ancestor. Historical certificate recovery and initial sync without old sidecars have separate requirements.

## Choosing the right record for a transaction

| Question | What to check |
| --- | --- |
| Did a SYS payment enter a block? | Find the UTXO transaction and verify its block hash on the Core active chain. |
| Is the Core block finalized? | Read Core’s accepted ChainLock and check that the lock covers the block’s history. |
| Did an NEVM call execute? | Query the NEVM transaction receipt. It gives the execution status, block, and logs. Follow that block’s correspondence to Core when checking finality. |
| Can I recover a published blob? | Retrieve the payload from Core or an archive and recompute its digest. |

NEVM’s `latest` tag refers to its execution head. When using `safe` or `finalized`, check the returned block and your node’s finality information. Finality information can lag during synchronization or recovery. NEVM RPC commands

## Which finality rules apply?

The post-quantum ChainLock design uses hash-based Sentry signatures. For a specific block, check the network parameters and the rules active at that height.
