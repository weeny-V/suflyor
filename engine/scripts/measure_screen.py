"""Solves invented tasks on pictures with the real model: right or wrong, how fast, the price.

    uv run python -m scripts.measure_screen                  # estimate only
    uv run python -m scripts.measure_screen --yes            # every task
    uv run python -m scripts.measure_screen --yes --only grammar,code --show-text
    uv run python -m scripts.measure_screen --save DIR       # the pictures; free

Each task runs through the engine's own ScreenRun, one after another, so that what is
measured is what the user gets: the quick answer and its check, or the solution. The
pictures are drawn here, so nobody's screen is needed. A task with `planted` gets that
wrong quick answer instead of the model's: it shows whether the check finds the mistake.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import re
import sys
import time
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scripts._common import (
    Budget,
    Estimate,
    announce,
    cost_usd,
    find_model,
    get_key,
    known_models,
    margined,
    maybe_billed,
    median,
    read_anthropic_key,
)
from suflyor_engine.adapters.llm.claude import (
    ANSWER_MAX_TOKENS,
    THOROUGH_MAX_TOKENS,
    ClaudeClient,
)
from suflyor_engine.adapters.screen.fake import FakeGrabber
from suflyor_engine.core.answer_run import AnswerRecord, AnswerSink
from suflyor_engine.core.llm_types import (
    ImagePart,
    LlmClient,
    LlmError,
    LlmModel,
    LlmUsage,
    Prompt,
)
from suflyor_engine.core.profile import estimate_tokens, image_tokens
from suflyor_engine.core.screen_run import ScreenRun
from suflyor_engine.core.screen_types import ScreenRect

DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_MAX_USD = 0.50
REGION = (1100, 620)
FULL_SCREEN = (1920, 1080)

# Guesses for the estimate; the real figures come from the usage of each request.
ESTIMATED_FIRST_TOKENS = 90
ESTIMATED_THOROUGH_TOKENS = 1200  # with the thinking


@dataclass(frozen=True)
class Task:
    """`right`: patterns that must all be found in the final answer. `ways`: the replies
    of the first request that are fine for it."""

    name: str
    text: str
    right: tuple[str, ...]
    ways: tuple[str, ...]
    size: tuple[int, int] = REGION
    code: bool = False  # the solution must have a block of code
    planted: str = ""  # a wrong quick answer


_GRAMMAR = """Choose the correct form of the verb.

Look! My mother ______ breakfast in the kitchen now.

   A)  cooks
   B)  cooked
   C)  is cooking
   D)  has cooked"""

_FIVE = """English test. Choose the correct option.

