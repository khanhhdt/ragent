from functools import cached_property
from os import environ
from pathlib import Path
from queue import Queue
from threading import Lock


class OpenVINOModel:
    def __init__(self, path: str, *, num_requests: int = 2):
        self.path = Path(path)
        self.num_requests = max(1, num_requests)
        self._init_lock = Lock()
        self._tokenizer_lock = Lock()

    @cached_property
    def runtime(self):
        with self._init_lock:
            from openvino import Core
            from transformers import AutoTokenizer

            tokenizer = AutoTokenizer.from_pretrained(self.path, local_files_only=True)
            hint = "THROUGHPUT" if self.num_requests > 1 else "LATENCY"
            config: dict[str, object] = {
                "PERFORMANCE_HINT": hint,
                "INFERENCE_NUM_THREADS": int(environ.get("OMP_NUM_THREADS", "2")),
            }
            if self.num_requests > 1:
                config["NUM_STREAMS"] = str(self.num_requests)
            compiled = Core().compile_model(self.path / "openvino_model.xml", "CPU", config)
            inputs = [port.get_any_name() for port in compiled.inputs]
            output_port = compiled.output(0)
            pool: Queue = Queue(maxsize=self.num_requests)
            for _ in range(self.num_requests):
                pool.put(compiled.create_infer_request())
            return tokenizer, pool, inputs, output_port

    def predict(self, texts: list[str], pairs: list[str] | None = None):
        tokenizer, pool, inputs, output_port = self.runtime
        with self._tokenizer_lock:
            encoded = tokenizer(
                texts, text_pair=pairs, padding=True, truncation=True, max_length=8192, return_tensors="np",
            )
        feed = {name: encoded[name] for name in inputs}
        request = pool.get()
        try:
            result = request.infer(feed)[output_port]
            return result.copy() if hasattr(result, "copy") else result
        finally:
            pool.put(request)
