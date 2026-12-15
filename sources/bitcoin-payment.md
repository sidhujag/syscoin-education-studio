# Verify a Bitcoin output

Ask a Bitcoin Core node with the block available for getrawtransaction using the transaction ID, verbose output and the explicit Bitcoin block hash. With that hash supplied, inspect in_active_chain. A true value reports that the block containing the transaction is on this node's active chain at the time of the query.

Look at the transaction's vout entries. Compare the amount in BTC and the locking script (scriptPubKey) to the expected payment. For a proposed mining reward the relevant transaction is the parent candidate's coinbase. An output paying a pool does not establish that a particular member received a separate payout.

An unavailable block or missing response leaves the check unresolved. This check is time-specific. A BTC output by itself cannot identify the person controlling the destination.

Source: https://developer.bitcoin.org/reference/rpc/getrawtransaction.html
