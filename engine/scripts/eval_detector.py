"""Runs tests/fixtures/detector_cases.json through the real question detector.

    uv run python -m scripts.eval_detector            # price estimate only
    uv run python -m scripts.eval_detector --yes      # sends about 110 small requests

Reports how many questions are caught, how many false alarms there are, how well
"only me" names the addressee, and the time per request. Cases tagged "hard" are
reported apart and do not count toward the thresholds. Texts of the cases are
never printed unless --show-text is given.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from scripts._common import (
    Budget,
    Estimate,
    Streak,
    announce,
    cost_usd,
    find_model,
    get_key,
    known_models,
    margined,
    maybe_billed,
    median,
    percent,
    read_anthropic_key,
)
from suflyor_engine.adapters.llm.claude import CLASSIFY_MAX_TOKENS, ClaudeClient
from suflyor_engine.adapters.llm.fake import FakeLlm
from suflyor_engine.core.llm_types import LlmClient, LlmError, LlmModel
from suflyor_engine.core.profile import estimate_tokens
from suflyor_engine.core.question_detector import (
    DETECTOR_SCHEMA,
    DetectorInput,
    Verdict,
    detect,
)
from suflyor_engine.core.transcript import Utterance

DEFAULT_CASES = Path(__file__).parents[2] / "tests" / "fixtures" / "detector_cases.json"
DEFAULT_MODEL = "claude-haiku-5-5"
DEFAULT_CONCURRENCY = 3
DEFAULT_MAX_USD = 0.10

# Acceptance thresholds (plan, Task 12)
MIN_QUESTIONS_CAUGHT = 95.0
MAX_FALSE_ALARMS = 5.0
MIN_ONLY_ME_RIGHT = 90.0

ESTIMATED_REPLY_TOKENS = 60  # the verdict as JSON

_SKIP = {
    "verdict": "skip",
    "continues_previous": False,
    "reason": "not_question",
    "addressee": "",
    "question": "",
    "lang": "en",
}


@dataclass(frozen=True)
class Case:
    id: str
    mode: Literal["all", "only_me"]
    names: tuple[str, ...]
    recent: tuple[str, ...]
    new: tuple[str, ...]
    previous_question: str | None
    expect: dict[str, Any]
    hard: bool

    @property
    def text(self) -> str:
        return " / ".join(self.new)


def load_cases(path: Path) -> list[Case]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        Case(
            id=c["id"],
            mode=c["mode"],
            names=tuple(c["names"]),
            recent=tuple(c["recent"]),
            new=tuple(c["new"]),
            previous_question=c["previous_question"],
            expect=c["expect"],
            hard="hard" in c.get("tags", []),
        )
        for c in raw
    ]


def detector_input(case: Case) -> DetectorInput:
    """The cases file keeps plain strings; every line is the other side's."""
    n = 0

    def line(text: str) -> Utterance:
        nonlocal n
        n += 1
        return Utterance("them", n, text, None, 0, 0)

    return DetectorInput(
        recent=tuple(line(t) for t in case.recent),
        open=tuple(line(t) for t in case.new),
        mode=case.mode,
        names=case.names,
        previous_question=case.previous_question,
    )


_CYRILLIC = re.compile(r"[а-яёіїєґ]+")
# Russian and Ukrainian spell the same name with different letters
_UNIFY = str.maketrans("ёіїєґ", "еииег")
_ENDINGS = "аяуюеиыоьй"


def _stems(text: str) -> list[str]:
    """Names without case endings. Cyrillic: Андрій, Андрей, Андрея -> андр; Latin
    names do not decline and stay as they are."""
    stems = []
    for word in re.findall(r"\w+", text.casefold()):
        if _CYRILLIC.fullmatch(word):
            # Ілля / Илья: Ukrainian doubles the consonant, Russian softens it
            word = word.translate(_UNIFY).replace("ль", "л").replace("лл", "л")
            stem = word
            for _ in range(2):
                if len(stem) > 2 and stem[-1] in _ENDINGS:
                    stem = stem[:-1]
            word = stem
        stems.append(word)
    return stems


def same_person(expected: str, got: str) -> bool:
    """The same person, whatever the case or the ending: Марина / Марину,
    Андрій / Андрей. A short form counts (Alex / Alexander) from 4 letters; Олена and
    Олег, Maria and Mark do not."""
    for a in _stems(expected):
        for b in _stems(got):
            short, long = sorted((a, b), key=len)
            if short == long or (len(short) >= 4 and long.startswith(short)):
                return True
    return False


