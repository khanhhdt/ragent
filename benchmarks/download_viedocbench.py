import json
from pathlib import Path
from huggingface_hub import snapshot_download

ROOT = Path("artifacts/viedocbench/raw")
sel = json.loads((ROOT / "vidocparse_120_selection.json").read_text(encoding="utf-8"))

allow_patterns = [
    "manifest.jsonl",
    "exclude_from_training.json",
    "meddies/*",
    "meddies/**",
    "mdpvi/*",
    "mdpvi/**",
    *sel["patterns"],
]

print(f"Downloading meddies + mdpvi + {len(sel['samples'])} vidocparse samples ({len(allow_patterns)} patterns)...")
snapshot_download(
    repo_id="GreenNode/VieDocOCR-Benchmark",
    repo_type="dataset",
    local_dir=str(ROOT),
    allow_patterns=allow_patterns,
    max_workers=8,
)
print("Download completed.")
