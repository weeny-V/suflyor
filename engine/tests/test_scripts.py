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
    assert re.search(
        r"Estimated price: typically about \$\d+\.\d{2}, at most \$\d+\.\d{2}", out
    )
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
    (case("e1", "OSCAR", "question"), LlmError("overloaded", "529")),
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
    cases += [case("s1", "SKIPPED", "skip", reason="not_question")]
    cases += [case("m1", "MINE", "question", mode="only_me", names=("Влад",))]
    table = {c["new"][0]: verdict("question") for c in cases[:20] + cases[-1:]}
    table["SKIPPED"] = verdict("skip", reason="not_question")
    spy = Spy(ByText(table))
    code = await eval_detector.run(
        ["--cases", write_cases(tmp_path, cases), "--yes"],
        llm_factory=spy.make_client,
        read_key=spy.read_key,
    )
    out = squash(capsys.readouterr().out)
    assert code == 0
    assert "Questions caught: 21 of 21 (100.0%) need >= 95% ok" in out
    assert "False alarms: 0 of 1 (0.0%)" in out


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
    assert "No verdict: 1 timeouts (t1), 1 errors (e1: overloaded)" in out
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
    """The script reads the real cases file as it is (110 cases, two tagged hard)."""
    cases = eval_detector.load_cases(FIXTURE_CASES)
    assert len(cases) == 110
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
    assert (args.questions, args.cold_questions, args.scan_pages) == (10, 1, 40)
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
    assert "Stopped: bad_key" in capsys.readouterr().out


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


# --- fix round 1 ------------------------------------------------------------

from scripts._common import TOKEN_MARGIN, Budget  # noqa: E402
from suflyor_engine.adapters.llm.claude import (  # noqa: E402
    ANSWER_MAX_TOKENS,
    CLASSIFY_MAX_TOKENS,
)


def test_long_request_surcharge_belongs_to_haiku_only():
    big = LlmUsage(input=1000, cache_read=150_000, cache_write=0, output=0)
    # Haiku: cache reads count into the length of the prompt
    assert cost_usd("claude-haiku-5-5", big) == pytest.approx(
        (1000 * 0.1 + 150_000 * 0.01) / 1e6 * 5
    )
    long = LlmUsage(input=200_000, cache_read=0, cache_write=0, output=0)
    assert cost_usd("claude-sonnet-5-5", long) == pytest.approx(0.4)
    assert cost_usd("claude-opus-5-5", long) == pytest.approx(0.8)
    assert price_for("claude-haiku-5-5").long_factor == 5
    assert price_for("claude-sonnet-5-5").long_factor == 1


def test_estimates_carry_a_margin_for_the_newer_tokenizer():
    assert TOKEN_MARGIN >= 1.25


async def test_budget_cannot_be_passed_by_requests_running_together():
    budget = Budget(limit=0.05)
    started = 0

    async def request() -> None:
        nonlocal started
        if not budget.reserve(0.012):
            return
        started += 1
        await asyncio.sleep(0.001)
        budget.settle(0.012, 0.012)

    await asyncio.gather(*(request() for _ in range(40)))
    assert started == 4  # 4 x 0.012 = 0.048 fits; a fifth would reach 0.06
    assert budget.spent == pytest.approx(0.048)
    assert budget.spent <= 0.05
    assert budget.refused == 36


def test_budget_counts_what_a_settled_request_really_cost():
    budget = Budget(limit=0.10)
    assert budget.reserve(0.06)
    budget.settle(0.06, 0.07)  # the estimate was too low
    assert not budget.reserve(0.04)  # 0.07 + 0.04 > 0.10
    assert budget.reserve(0.03)


