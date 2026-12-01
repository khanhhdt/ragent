from functools import cached_property
from os import environ
from pathlib import Path
from threading import Lock


class OpenVINOModel:
    def __init__(self, path: str):
        self.path = Path(path)
        self.lock = Lock()

    @cached_property
    def runtime(self):
        from openvino import Core
        from transformers import AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(self.path, local_files_only=True)
        compiled = Core().compile_model(self.path / "openvino_model.xml", "CPU", {
            "PERFORMANCE_HINT": "LATENCY",
            "INFERENCE_NUM_THREADS": int(environ.get("OMP_NUM_THREADS", "2")),
        })
        inputs = [port.get_any_name() for port in compiled.inputs]
        return tokenizer, compiled, inputs

    def predict(self, texts: list[str], pairs: list[str] | None = None):
        # Both the tokenizer configuration and the default infer request are shared.
        with self.lock:
            tokenizer, compiled, inputs = self.runtime
            encoded = tokenizer(
                texts, text_pair=pairs, padding=True, truncation=True, max_length=8192, return_tensors="np",
            )
            return compiled({name: encoded[name] for name in inputs})[compiled.output(0)]
