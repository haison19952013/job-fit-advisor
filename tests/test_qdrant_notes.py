"""`QdrantNotes` against Qdrant's in-process mode (no server). Skipped when the native libraries
(onnxruntime through fastembed) cannot load on this machine: the check runs in a child process,
because a broken build crashes Python instead of raising."""

import pytest

from src.backend.services import vector_memory as vm

try:
    vm._check_libraries_load()
except vm.NotesUnavailable as e:
    pytest.skip(str(e), allow_module_level=True)

from qdrant_client import QdrantClient


@pytest.fixture
def notes():
    return vm.QdrantNotes(QdrantClient(":memory:"), vm.HashEmbedder(), "test_notes")


def test_add_search_list_delete_with_a_user_filter(notes):
    a = notes.add("alice", "preference", "prefers remote work", "c1")
    notes.add("bob", "background", "Bob writes Go", None)
    assert (
        a["new"] is True
        and notes.add("alice", "preference", "Prefers remote work", "c2")["new"] is False
    )
    assert [n["note"] for n in notes.search("alice", "remote work")] == [
        "Prefers remote work"
    ]  # the repeat updated the wording
    assert len(notes.list("alice")) == 1 and len(notes.list("bob")) == 1
    assert notes.delete("bob", a["id"]) is False  # not Bob's
    assert notes.delete("alice", a["id"]) is True
    assert notes.list("alice") == []


def test_a_collection_built_for_another_model_is_refused():
    client = QdrantClient(":memory:")
    vm.QdrantNotes(client, vm.HashEmbedder(), "x")

    class Wide(vm.HashEmbedder):
        dim = 128

    with pytest.raises(vm.NotesUnavailable):
        vm.QdrantNotes(client, Wide(), "x")
