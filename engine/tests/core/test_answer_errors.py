"""Exceptions let go of what their frames hold."""

from suflyor_engine.core.answer_errors import drop_frames


def raised(text: str, context: BaseException | None = None) -> Exception:
    try:
        raise ValueError(text)
    except ValueError as e:
        e.__context__ = context
        return e


def test_the_whole_chain_is_freed():
    first = raised("first")
    last = raised("last", raised("middle", first))
    drop_frames(last)
    assert last.__traceback__ is None
    assert last.__context__ is not None and last.__context__.__traceback__ is None
    assert first.__traceback__ is None


def test_chain_that_goes_round_ends():
    """Python itself does not stop at such a chain made by hand."""
    a, b, c = raised("a"), raised("b"), raised("c")
    a.__context__, b.__context__, c.__context__ = b, c, b
    drop_frames(a)
    assert [e.__traceback__ for e in (a, b, c)] == [None] * 3


def test_nothing_to_free():
    drop_frames(None)
