from app.core import ids


def test_new_id_has_prefix_and_is_unique():
    a = ids.new_id("task")
    b = ids.new_id("task")
    assert a.startswith("task_") and len(a) > 5
    assert a != b


def test_typed_id_helpers():
    assert ids.new_task_id().startswith("task_")
    assert ids.new_segment_id().startswith("seg_")
    assert ids.new_asset_id().startswith("asset_")
