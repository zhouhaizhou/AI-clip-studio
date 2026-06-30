from app.worker.providers.base import CropProvider


class CenterCrop(CropProvider):
    name = "center"

    def analyze(self, video_path, clips, target_aspect="9:16"):
        return {c["id"]: {"aspectRatio": target_aspect, "mode": "center", "keyframes": []}
                for c in clips}
