"""Return the commits behind the Syscoin Core tag referenced by an assignment."""
import json
import re
import subprocess
import sys

payload = json.load(sys.stdin)
match = re.search(r"\bv?(5\.\d{1,2}\.\d{1,2})\b", payload["topic"] + " " + payload["question"])
tag = "v" + match[1] if match else "v5.1.3"
origin = "https://github.com/syscoin/syscoin.git"
proc = subprocess.run(["git","ls-remote",origin,"refs/tags/"+tag,"refs/tags/"+tag+"^{}"],
                      capture_output=True, text=True, timeout=8, check=True)
refs = [line.split() for line in proc.stdout.splitlines()]
print(json.dumps({"status":"ok" if refs else "unavailable", "tag":tag,"refs":refs,"url":"https://github.com/syscoin/syscoin/releases/tag/"+tag}))
