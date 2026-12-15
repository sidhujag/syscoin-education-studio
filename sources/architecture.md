# How the Syscoin stack fits together

Pinned upstream source: https://github.com/syscoin/sys-docs/blob/8d4a8b462efdf5ef48b07eba6265ca186db896d1/docs/architecture/overview.mdx

A payment and the contract that authorized it need to agree on one history. Syscoin’s base layer (L1) has two parts. **Core** tracks which funds can be spent, checks published data and locks blocks into history with ChainLocks. **NEVM** runs Ethereum-compatible contracts. Each Core block identifies its corresponding NEVM block, so both follow the same history. Core and NEVM

With **zkSYS**, an app can run on its own chain, called an **Edgechain**. It groups transactions into batches and publishes the batch data to Core. In the direct settlement design, Core checks a proof for the whole batch and NEVM checks the corresponding receipt. Applications share the cost of verification across the transactions they include. Nodes can check the result without repeating every application transaction. zkSYS architecture · Network status

## Where one zkSYS batch goes

<figure className="batch-path" aria-label="zkSYS execution, data publication, proving, and settlement">
  <div className="batch-stage">
    <strong>zkSYS Edgechain</strong>
    <p>Execute transactions and group them into a batch.</p>
  </div>
  <div className="batch-branches">
    <div className="batch-branch">
      <strong>Publish on Core</strong>
      <p>Publish the full batch data. Each blob has a 32-byte fingerprint.</p>
    </div>
    <div className="batch-branch">
      <strong>Prove execution</strong>
      <p>Core verifies that the transactions produced the claimed result under the app’s rules.</p>
    </div>
  </div>
  <div className="batch-stage batch-join">
    <strong>Settle on NEVM</strong>
    <p>Match Core’s proof receipt to the expected batch and record the result.</p>
  </div>
  <div className="batch-arrow" aria-hidden="true" />
  <div className="batch-stage">
    <strong>Verify finality</strong>
    <p>Check that a ChainLock covers the Core block anchoring the settlement.</p>
  </div>
  <figcaption>Publication and proving can proceed in parallel after the batch is sealed.</figcaption>
</figure>

Two labs authorize an 80 SYS telescope booking. The payment is in batch 24. Try a proof for batch 25 to see why a valid proof for another batch cannot settle this payment.

### Which record answers which question?

| To check… | Look up |
| --- | --- |
| Whether the application processed the transaction | The Edgechain receipt and event logs. |
| Which data was published | The Core publication and matching blob digests. After expiry, retrieve the bytes from an archive. Verify a blob |
| Whether Core finalized the publication | The accepted ChainLock and the publication block's ancestry. ChainLock coverage |
| Whether the batch settled | The native receipt and NEVM batch execution event. Match the chain, batch, expected inputs and verifier. Check the settlement |
| Whether the settlement is final | Match the NEVM execution block to its Core anchor. A ChainLock must cover that anchor. A lock on the publication alone is insufficient. |
| Whether a cross-chain transfer completed | The execution record on the destination chain. Cross-chain messages |

## Why Core and zkSYS run at different speeds

Core targets a block every 150 seconds. Edgechains set their own execution cadence and can issue receipts before publication and settlement. Batching spreads settlement and proof work across many transactions. Independent validation costs · zkSYS transaction lifecycle

## Connecting settlement back to Bitcoin

Auxiliary proof of work lets participating Bitcoin miners reuse their work to mine Core blocks. Syscoin nodes validate that work against Syscoin’s target. It can qualify even when the Bitcoin network never accepts the parent block.

The checkpoint design gives NEVM a reference to a Bitcoin block hash. A contract can check evidence about a Bitcoin payment against that reference while BTC stays on Bitcoin. It still needs evidence of inclusion and a confirmation policy.

In the opposite direction, miners can publish a Syscoin ancestor reference in a Bitcoin coinbase. The bridge research uses those references to detect conflicts in the history claimed by a withdrawal. Bitcoin-anchored fork detection

## When an application can stay on Core

SYS and Syscoin Platform Tokens can move directly as UTXOs. For eligible unconfirmed token transfers, a recipient can query Z-DAG for the node's current view of conflicts. Check block inclusion and ChainLocks for confirmation and finality. UTXO assets · Z-DAG status codes

## Issuance tied to the base

In the zkSYS issuance design, eligible SYS stake or Sentry collateral sets reward weight. Users can deposit the separate zkSYS reward token into the Gas Tank to pay eligible fees. zkSYS issuance and fees

## Why use hashes in several layers?

| Use | Role of the hash |
| --- | --- |
| Merge mining | SHA-256 measures proof of work. |
| Data publication | A versioned digest commits to the blob bytes. |
| Spending | A fresh output can commit to a spending policy while keeping its public key hidden until use. |
| Post-quantum ChainLocks | Hash-based signatures authenticate Sentry operators and their votes. |
| zkSYS proofs | Hash commitments bind the prover to data checked by the proof system. |

Proof of Data Availability · Post-quantum ChainLocks · zkSYS verification
