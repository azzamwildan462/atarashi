import builtins
import os
import signal
from pathlib import Path

import numpy as np
import pytest

from atarashi import embedder
from atarashi.embedder import Embedder, EmbedderUnavailable

MODEL = Path(__file__).parents[1] / "bench" / "models" / "all-MiniLM-L6-v2"


def test_missing_model_is_unavailable(tmp_path):
    with pytest.raises(EmbedderUnavailable):
        Embedder(tmp_path).embed(["x"])


@pytest.mark.skipif(not (MODEL / "model.onnx").exists(), reason="model tidak ada; diuji lewat check-model di CI")
class TestRealModel:
    def test_similar_meaning_is_closer(self):
        with Embedder(MODEL) as e:
            a, b, c = e.embed(["robot path planning", "finding collision-free trajectories", "baking bread"])
        assert a.dtype == np.float32 and np.linalg.norm(a) == pytest.approx(1, abs=1e-4)
        assert a @ b > a @ c + 0.2

    def test_killed_model_process_is_reported_not_fatal(self):
        with Embedder(MODEL) as e:
            e.embed(["x"])
            os.kill(e.pid, signal.SIGKILL)
            with pytest.raises(EmbedderUnavailable):
                e.embed(["y"])


def test_runtime_telemetry_is_off_before_import(monkeypatch):
    """onnxruntime mengirim data pemakaian ke Microsoft kecuali variabel ini diatur sebelum impor."""
    monkeypatch.delenv("ORT_DISABLE_TELEMETRY", raising=False)
    seen = {}

    class Stop(Exception):
        pass

    def spy(name, *args, **kwargs):
        if name == "onnxruntime":
            seen["value"] = os.environ.get("ORT_DISABLE_TELEMETRY")
            raise Stop
        return real(name, *args, **kwargs)

    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", spy)
    with pytest.raises(Stop):
        embedder._load("x")
    assert seen["value"] == "1"
