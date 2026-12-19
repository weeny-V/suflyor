"""Runs tests/fixtures/detector_cases.json through the real question detector.

    uv run python -m scripts.eval_detector            # price estimate only
    uv run python -m scripts.eval_detector --yes      # sends about 90 small requests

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
    announce,
    cost_usd,
    find_model,
    get_key,
    known_models,
    median,
    percent,
    read_anthropic_key,
)
from suflyor_engine.adapters.llm.claude import ClaudeClient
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


def same_person(expected: str, got: str) -> bool:
    """Case and endings do not matter: Марина / Марину, Остап / Остапе."""
    for a in re.findall(r"\w+", expected.casefold()):
        for b in re.findall(r"\w+", got.casefold()):
            common = 0
            for x, y in zip(a, b, strict=False):
                if x != y:
                    break
                common += 1
            if common >= max(2, min(len(a), len(b)) - 1):
                return True
    return False


# --- running --------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    case: Case
    verdict: Verdict | None
    failure: tuple[Literal["timeout", "error"], str] | None
    seconds: float


async def ask(
    llm: LlmClient,
    key: str,
    model: LlmModel,
    case: Case,
    gate: asyncio.Semaphore,
    clock: Callable[[], float],
) -> Outcome:
    """One request, never repeated. A failure is a result, not an exception."""
    async with gate:
        started = clock()
        try:
            verdict = await detect(llm, key, model, detector_input(case))
        except LlmError as e:
            timed_out = e.kind == "network" and "timeout" in e.debug.lower()
            failure: tuple[Literal["timeout", "error"], str] = (
                ("timeout", e.kind) if timed_out else ("error", e.kind)
            )
            return Outcome(case, None, failure, clock() - started)
        except Exception as e:  # a script's boundary: report it, go on
            return Outcome(case, None, ("error", type(e).__name__), clock() - started)
        return Outcome(case, verdict, None, clock() - started)


async def estimate_usd(cases: Sequence[Case], model_id: str) -> float:
    """From the prompts the engine really builds, run through a model that sends
    nothing. The detector's prompt is not cached."""
    probe = FakeLlm(default_verdict=_SKIP)
    model = find_model(model_id)
    assert model is not None
    for case in cases:
        await detect(probe, "estimate", model, detector_input(case))
    tokens = 0
    for call in probe.calls_to("classify"):
        tokens += estimate_tokens(call.system) + estimate_tokens(call.user)
        tokens += estimate_tokens(json.dumps(DETECTOR_SCHEMA))
    return cost_usd(model_id, input=tokens, output=ESTIMATED_REPLY_TOKENS * len(cases))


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


def _ok(passed: bool) -> str:
    return "ok" if passed else "FAIL"


def _share(part_whole: tuple[int, int]) -> float | None:
    part, whole = part_whole
    return 100 * part / whole if whole else None


def thresholds(f: Figures) -> list[bool]:
    caught, false_alarms, only_me = (
        _share(f.caught),
        _share(f.false_alarms),
        _share(f.only_me),
    )
    return [
        caught is None or caught >= MIN_QUESTIONS_CAUGHT,
        false_alarms is None or false_alarms <= MAX_FALSE_ALARMS,
        only_me is None or only_me >= MIN_ONLY_ME_RIGHT,
    ]


def _ids(outcomes: Sequence[Outcome], wrong: Callable[[Outcome], bool]) -> str:
    ids = [o.case.id for o in outcomes if o.verdict is not None and wrong(o)]
    return ", ".join(ids) if ids else "none"


def report(
    outcomes: Sequence[Outcome], model: LlmModel, *, show_text: bool, wall_s: float
) -> bool:
    """Prints the results; True if the thresholds hold."""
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
    return all(marks)


# --- entry ----------------------------------------------------------------


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="eval_detector", description=__doc__)
    p.add_argument("--yes", action="store_true", help="send the requests (paid)")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--cases", default=str(DEFAULT_CASES))
    p.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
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
    usd = await estimate_usd(cases, model.id)
    announce(usd, f"{len(cases)} requests to {model.id}", args.yes)
    if not args.yes:
        return 0
    key = await get_key(read_key)
    if not key:
        print("No Claude key in Credential Manager (service Suflyor, name anthropic).")
        return 2
    llm = llm_factory()
    try:
        await llm.preload()
        gate = asyncio.Semaphore(max(1, args.concurrency))
        started = clock()
        outcomes = await asyncio.gather(
            *(ask(llm, key, model, c, gate, clock) for c in cases)
        )
        wall = clock() - started
    finally:
        await llm.aclose()
    return 0 if report(outcomes, model, show_text=args.show_text, wall_s=wall) else 1


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(asyncio.run(run(sys.argv[1:])))


if __name__ == "__main__":
    main()
