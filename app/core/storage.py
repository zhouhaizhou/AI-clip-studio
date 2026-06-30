import json
import os


class LocalStorage:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)

    def task_dir(self, task_id: str) -> str:
        return f"tasks/{task_id}"

    def key(self, *parts: str) -> str:
        return "/".join(p.strip("/") for p in parts)

    def path(self, key: str) -> str:
        p = os.path.join(self.root, key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        return p

    def write_text(self, key: str, text: str) -> str:
        p = self.path(key)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return key

    def read_text(self, key: str) -> str:
        with open(self.path(key), "r", encoding="utf-8") as f:
            return f.read()

    def write_json(self, key: str, obj) -> str:
        return self.write_text(key, json.dumps(obj, ensure_ascii=False, indent=2))

    def read_json(self, key: str):
        return json.loads(self.read_text(key))

    def public_url(self, key: str) -> str:
        return "/files/" + key.strip("/")

    def exists(self, key: str) -> bool:
        return os.path.exists(os.path.join(self.root, key))
