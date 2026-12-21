import pytest
from backend.app.indexing import EmbeddingError, embed_batch


class Response:
    def __init__(self, payload, status=200): self.payload, self.status_code = payload, status
    def raise_for_status(self):
        if self.status_code >= 400: raise RuntimeError("http")
    def json(self): return self.payload


class Client:
    def __init__(self): self.calls = 0
    def post(self, *args, **kwargs): self.calls += 1; return Response({"embeddings": [[0.1] * 4]})


def test_batch_embedding_shape_and_payload():
    c=Client(); out=embed_batch("http://x", "bge-m3:latest", ["文本"], dimension=4, client=c)
    assert len(out)==1 and len(out[0])==4 and c.calls==1


def test_empty_text_rejected():
    with pytest.raises(ValueError): embed_batch("http://x", "m", [" "])


def test_dimension_mismatch_retries_and_fails():
    class BadClient(Client):
        def post(self, *args, **kwargs): return Response({"embeddings": [[0.1] * 3]})
    with pytest.raises(EmbeddingError): embed_batch("http://x", "m", ["文本"], dimension=4, retries=0, client=BadClient())
