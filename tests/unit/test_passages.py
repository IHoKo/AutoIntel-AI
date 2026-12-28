import tiktoken

from autointel.retrieval.passages import split

TEXT = " ".join(f"word{n}\n" if n % 9 == 0 else f"word{n}" for n in range(400))


def test_split_covers_the_text_with_overlap() -> None:
    pieces = [piece.text for piece in split(TEXT, 100, 20)]
    starts = [TEXT.index(piece) for piece in pieces]  # exact substrings, so quotes can be checked
    ends = [start + len(piece) for start, piece in zip(starts, pieces, strict=True)]
    assert len(pieces) > 5
    assert (starts[0], ends[-1]) == (0, len(TEXT))
    assert all(starts[i + 1] < ends[i] for i in range(len(pieces) - 1))


def test_split_respects_the_size() -> None:
    assert all(piece.tokens <= 100 for piece in split(TEXT, 100, 20))


def test_split_short_empty_and_oversized() -> None:
    assert [p.text for p in split(" short text ", 100, 20)] == ["short text"]
    assert list(split("  \n", 100, 20)) == []
    huge = "x1y2" * 300
    assert [p.text for p in split(f"a {huge} b", 50, 10)] == ["a", huge, "b"]


def test_token_count_is_close_to_the_real_one() -> None:
    text = "The dealer replaced the brake booster, but the pedal still feels soft at 45 mph. " * 20
    exact = len(tiktoken.get_encoding("cl100k_base").encode(text))
    counted = sum(piece.tokens for piece in split(text, 8000, 0))
    assert abs(counted - exact) <= exact * 0.02
