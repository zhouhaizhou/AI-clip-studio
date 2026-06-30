from app.core.storage import LocalStorage


def test_key_and_path(tmp_path):
    s = LocalStorage(str(tmp_path))
    k = s.key("task_1", "artifacts", "transcript.json")
    assert k == "task_1/artifacts/transcript.json"
    p = s.path(k)
    assert p.startswith(str(tmp_path))


def test_write_read_json_roundtrip(tmp_path):
    s = LocalStorage(str(tmp_path))
    k = s.key("task_1", "artifacts", "x.json")
    s.write_json(k, {"a": 1})
    assert s.read_json(k) == {"a": 1}
    assert s.exists(k)


def test_public_url(tmp_path):
    s = LocalStorage(str(tmp_path))
    assert s.public_url("tasks/task_1/proxy/preview.mp4") == "/files/tasks/task_1/proxy/preview.mp4"
