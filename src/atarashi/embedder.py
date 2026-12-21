"""Model embedding di proses anak.

Proses terpisah membuat worker selamat jika model kehabisan memori atau CPU tidak mendukungnya,
dan seluruh RAM model kembali begitu prosesnya ditutup.
"""
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

MODEL_NAME = "all-MiniLM-L6-v2/int8"
DIMENSIONS = 384
BATCH = 8
MAX_TOKENS = 256
TIMEOUT = 600

_session = _tokenizer = None


class EmbedderUnavailable(Exception):
    pass


class Embedder:
    def __init__(self, model_dir: Path):
        self._dir, self._pool = model_dir, None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown()
            self._pool = None

    @property
    def pid(self) -> int:
        return self._pool.submit(os.getpid).result()

    def embed(self, texts: list[str]) -> np.ndarray:
        """Vektor float32 sepanjang 1, satu baris per teks."""
        if not (self._dir / "model.onnx").is_file():
            raise EmbedderUnavailable("Model tidak ditemukan")
        if self._pool is None:
            self._pool = ProcessPoolExecutor(
                1, multiprocessing.get_context("spawn"), _load, (str(self._dir),)
            )
        try:
            return self._pool.submit(_embed, texts).result(timeout=TIMEOUT)
        except Exception as e:
            self.close()
            raise EmbedderUnavailable(f"Proses model berhenti ({type(e).__name__})") from e


def _load(model_dir: str) -> None:
    global _session, _tokenizer
    # Harus sebelum impor: build resminya mengirim telemetri ke Microsoft secara bawaan.
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    import onnxruntime
    from tokenizers import Tokenizer

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    _session = onnxruntime.InferenceSession(
        f"{model_dir}/model.onnx", options, providers=["CPUExecutionProvider"]
    )
    _tokenizer = Tokenizer.from_file(f"{model_dir}/tokenizer.json")
    _tokenizer.enable_truncation(MAX_TOKENS)
    _tokenizer.enable_padding()


def _embed(texts: list[str]) -> np.ndarray:
    parts = []
    for i in range(0, len(texts), BATCH):
        encoded = _tokenizer.encode_batch(texts[i : i + BATCH])
        ids = np.array([e.ids for e in encoded], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
        hidden = _session.run(
            None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        )[0]
        pooled = (hidden * mask[..., None]).sum(1) / mask.sum(1, keepdims=True)
        parts.append(pooled / np.linalg.norm(pooled, axis=1, keepdims=True))
    return np.concatenate(parts).astype(np.float32)
