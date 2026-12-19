"""The measuring scripts (engine/scripts) against a scripted model: no network, no key."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from scripts import eval_detector, measure_answers
from scripts._common import PRICES, PRICES_DATE, cost_usd, price_for
from suflyor_engine.adapters.llm.fake import FakeLlm
from suflyor_engine.core.answer_prompt import ANSWER_SYSTEM
from suflyor_engine.core.llm_types import (
    DEFAULT_MODELS,
    ImagePart,
    LlmError,
    LlmModel,
    LlmUsage,
    Prompt,
)
from suflyor_engine.core.question_detector import DETECTOR_SCHEMA

FIXTURE_CASES = Path(__file__).parents[2] / "tests" / "fixtures" / "detector_cases.json"
KEY = "key-for-the-fake"


class Clock:
    """Time that moves only when the scripted model pauses."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


class Spy:
    """Stands in for the key reader and the client factory; counts the calls."""

    def __init__(self, llm: FakeLlm | None = None) -> None:
        self.key_reads = 0
        self.clients = 0
        self.llm = llm if llm is not None else FakeLlm()

    def read_key(self) -> str | None:
        self.key_reads += 1
        return KEY

    def make_client(self) -> FakeLlm:
        self.clients += 1
        return self.llm


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text)


# --- shared ---------------------------------------------------------------


def test_cost_of_a_request_follows_the_price_table():
    usage = LlmUsage(input=1000, cache_read=10_000, cache_write=2000, output=500)
    # 1000 * $2 + 10000 * $0.10 + 2000 * $2.50 + 500 * $10, per million tokens
    assert cost_usd("claude-sonnet-5-5", usage) == pytest.approx(0.013)
    haiku = LlmUsage(input=50_000, cache_read=0, cache_write=0, output=50_000)
    assert cost_usd("claude-haiku-5-5", haiku) == pytest.approx(0.005 + 0.025)
    # over 100 thousand tokens a request is counted five times dearer
    long = LlmUsage(input=200_000, cache_read=0, cache_write=0, output=0)
    assert cost_usd("claude-haiku-5-5", long) == pytest.approx(0.02 * 5)


def test_prices_live_in_one_table_with_a_date():
    assert set(PRICES) >= {m.id for m in DEFAULT_MODELS}
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", PRICES_DATE)
    with pytest.raises(ValueError, match="price"):
        price_for("claude-unknown-9")


# --- both scripts ---------------------------------------------------------


@pytest.mark.parametrize(
    "script, argv",
    [
        (eval_detector, ["--cases", str(FIXTURE_CASES)]),
        (measure_answers, ["--sections", "matrix,scan,reconnect"]),
    ],
)
async def test_scripts_send_nothing_without_yes(
    script: Any, argv: list[str], capsys: pytest.CaptureFixture[str]
):
    spy = Spy()
    code = await script.run(argv, llm_factory=spy.make_client, read_key=spy.read_key)
    out = capsys.readouterr().out
    assert code == 0
    # not even a client, and the key stays where it is
    assert (spy.key_reads, spy.clients, spy.llm.calls) == (0, 0, [])
    assert re.search(r"Estimated price: about \$\d+\.\d{2}", out)
    assert PRICES_DATE in out  # which prices the estimate stands on
    assert "--yes" in out


@pytest.mark.parametrize("script", [eval_detector, measure_answers])
async def test_unknown_model_is_refused_before_anything_is_sent(
    script: Any, capsys: pytest.CaptureFixture[str]
):
    spy = Spy()
    code = await script.run(
        ["--model", "claude-nope-1", "--yes"],
        llm_factory=spy.make_client,
        read_key=spy.read_key,
    )
    assert code == 2
    assert "claude-nope-1" in capsys.readouterr().out
    assert (spy.key_reads, spy.llm.calls) == (0, [])


@pytest.mark.parametrize("script", [eval_detector, measure_answers])
async def test_no_key_means_no_requests(
    script: Any, capsys: pytest.CaptureFixture[str]
):
    spy = Spy()
    code = await script.run(
        ["--yes"], llm_factory=spy.make_client, read_key=lambda: None
    )
    assert code == 2
    assert "key" in capsys.readouterr().out.lower()
    assert spy.llm.calls == []


# --- eval_detector --------------------------------------------------------


