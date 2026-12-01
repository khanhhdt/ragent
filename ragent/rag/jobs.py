from ragent.models import EvaluationRun, Job


def evaluate(db, services, job: Job):
    from evaluation.run import evaluate_run

    item = db.get(EvaluationRun, job.target_id)
    if item and item.tenant_id == job.tenant_id:
        evaluate_run(db, services, item)


def mark_evaluation_failed(db, job: Job):
    item = db.get(EvaluationRun, job.target_id)
    if item:
        item.status = "failed"
        item.result = {"code": job.error}
