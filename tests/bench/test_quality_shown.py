from scripts.bench.quality_eval import _shown  # pyright: ignore[reportPrivateUsage]


def test_cut_off_answers_are_marked() -> None:
    assert _shown({"answer": "a", "finish_reason": "length"}).endswith("output-length limit)_")
    assert _shown({"answer": "a", "finish_reason": "stop"}) == "a"
    assert _shown({"answer": "a"}) == "a"