1. She ______ to school every day.          A) go     B) goes    C) going
2. They ______ football when it started to rain.   A) played   B) play   C) were playing
3. I have lived here ______ 2015.           A) for    B) since   C) from
4. If it rains, we ______ at home.          A) will stay   B) stayed   C) stay would
5. This book is ______ than that one.       A) interesting  B) more interesting  C) most interesting"""

TASKS: tuple[Task, ...] = (
    Task("grammar", _GRAMMAR, (r"is cooking",), ("quick",)),
    Task("grammar_screen", _GRAMMAR, (r"is cooking",), ("quick",), FULL_SCREEN),
    Task(
        "five_questions",
        _FIVE,
        (
            r"1\W+(B|goes)",
            r"2\W+(C|were playing)",
            r"3\W+(B|since)",
            r"4\W+(A|will stay)",
            r"5\W+(B|more interesting)",
        ),
        ("quick",),
    ),
    Task(
        "history_uk",
        "Питання 7 з 20\n\nУ якому році було прийнято Конституцію України?\n\n"
        "   А)  1991\n   Б)  1994\n   В)  1996\n   Г)  2004",
        (r"1996",),
        ("quick",),
    ),
    Task(
        "several_right",
        "Which of these HTTP methods are idempotent? Select all that apply.\n\n"
        "   A)  GET\n   B)  POST\n   C)  PUT\n   D)  DELETE",
        (r"GET", r"PUT", r"DELETE", r"^(?!.*POST)"),
        ("quick", "pass"),
    ),
    Task(
        "python_output",
        "Что выведет программа?\n\ndef add(x, items=[]):\n    items.append(x)\n"
        "    return items\n\na = add(1)\nb = add(2, [])\nc = add(3)\n"
        "print(len(a), len(b), len(c))\n\n"
        "   А)  1 1 1\n   Б)  2 1 2\n   В)  1 1 2\n   Г)  2 1 3",
        (r"2 1 2",),
        ("pass",),
    ),
    Task(
        "price_test",
        "Цена куртки 2400 грн. Сначала её подняли на 15 %, потом снизили на 20 %.\n"
        "Сколько стоит куртка теперь?\n\n"
        "   А)  2280 грн\n   Б)  2208 грн\n   В)  2160 грн\n   Г)  2256 грн",
        (r"2\s?208",),
        ("pass",),
    ),
    Task(
        "physics",
        "Задача 3.\n\nТело бросили вертикально вверх со скоростью 20 м/с с балкона\n"
        "на высоте 25 м. Сопротивлением воздуха пренебречь, g = 10 м/с².\n\n"
        "Найти наибольшую высоту тела над землёй и время полёта до земли.",
        (r"45", r"\b5\b"),
        ("start",),
    ),
    Task(
        "code",
        "Write a Python function that returns the length of the longest substring\n"
        'without repeating characters.\n\nExample:\n  Input:  s = "abcabcbb"\n'
        "  Output: 3\n\nConstraints: 0 <= len(s) <= 50000",
        (r"O\(n\)",),
        ("start",),
        code=True,
    ),
    Task(
        "logic",
        "На острове живут рыцари, которые всегда говорят правду, и лжецы,\n"
        "которые всегда лгут. Перед вами трое: А, Б и В.\n\n"
        "А: «Мы все лжецы».\nБ: «Ровно один из нас рыцарь».\n\n"
        "Кто из них рыцарь, а кто лжец? Объясните.",
        (r"Б\W+рыцарь|рыцарь\W+(это\W+)?Б",),
        ("start", "pass"),
    ),
    Task(
        "check_one",
        _GRAMMAR,
        (r"is cooking",),
        ("quick",),
        planted="= A — cooks\n---\nЭто привычное действие.",
    ),
    Task(
        "check_five",
        _FIVE,
        (r"1\W+(B|goes)", r"2\W+(C|were playing)", r"3\W+(B|since)"),
        ("quick",),
        planted="= 1 — B. goes\n= 2 — C. were playing\n= 3 — A. for\n"
        "= 4 — A. will stay\n= 5 — B. more interesting",
    ),
)


def draw(task: Task) -> ImagePart:
    """The task as it looks on a page: black text on white, code in a fixed width."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", task.size, "white")
    pen = ImageDraw.Draw(image)
    fonts = Path("C:/Windows/Fonts")

    def font(name: str, size: int) -> Any:
        try:
            return ImageFont.truetype(str(fonts / name), size)
        except OSError:
            return ImageFont.load_default(size)

    left, top = 40, 36
    if task.size == FULL_SCREEN:  # a page in a browser
        pen.rectangle((0, 0, task.size[0], 90), fill="#dee1e6")
        pen.text(
            (60, 12),
            "Test 4 – Present tenses",
            font=font("segoeui.ttf", 18),
            fill="#222",
        )
        pen.text(
            (60, 54),
            "school.example/tests/4",
            font=font("segoeui.ttf", 18),
            fill="#555",
        )
        left, top = 480, 200
    is_code = task.text.count("def ") > 0
    body = font("consola.ttf" if is_code else "segoeui.ttf", 24)
    pen.multiline_text((left, top), task.text, font=body, fill="#111", spacing=10)
    out = io.BytesIO()
    image.save(out, "PNG")
    return ImagePart("image/png", out.getvalue())


# --- one task -------------------------------------------------------------


class OverBudget(Exception):
    """The next request could pass the limit: it was not sent."""


