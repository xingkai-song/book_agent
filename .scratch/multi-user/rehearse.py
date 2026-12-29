"""本机专用库练习。预先按实施记录用 import_library 核验并导入测试副本。"""
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import sys
from threading import Event, Thread
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
if os.environ.get("PGDATABASE") != "shuban_rehearsal" or os.environ.get("SHUBAN_LOCAL") != "1":
    raise SystemExit("仅在本机 shuban_rehearsal 专用库执行。")

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.config.settings")
import django
django.setup()
from django.contrib.auth.models import User
from django.db import connections
from django.test import Client

from backend.workers.qa import answer_once
from backend.models import Book, Entry, IndexJob, Model, Provider, Usage
from backend.providers.services import seal
from tests.fixtures import FakeRetrievalRuntime

epub = next(Path("books_example").glob("冰与火*.epub")).read_bytes()
run = uuid4().hex[:8]
provider = Provider.objects.create(name=run, base_url="https://example.org/v1", platform=seal("test-platform"))
model = Model.objects.create(provider=provider, name="fixture")
accounts = [User.objects.create_user(f"reader{i}-{run}") for i in range(2)]
stop = Event()
captured = []
choices = [{"source": "platform", "model_id": model.pk}, {}]


def client_for(i):
    c = Client(HTTP_HOST="localhost")
    c.force_login(accounts[i])
    return c


def upload(i):
    try:
        c = client_for(i)
        r = c.post("/api/books", epub, content_type="application/epub+zip")
        assert r.status_code == 202, r.status_code
        path = "/api/books/" + r.json()["id"]
        pos = {"chapter": [10, 40][i], "offset": [500, 1200][i], "progress_revision": 0}
        assert c.put(path+"/progress", pos, content_type="application/json").status_code == 200
        if i:
            res = c.post("/api/me/keys", {"base_url": "https://personal.example/v1", "model": "my-model",
                         "api_key": "test-personal"}, content_type="application/json")
            assert res.status_code == 200
            choices[i] = {"source": "personal", "profile_version": res.json()["version"]}
        return path
    finally:
        connections.close_all()


def worker():
    runtime = FakeRetrievalRuntime()
    runtime.embedding_width = 1024
    try:
        while not stop.is_set():
            if not answer_once(runtime):
                stop.wait(.02)
    finally:
        connections.close_all()


def generate(config, data, *, usage):
    captured.append(config.api_key)
    usage["total_tokens"] = 30
    return {"content": "测试结果 [1]"}


def load(i, qa):
    client = client_for(i)
    path = paths[i]
    assert client.get(paths[1-i]).status_code == 404
    observations = []
    try:
        for n in range(8 if qa else 80):
            start = monotonic()
            if qa:
                data = dict(request_id=str(uuid4()), question="琼恩为什么想加入守夜人？",
                            progress_revision=1, **choices[i])
                r = client.post(path+"/questions", data, content_type="application/json")
                assert r.status_code == 202, r.content
                if n == 0:
                    duplicate = client.post(path+"/questions", data, content_type="application/json")
                    assert r.json()["id"] == duplicate.json()["id"]
                while monotonic()-start < 30:
                    result = client.get("/api/questions/"+r.json()["id"]).json()
                    if result["state"] == "completed":
                        break
                    assert result["state"] in ("queued", "retrieving", "generating", "staged"), result["state"]
                    sleep(.05)
                assert result["state"] == "completed"
                boundary = ([10, 40][i], [500, 1200][i])
                assert all((ev["chapter"], ev["end"]) <= boundary for ev in result["result"]["evidence"])
            else:
                assert client.get(path+f"/chapters/{n%10}").status_code == 200
            observations.append((monotonic()-start)*1000)
        return observations
    finally:
        connections.close_all()


def summary(obs):
    vals = sorted(obs)
    return {"n": len(obs), **{f"p{p}_ms": round(vals[math.ceil(len(vals)*p/100)-1], 1) for p in [50, 95]}}


with ThreadPoolExecutor(max_workers=4) as pool:
    paths = list(pool.map(upload, [0, 1]))
    assert paths[0] != paths[1] and Book.objects.count() == IndexJob.objects.count() == 1
    with patch("backend.application.model_calls.request_model", side_effect=generate):
        threads = [Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        try:
            a, b, x, y = list(pool.map(lambda args: load(*args), [(0, False), (1, False), (0, True), (1, True)]))
        finally:
            stop.set()
            for t in threads:
                t.join()
assert captured.count("test-personal") == captured.count("test-platform") == 8
for i in (0, 1):
    assert Usage.objects.filter(user=accounts[i], debit=0 if i else 30).count() == 8
assert client_for(0).delete(paths[0]).status_code == 200
assert client_for(1).get(paths[1]+"/chapters/0").status_code == 200
print(json.dumps(dict(chapters=summary(a+b), questions=summary(x+y), calls=len(captured))))
