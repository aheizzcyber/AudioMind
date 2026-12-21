from backend.app.chunking import ChunkConfig, chunk_document


def _doc():
    return {"document_id":"d1","version_id":"v1","content":"# 第一节\n" + "甲" * 700 + "\n# 第二节\n" + "乙" * 700,
            "canonical_locator":"x.md","page_start":None,"page_end":None,"category":"audio_dsp",
            "subcategory":"fourier","language":"zh-CN"}


def test_parent_child_schema_and_provenance():
    parents, children = chunk_document(_doc())
    assert parents and children
    assert {c["parent_id"] for c in children} <= {p["parent_id"] for p in parents}
    assert all(c["document_id"] == "d1" and c["version_id"] == "v1" for c in children)
    assert all(0 <= c["char_start"] < c["char_end"] for c in children)


def test_chunk_ids_are_deterministic():
    assert chunk_document(_doc()) == chunk_document(_doc())


def test_invalid_overlap_rejected():
    try:
        chunk_document(_doc(), ChunkConfig(child_size=10, overlap=10))
    except ValueError:
        pass
    else:
        raise AssertionError("必须拒绝 overlap >= size")


def test_excluded_section_absent_from_parent_child_and_recall():
    parents, children = chunk_document(_doc(), excluded_sections={"第二节"})
    assert all("乙" not in p["content"] for p in parents)
    assert all("乙" not in c["text"] for c in children)
    assert {p["parent_id"] for p in parents} == {c["parent_id"] for c in children}