class MeteredClient(LlmClient):
    """Passes the requests of ScreenRun on, after reserving their worst price."""

    def __init__(self, llm: LlmClient, budget: Budget, pixels: int) -> None:
        self._llm = llm
        self._budget = budget
        self._picture = pixels
        self.planted = ""
        self.replies: list[str] = []
        self.usages: list[LlmUsage] = []
        self.usd = 0.0
        self.refused = False
        self.blocked: str | None = None

    async def answer(
        self, key: str, model: LlmModel, prompt: Prompt, thorough: bool = False
    ) -> AsyncGenerator[str | LlmUsage, None]:
        if self.planted and not thorough:
            self.replies.append(self.planted)
            yield self.planted
            return
        worst = worst_case(model.id, prompt, self._picture, thorough)
        if not self._budget.reserve(worst):
            self.refused = True
            raise OverBudget
        place = len(self.replies)
        self.replies.append("")
        spent: float | None = None
        try:
            async with aclosing(
                self._llm.answer(key, model, prompt, thorough=thorough)
            ) as stream:
                async for piece in stream:
                    if isinstance(piece, LlmUsage):
                        spent = cost_usd(model.id, piece)
                        self.usages.append(piece)
                    else:
                        self.replies[place] += piece
                    yield piece
        except LlmError as e:
            if e.blocks_answers:
                self.blocked = e.kind
            if spent is None and not maybe_billed(e) and not self.replies[place]:
                spent = 0.0
            raise
        finally:  # without its usage a request may have cost all it could
            actual = worst if spent is None else spent
            self._budget.settle(worst, actual)
            self.usd += actual

    async def preload(self) -> None:
        await self._llm.preload()

    async def classify(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError

    async def warm_up(self, key: str, model: LlmModel, prompt: Prompt) -> LlmUsage:
        raise NotImplementedError

    async def list_models(self, key: str) -> list[LlmModel]:
        raise NotImplementedError

    async def check_key(self, key: str) -> None:
        await self._llm.check_key(key)

    async def aclose(self) -> None:
        """The inner client is closed once, by `run`."""


@dataclass
class Times(AnswerSink):
    """When the parts of the card came, in seconds from the start of the task."""

    clock: Callable[[], float]
    begun: float = 0.0
    parts: dict[str, float] = field(default_factory=dict)

    def _now(self, name: str) -> None:
        self.parts.setdefault(name, self.clock() - self.begun)

    def screen_started(self, id: int, replaces: int | None) -> None:
        self.begun = self.clock()

    def delta(self, id: int, part: Any, text: str) -> None:
        self._now(part)

    def check(self, id: int, state: Any, result: str, why: str) -> None:
        self._now(state)

    def done(self, id: int, sources: Any) -> None:
        self._now("end")

    def failed(self, id: int, code: str) -> None:
        self._now("end")

    def slow(self, id: int) -> None: ...

    def started(self, *args: Any, **kwargs: Any) -> None: ...

    def skipped(self, *args: Any, **kwargs: Any) -> None: ...

    def state(self, *args: Any, **kwargs: Any) -> None: ...


@dataclass(frozen=True)
class Outcome:
    task: Task
    way: str  # of the first reply: quick, pass or start
    record: AnswerRecord
    times: dict[str, float]
    usd: float
    output: tuple[int, ...]  # tokens of each request
    replies: tuple[str, ...]

    @property
    def final(self) -> str:
        return self.record.fix_result or self.record.result

    @property
    def right(self) -> bool:
        return (
            self.record.state == "done"
            and all(re.search(p, self.final, re.I | re.S) for p in self.task.right)
            and bool(self.record.code_text) == self.task.code
        )

    @property
    def spoken_words(self) -> int:
        return len((self.record.fix_why or self.record.body).split())


def way_of(reply: str) -> str:
    start = reply.lstrip()[:1]
    return {"=": "quick", "?": "pass", "": "none"}.get(start, "start")


async def solve(
    task: Task,
    number: int,
    llm: LlmClient,
    key: str,
    model: LlmModel,
    budget: Budget,
    clock: Callable[[], float],
) -> tuple[Outcome, MeteredClient]:
    image = draw(task)
    client = MeteredClient(llm, budget, image_tokens(*task.size))
    client.planted = task.planted
    times = Times(clock)
    run = ScreenRun(
        number,
        ScreenRect(0, 0, *task.size),
        model,
        None,
        times,
        clock,
        asyncio.sleep,
    )
    run.show(None)

    async def get_key() -> str:
        return key

    await run.solve(client, FakeGrabber(image), get_key, (), lambda: None)
    outcome = Outcome(
        task,
        way_of(client.replies[0]) if client.replies else "none",
        run.record(),
        times.parts,
        client.usd,
        tuple(u.output for u in client.usages),
        tuple(client.replies),
    )
    return outcome, client


# --- money ----------------------------------------------------------------


def worst_case(model_id: str, prompt: Prompt, picture: int, thorough: bool) -> float:
    return cost_usd(
        model_id,
        cache_write=margined(estimate_tokens(prompt.system)),
        input=picture + margined(estimate_tokens(prompt.volatile)),
        output=THOROUGH_MAX_TOKENS if thorough else ANSWER_MAX_TOKENS,
    )


def estimate(model_id: str, tasks: Sequence[Task]) -> Estimate:
    from suflyor_engine.core.screen_prompt import build_solve_prompt, build_start_prompt

    blank = ImagePart("image/png", b"")
    first, second = (
        build_start_prompt(blank, ()),
        build_solve_prompt(None, blank, (), ""),
    )
    typical = at_most = 0.0
    for task in tasks:
        picture = image_tokens(*task.size)
        steps = [(second, True)] if task.planted else [(first, False), (second, True)]
        for prompt, thorough in steps:
            at_most += worst_case(model_id, prompt, picture, thorough)
            typical += cost_usd(
                model_id,
                cache_write=margined(estimate_tokens(prompt.system)),
                input=picture + margined(estimate_tokens(prompt.volatile)),
                output=ESTIMATED_THOROUGH_TOKENS
                if thorough
                else ESTIMATED_FIRST_TOKENS,
            )
    return Estimate(typical, at_most)


# --- the report -----------------------------------------------------------


def _s(times: dict[str, float], *names: str) -> str:
    found = [times[n] for n in names if n in times]
    return f"{min(found):.1f}" if found else "-"


def report_one(o: Outcome, show_text: bool) -> None:
    r, t = o.record, o.times
    print(
        f"{'ok ' if o.right else 'BAD'} {o.task.name:15} "
        f"{o.way + ('' if o.way in o.task.ways else '!'):7} "
        f"start {_s(t, 'start'):>5}  answer {_s(t, 'result'):>5}  "
        f"check {r.check or '-':9} {_s(t, 'confirmed', 'corrected', 'failed'):>5}  "
        f"end {_s(t, 'end'):>5} s  words {o.spoken_words:3}  "
        f"out {'+'.join(map(str, o.output)):>9}  ${o.usd:.4f}"
        + (f"  {r.code}" if r.code else ""),
        flush=True,
    )
    if show_text:
        for reply in o.replies:
            print("\n".join("      | " + line for line in reply.splitlines()))


def report(outcomes: Sequence[Outcome], budget: Budget) -> None:
    quick = [
        o.times["result"]
        for o in outcomes
        if o.way == "quick" and not o.task.planted and "result" in o.times
    ]
    print(
        f"\nRight: {sum(o.right for o in outcomes)} of {len(outcomes)}. Taken the way "
        f"they should: {sum(o.way in o.task.ways for o in outcomes)}."
    )
    if quick:
        print(f"Quick answer: median {median(quick):.1f} s, worst {max(quick):.1f} s.")
    print(f"Spent ${budget.spent:.4f} of ${budget.limit:g}.")


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--yes", action="store_true", help="send the requests (paid)")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--only", default="", help="names of tasks, with commas")
    p.add_argument("--save", default="", help="write the pictures here and stop")
    p.add_argument("--max-usd", type=float, default=DEFAULT_MAX_USD)
    p.add_argument("--show-text", action="store_true", help="print the replies")
    return p.parse_args(argv)