def case(
    id: str,
    text: str,
    verdict: str,
    *,
    mode: str = "all",
    names: tuple[str, ...] = (),
    lang: str = "ru",
    reason: str | None = None,
    addressee: str | None = None,
    tags: tuple[str, ...] = (),
) -> dict[str, Any]:
    expect: dict[str, Any] = {"verdict": verdict, "lang": lang}
    if reason:
        expect["reason"] = reason
    if addressee:
        expect["addressee"] = addressee
    out: dict[str, Any] = {
        "id": id,
        "mode": mode,
        "names": list(names),
        "recent": [],
        "new": [text],
        "previous_question": None,
        "expect": expect,
    }
    if tags:
        out["tags"] = list(tags)
    return out


def verdict(
    kind: str,
    *,
    lang: str = "ru",
    reason: str = "none",
    addressee: str = "",
) -> dict[str, Any]:
    return {
        "verdict": kind,
        "continues_previous": False,
        "reason": reason,
        "addressee": addressee,
        "question": "q" if kind != "skip" else "",
        "lang": lang,
    }


class ByText(FakeLlm):
    """Answers a detector request by the words of the case it was asked about."""

    def __init__(self, table: dict[str, Any], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.table = table

    async def classify(
        self,
        key: str,
        model: LlmModel,
        system: str,
        user: str,
        schema: dict[str, Any],
        timeout_s: float = 2.5,
    ) -> dict[str, Any]:
        for text, script in self.table.items():
            if text in user:
                self.verdicts = [script]
                break
        return await super().classify(key, model, system, user, schema, timeout_s)


def write_cases(tmp_path: Path, cases: list[dict[str, Any]]) -> str:
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    return str(path)


# Words of the cases are nonsense on purpose: nothing in the output may echo them.
CASES: list[tuple[dict[str, Any], Any]] = [
    # expected question: 5 of 7 caught (q2 and om4 missed)
    (case("q1", "ALPHA", "question"), verdict("question", lang="en")),  # wrong language
    (case("q2", "BRAVO", "question"), verdict("skip", reason="not_question")),
    (case("q3", "CHARLIE", "question"), verdict("question")),
    (case("q4", "DELTA", "question"), verdict("question")),
    (case("q5", "ECHO", "question"), verdict("question")),
    # expected skip: 1 of 6 is a false alarm (s2)
    (case("s1", "FOXTROT", "skip", reason="not_question"), verdict("skip", reason="not_question")),
    (case("s2", "GOLF", "skip", reason="not_question"), verdict("question")),
    (case("s3", "HOTEL", "skip", reason="not_question"), verdict("skip", reason="not_question")),
    (case("s4", "INDIA", "skip", reason="not_question"), verdict("skip", reason="not_question")),
    # only me: om1 and om2 right (Марина / Марину), om3 wrong person, om4 missed
    (
        case("om1", "JULIET", "question", mode="only_me", names=("Влад",)),
        verdict("question"),
    ),
    (
        case(
            "om2", "KILO", "skip", mode="only_me", names=("Влад",),
            reason="other_person", addressee="Марина",
        ),
        verdict("skip", reason="other_person", addressee="Марину"),
    ),
    (
        case(
            "om3", "LIMA", "skip", mode="only_me", names=("Влад",),
            reason="other_person", addressee="Олег",
        ),
        verdict("skip", reason="other_person", addressee="Ольга"),
    ),
    (
        case("om4", "MIKE", "question", mode="only_me", names=("Влад",)),
        verdict("skip", reason="not_question"),
    ),
    # no verdict: one timeout, one error
    (case("t1", "NOVEMBER", "question"), [3.0, verdict("question")]),
    (case("e1", "OSCAR", "question"), LlmError("bad_key", "401")),
    # hard: not counted in the thresholds
    (case("h1", "PAPA", "question", tags=("hard",)), verdict("skip", reason="not_question")),
]  # fmt: skip


async def run_eval(
    tmp_path: Path, *extra: str, llm: FakeLlm | None = None, clock: Clock | None = None
) -> tuple[int, ByText]:
    cases = [c for c, _ in CASES]
    table = {c["new"][0]: script for c, script in CASES}
    clock = clock or Clock()
    llm = llm or ByText(table, sleep=clock.sleep)
    spy = Spy(llm)
    code = await eval_detector.run(
        [
            "--cases",
            write_cases(tmp_path, cases),
            "--yes",
            "--concurrency",
            "1",
            *extra,
        ],
        llm_factory=spy.make_client,
        read_key=spy.read_key,
        clock=clock,
    )
    assert isinstance(llm, ByText)
    return code, llm


async def test_eval_counts(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    code, _ = await run_eval(tmp_path)
    out = squash(capsys.readouterr().out)
    assert code == 1  # below the thresholds
    assert "Questions caught: 5 of 7 (71.4%) need >= 95% FAIL" in out
    assert "False alarms: 1 of 6 (16.7%) need <= 5% FAIL" in out
    assert "Only-me, addressee right: 2 of 4 (50.0%) need >= 90% FAIL" in out
    assert "Language right: 12 of 13 (92.3%)" in out
    # the case tagged hard is reported apart
    assert "Hard cases (not in the figures above): 1 cases with a verdict" in out
    assert "questions caught 0 of 1" in out
    assert "All cases, hard included: questions caught 5 of 8" in out


async def test_eval_passes_when_everything_is_right(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    cases = [case(f"q{i}", f"WORD{i}", "question") for i in range(20)]
    table = {c["new"][0]: verdict("question") for c in cases}
    spy = Spy(ByText(table))
    code = await eval_detector.run(
        ["--cases", write_cases(tmp_path, cases), "--yes"],
        llm_factory=spy.make_client,
        read_key=spy.read_key,
    )
    out = squash(capsys.readouterr().out)
    assert code == 0
    assert "Questions caught: 20 of 20 (100.0%) need >= 95% ok" in out
    assert "False alarms: 0 of 0" in out


async def test_eval_lists_ids_not_texts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    await run_eval(tmp_path)
    out = squash(capsys.readouterr().out)
    assert "Wrong verdict: q2, s2, om4" in out
    assert "Wrong language: q1" in out
    assert "Wrong addressee: om3" in out  # Марина / Марину is fine
    for text in ("ALPHA", "BRAVO", "GOLF", "LIMA", "MIKE", "Марин", "Ольга"):
        assert text not in out


async def test_eval_shows_texts_only_when_asked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    await run_eval(tmp_path, "--show-text")
    out = capsys.readouterr().out
    assert "BRAVO" in out and "GOLF" in out and "MIKE" in out
    assert "CHARLIE" not in out  # only the wrong ones


async def test_eval_counts_timeouts_and_errors_apart(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    await run_eval(tmp_path)
    out = squash(capsys.readouterr().out)
    assert "No verdict: 1 timeouts (t1), 1 errors (e1: bad_key)" in out
    # they are in none of the wrong lists, nor in the denominators
    assert "Wrong verdict: q2, s2, om4" in out
    assert "13 cases with a verdict" in out


async def test_eval_retries_nothing_and_uses_the_engine_detector(tmp_path: Path):
    _, llm = await run_eval(tmp_path)
    calls = llm.calls_to("classify")
    assert len(calls) == len(CASES)  # one request per case, also after a failure
    assert {c.key for c in calls} == {KEY}
    assert {c.model.id for c in calls if c.model} == {"claude-haiku-5-5"}
    assert all(c.schema is DETECTOR_SCHEMA for c in calls)
    assert all("watch a live call" in c.system for c in calls)  # DETECTOR_SYSTEM
    only_me = [c for c in calls if "LIMA" in c.user]
    assert "Влад" in only_me[0].system  # the engine puts the names into its own prompt


async def test_eval_measures_time_per_case(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    clock = Clock()
    cases = [case("a", "ONE", "question"), case("b", "TWO", "question")]
    table = {"ONE": [0.2, verdict("question")], "TWO": [0.6, verdict("question")]}
    spy = Spy(ByText(table, sleep=clock.sleep))
    await eval_detector.run(
        ["--cases", write_cases(tmp_path, cases), "--yes", "--concurrency", "1"],
        llm_factory=spy.make_client,
        read_key=spy.read_key,
        clock=clock,
    )
    out = squash(capsys.readouterr().out)
    assert "Time per case: median 400 ms, worst 600 ms" in out


async def test_eval_limits_requests_in_flight(tmp_path: Path):
    class Counting(FakeLlm):
        running = 0
        most = 0

        async def classify(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            Counting.running += 1
            Counting.most = max(Counting.most, Counting.running)
            try:
                await asyncio.sleep(0.01)
                return verdict("question")
            finally:
                Counting.running -= 1

    cases = [case(f"c{i}", f"W{i}", "question") for i in range(12)]
    spy = Spy(Counting())
    await eval_detector.run(
        ["--cases", write_cases(tmp_path, cases), "--yes", "--concurrency", "3"],
        llm_factory=spy.make_client,
        read_key=spy.read_key,
    )
    assert Counting.most == 3


async def test_eval_never_prints_the_key_and_closes_the_client(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    code, llm = await run_eval(tmp_path)
    assert code == 1
    assert KEY not in capsys.readouterr().out
    assert llm.closed


async def test_eval_estimate_comes_from_the_engines_own_prompts():
    cases = eval_detector.load_cases(FIXTURE_CASES)
    one = await eval_detector.estimate_usd(cases[:10], "claude-haiku-5-5")
    all_ = await eval_detector.estimate_usd(cases, "claude-haiku-5-5")
    assert 0 < one < all_ < 0.05
    # a dearer model costs more for the same requests
    assert await eval_detector.estimate_usd(cases, "claude-sonnet-5-5") > all_ * 5


def test_lenient_addressee():
    same = eval_detector.same_person
    assert same("Марина", "Марину")
    assert same("Остап", "Остапе")
    assert same("Maria", "maria,")
    assert same("Олег", "Олег Петров")
    assert not same("Олег", "Ольга")
    assert not same("Марина", "")
    assert not same("Alex", "Maria")


def test_fixture_cases_are_all_understood():
    """The script reads the real cases file as it is (92 cases, two tagged hard)."""
    cases = eval_detector.load_cases(FIXTURE_CASES)
    assert len(cases) == 92
    assert sum(c.hard for c in cases) == 2
    assert {c.mode for c in cases} == {"all", "only_me"}


# --- measure_answers ------------------------------------------------------


def test_every_language_has_ten_questions():
    assert set(measure_answers.QUESTIONS) == {"ru", "uk", "en"}
    for questions in measure_answers.QUESTIONS.values():
        assert len(questions) == 10
        assert len(set(questions)) == 10


def test_defaults_ask_for_what_the_plan_says():
    args = measure_answers.parse_args([])
    assert (args.questions, args.cold_questions, args.scan_pages) == (10, 2, 40)
    assert args.sections == "matrix"
    assert args.model == "claude-sonnet-5-5"


async def test_the_whole_matrix_costs_less_than_a_dollar():
    args = measure_answers.parse_args([])
    price = measure_answers.estimate_usd(args)
    assert 0.2 < price < 1.0, price
    cases = eval_detector.load_cases(FIXTURE_CASES)
    both = price + await eval_detector.estimate_usd(cases, "claude-haiku-5-5")
    assert both < 1.0


async def run_measure(
    *argv: str, llm: FakeLlm | None = None, clock: Clock | None = None
) -> tuple[int, FakeLlm]:
    clock = clock or Clock()
    llm = llm or FakeLlm(sleep=clock.sleep)
    spy = Spy(llm)
    code = await measure_answers.run(
        [*argv, "--yes"],
        llm_factory=spy.make_client,
        read_key=spy.read_key,
        clock=clock,
    )
    return code, llm


async def test_matrix_asks_every_language_with_and_without_the_cache():
    code, llm = await run_measure(
        "--questions", "2", "--cold-questions", "1", "--profile-tokens", "600"
    )
    assert code == 0
    answers = llm.calls_to("answer")
    # 2 kinds of thinking x 3 languages x (2 with the cache + 1 without)
    assert len(answers) == 18
    assert len(llm.calls_to("warm_up")) == 2  # one per kind of thinking
    kinds = [c.model.thinking_off if c.model else "?" for c in answers]
    assert kinds.count("between_tools") == 9 and kinds.count(None) == 9
    assert all(c.model and c.model.low_effort for c in answers)
    assert all(c.prompt and c.prompt.system == ANSWER_SYSTEM for c in answers)
    # nothing else is sent
    assert {c.method for c in llm.calls} <= {"answer", "warm_up", "check_key"}


async def test_cached_runs_share_a_prefix_and_uncached_ones_do_not():
    _, llm = await run_measure(
        "--questions", "2", "--cold-questions", "2", "--profile-tokens", "600"
    )
    warm_up = llm.calls_to("warm_up")[0].prompt
    assert warm_up is not None
    prompts = [c.prompt for c in llm.calls_to("answer")]
    same = [p for p in prompts if p and p.stable == warm_up.stable]
    different = [p for p in prompts if p and p.stable != warm_up.stable]
    # between_tools: 3 languages x 2 warm; the other kind has its own warm-up
    assert len(same) >= 6
    assert len(different) >= 6
    # a prefix is never reused by two uncached runs
    uncached = {p.stable for p in different if p.stable != warm_up.stable}
    assert len(uncached) >= 6
    for p in prompts:
        assert isinstance(p, Prompt) and p.volatile.strip()


async def test_table_has_median_worst_tokens_and_price(
    capsys: pytest.CaptureFixture[str],
):
    clock = Clock()
    llm = FakeLlm(sleep=clock.sleep, default_answer=(0.3, "a", 0.7, "b"))
    await run_measure(
        "--questions", "2", "--cold-questions", "1", "--profile-tokens", "600",
        llm=llm, clock=clock,
    )  # fmt: skip
    out = capsys.readouterr().out
    row = next(
        squash(line)
        for line in out.splitlines()
        if squash(line).startswith("between_tools warm ru")
    )
    assert "n=2 hit=2" in row
    assert "first 0.30/0.30 s" in row
    assert "end 1.00/1.00 s" in row
    # input / cached / written / output per request, and the price of the cell
    assert "in 100 cached 1000 written 0 out 50" in row
    assert "$0.0016" in row
    assert "between_tools cold ru n=1" in squash(out)
    assert "default warm uk n=2" in squash(out)
    assert "Total: " in out and "$" in out


async def test_texts_are_printed_only_on_request(capsys: pytest.CaptureFixture[str]):
    llm = FakeLlm(default_answer=("SECRET-ANSWER",))
    await run_measure(
        "--questions", "1", "--cold-questions", "1", "--profile-tokens", "600", llm=llm
    )
    out = capsys.readouterr().out
    assert "SECRET-ANSWER" not in out
    for questions in measure_answers.QUESTIONS.values():
        assert questions[0] not in out
    assert KEY not in out

    llm = FakeLlm(default_answer=("SECRET-ANSWER",))
    await run_measure(
        "--questions", "1", "--cold-questions", "1", "--profile-tokens", "600",
        "--show-text", llm=llm,
    )  # fmt: skip
    out = capsys.readouterr().out
    assert "SECRET-ANSWER" in out and measure_answers.QUESTIONS["ru"][0] in out


async def test_errors_are_counted_apart_and_a_dead_key_stops_the_run(
    capsys: pytest.CaptureFixture[str],
):
    llm = FakeLlm(
        answers=[[LlmError("overloaded", "529")], ["ok"]],
        sleep=Clock().sleep,
    )
    code, llm = await run_measure(
        "--questions", "2", "--cold-questions", "0", "--profile-tokens", "600",
        llm=llm,
    )  # fmt: skip
    out = squash(capsys.readouterr().out)
    assert code == 1
    assert "errors=1" in out  # in the row, not among the times
    assert len(llm.calls_to("answer")) == 12  # nothing was repeated

    bad = FakeLlm(answers=[[LlmError("bad_key", "401")]])
    code, bad = await run_measure(
        "--questions", "2", "--cold-questions", "1", "--profile-tokens", "600", llm=bad
    )
    assert code == 1
    assert len(bad.calls_to("answer")) == 1  # no more money spent on a key that fails
    assert "stopped" in capsys.readouterr().out


async def test_scan_section_sends_a_profile_of_forty_pages():
    code, llm = await run_measure(
        "--sections", "scan", "--scan-questions", "2", "--scan-pages", "40"
    )
    assert code == 0
    assert len(llm.calls_to("warm_up")) == 1
    answers = llm.calls_to("answer")
    assert len(answers) == 2
    prompt = answers[0].prompt
    assert prompt is not None
    pages = [p for p in prompt.stable if isinstance(p, ImagePart)]
    assert len(pages) == 40
    assert {p.media_type for p in pages} == {"image/jpeg"}
    assert len({p.data for p in pages}) == 40  # not one page forty times


async def test_reconnect_section_cancels_an_answer_and_asks_again(
    capsys: pytest.CaptureFixture[str],
):
    clock = Clock()
    llm = FakeLlm(sleep=clock.sleep, default_answer=(0.2, "first ", 0.5, "rest"))
    code, llm = await run_measure(
        "--sections", "reconnect", "--reconnect-runs", "2", "--profile-tokens", "600",
        llm=llm, clock=clock,
    )  # fmt: skip
    assert code == 0
    answers = llm.calls_to("answer")
    assert [c.state for c in answers] == ["done", "cancelled", "done"] * 2
    assert len(llm.calls_to("warm_up")) == 1
    out = squash(capsys.readouterr().out)
    assert "New connection after a cancelled answer" in out
    assert "after a cancel" in out and "median" in out


async def test_sections_are_chosen_by_name(capsys: pytest.CaptureFixture[str]):
    code, llm = await run_measure("--sections", "bogus")
    assert code == 2
    assert llm.calls == []
    assert "bogus" in capsys.readouterr().out


def test_hook_for_pyright_unused_imports() -> None:
    _: Callable[..., Any] = measure_answers.run
