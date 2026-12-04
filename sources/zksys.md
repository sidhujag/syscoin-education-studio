# Follow a zkSYS batch through settlement

Pinned upstream source: https://github.com/syscoin/sys-docs/blob/534a636764829659892690ddad6eb98e10ef9d0d/docs/architecture/zksys.mdx

zkSYS runs Ethereum-compatible applications on chains called Edgechains. An Edgechain executes transactions and publishes its batch data to Syscoin Core. **Gateway**, the shared settlement chain, checks a batch’s commitment and proof, then settles its own batches on NEVM. Edgechains can share that path while setting their own execution and fee policies. zkSYS server

The Genesis example below uses a test verifier on Tanenbaum NEVM. See network and release status for deployments and verifier modes for the real-proof configuration.

## What zkSYS uses from each layer

| Layer | What zkSYS uses it for |
| --- | --- |
| Core and ChainLocks | Order publications and finalize Core history. |
| PoDA | Publish the complete encoded batch data. A reader can fetch and hash the blobs. The Edge commit on Gateway carries their ordered identifiers. |
| Gateway | Accept Edgechain batch commitments and proofs. |
| NEVM | Settle Gateway batches. |
| Airbender and the settlement verifier | Prove execution in batches and verify succinct claims about the state changes. |
| SYS-linked issuance and fees | Allocate a separate reward token using base-asset stake and eligible collateral. Use that token for eligible execution fees through the Gas Tank. |

## Follow an application transaction

```mermaid
flowchart TB
    accTitle: Real-proof zkSYS design — follow the bytes, proof and two settlements
    accDescr: The batcher publishes full blobs to Core and puts their ordered IDs in the Edge commit on Gateway. Gateway checks a DA metadata lookup and the wrapped proof. The Gateway block containing Edge batch execution belongs to a Gateway batch that settles on NEVM.
    Batch["Seal a batch of zkSYS blocks"] --> Encode["Encode batch dataand derive blob IDs"]
    Encode -->|Full blobs| Core["Publish on Syscoin Core"]
    Encode -->|Ordered blob IDs| Gateway["Commit, prove and executethe Edge batch on Gateway"]
    Core -.->|DA metadata lookup| Gateway
    Batch --> Prove["Prove the state changebound to the DA commitment"]
    Prove -->|Real wrapped proof| Gateway
    Core -->|Retrieve and hash| Reader["Reader checks published bytes"]
    Gateway -->|Gateway blocks| GBatch["Seal a Gateway batch"]
    GBatch -->|Gateway commitment and proof| NEVM["Settle on Syscoin NEVM"]
```

1. **Read the local receipt.** The sequencer orders the payment in an Edgechain block. The receipt records its execution status and logs. A batch later groups that block with others.
2. **Identify the published data.** The batcher derives a 32-byte BLAKE2s ID from each encoded blob and submits the full blobs to Core. For 5 MiB of application data, the Edge commit carries three IDs, **96 bytes** in its blob-ID field. Anyone with a copy can hash each blob and match it against the ordered list. Batch publication · Encoding and exact wire sizes
3. **Check execution against that data.** The proving program derives the blob IDs from the batch it executed. Keccak-256 commits to the IDs in order. The wrapped proof binds the state transition to the batch commitment. To accept it, the real verifier must check the proof against the agreed public input. A reader who wants to inspect a published payload fetches its bytes from Core or a retaining archive. Proving guest · Ordered commitment · Settlement public input
4. **Match the two settlements.** Find the Edge batch’s execution event on Gateway. Its Gateway block belongs to a numbered Gateway batch. On NEVM, match that range to the Gateway batch’s commit, proof and execution records. Before submitting the Gateway commit, the node checks its own DA publications and the forwarded Edge blob references under its configured finality policy. Gateway commit checks

Try the two-settlement check on Genesis. Edge block **10,968** belongs to Edge batch **10,436**. Gateway executed that batch in **block 31,362**. In turn, Gateway batch **9,448** covers blocks **31,360–31,362** and settled on Tanenbaum NEVM. The five public records span **22 minutes 37 seconds**. The NEVM proof transaction for this Gateway batch used the V8 testnet mock format. Trace the transaction and decode the proof format

## Why there are two proof stages

The V32 server code separates execution V7 from proving V8. In the V8 proof path a worker proves the RISC-V batch program with Airbender. FRI is a low-degree test used by the proof system to check polynomial encodings of execution constraints. Merkle commitments bind queries to previously committed data. The server verifies the submitted proof and binds its output to the expected batch public input and program. Proof shape, recursion, and batch input checks all matter to what the verifier has accepted. Execution and proving versions · V8 proof verifier · Airbender source

The separate SNARK stage aggregates and wraps proof work for an EVM-friendly verifier. The real proof producer checks that the deployed wrapper identifies itself as production mode and exposes the expected canonical verification key. An installed wrapper and valid public-input binding are part of the settlement security model. With a PLONK wrapper, the end-to-end system also has the wrapper's cryptographic and setup assumptions. The wrapper makes the proof cheap to verify in an EVM contract, at the cost of carrying those assumptions through settlement. Wrapper readiness · Wrapper implementation · Airbender prover implementation