# --- running --------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    case: Case
    verdict: Verdict | None
    failure: tuple[Literal["timeout", "error", "not_sent"], str] | None
    seconds: float


@dataclass
class RunState:
    """What every request of one run shares: the money, and why the run stopped."""

    budget: Budget
    streak: Streak
    worst: dict[str, float]
    stopped: str | None = None
    requests: int = 0


async def ask(
    llm: LlmClient,
    key: str,
    model: LlmModel,
    case: Case,
    gate: asyncio.Semaphore,
    clock: Callable[[], float],
    state: RunState,
) -> Outcome:
    """One request, never repeated. A failure is a result, not an exception."""
    async with gate:
        if state.stopped is None and not state.budget.reserve(state.worst[case.id]):
            limit = state.budget.limit
            state.stopped = f"the limit of ${limit:g} would be passed"
        if state.stopped is not None:
            return Outcome(case, None, ("not_sent", state.stopped), 0.0)
        worst = state.worst[case.id]
        state.requests += 1
        started = clock()
        kind: str | None = None
        billed = True  # a detector reply carries no usage: counted at its worst
        try:
            verdict = await detect(llm, key, model, detector_input(case))
            outcome = Outcome(case, verdict, None, clock() - started)
        except LlmError as e:
            kind = e.kind
            timed_out = e.kind == "network" and "timeout" in e.debug.lower()
            failure: tuple[Literal["timeout", "error", "not_sent"], str] = (
                ("timeout", e.kind) if timed_out else ("error", e.kind)
            )
            outcome = Outcome(case, None, failure, clock() - started)
            billed = maybe_billed(e)
            if e.blocks_answers:
                state.stopped = e.kind
        except Exception as e:  # a script's boundary: report it, go on
            kind = type(e).__name__
            outcome = Outcome(case, None, ("error", kind), clock() - started)
        except BaseException:  # Ctrl+C, a cancel: the request may be billed
            state.budget.settle(worst, worst)
            raise
        state.budget.settle(worst, worst if billed else 0.0)
        why = state.streak.note(kind)
        if state.stopped is None and why:
            state.stopped = why
        return outcome


async def estimate(cases: Sequence[Case], model_id: str) -> Estimate:
    """From the prompts the engine really builds, run through a model that sends
    nothing. The detector's prompt is not cached."""
    return (await _estimate(cases, model_id))[0]


async def _estimate(
    cases: Sequence[Case], model_id: str
) -> tuple[Estimate, dict[str, float]]:
    probe = FakeLlm(default_verdict=_SKIP)
    model = find_model(model_id)
    assert model is not None
    for case in cases:
        await detect(probe, "estimate", model, detector_input(case))
    typical = 0.0
    worst: dict[str, float] = {}
    for case, call in zip(cases, probe.calls_to("classify"), strict=True):
        tokens = margined(
            estimate_tokens(call.system)
            + estimate_tokens(call.user)
            + estimate_tokens(json.dumps(DETECTOR_SCHEMA))
        )
        typical += cost_usd(model_id, input=tokens, output=ESTIMATED_REPLY_TOKENS)
        worst[case.id] = cost_usd(
            model_id, cache_write=tokens, output=CLASSIFY_MAX_TOKENS
        )
    return Estimate(typical, sum(worst.values())), worst


async def estimate_usd(cases: Sequence[Case], model_id: str) -> float:
    return (await estimate(cases, model_id)).typical


# --- judging --------------------------------------------------------------


def verdict_right(o: Outcome) -> bool:
    return o.verdict is not None and o.verdict.kind == o.case.expect["verdict"]


def language_right(o: Outcome) -> bool:
    return o.verdict is not None and o.verdict.lang == o.case.expect["lang"]


def addressee_right(o: Outcome) -> bool:
    """For "only me": the verdict is right and, when a skip says why, so is the
    reason and the person named."""
    if not verdict_right(o):
        return False
    assert o.verdict is not None
    expect = o.case.expect
    if expect["verdict"] != "skip" or "reason" not in expect:
        return True
    if o.verdict.reason != expect["reason"]:
        return False
    if "addressee" in expect:
        return same_person(expect["addressee"], o.verdict.addressee or "")
    return True


@dataclass(frozen=True)
class Figures:
    caught: tuple[int, int]
    false_alarms: tuple[int, int]
    only_me: tuple[int, int]
    language: tuple[int, int]


