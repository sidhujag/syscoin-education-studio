# Network status and activation

Pinned upstream source: https://github.com/syscoin/sys-docs/blob/8d4a8b462efdf5ef48b07eba6265ca186db896d1/docs/intro/status.mdx

Syscoin Core and NEVM share one settlement history. A zkSYS receipt shows execution on an application chain. To check direct settlement on NEVM, you also need the deployment’s contract addresses and verifier configuration.

## Mainnet and testnets

| Network | Available today | Connect or verify |
| --- | --- | --- |
| **Syscoin Core mainnet** | SYS and UTXO assets, Bitcoin merge mining, BLS ChainLocks, and Proof of Data Availability (PoDA). | Core releases · Core RPC · Mainnet Blockbook |
| **Syscoin NEVM mainnet** | Ethereum-compatible contracts on chain ID **57**. Ordinary accounts use secp256k1 signatures. | NEVM RPC and wallet settings · Mainnet explorer |
| **Tanenbaum testnet** | Core testnet and Tanenbaum NEVM on chain ID **5700**. | Testnet Core setup · Tanenbaum explorer |
| **zkSYS Genesis testnet** | zkSYS application execution on chain ID **57057**. Verify the settlement contract for the batch you are checking. | Genesis quickstart · Genesis explorer · Check a receipt |

## Development and research

| Work | Status |
| --- | --- |
| Core spending | **Integration.** Check which spending policies Core enforces on your network. Check the preparation rules for SHRINCS payments and the separate activation height for post-quantum ChainLocks. |
| Post-quantum ChainLocks | **Integration.** The SHRINCS signing design separates operator and scheduled voting keys. No mainnet activation height is set for these rules. |
| NEVM data availability lookup | **Released.** Contracts query recent data registrations through the NEVM precompile at `0x63`. Check the Core publication separately for its block and ChainLock coverage. |
| Direct zkSYS settlement | **Integration.** In the native proof path, Core verifies the GKR/WHIR proof and NEVM checks its receipt. Confirm Core activation, the NEVM proof index at `0x67` and the settlement contract’s recursion hash before using this path. |
| Frame accounts | **Integration on zkSYS, planned for NEVM.** The native zkSYS account policy uses SHRINCS and replaces its key commitment on authorization. Check the account’s actual validation and recovery rules. |
| zkSYS issuance and gas credit | **Reference design.** Eligible SYS stake or Sentry collateral sets reward weight. The separate zkSYS token can fund eligible fees through the Gas Tank where the contracts are deployed and configured. |
| Bitcoin withdrawals | **Research.** The proposed bridge uses a conflicting Syscoin history referenced in a Bitcoin coinbase to challenge a withdrawal. Witness encryption is a separate research direction. |

## Verify a transaction

For a transaction, use the architecture guide to find the relevant receipt, publication, and settlement record.