def test_same_person_table():
    same = eval_detector.same_person
    for a, b in [
        ("Андрій", "Андрей"),
        ("Андрій", "Андрія"),
        ("Олена", "Олену"),
        ("Олег", "Олега"),
        ("Марина", "Мариной"),
        ("Alex", "Alexander"),
        ("Влад", "Владу"),
        ("Ілля", "Илья"),
    ]:
        assert same(a, b), (a, b)
    for a, b in [
        ("Олена", "Олег"),
        ("Maria", "Mark"),
        ("Maria", "Mario"),
        ("Олег", "Ольга"),
        ("Андрій", "Анна"),
        ("Дмитро", "Дарина"),
        ("Alex", "Maria"),
    ]:
        assert not same(a, b), (a, b)


# eval_detector


async def run_eval_cases(
    tmp_path: Path,
    cases: list[dict[str, Any]],
    table: dict[str, Any],
    *extra: str,
    llm: FakeLlm | None = None,
) -> tuple[int, FakeLlm]:
    llm = llm or ByText(table)
    spy = Spy(llm)
    code = await eval_detector.run(
        ["--cases", write_cases(tmp_path, cases), "--yes", *extra],
        llm_factory=spy.make_client,
        read_key=spy.read_key,
    )
    return code, llm


def good_cases() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cases = [
        case("q1", "ONE", "question"),
        case("s1", "TWO", "skip", reason="not_question"),
        case("m1", "THREE", "question", mode="only_me", names=("Влад",)),
    ]
    table = {
        "ONE": verdict("question"),
        "TWO": verdict("skip", reason="not_question"),
        "THREE": verdict("question"),
    }
    return cases, table


async def test_eval_where_every_request_fails_is_not_a_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    cases, _ = good_cases()
    table = {w: LlmError("overloaded", "529") for w in ("ONE", "TWO", "THREE")}
    code, _ = await run_eval_cases(tmp_path, cases, table)
    out = squash(capsys.readouterr().out)
    assert code == 1
    assert "FAILED: no case got a verdict" in out
    assert "ok" not in re.findall(r"need [<>=]+ \d+% (\w+)", out)


async def test_eval_with_one_case_without_a_verdict_is_incomplete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    cases, table = good_cases()
    table["TWO"] = [3.0, verdict("skip")]  # a timeout
    code, _ = await run_eval_cases(tmp_path, cases, table)
    out = squash(capsys.readouterr().out)
    assert code == 1  # the figures that exist are fine, but the run is not complete
    assert "INCOMPLETE: 1 of 3 cases have no verdict" in out


async def test_eval_with_an_empty_denominator_is_not_a_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    cases = [case("q1", "ONE", "question"), case("q2", "TWO", "question")]
    table = {"ONE": verdict("question"), "TWO": verdict("question")}
    code, _ = await run_eval_cases(tmp_path, cases, table)
    out = squash(capsys.readouterr().out)
    assert code == 1
    assert "NOT MEASURED: no cases for false alarms, only-me" in out


async def test_eval_stops_at_the_first_error_that_blocks_answers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    cases = [case(f"c{i}", f"W{i}", "question") for i in range(10)]
    table = {f"W{i}": LlmError("bad_key", "401") for i in range(10)}
    code, llm = await run_eval_cases(tmp_path, cases, table, "--concurrency", "1")
    out = squash(capsys.readouterr().out)
    assert code == 1
    assert len(llm.calls_to("classify")) == 1
    assert "Stopped: bad_key" in out
    assert "9 cases were not sent" in out


async def test_eval_stops_after_three_rejected_requests_in_a_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    cases = [case(f"c{i}", f"W{i}", "question") for i in range(10)]
    table = {f"W{i}": LlmError("rejected", "400") for i in range(10)}
    code, llm = await run_eval_cases(tmp_path, cases, table, "--concurrency", "1")
    assert code == 1
    assert len(llm.calls_to("classify")) == 3
    assert "Stopped: 3 requests in a row were rejected" in capsys.readouterr().out


