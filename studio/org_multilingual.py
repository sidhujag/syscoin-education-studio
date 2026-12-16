"""On-device multilingual retrieval. No remote inference or runtime downloads."""

from hashlib import sha256
import os
from pathlib import Path
import threading

REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
MODEL = f"paraphrase-multilingual-MiniLM-L12-v2:{REVISION[:12]}:fp32"
ASSETS = {
    "model.onnx": "10f7a088420252b26caf819236ca2c9d2987afd0fc06fec7553b542a5655a05a",
    "tokenizer.json": "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8",
}
COMPACT_FILE = "model_qint8_avx512.onnx"
COMPACT_ASSETS = {
    # This revision has identical bytes for its signed int8 x86 and ARM exports.
    COMPACT_FILE: "783fea82d71a58179b830a4dbd2d58447e640609e98eedf9ffa12622d375a672",
    "tokenizer.json": ASSETS["tokenizer.json"],
}


def location():
    override = os.getenv("STUDIO_MEMORY_MODEL_DIR")
    return Path(override) if override else Path.home()/".cache"/"syscoin-studio"/REVISION


def verified(path):
    digest = sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024*1024), b""):
            digest.update(block)
    return digest.hexdigest() == (COMPACT_ASSETS if path.name == COMPACT_FILE else ASSETS)[path.name]


class Multilingual:
    """Mean pooling over unmasked tokens. Queries and documents use the same vector space."""

    tag = MODEL

    def __init__(self, directory, *, compact=False):
        if compact:
            self.tag = MODEL.removesuffix("fp32") + "int8"
        assets = COMPACT_ASSETS if compact else ASSETS
        if not all(verified(directory / name) for name in assets):
            raise ValueError("The local language model files do not match the supported revision.")
        import onnxruntime as ort
        from tokenizers import Tokenizer
        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning","0")
        self.session = ort.InferenceSession(str(directory / (COMPACT_FILE if compact else "model.onnx")),
                                           sess_options=options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=128)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        self.lock = threading.Lock()

    def encode(self, texts, *, query=False):
        import numpy as np
        result = []
        for start in range(0, len(texts), 8):
            with self.lock:
                batch = self.tokenizer.encode_batch(texts[start:start+8])
                token_ids = np.array([b.ids for b in batch], dtype=np.int64)
                mask = np.array([b.attention_mask for b in batch], dtype=np.int64)
                hidden, = self.session.run(None, {"input_ids":token_ids,"attention_mask":mask,
                                                "token_type_ids":np.zeros_like(token_ids)})
                # Sum and mean have the same direction after L2 normalization.
                pooled = np.einsum("ijk,ij->ik",hidden,mask.astype(np.float32))
                for row in pooled:
                    norm = np.linalg.norm(row)
                    if norm > 0 and np.isfinite(norm):
                        result.append((self.tag, (row / norm).astype("<f4").tobytes()))
                    else:
                        result.append(None)
        return result

    def close(self):
        self.session = None
