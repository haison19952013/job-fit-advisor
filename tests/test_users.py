"""The users file: hashed keys, create/rotate, reload on change, fail closed."""

import json

import pytest

from src.backend.harness.users import UserStore, add_user, hash_key


def test_add_user_stores_only_a_hash_and_the_key_works(tmp_path):
    path = tmp_path / "users.json"
    key = add_user(path, "carol", name="Carol")
    text = path.read_text()
    assert key not in text  # the key itself is never stored
    assert json.loads(text)["carol"]["api_key_sha256"] == hash_key(key)
    store = UserStore(path)
    assert store.lookup(key) == "carol" and store.user("carol").name == "Carol"
    assert store.lookup("wrong") is None and store.lookup(None) is None


def test_existing_user_needs_rotate_and_rotation_replaces_the_key(tmp_path):
    path = tmp_path / "users.json"
    old = add_user(path, "carol", name="Carol")
    with pytest.raises(ValueError, match="exists"):
        add_user(path, "carol")
    new = add_user(path, "carol", rotate=True)
    store = UserStore(path)
    assert store.lookup(old) is None and store.lookup(new) == "carol"
    assert store.user("carol").name == "Carol"  # name kept


def test_changes_are_picked_up_without_a_restart(tmp_path):
    path = tmp_path / "users.json"
    store = UserStore(path)
    assert store.lookup("anything") is None  # no file yet: nobody is authorized
    key = add_user(path, "dave")
    assert store.lookup(key) == "dave"


def test_unreadable_or_invalid_file_authorizes_nobody(tmp_path):
    path = tmp_path / "users.json"
    key = add_user(path, "erin")
    store = UserStore(path)
    assert store.lookup(key) == "erin"
    path.write_text("{ not json", encoding="utf-8")
    assert store.lookup(key) is None
    path.write_text(json.dumps({"erin": {"api_key_sha256": "short"}}), encoding="utf-8")
    assert store.lookup(key) is None