async def test_eval_opens_the_connection_before_the_first_case(tmp_path: Path):
    cases, table = good_cases()
    _, llm = await run_eval_cases(tmp_path, cases, table)
    assert llm.calls[0].method == "check_key"
    assert llm.calls[0].key == KEY

    llm = ByText({})
    llm.errors["check_key"] = LlmError("bad_key", "401")
    code, llm = await run_eval_cases(tmp_path, cases, {}, llm=llm)
    assert code == 1
    assert llm.calls_to("classify") == []


async def test_eval_limit_cannot_be_passed_also_with_requests_together(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    cases = [case(f"c{i}", f"WORD{i}", "question") for i in range(30)]
    table = {f"WORD{i}": verdict("question") for i in range(30)}
    code, llm = await run_eval_cases(
        tmp_path, cases, table, "--concurrency", "5", "--max-usd", "0.002"
    )
    out = squash(capsys.readouterr().out)
    sent = len(llm.calls_to("classify"))
    assert 0 < sent < 30
    spent = float(re.search(r"Spent \(at most\): \$(\d+\.\d+)", out).group(1))  # type: ignore[union-attr]
    assert spent <= 0.002 + 1e-9
    assert code == 1
    assert (
        f"Stopped: the limit of $0.002 would be passed. {30 - sent} cases were not sent"
        in out
    )


def test_eval_default_limit_and_estimate_pair():
    assert eval_detector.parse_args([]).max_usd == pytest.approx(0.10)


async def test_eval_estimate_has_a_typical_and_an_upper_figure():
    cases = eval_detector.load_cases(FIXTURE_CASES)
    est = await eval_detector.estimate(cases, "claude-haiku-5-5")
    assert 0 < est.typical < est.at_most < 0.10  # the whole run fits the limit
    # the upper figure counts the engine's own limit on the reply
    assert est.at_most > len(cases) * CLASSIFY_MAX_TOKENS * 0.5 / 1e6


async def test_eval_reports_continuation_apart_from_the_thresholds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    cases, table = good_cases()
    c = case("k1", "FOUR", "question")
    c["expect"]["continues_previous"] = True
    k2 = case("k2", "FIVE", "question")
    k2["expect"]["continues_previous"] = True
    cases += [c, k2]
    right = verdict("question")
    right["continues_previous"] = True
    table |= {"FOUR": right, "FIVE": verdict("question")}
    code, _ = await run_eval_cases(tmp_path, cases, table)
    out = squash(capsys.readouterr().out)
    assert code == 0  # not a threshold
    assert (
        "Continuation flag right: 1 of 2 (50.0%) (not a threshold) Wrong continuation: k2"
        in out
    )
    assert "Spent (at most): $" in out


# measure_answers


def test_measure_default_limit_and_estimate_pair():
    args = measure_answers.parse_args([])
    assert args.max_usd == pytest.approx(0.90)
    est = measure_answers.estimate(args)
    assert est.typical < args.max_usd < est.at_most
    # the upper figure has no cache hits and the engine's max tokens
    assert est.at_most > 74 * ANSWER_MAX_TOKENS * 10 / 1e6


async def test_measure_stops_before_a_request_that_could_pass_the_limit(
    capsys: pytest.CaptureFixture[str],
):
    code, llm = await run_measure(
        "--questions", "5", "--cold-questions", "2", "--profile-tokens", "600",
        "--max-usd", "0.03",
    )  # fmt: skip
    out = squash(capsys.readouterr().out)
    sent = len(llm.calls_to("answer"))
    assert 0 < sent < 42
    spent = float(re.search(r"Total: \$(\d+\.\d+)", out).group(1))  # type: ignore[union-attr]
    assert spent <= 0.03
    assert code == 1
    assert "Stopped: the limit of $0.03 would be passed" in out
    left = 44 - sent - len(llm.calls_to("warm_up"))  # 2 x (1 + 3 x (5 + 2)) planned
    assert f"{left} requests were left out" in out


async def test_matrix_order_keeps_every_language_and_the_apps_setting_first():
    _, llm = await run_measure(
        "--questions", "3", "--cold-questions", "1", "--profile-tokens", "600"
    )
    assert [c.method for c in llm.calls[:4]] == [
        "check_key", "warm_up", "warm_up", "answer",
    ]  # fmt: skip
    first = llm.calls_to("answer")[:6]
    assert {c.model.thinking_off for c in first if c.model} == {"between_tools"}
    langs = []
    for c in first:
        assert c.prompt
        langs.append(
            next(
                lang
                for lang, qs in measure_answers.QUESTIONS.items()
                if any(q in c.prompt.volatile for q in qs)
            )
        )
    assert langs[:3] == ["ru", "uk", "en"]  # every language before any repeats
    assert sorted(langs[3:]) == ["en", "ru", "uk"]


async def test_failed_warm_up_stops_the_run(capsys: pytest.CaptureFixture[str]):
    llm = FakeLlm()
    llm.errors["warm_up"] = LlmError("overloaded", "529")
    code, llm = await run_measure(
        "--questions", "2", "--cold-questions", "1", "--profile-tokens", "600", llm=llm
    )
    out = squash(capsys.readouterr().out)
    assert code == 1
    assert llm.calls_to("answer") == []  # warm numbers without a cache are worthless
    assert "Stopped: the warm-up failed (overloaded)" in out


async def test_a_cache_that_is_not_read_stops_the_run(
    capsys: pytest.CaptureFixture[str],
):
    nothing_cached = LlmUsage(input=1100, cache_read=0, cache_write=0, output=50)
    llm = FakeLlm(default_answer=("text", nothing_cached))
    code, llm = await run_measure(
        "--questions", "3", "--cold-questions", "1", "--profile-tokens", "600", llm=llm
    )
    out = squash(capsys.readouterr().out)
    assert code == 1
    assert len(llm.calls_to("answer")) == 1
    assert (
        "Stopped: the first answer after the warm-up read nothing from the cache" in out
    )


async def test_first_words_are_the_first_text_the_app_would_show(
    capsys: pytest.CaptureFixture[str],
):
    clock = Clock()
    # "- " alone is only the start of a bullet: the app shows nothing until "Key"
    llm = FakeLlm(sleep=clock.sleep, default_answer=("- ", 0.5, "Key", 0.5, " point\n"))
    await run_measure(
        "--questions", "1", "--cold-questions", "0", "--profile-tokens", "600",
        llm=llm, clock=clock,
    )  # fmt: skip
    out = squash(capsys.readouterr().out)
    assert "first 0.50/0.50 s" in out
    assert "from sending the request" in out


async def test_sum_with_the_detector_is_printed_against_the_target(
    capsys: pytest.CaptureFixture[str],
):
    clock = Clock()
    llm = FakeLlm(sleep=clock.sleep, default_answer=(1.0, "text"))
    await run_measure(
        "--questions", "1", "--cold-questions", "0", "--profile-tokens", "600",
        "--detector-median-ms", "400", llm=llm, clock=clock,
    )  # fmt: skip
    out = squash(capsys.readouterr().out)
    assert "plus the detector's median 400 ms: 1.40 s" in out
    assert "target 2 s, limit 3 s" in out


async def test_a_request_that_failed_after_streaming_began_is_priced_at_most(
    capsys: pytest.CaptureFixture[str],
):
    llm = FakeLlm(answers=[["partial", LlmError("network", "reset")]])
    await run_measure(
        "--questions", "1", "--cold-questions", "0", "--profile-tokens", "600", llm=llm
    )
    out = squash(capsys.readouterr().out)
    total = float(re.search(r"Total: \$(\d+\.\d+)", out).group(1))  # type: ignore[union-attr]
    assert total > ANSWER_MAX_TOKENS * 10 / 1e6  # the dearest it could have been
    assert "at most" in out


async def test_the_spent_sum_is_printed_also_when_the_run_is_interrupted(
    capsys: pytest.CaptureFixture[str],
):
    class Interrupted(FakeLlm):
        async def answer(self, *args: Any, **kwargs: Any):  # type: ignore[override]
            raise asyncio.CancelledError
            yield ""  # pragma: no cover

    with pytest.raises(asyncio.CancelledError):
        await run_measure(
            "--questions", "1", "--cold-questions", "0", "--profile-tokens", "600",
            llm=Interrupted(),
        )  # fmt: skip
    out = capsys.readouterr().out
    assert "Interrupted. Spent" in out
    spent = float(re.search(r"Interrupted\. Spent \$(\d+\.\d+)", out).group(1))  # type: ignore[union-attr]
    assert spent > ANSWER_MAX_TOKENS * 10 / 1e6  # a cancel may be billed in full


async def test_three_rejected_requests_in_a_row_stop_the_run(
    capsys: pytest.CaptureFixture[str],
):
    rejected = [[LlmError("rejected", "400")] for _ in range(10)]
    code, llm = await run_measure(
        "--questions", "3", "--cold-questions", "0", "--profile-tokens", "600",
        llm=FakeLlm(answers=rejected),
    )  # fmt: skip
    assert code == 1
    assert len(llm.calls_to("answer")) == 3
    assert "Stopped: 3 requests in a row were rejected" in capsys.readouterr().out


# --- fix round 2 ------------------------------------------------------------


def measure_total(out: str) -> float:
    return float(re.search(r"Total: \$(\d+\.\d+)", squash(out)).group(1))  # type: ignore[union-attr]


async def test_requests_of_unknown_outcome_are_priced_at_worst_and_stop_the_run(
    capsys: pytest.CaptureFixture[str],
):
    timeouts = [[LlmError("network", "answer: TimeoutError")] for _ in range(20)]
    code, llm = await run_measure(
        "--questions", "5", "--cold-questions", "1", "--profile-tokens", "600",
        llm=FakeLlm(answers=[["a"], ["b"], *timeouts]),
    )  # fmt: skip
    out = capsys.readouterr().out
    assert code == 1
    assert len(llm.calls_to("answer")) == 2 + 4  # the fourth failure in a row stops it
    assert "Stopped: 4 requests in a row failed" in squash(out)
    # every failed request may have been billed (the cache write, the thinking)
    assert measure_total(out) > 4 * ANSWER_MAX_TOKENS * 10 / 1e6


@pytest.mark.parametrize(
    "kind",
    [
        "no_key",
        "bad_key",
        "no_balance",
        "rate_limit",
        "overloaded",
        "bad_model",
        "rejected",
    ],
)
async def test_clearly_unbilled_errors_cost_nothing(
    kind: str, capsys: pytest.CaptureFixture[str]
):
    code, _ = await run_measure(
        "--questions", "1", "--cold-questions", "0", "--profile-tokens", "600",
        "--sections", "matrix",
        llm=FakeLlm(answers=[[LlmError(kind, "x")]]),  # type: ignore[arg-type]
    )  # fmt: skip
    out = capsys.readouterr().out
    assert measure_total(out) < 0.01  # the other answers only, not a worst case


async def test_a_cancelled_warm_up_and_a_failed_one_are_priced_at_worst(
    capsys: pytest.CaptureFixture[str],
):
    llm = FakeLlm()
    llm.errors["warm_up"] = LlmError("network", "warm-up: reset")
    await run_measure(
        "--questions", "1", "--cold-questions", "0", "--profile-tokens", "600", llm=llm
    )
    assert measure_total(capsys.readouterr().out) > 0.003


async def test_errors_of_any_kind_in_a_row_stop_but_a_success_resets_the_count(
    capsys: pytest.CaptureFixture[str],
):
    odd = [
        [LlmError("failed", "x")],
        [LlmError("network", "x")],
        [LlmError("failed", "x")],
    ]
    answers = [*odd, ["fine"], *odd, ["fine"], *odd, ["fine"]]
    code, llm = await run_measure(
        "--questions", "3", "--cold-questions", "0", "--profile-tokens", "600",
        llm=FakeLlm(answers=answers),
    )  # fmt: skip
    assert len(llm.calls_to("answer")) == 18  # all of them: never 4 in a row
    assert "Stopped" not in capsys.readouterr().out


async def test_a_later_warm_answer_that_read_no_cache_is_flagged_and_left_out(
    capsys: pytest.CaptureFixture[str],
):
    miss = LlmUsage(input=11000, cache_read=0, cache_write=0, output=50)
    llm = FakeLlm(answers=[["ok"], ["text", miss], ["ok"]])
    code, _ = await run_measure(
        "--questions", "1", "--cold-questions", "0", "--profile-tokens", "600", llm=llm
    )
    out = capsys.readouterr().out
    row = next(
        squash(x)
        for x in out.splitlines()
        if squash(x).startswith("between_tools warm uk")
    )
    assert "n=0" in row and "miss=1" in row  # not in the medians
    assert code == 1
    assert "1 warm answers read nothing from the cache" in squash(out)


async def test_two_cache_misses_in_a_row_stop_the_run(
    capsys: pytest.CaptureFixture[str],
):
    miss = LlmUsage(input=11000, cache_read=0, cache_write=0, output=50)
    llm = FakeLlm(answers=[["ok"], ["x", miss], ["x", miss], ["ok"]])
    code, llm = await run_measure(
        "--questions", "3", "--cold-questions", "0", "--profile-tokens", "600", llm=llm
    )
    assert code == 1
    assert len(llm.calls_to("answer")) == 3
    assert "Stopped: 2 warm answers in a row read nothing from the cache" in squash(
        capsys.readouterr().out
    )


@pytest.mark.parametrize("script", [eval_detector, measure_answers])
async def test_a_failed_key_check_is_not_an_interruption(
    script: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    llm = FakeLlm()
    llm.errors["check_key"] = LlmError("bad_key", "401")
    spy = Spy(llm)
    code = await script.run(
        ["--yes"], llm_factory=spy.make_client, read_key=spy.read_key
    )
    out = capsys.readouterr().out
    assert code == 1
    assert "key check failed" in out
    assert "Interrupted" not in out


@pytest.mark.parametrize("script", [eval_detector, measure_answers])
async def test_the_limit_text_says_how_it_can_be_passed(
    script: Any, capsys: pytest.CaptureFixture[str]
):
    await script.run([], llm_factory=Spy().make_client, read_key=Spy().read_key)
    out = squash(capsys.readouterr().out)
    assert "can be passed by" in out and "real usage" in out and "worst case" in out


async def test_eval_unknown_outcomes_are_priced_at_worst_and_stop_the_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    cases = [case(f"c{i}", f"W{i}", "question") for i in range(10)]
    table = {f"W{i}": LlmError("network", "reset") for i in range(10)}
    code, llm = await run_eval_cases(tmp_path, cases, table, "--concurrency", "1")
    out = squash(capsys.readouterr().out)
    assert code == 1
    assert len(llm.calls_to("classify")) == 4
    assert "Stopped: 4 requests in a row failed" in out
    assert "Spent (at most): $0.0" in out and "for 4 requests" in out


def spent_of(out: str) -> float:
    found = re.search(r"Spent \(at most\): \$(\d+\.\d+)", out)
    assert found, out
    return float(found.group(1))


async def test_eval_clearly_unbilled_errors_cost_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    cases, table = good_cases()
    await run_eval_cases(tmp_path, cases, table)
    full = spent_of(capsys.readouterr().out)
    table["TWO"] = LlmError("overloaded", "529")
    await run_eval_cases(tmp_path, cases, table)
    assert spent_of(capsys.readouterr().out) < full
