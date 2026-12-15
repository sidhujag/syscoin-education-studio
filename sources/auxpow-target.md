# Which target does Syscoin use for merge mining?

[Syscoin Core documentation](https://docs.syscoin.org/docs/architecture/core) explains that “Pools can reuse the same SHA-256 work on both networks.”

[Syscoin v5.1.3](https://github.com/syscoin/syscoin/blob/ff8df9b44d603faf3cf78af28c633a066a8ec9a7/src/validation.cpp#L1871-L1878) calls `CheckProofOfWork(block.auxpow->getParentBlockHash(), block.nBits, params)`.

The hash comes from the parent header. The Syscoin child supplies the target in `block.nBits`. Syscoin also checks the AuxPoW commitment linking the child to the parent coinbase and header.

[Syscoin rejects](https://github.com/syscoin/syscoin/blob/ff8df9b44d603faf3cf78af28c633a066a8ec9a7/src/validation.cpp#L4921-L4922) a block if `block.nBits != GetNextWorkRequired(pindexPrev, &block, consensusParams)`.

For a valid target, [Syscoin's rejection test](https://github.com/syscoin/syscoin/blob/ff8df9b44d603faf3cf78af28c633a066a8ec9a7/src/pow.cpp#L133-L150) is `if (UintToArith256(hash) > bnTarget)`. Equality passes.

Suppose Bitcoin requires 10 or less and Syscoin allows 40 or less. In this toy example, a parent hash of 25 passes Syscoin's target and fails Bitcoin's. Assume all other Syscoin checks pass.

Syscoin can accept that child block. Bitcoin rejects this parent, so its proposed coinbase earns no BTC. To establish a Bitcoin payment, check the actual transaction on Bitcoin's active chain.

Code excerpts from Syscoin Core v5.1.3 are covered by the [MIT license](licenses/syscoin-core.txt).
