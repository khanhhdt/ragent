import json
from pathlib import Path

from evaluation.run import (
    ChitchatCase,
    Corpus,
    evaluate,
    evaluate_router,
    evidence_recall_at_k,
    list_datasets,
)
from ragent.indexes import Chunk


def test_golden_bizdocbench_v1_validates_and_is_listed():
    eval_dir = Path(__file__).resolve().parent.parent / "evaluation"
    dataset_file = eval_dir / "golden-bizdocbench-v1.json"
    assert dataset_file.is_file()
    corpus = Corpus.model_validate_json(dataset_file.read_bytes())
    assert corpus.version == "golden-bizdocbench-v1"
    assert len(corpus.cases) >= 80
    assert len(corpus.chitchat_cases) >= 20
    categories = {c.category for c in corpus.cases}
    assert {"single_hop", "multi_evidence", "table", "cross_lingual", "followup", "filtered", "unanswerable"}.issubset(
        categories
    )
    listed = {item["id"] for item in list_datasets(str(eval_dir))}
    assert "golden-bizdocbench-v1" in listed
    assert "golden-v1" not in listed


def test_evidence_recall_normalizes_table_delimiters():
    chunks = [
        Chunk("c1", "t", "v", "iPhone net sales | $209,586 million | FY2025", 1),
        Chunk("c2", "t", "v", "Unrelated text here", 2),
    ]
    assert evidence_recall_at_k(chunks, ["iPhone net sales │ $209,586 million"], k=10) == 1.0
    assert evidence_recall_at_k(chunks, ["iPhone net sales", "missing span"], k=10) == 0.5


def test_evaluate_supports_router_filters_followup_and_by_category(env, tmp_path):
    # Upload two documents with different media types so filter precision is exercised.
    up1 = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("policy.txt", b"The approval deadline for purchase orders is 48 hours.", "text/plain")},
        data={"title": "policy.txt", "visibility": "tenant"},
    )
    up2 = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("notes.md", b"# Remote Work\nRemote work allowance is 2 days per week.", "text/markdown")},
        data={"title": "notes.md", "visibility": "tenant"},
    )
    assert up1.status_code == 202 and up2.status_code == 202
    assert env.process() is True
    assert env.process() is True

    suite = {
        "version": "test-upgraded-v1",
        "cases": [
            {
                "id": "single-1",
                "language": "en",
                "split": "test",
                "category": "single_hop",
                "question": "What is the purchase order approval deadline?",
                "expected": "48 hours",
                "relevant_titles": ["policy.txt"],
                "expected_evidence": ["approval deadline for purchase orders is 48 hours"],
            },
            {
                "id": "filtered-1",
                "language": "en",
                "split": "test",
                "category": "filtered",
                "question": "What is the remote work allowance?",
                "expected": "2 days per week",
                "relevant_titles": ["notes.md"],
                "expected_evidence": ["Remote work allowance is 2 days per week"],
                "filters": {"media_types": ["text/markdown"]},
            },
            {
                "id": "followup-1",
                "language": "en",
                "split": "test",
                "category": "followup",
                "question": "What is the allowance for it?",
                "expected": "2 days per week",
                "relevant_titles": ["notes.md"],
                "history": [["Tell me about remote work policy.", "We have a remote work policy."]],
            },
            {
                "id": "unans-1",
                "language": "en",
                "split": "test",
                "category": "unanswerable",
                "question": "What is the lunar base catering budget?",
                "expected": "",
                "relevant_titles": [],
            },
        ],
        "chitchat_cases": [
            {"id": "cc-1", "language": "vi", "text": "Xin chào!", "expect_chitchat": True, "expected_intent": "greeting"},
            {"id": "neg-1", "language": "en", "text": "What is the purchase order approval deadline?", "expect_chitchat": False},
        ],
    }
    ds_path = tmp_path / "suite.json"
    ds_path.write_text(json.dumps(suite), encoding="utf-8")

    from ragent.models import Member

    alice_id = env.client.get("/v1/me", headers=env.auth("alice")).json()["id"]
    with env.services.sessions() as db:
        alice = db.get(Member, alice_id)
        report = evaluate(db, env.services, alice, ds_path, "test", generate=True, modes=["hybrid"])

    assert "router" in report
    assert report["router"]["cases"] == 2
    assert report["router"]["metrics"]["false_positive_rate"] == 0.0

    hybrid = report["variants"]["hybrid"]
    metrics = hybrid["metrics"]
    assert metrics["recall_at_10"] == 1.0
    assert metrics["evidence_recall_at_10"] == 1.0
    assert metrics["filter_precision"] == 1.0
    assert metrics["followup_recall_at_10"] == 1.0
    assert metrics["abstention_accuracy"] == 1.0
    assert set(hybrid["by_category"].keys()) == {"filtered", "followup", "single_hop", "unanswerable"}


def test_evaluations_datasets_endpoint_requires_operator(env):
    forbidden = env.client.get("/v1/evaluations/datasets", headers=env.auth("alice"))
    assert forbidden.status_code == 403
    ok = env.client.get("/v1/evaluations/datasets", headers=env.auth("operator"))
    assert ok.status_code == 200
    assert isinstance(ok.json(), list)


def test_ci_real_subset_manifest_and_golden_consistency():
    corpus_path = Path("evaluation/ci/corpus-real-subset.json")
    golden_path = Path("evaluation/ci/golden-real-subset.json")
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    suite = Corpus.model_validate_json(golden_path.read_bytes())

    assert len(corpus["documents"]) >= 5
    titles = set()
    for entry in corpus["documents"]:
        file_path = corpus_path.parent / entry["path"]
        assert file_path.is_file() and file_path.stat().st_size > 0, f"Missing CI document: {file_path}"
        titles.add(entry["title"])

    answerable = [case for case in suite.cases if case.relevant_titles]
    assert len(answerable) >= 10
    for case in answerable:
        assert set(case.relevant_titles).issubset(titles)

    # CI subfolder must not clutter the UI's top-level evaluation dataset list
    listed_ids = {item["id"] for item in list_datasets("evaluation")}
    assert "golden-real-subset" not in listed_ids
    assert "corpus-real-subset" not in listed_ids
