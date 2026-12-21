"""Ukur waktu muat, waktu embedding, dan puncak RAM satu model ONNX."""
import json
import os
import resource
import sys
import time
from pathlib import Path

os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # harus sebelum impor onnxruntime

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

model_dir = Path(sys.argv[1])
texts = json.loads(Path(__file__).with_name("abstracts.json").read_text())

t0 = time.perf_counter()
opts = ort.SessionOptions()
opts.intra_op_num_threads = 1
opts.inter_op_num_threads = 1
session = ort.InferenceSession(
    str(model_dir / "model.onnx"), opts, providers=["CPUExecutionProvider"]
)
tok = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
tok.enable_truncation(256)
tok.enable_padding()
names = {i.name for i in session.get_inputs()}
load_s = time.perf_counter() - t0

t0 = time.perf_counter()
count = 0
for i in range(0, len(texts), 8):
    enc = tok.encode_batch(texts[i : i + 8])
    ids = np.array([e.ids for e in enc], dtype=np.int64)
    mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
    feed = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
    out = session.run(None, {k: v for k, v in feed.items() if k in names})[0]
    count += len(out)
embed_s = time.perf_counter() - t0

print(json.dumps({
    "model": model_dir.name,
    "papers": count,
    "load_s": round(load_s, 2),
    "embed_s": round(embed_s, 2),
    "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
}))
