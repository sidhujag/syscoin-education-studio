# Bitcoin mining, pool shares and payouts

One miner can earn both BTC and SYS from the same hashing work when both blocks enter their respective active chains and both rewards pay the miner.

[Bitcoin](https://developer.bitcoin.org/reference/block_chain.html#block-headers) defines `nBits` as “An encoded version of the target threshold this block’s header hash must be less than or equal to.”

[Bitcoin Core v30.0](https://github.com/bitcoin/bitcoin/blob/d0f6d9953a15d7c7111d46dcb76ab2bb18e5dee3/src/validation.cpp#L3924-L3928) calls `CheckProofOfWork(block.GetHash(), block.nBits, consensusParams)`.

For a valid target, [Bitcoin Core rejects a high hash](https://github.com/bitcoin/bitcoin/blob/d0f6d9953a15d7c7111d46dcb76ab2bb18e5dee3/src/pow.cpp#L161-L171) with `if (UintToArith256(hash) > bnTarget)`.

Meeting a target lets the miner submit a candidate block. Nodes also check the transactions and other block rules. A valid block can still end up outside the active chain.

[Bitcoin's mining guide](https://developer.bitcoin.org/devguide/mining.html#pool-mining) calls a submission “a share because it proves the miner did a share of the work.”

A pool can set an easier target and credit a share even if Bitcoin rejects the header. The guide describes a typical pool job. “This usually means that the coinbase transaction must pay the pool.”

Check the pool's terms for each coin. To verify a member's separate Bitcoin payout, get the payout transaction ID from the pool and check the output to the member's expected destination.

Bitcoin Core code excerpts are covered by the [MIT license](https://github.com/bitcoin/bitcoin/blob/d0f6d9953a15d7c7111d46dcb76ab2bb18e5dee3/COPYING).
