# Reproduce Studio’s PDF preview assets

[The chat reader](work-and-conversations.md#share-and-play-media) loads `pdfjs-dist@6.5.438` on the first PDF preview. [pdf-reader.js](../portal/pdf-reader.js) passes the file bytes to PDF.js and paints one page on a canvas. The worker and the JavaScript image decoders load from the portal origin. WebAssembly, XFA and annotation rendering are disabled.

The two minified modules come from `legacy/build/`. The decoders come from `wasm/`. Studio ships the package’s [Apache 2.0 license](../portal/pdfjs-license.txt) and [JBIG2 and OpenJPEG notices](../portal/pdfjs-decoder-licenses.txt) alongside them.

| Archive source under `package/` | Published filename | SHA-256 |
| --- | --- | --- |
| `legacy/build/pdf.min.mjs` | `pdf.mjs` | `522ad2c83bc8a0010e7f0cc60d0892b77c8d2bf2c9702dc12288311d94270f42` |
| `legacy/build/pdf.worker.min.mjs` | `pdf.worker.mjs` | `b4c8353ded0d88d2e2009574a29eb4e0c3ff7e942ecdf51ef5f71566a9667f31` |
| `wasm/jbig2_nowasm_fallback.js` | `jbig2_nowasm_fallback.js` | `70150223396487e1ccfef7eac61fc780074ad7fcc9e843b702a8a3bc23107494` |
| `wasm/openjpeg_nowasm_fallback.js` | `openjpeg_nowasm_fallback.js` | `2855f1590e7fd7abbbf204cd13a5c09d30c92fe2c9313fb72b64aa763fe8b4f3` |
| `LICENSE` | `pdfjs-license.txt` | `0d542e0c8804e39aa7f37eb00da5a762149dc682d7829451287e11b938e94594` |
| Four notices combined below | `pdfjs-decoder-licenses.txt` | `5242b2c414c6ed2c11b3015b261d2646750e91249d87a4fb56579b8b4a788d9c` |

From the repository root, set `ARCHIVE` to the local npm tarball for this version. The following check verifies npm’s SHA-512 integrity value, reconstructs all six files in memory and compares them with `portal/`.

```sh
python3 -B - "$ARCHIVE" <<'PY'
import base64, hashlib, io, sys, tarfile
from pathlib import Path

data = Path(sys.argv[1]).read_bytes()
integrity = "sha512-vg8Pw1x+AFKy4AMDvhuWl5cOYV8d698UoEANoFFhc79hqXDnZQqnOXoxw3HG907WHOg1JYOvLhP756boddFxpA=="
if "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode() != integrity:
    raise SystemExit("Unexpected PDF.js archive")
with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as package:
    def read(name):
        return package.extractfile("package/" + name).read()

    files = {"pdf.mjs": read("legacy/build/pdf.min.mjs"),
             "pdf.worker.mjs": read("legacy/build/pdf.worker.min.mjs"),
             "pdfjs-license.txt": read("LICENSE")}
    for codec in ("jbig2", "openjpeg"):
        filename = codec + "_nowasm_fallback.js"
        files[filename] = read("wasm/" + filename)
    notices = []
    for name in ("LICENSE_JBIG2", "LICENSE_PDFJS_JBIG2", "LICENSE_OPENJPEG", "LICENSE_PDFJS_OPENJPEG"):
        lines = read("wasm/" + name).split(b"\n")
        notices.append(f"=== {name} ===\n\n".encode() + b"\n".join(line.rstrip() for line in lines))
    files["pdfjs-decoder-licenses.txt"] = b"\n".join(notices)

for name, content in files.items():
    if Path("portal", name).read_bytes() != content:
        raise SystemExit("Mismatch in " + name)
    print(hashlib.sha256(content).hexdigest(), name)
PY
```

`python3 -B scripts/build_portal.py` copies the files to `public/` without an npm install. Keep [the deployment filter](../.vercelignore) and [build list](../scripts/build_portal.py) in sync. Run `node --test tests/cloud_gateway.cjs` to check packaging and response policies.