async def run(
    argv: Sequence[str],
    *,
    llm_factory: Callable[[], LlmClient] = ClaudeClient,
    read_key: Callable[[], str | None] = read_anthropic_key,
    clock: Callable[[], float] = time.perf_counter,
) -> int:
    args = parse_args(argv)
    names = [n for n in args.only.split(",") if n]
    known = [t.name for t in TASKS]
    if bad := [n for n in names if n not in known]:
        print(f"Unknown task {', '.join(bad)}. Known: {', '.join(known)}")
        return 2
    tasks = [t for t in TASKS if not names or t.name in names]
    if args.save:
        folder = Path(args.save)
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        for task in tasks:
            path = folder / f"{task.name}.png"
            await asyncio.to_thread(path.write_bytes, draw(task).data)
        return 0
    model = find_model(args.model)
    if model is None:
        print(f"Unknown model {args.model}. Known: {known_models()}")
        return 2
    what = f"{len(tasks)} tasks for {model.id}"
    announce(estimate(model.id, tasks), what, args.yes, args.max_usd)
    if not args.yes:
        return 0
    key = await get_key(read_key)
    if not key:
        print("No Claude key in Credential Manager (service Suflyor, name anthropic).")
        return 2
    llm = llm_factory()
    budget = Budget(args.max_usd)
    outcomes: list[Outcome] = []
    stopped: str | None = None
    try:
        await llm.preload()
        await llm.check_key(key)  # free, and it opens the connection
        for number, task in enumerate(tasks, 1):
            outcome, client = await solve(task, number, llm, key, model, budget, clock)
            if client.refused:
                stopped = f"the limit of ${budget.limit:g} could be passed"
                break
            outcomes.append(outcome)
            report_one(outcome, args.show_text)
            if client.blocked:
                stopped = client.blocked
                break
    except LlmError as e:
        print(f"The key check failed ({e.kind}); nothing was measured.")
        return 1
    finally:
        await llm.aclose()
    report(outcomes, budget)
    if stopped:
        print(f"Stopped after {len(outcomes)} of {len(tasks)} tasks: {stopped}.")
    return 0 if not stopped and all(o.right for o in outcomes) else 1


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(asyncio.run(run(sys.argv[1:])))


if __name__ == "__main__":
    main()