def figures(outcomes: Sequence[Outcome]) -> Figures:
    done = [o for o in outcomes if o.verdict is not None]
    questions = [o for o in done if o.case.expect["verdict"] == "question"]
    others = [o for o in done if o.case.expect["verdict"] != "question"]
    only_me = [o for o in done if o.case.mode == "only_me"]
    assert all(o.verdict for o in done)
    return Figures(
        caught=(sum(1 for o in questions if verdict_right(o)), len(questions)),
        false_alarms=(
            sum(1 for o in others if o.verdict and o.verdict.kind == "question"),
            len(others),
        ),
        only_me=(sum(1 for o in only_me if addressee_right(o)), len(only_me)),
        language=(sum(1 for o in done if language_right(o)), len(done)),
    )


def continuation_right(o: Outcome) -> bool:
    return o.verdict is not None and (
        o.verdict.continues_previous == o.case.expect["continues_previous"]
    )


def _ok(passed: bool | None) -> str:
    return "n/a" if passed is None else "ok" if passed else "FAIL"


def _share(part_whole: tuple[int, int]) -> float | None:
    part, whole = part_whole
    return 100 * part / whole if whole else None


def thresholds(f: Figures) -> list[bool | None]:
    """ok / not ok for each threshold; None where there were no cases to judge."""
    caught, false_alarms, only_me = (
        _share(f.caught),
        _share(f.false_alarms),
        _share(f.only_me),
    )
    return [
        None if caught is None else caught >= MIN_QUESTIONS_CAUGHT,
        None if false_alarms is None else false_alarms <= MAX_FALSE_ALARMS,
        None if only_me is None else only_me >= MIN_ONLY_ME_RIGHT,
    ]


def _ids(outcomes: Sequence[Outcome], wrong: Callable[[Outcome], bool]) -> str:
    ids = [o.case.id for o in outcomes if o.verdict is not None and wrong(o)]
    return ", ".join(ids) if ids else "none"


def report(
    outcomes: Sequence[Outcome],
    model: LlmModel,
    *,
    show_text: bool,
    wall_s: float,
    stopped: str | None = None,
) -> bool:
    """Prints the results; True only if every threshold was measured and holds, every
    case has a verdict and the run was not stopped."""
    counted = [o for o in outcomes if not o.case.hard]
    hard = [o for o in outcomes if o.case.hard]
    f = figures(counted)
    marks = thresholds(f)
    with_verdict = sum(1 for o in counted if o.verdict)

    print(f"\nDetector model: {model.id}; {len(outcomes)} cases, {len(hard)} hard")
    print(f"Figures below: {with_verdict} cases with a verdict (hard ones left out)")
    print(
        f"Questions caught: {percent(*f.caught)}  need >= {MIN_QUESTIONS_CAUGHT:.0f}%  "
        f"{_ok(marks[0])}"
    )
    print(
        f"False alarms: {percent(*f.false_alarms)}  need <= {MAX_FALSE_ALARMS:.0f}%  "
        f"{_ok(marks[1])}"
    )
    print(
        f"Only-me, addressee right: {percent(*f.only_me)}  "
        f"need >= {MIN_ONLY_ME_RIGHT:.0f}%  {_ok(marks[2])}"
    )
    print(f"Language right: {percent(*f.language)}")
    expecting = [o for o in counted if "continues_previous" in o.case.expect]
    if any(o.verdict for o in expecting):
        got = (
            sum(1 for o in expecting if o.verdict and continuation_right(o)),
            sum(1 for o in expecting if o.verdict),
        )
        print(f"Continuation flag right: {percent(*got)} (not a threshold)")
        print(
            "Wrong continuation: "
            + _ids(expecting, lambda o: not continuation_right(o))
        )

    times = [o.seconds * 1000 for o in outcomes if o.verdict is not None]
    if times:
        print(
            f"Time per case: median {median(times):.0f} ms, worst {max(times):.0f} ms "
            f"(requests {wall_s:.1f} s in all)"
        )

    h = figures(hard)
    print(
        f"Hard cases (not in the figures above): "
        f"{sum(1 for o in hard if o.verdict)} cases with a verdict; "
        f"questions caught {h.caught[0]} of {h.caught[1]}, "
        f"false alarms {h.false_alarms[0]} of {h.false_alarms[1]}, "
        f"only-me {h.only_me[0]} of {h.only_me[1]}, language {h.language[0]} of {h.language[1]}"
    )
    a = figures(outcomes)
    print(
        f"All cases, hard included: questions caught {a.caught[0]} of {a.caught[1]}, "
        f"false alarms {a.false_alarms[0]} of {a.false_alarms[1]}, "
        f"only-me {a.only_me[0]} of {a.only_me[1]}"
    )

    print(f"Wrong verdict: {_ids(counted, lambda o: not verdict_right(o))}")
    print(f"Wrong language: {_ids(counted, lambda o: not language_right(o))}")
    only_me = [o for o in counted if o.case.mode == "only_me"]
    print(f"Wrong addressee: {_ids(only_me, lambda o: not addressee_right(o))}")
    print(f"Hard, wrong verdict: {_ids(hard, lambda o: not verdict_right(o))}")

    timeouts = [o for o in outcomes if o.failure and o.failure[0] == "timeout"]
    errors = [o for o in outcomes if o.failure and o.failure[0] == "error"]
    unsent = [o for o in outcomes if o.failure and o.failure[0] == "not_sent"]
    if timeouts or errors:
        t = ", ".join(o.case.id for o in timeouts)
        e = ", ".join(f"{o.case.id}: {o.failure[1]}" for o in errors if o.failure)
        print(f"No verdict: {len(timeouts)} timeouts ({t}), {len(errors)} errors ({e})")
        print("These are in none of the figures; fix the cause and run again.")
    else:
        print("No verdict: none")

    if show_text:
        print("\nTexts of the wrong cases:")
        for o in outcomes:
            if o.verdict is not None and not (
                verdict_right(o) and language_right(o) and addressee_right(o)
            ):
                print(f"  {o.case.id}: {o.case.text}")

    missing = sum(1 for o in outcomes if o.verdict is None)
    unmeasured = [
        name
        for name, mark in zip(
            ("questions caught", "false alarms", "only-me"), marks, strict=True
        )
        if mark is None
    ]
    if stopped:
        print(f"Stopped: {stopped}. {len(unsent)} cases were not sent.")
    if missing == len(outcomes):
        print("FAILED: no case got a verdict. Nothing above means anything.")
    elif missing:
        print(f"INCOMPLETE: {missing} of {len(outcomes)} cases have no verdict.")
    if unmeasured and missing < len(outcomes):
        print(f"NOT MEASURED: no cases for {', '.join(unmeasured)}.")
    return not missing and not unmeasured and all(marks) and not stopped


