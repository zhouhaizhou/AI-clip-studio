from app.worker.providers.base import PackagingProvider


class MockPackaging(PackagingProvider):
    name = "mock"
    prompt_version = "mock-pkg-v1"

    def generate(self, candidate, transcript_text, platform_style=None, variants=1):
        return [{
            "title": candidate.title,
            "hook": candidate.hook,
            "cover_text": candidate.title[:12],
            "recommendation": "适合做成竖屏知识短视频。",
            "tags": candidate.tags,
            "risk_level": "low",
        }]
