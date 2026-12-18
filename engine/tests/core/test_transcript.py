from suflyor_engine.core.stt_types import SttEndpoint, SttUpdate
from suflyor_engine.core.transcript import TranscriptAssembler


def upd(
    final: str = "",
    pending: str = "",
    lang: str | None = "ru",
    end_ms: int | None = None,
) -> SttUpdate:
    return SttUpdate(final=final, pending=pending, lang=lang, end_ms=end_ms)


def test_partial_then_final_builds_utterance():
    a = TranscriptAssembler("them")
    partial, done = a.feed(upd("Привет ", "как", end_ms=400))
    assert partial == "Привет как" and done is None
    partial, done = a.feed(upd("как дела?", "", end_ms=1200))
    assert partial == "Привет как дела?" and done is None
    partial, done = a.feed(SttEndpoint())
    assert partial is None and done is not None
    assert done.text == "Привет как дела?"
    assert done.id == 1
    assert done.source == "them"
    assert done.lang == "ru"
    assert done.start_ms == 400 and done.end_ms == 1200


def test_language_is_majority_of_final_text():
    a = TranscriptAssembler("them")
    a.feed(upd("a" * 5, lang="en"))
    a.feed(upd("б" * 20, lang="ru"))
    a.feed(upd("", pending="x" * 100, lang="en"))  # pending text does not vote
    _, done = a.feed(SttEndpoint())
    assert done is not None and done.lang == "ru"


def test_mid_sentence_switch_keeps_one_utterance():
    a = TranscriptAssembler("them")
    _, d1 = a.feed(upd("Я думаю, ", lang="ru", end_ms=900))
    _, d2 = a.feed(upd("that is a good idea", lang="en", end_ms=2100))
    p3, d3 = a.feed(upd(" — так и сделаем", lang="ru", end_ms=3000))
    assert (d1, d2, d3) == (None, None, None)
    assert p3 == "Я думаю, that is a good idea — так и сделаем"
    _, done = a.feed(SttEndpoint())
    assert done is not None
    assert done.text == "Я думаю, that is a good idea — так и сделаем"
    assert done.lang == "ru"  # 19 non-space ru characters vs 15 en
    _, nothing = a.feed(SttEndpoint())
    assert nothing is None  # exactly one utterance


def test_empty_utterance_is_skipped():
    a = TranscriptAssembler("them")
    a.feed(upd("  ", pending=" "))
    _, done = a.feed(SttEndpoint())
    assert done is None
    a.feed(upd("Да.", end_ms=100))
    _, done = a.feed(SttEndpoint())
    assert done is not None and done.id == 1  # the skipped one took no id


def test_empty_endpoint_clears_shown_partial():
    a = TranscriptAssembler("them")
    partial, _ = a.feed(upd("", pending="эм"))
    assert partial == "эм"
    partial, done = a.feed(SttEndpoint())
    assert partial == "" and done is None


def test_ids_increase_per_source():
    them = TranscriptAssembler("them")
    me = TranscriptAssembler("me")
    ids = []
    for a in (them, me, them, them, me):
        a.feed(upd("слово"))
        _, done = a.feed(SttEndpoint())
        assert done is not None
        ids.append((done.source, done.id))
    assert ids == [("them", 1), ("me", 1), ("them", 2), ("them", 3), ("me", 2)]


def test_unchanged_text_gives_no_partial():
    a = TranscriptAssembler("them")
    assert a.feed(upd("", pending="как"))[0] == "как"
    assert a.feed(upd("", pending="как"))[0] is None


def test_flush_finishes_open_utterance_with_pending_tail():
    a = TranscriptAssembler("them")
    a.feed(upd("Слово ", pending="незакон", end_ms=700))
    done = a.flush()
    assert done is not None and done.text == "Слово незакон" and done.id == 1
    assert a.flush() is None


def test_start_ms_from_provider_when_given():
    a = TranscriptAssembler("them")
    a.feed(SttUpdate("", "При", "ru", 300, 150))
    a.feed(SttUpdate("Привет ", "как", "ru", 600, 120))  # revised: started earlier
    a.feed(SttUpdate("как дела?", "", "ru", 1200, 650))
    _, done = a.feed(SttEndpoint())
    assert done is not None and (done.start_ms, done.end_ms) == (120, 1200)


def test_start_ms_falls_back_to_first_end_without_provider_start():
    a = TranscriptAssembler("them")
    a.feed(upd("Привет ", end_ms=400))
    a.feed(upd("как дела?", end_ms=1200))
    _, done = a.feed(SttEndpoint())
    assert done is not None and (done.start_ms, done.end_ms) == (400, 1200)


def test_times_without_end_ms_follow_previous_utterance():
    a = TranscriptAssembler("them")
    a.feed(upd("раз", end_ms=1000))
    a.feed(SttEndpoint())
    a.feed(upd("два", end_ms=None))
    _, done = a.feed(SttEndpoint())
    assert done is not None and done.start_ms == 1000 and done.end_ms == 1000
