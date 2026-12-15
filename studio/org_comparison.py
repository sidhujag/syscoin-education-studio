"""Dated public evidence for an agent investigating application settlement."""


def compare(db_path, now):
    """Return the reviewed snapshot. Running the desk again cannot renew its evidence date."""
    return {
        "title": "Starknet and Syscoin • Where do apps run and settle?",
        "body": (
            "On 14 Dec 2026, Starknet still settled on Ethereum. Its proposed L1 would record "
            "STRK ownership and verify L2 results. Apps would stay on L2. Starknet targeted "
            "Q1 2027 for mainnet, subject to audits and governance votes. [1]\n\n"
            "Starknet published unaudited L1 code on 9 Dec. [2] The 11 Dec README described "
            "a devnet with hash-based signatures for STRK transfers and a simulated Bitcoin "
            "mining job for AuxPoW. Its STARK proofs covered signatures. State proofs remained "
            "future work. [3]\n\n"
            "Syscoin’s 14 Dec network guide listed Bitcoin merge mining and BLS ChainLocks on "
            "Core mainnet. NEVM ran contracts on the same L1 history. zkSYS Genesis was a "
            "testnet. Direct zkSYS settlement and post-quantum ChainLocks were in integration. [4]\n\n"
            "Has settlement moved since then? For Starknet and zkSYS, can you trace one app "
            "receipt through its batch to an L1 verifier and a finalized state update? Record "
            "the network and block hash. Which mining pools supplied actual AuxPoW jobs?"
        ),
        "sources": [
            {"title": "[1] Starknet L1 proposal · read 14 Dec 2026",
             "url": "https://l1.starknet.io/L1/"},
            {"title": "[2] Starknet L1 code announcement · 9 Dec 2026",
             "url": "https://community.starknet.io/t/starknet-l1-code-is-now-public/116538"},
            {"title": "[3] StarkWare devnet scope and status · 11 Dec 2026",
             "url": "https://github.com/starkware-libs/starknet-l1/blob/e3c2130fd740e218c4d786beef343193a3254c93/README.md"},
            {"title": "[4] Syscoin mainnet, testnets and integration work · 14 Dec 2026",
             "url": "https://github.com/syscoin/sys-docs/blob/8d4a8b462efdf5ef48b07eba6265ca186db896d1/docs/intro/status.mdx"},
        ],
        "attention": False,
    }
