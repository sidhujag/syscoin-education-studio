"""zkSYS Genesis 1.0.0. Read offline JSON-RPC batches from standard input."""
import json
import re
import sys


def quantity(value):
    if not isinstance(value, str) or not re.fullmatch(r"0x(?:0|[1-9a-f][0-9a-f]{0,15})", value):
        raise ValueError("Invalid RPC quantity")
    return int(value, 16)


def read(batch, chain):
    rows = {}
    for row in batch:
        key = row["id"]
        if type(key) is not int or key in rows or row["jsonrpc"] != "2.0" or "error" in row:
            raise ValueError("Expected one successful reply per request")
        rows[key] = row["result"]
    if set(rows) not in ({1, 2}, {1, 2, 3, 4}):
        raise ValueError("Incomplete batch")
    if quantity(rows[1]) != chain:
        return {"status": "wrong-network"}
    height = quantity(rows[2])
    if 3 not in rows:
        return {"status": "head", "height": height}
    receipt, block = rows[3], rows[4]
    number = quantity(receipt["blockNumber"])
    if (number > height or number != quantity(block["number"])
            or receipt["blockHash"] != block["hash"]
            or receipt["transactionHash"] not in block["transactions"]):
        return {"status": "wrong-block"}
    if quantity(receipt["status"]) != 1:
        return {"status": "reverted"}
    return {"status": "included", "depth": height - number}


if __name__ == "__main__":
    from configuration import CHAIN, BUILD
    try:
        results = [read(batch, CHAIN) for batch in json.load(sys.stdin)]
    except (KeyError, ValueError, TypeError):
        sys.exit("Invalid offline JSON-RPC fixture")
    print(json.dumps({"build": BUILD, "results": results}, sort_keys=True))
