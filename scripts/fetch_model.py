"""Unduh model embedding dengan versi dan hash terkunci: fetch_model.py <folder>"""
import hashlib
import sys
import urllib.request
from pathlib import Path

# Konversi ONNX int8 dari sentence-transformers/all-MiniLM-L6-v2, lisensi Apache-2.0.
BASE = "https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9"
FILES = {
    "model.onnx": ("onnx/model_int8.onnx", "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1"),
    "tokenizer.json": ("tokenizer.json", "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0"),
}

target = Path(sys.argv[1])
target.mkdir(parents=True, exist_ok=True)
for name, (path, expected) in FILES.items():
    with urllib.request.urlopen(f"{BASE}/{path}", timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != expected:
        sys.exit(f"Hash {path} tidak cocok")
    (target / name).write_bytes(data)
    print(name, len(data))
