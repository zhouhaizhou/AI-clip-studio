# 单价：每 1M token 美元（claude-api skill 当前表）
PRICES = {
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
}


def cost(model: str, input_tokens, output_tokens) -> float:
    if not model or model not in PRICES or input_tokens is None or output_tokens is None:
        return 0.0
    pin, pout = PRICES[model]
    return (input_tokens / 1_000_000) * pin + (output_tokens / 1_000_000) * pout
