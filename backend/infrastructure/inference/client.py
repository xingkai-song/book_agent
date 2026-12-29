import json
from urllib.request import Request, urlopen

import numpy as np
from django.conf import settings


class RemoteRuntime:
    def __init__(self, background=False):
        self.background = background

    def call(self, path, **body):
        req = Request(settings.BGE_URL + path, json.dumps(body, ensure_ascii=False).encode(),
                      {"Authorization": "Bearer " + settings.BGE_TOKEN, "Content-Type": "application/json"})
        with urlopen(req, timeout=240) as response:
            return json.load(response)

    def embed(self, texts):
        return np.asarray(self.call("/embed", texts=texts, background=self.background), dtype="<f4")

    def rerank(self, question, passages):
        return self.call("/rerank", question=question, texts=passages)
