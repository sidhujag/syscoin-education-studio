# Network and release status

Pinned upstream source: https://github.com/syscoin/sys-docs/blob/534a636764829659892690ddad6eb98e10ef9d0d/docs/intro/status.mdx

Syscoin Core and NEVM run on mainnet and on the Tanenbaum testnet. zkSYS Genesis is a separate public testnet that settles through Gateway on Tanenbaum NEVM.

## Mainnet and testnets {#released-networks-and-public-records}

| Network | Available today | Connect or verify |
| --- | --- | --- |
| **Syscoin Core mainnet** | SYS and UTXO assets, Bitcoin merge mining, BLS ChainLocks, and Proof of Data Availability (PoDA). | Core releases · Core RPC · Mainnet Blockbook |
| **Syscoin NEVM mainnet** | Ethereum-compatible contracts on chain ID **57**. Ordinary accounts use secp256k1 signatures. | NEVM RPC and wallet settings · Mainnet explorer |
| **Tanenbaum testnet** | Core testnet and Tanenbaum NEVM on chain ID **5700**. | Testnet Core setup · Tanenbaum explorer |
| **zkSYS Genesis testnet** | zkSYS application execution on chain ID **57057**. Edgechain batches settle on Gateway. Gateway batches settle on Tanenbaum NEVM. | Genesis quickstart · Genesis explorer |

In the worked Genesis transaction, Gateway batch **9,448** settled on Tanenbaum NEVM with a mock proof. Check the verifier and proof format for the specific batch you are inspecting.

## Development and research {#candidate-rules-design-targets-and-research}

| Work | Status |
| --- | --- |
| Post-quantum ChainLocks | **Regtest.** Core verifies hash-based Sentry votes directly. Mainnet uses BLS ChainLocks, and the mainnet activation height for post-quantum ChainLocks is unset. |
| NEVM data availability lookup | **Released.** Contracts query recent data registrations through the NEVM precompile at `0x63`. An index update in development improves handling of repeat registrations and reads during head changes. NEVM index design |
| zkSYS validity proofs | **Deployment dependent.** The zkSYS stack supports real batch proofs. Check the settlement verifier, verification key, and proof type on the deployment you use. |
| zkSYS issuance and gas credit | **Reference design.** Eligible SYS stake or Sentry collateral sets reward weight. The separate zkSYS token can fund eligible fees through the Gas Tank where the contracts are deployed and configured. |
| Bitcoin withdrawals | **Research.** The proposed bridge uses a conflicting Syscoin history referenced in a Bitcoin coinbase to challenge a withdrawal. Witness encryption is a separate research direction. |

## Verify a transaction {#follow-the-evidence-across-services}

For a transaction, use the architecture guide to find the relevant receipt, publication, and settlement record.
