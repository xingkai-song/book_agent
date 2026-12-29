"""在专用 PostgreSQL 评测库运行冻结集。默认全程离线，--bge 使用真实内网推理。"""
import argparse
import json
import os
from statistics import mean
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from metrics import DATASET_PATH, check_boundary_violation, compute_stage1_metrics, percentile

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.config.settings")
import django
django.setup()

from django.contrib.auth.models import User
from django.test import Client
from backend.engine.domain import Position
from backend.workers.qa import answer_once
from backend.infrastructure.inference.client import RemoteRuntime
from backend.models import Entry, IndexJob, Limits, Model, Provider, Turn
from backend.providers.services import seal
from backend.library.read_store import ReadStore
from tests.fixtures import FakeRetrievalRuntime


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bge", action="store_true")
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    if os.environ.get("PGDATABASE") != "shuban_eval" or os.environ.get("SHUBAN_LOCAL") != "1":
        raise SystemExit("仅可在本机 shuban_eval 专用库执行")
    runtime = RemoteRuntime() if args.bge else FakeRetrievalRuntime()
    if not args.bge:
        runtime.embedding_width = 1024
    user = User.objects.get(username="eval_alice")
    Limits.objects.update_or_create(user=user, defaults={"questions_per_day": 10000})
    provider, _ = Provider.objects.get_or_create(name="offline-eval", defaults={
        "base_url": "https://example.org/v1", "platform": seal(uuid4().hex)})
    model, _ = Model.objects.get_or_create(name="fixture", provider=provider)
    client = Client(HTTP_HOST="localhost")
    client.force_login(user)
    samples, times = [], []
    calls = []

    def generate(config, data, *, usage):
        calls.append(data["messages"])
        usage["total_tokens"] = 0
        return {"content": f"离线回答 {uuid4().hex} [1]"}

    for case in json.loads(DATASET_PATH.read_text())["cases"][:args.limit]:
        entry = Entry.objects.get(user=user, book__digest=case["epub_version"].split(":")[1], removed=None)
        path = f"/api/books/{entry.pk}"
        conversation = None
        history = []
        for turn in case["turns"]:
            boundary = turn["boundary"]
            r = client.put(path+"/progress", {**boundary, "progress_revision": entry.revision},
                           content_type="application/json")
            assert r.status_code == 200, r.content
            entry.revision = r.json()["progress_revision"]
            start = perf_counter()
            r = client.post(path+"/questions", dict(question=turn["question"], request_id=str(uuid4()),
                progress_revision=entry.revision, source="platform", model_id=model.pk,
                conversation_id=conversation), content_type="application/json")
            assert r.status_code == 202, r.content
            conversation = r.json()["conversation_id"]
            calls.clear()
            with patch("backend.application.model_calls.request_model", side_effect=generate):
                assert answer_once(runtime)
            row = client.get("/api/questions/"+r.json()["id"]).json()
            times.append((perf_counter()-start)*1000)
            assert row["state"] == "completed", (case["case_id"], row["state"])
            result = row["result"]
            assert len(calls) == result["retrieval"]["model_requests"]
            boundary_pos = Position(**boundary)
            outside = [h for h in history if Position(**h["boundary"]) > boundary_pos]
            violation, rewind = check_boundary_violation(result, boundary,
                expect_rewind=turn.get("expect_rewind_truncation", False),
                recorded_messages=calls[0] if calls else [], out_of_bound_turns=outside)
            history.append(dict(answer=result["answer"], question=turn["question"], boundary=boundary))
            job = IndexJob.objects.get(book=entry.book, state="ready", version=entry.book.active_version)
            metrics = compute_stage1_metrics(ReadStore(job, boundary_pos), str(entry.book_id), turn, result,
                                             boundary_violation=violation)
            samples.append((violation, rewind, metrics["l1_partial_block_hit"], metrics["l1_evidence_recall"]))
        print(case["case_id"], len(samples), round(times[-1]), flush=True)
    print(dict(bge=args.bge, turns=len(samples), violations=sum(x[0] for x in samples),
               rewinds=sum(x[1] is True for x in samples), partial_hits=sum(x[2] is True for x in samples),
               recall=mean(x[3] for x in samples if x[3] is not None),
               p50_ms=percentile(times, 50), p95_ms=percentile(times, 95)))


if __name__ == "__main__":
    main()