## What Gateway changes

Gateway processes compact references from multiple Edgechains. Each chain publishes its full batch data on Core and puts an ordered list of 32-byte digests in its Gateway commit. The validity proof binds execution to the data commitment. Edgechains still share Gateway’s capacity for transaction processing, proving, and settlement. Publication format · Testnet measurements

1. **Admit a commitment.** In compact-reference mode, Gateway verifies the commitment format and checks availability through its configured Core DA node. The v0.24.4 admission path checks metadata in a bounded batch and can fall back to a configured archive for missing entries. A reader can obtain the full payload and verify its digest. Admission does not itself download and hash every blob or establish confirmation. Availability check · DA client and archive lookup
2. **Recover outstanding publications.** If a publication stalls and the configured recovery policy allows another attempt, the finality gate can fetch the full blob, authenticate it against its digest, and republish it. Recovery depends on bytes still being available, a funded wallet, and the bounded recovery rules. Authenticated recovery path
3. **Check finality before settling.** Gateway's commit path checks its own publications and forwarded Edge commitments against the configured policy. The NEVM `0x63` precompile exposes registered digest membership as a separate on-chain interface. An application that needs to prove historical availability, replay, or ChainLock ancestry needs the corresponding evidence. Gateway commit gate · NEVM membership check

## SYS collateral, issuance, and gas

SYS is the native balance on zkSYS. The zkSYS token is a separate 18-decimal ERC-20 issued on the Edgechain. In the reference design, native SYS staked on zkSYS and eligible Core Sentry collateral determine how accounts share scheduled zkSYS issuance. Wallets can use their issued or acquired zkSYS to prepay execution fees through the gas tank. Token contract · Reference deployment and roles

```mermaid
flowchart TB
    accTitle: Reference contracts — how SYS stake can lead to a zkSYS gas payment
    accDescr: Vault stake and observed Sentry collateral determine reward weight. Eligible accounts can claim scheduled zkSYS, deposit it for gas credit, and spend that credit on eligible fees. Base fees create surplus available to burn.
    Stake["Native SYS stakein the Edgechain vault"] --> Weight["Eligible reward weight"]
    Core["Eligible Sentry collateralobserved through NEVM"] --> Weight
    Weight --> Issuer["Reference issuer contractClaim scheduled zkSYS issuance"]
    Issuer --> Tank["Deposit zkSYS for gas credit"]
    Tank --> Charge["Pay an eligible execution fee"]
    Charge --> Refund["Refund and priority tipremain as credits"]
    Charge --> Burn["Consumed credit freestokens for a later burn"]
```

### Collateral and issuance

1. **Stake native SYS.** The staking vault holds native SYS on zkSYS and reports an account's balance to the reward registry. A withdrawal lowers the account's stake and returns native SYS from its vault balance. Native staking vault
2. **Recognize Core Sentry collateral.** The NEVM registry bridge derives collateral height from the registered Sentry address via precompile `0x62` and enqueues a membership observation for the Edgechain registry. Each relay samples the addresses supplied to it, so membership and reward weights depend on updates reaching zkSYS, including removals and replacements. The resulting weight can depend on collateral seniority and whether service accounting is active. Registry bridge · Membership update path
3. **Claim scheduled rewards.** The weight registry feeds periodic issuance accounting. Eligible accounts claim the rewards attributed to them and the issuer mints the ERC-20. The cumulative schedule applies 20%, 12%, and 8% of the remaining cap in the first three schedule years, then 5% per year, prorated over periods, subject to the 210 million zkSYS cap. SYS stake affects the share of this schedule. The token has its own supply and carries no contractual right to redeem it for SYS. Reward weight registry · Issuer schedule and claims

The reference configuration grants the issuer `MINTER_ROLE` and the Gas Tank `BURNER_ROLE`. Role administrators can change those assignments, and the proxy administrator can upgrade the token. Token role checks · Bootstrap authority wiring

### Paying execution fees

1. **Fund gas credit.** With an ERC-20 allowance, `fund` deposits zkSYS for the caller. `fundFor` deposits for another account, and that recipient owns the resulting credit. The tank holds one atomic zkSYS unit for each atomic credit unit. A holder can withdraw unused credit as zkSYS. Gas tank funding, typed balances, and withdrawals
2. **Precharge.** The bootloader validates the sender's native SYS balance first. An ordinary transaction needs enough native balance for its value and maximum fee requirement even when it ultimately pays from the tank. Sufficient tank credit and execution resources allow the bootloader to precharge credit at the same numeric atomic-unit fee amount. Otherwise it can pay in native SYS. This native balance check is distinct from reward-eligible Sentry collateral and vault stake. Native balance validation · Bootloader fee selection
