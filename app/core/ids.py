import secrets


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def new_task_id() -> str:
    return new_id("task")


def new_segment_id() -> str:
    return new_id("seg")


def new_asset_id() -> str:
    return new_id("asset")