# --- entry ----------------------------------------------------------------


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="eval_detector", description=__doc__)
    p.add_argument("--yes", action="store_true", help="send the requests (paid)")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--cases", default=str(DEFAULT_CASES))
    p.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    p.add_argument(
        "--max-usd",
        type=float,
        default=DEFAULT_MAX_USD,
        help="stop before a request that could take the spent money past this",
    )
    p.add_argument("--show-text", action="store_true", help="print wrong cases' texts")
    return p.parse_args(argv)


async def run(
    argv: Sequence[str],
    *,
    llm_factory: Callable[[], LlmClient] = ClaudeClient,
    read_key: Callable[[], str | None] = read_anthropic_key,
    clock: Callable[[], float] = time.perf_counter,
) -> int:
    args = parse_args(argv)
    model = find_model(args.model)
    if model is None or not model.can_detect:
        print(f"Unknown or unsuitable model {args.model}. Known: {known_models()}")
        return 2
    cases = load_cases(Path(args.cases))
    est, worst = await _estimate(cases, model.id)
    announce(est, f"{len(cases)} requests to {model.id}", args.yes, args.max_usd)
    if not args.yes:
        return 0
    key = await get_key(read_key)
    if not key:
        print("No Claude key in Credential Manager (service Suflyor, name anthropic).")
        return 2
    llm = llm_factory()
    state = RunState(Budget(args.max_usd), Streak(), worst)
    done = False
    try:
        await llm.preload()
        try:
            # free; opens the connection, so that its setup is not counted as a timeout
            await llm.check_key(key)
        except LlmError as e:
            print(f"The key check failed ({e.kind}); nothing was measured.")
            done = True
            return 1
        gate = asyncio.Semaphore(max(1, args.concurrency))
        started = clock()
        outcomes = await asyncio.gather(
            *(ask(llm, key, model, c, gate, clock, state) for c in cases)
        )
        good = report(
            outcomes,
            model,
            show_text=args.show_text,
            wall_s=clock() - started,
            stopped=state.stopped,
        )
        done = True
        return 0 if good else 1
    finally:
        await llm.aclose()
        print(
            f"{'' if done else 'Interrupted. '}Spent (at most): "
            f"${state.budget.spent:.4f}"
            f"{'' if done else f' (plus ${state.budget.reserved:.4f} reserved)'} "
            f"for {state.requests} requests "
            "(a detector reply carries no usage, so each is counted at its worst)."
        )


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(asyncio.run(run(sys.argv[1:])))


if __name__ == "__main__":
    main()
