"""Measures real answers: time to the first words and to the end, tokens and price.

    uv run python -m scripts.measure_answers                         # estimate only
    uv run python -m scripts.measure_answers --yes                   # the matrix
    uv run python -m scripts.measure_answers --yes --sections matrix,scan,reconnect

Sections:
  matrix     10 questions in each of ru, uk, en, once with the profile in the provider's
             cache (warm) and a few times with a cache miss (cold: the profile is
             written to the cache again, as after 5 idle minutes), for the model with
             thinking turned off (as the engine asks) and with its usual thinking at
             low effort.
  scan       a profile of 40 page scans (pictures): the latency the user would see.
  reconnect  an answer is cancelled, the next one starts at once: what the new
             connection costs.

Prompts, client and time limits are the engine's own. The profile is invented text,
the questions are invented. Nothing is printed of them unless --show-text is given.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field, replace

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
    read_anthropic_key,
)
from suflyor_engine.adapters.llm.claude import ANSWER_MAX_TOKENS, ClaudeClient
from suflyor_engine.core.answer_format import AnswerParser
from suflyor_engine.core.answer_prompt import build_prompt
from suflyor_engine.core.llm_types import (
    ImagePart,
    LlmClient,
    LlmError,
    LlmModel,
    LlmUsage,
    Prompt,
    TextPart,
)
from suflyor_engine.core.profile import (
    ActiveProfile,
    Document,
    Profile,
    ProfileFile,
    estimate_tokens,
    image_tokens,
)
from suflyor_engine.core.transcript import Utterance

DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_MAX_USD = 0.90
SECTIONS = ("matrix", "scan", "reconnect")
LANGS = ("ru", "uk", "en")
SCAN_SIZE = (1109, 1568)  # a page of A4, as parse.py renders it (1568 px at most)

# Guesses for the estimate; the real figures come from the usage of each request.
ESTIMATED_ANSWER_TOKENS = 350  # 3-5 bullets and 2-6 spoken sentences, Cyrillic
ESTIMATED_THINKING_TOKENS = 500  # ordinary thinking at low effort
ESTIMATED_CANCELLED_TOKENS = 30

# Invented, about the invented profile below.
QUESTIONS: dict[str, tuple[str, ...]] = {
    "ru": (
        "Расскажите о себе в двух словах.",
        "Какой у вас самый сложный проект за последние годы?",
        "С какими базами данных вы работали и что выбрали бы для платёжной системы?",
        "Как вы находили узкие места в производительности сервиса?",
        "Почему вы решили уйти с прошлого места работы?",
        "Как вы организуете код-ревью в команде?",
        "Приведите пример, когда вы не согласились с решением команды.",
        "Что вы знаете про очереди сообщений и где их применяли?",
        "Какие у вас ожидания по зарплате и формату работы?",
        "Как вы действуете, когда сервис упал ночью?",
    ),
    "uk": (
        "Розкажіть про себе в двох словах.",
        "Який у вас найскладніший проєкт за останні роки?",
        "З якими базами даних ви працювали і що обрали б для платіжної системи?",
        "Як ви знаходили вузькі місця в продуктивності сервісу?",
        "Чому ви вирішили піти з попереднього місця роботи?",
        "Як ви організовуєте код-рев'ю в команді?",
        "Наведіть приклад, коли ви не погодилися з рішенням команди.",
        "Що ви знаєте про черги повідомлень і де їх застосовували?",
        "Які у вас очікування щодо зарплати і формату роботи?",
        "Як ви діяли, коли сервіс упав уночі?",
    ),
    "en": (
        "Tell me a little about yourself.",
        "What was your most difficult project in recent years?",
        "Which databases have you used, and what would you pick for a payment system?",
        "How did you find performance bottlenecks in a service?",
        "Why did you decide to leave your previous job?",
        "How do you organise code review in a team?",
        "Give an example of disagreeing with a team decision.",
        "What do you know about message queues, and where did you use them?",
        "What are your expectations about salary and work format?",
        "What do you do when a service goes down at night?",
    ),
}

_DOMAINS = (
    "payments",
    "logistics",
    "ad tech",
    "telemedicine",
    "e-commerce",
    "banking",
    "travel booking",
    "food delivery",
)
_STACKS = (
    ("Python", "PostgreSQL", "Kafka"),
    ("Go", "Redis", "RabbitMQ"),
    ("Python", "MongoDB", "Celery"),
    ("Java", "PostgreSQL", "Kafka"),
    ("Go", "ClickHouse", "NATS"),
)


def profile_text(tokens: int) -> str:
    """An invented resume of about this many tokens (by the engine's own estimate)."""
    parts = [
        "Alex Sample. Backend engineer, nine years of experience. Lives in Lisbon, "
        "works remotely. Languages: English, Russian, Ukrainian.\n"
    ]
    used = estimate_tokens(parts[0])
    n = 0
    while used < tokens:
        n += 1
        domain = _DOMAINS[n % len(_DOMAINS)]
        db, store, queue = _STACKS[n % len(_STACKS)]
        block = (
            f"\nProject {n}: {domain} platform, {2 + n % 5} years ago.\n"
            f"Role: backend engineer, then tech lead of {3 + n % 6} people. "
            f"Stack: {db}, {store}, {queue}, Docker, Kubernetes.\n"
            f"Result: cut the 95th percentile latency of the main API from "
            f"{300 + 7 * n} ms to {80 + n} ms by adding a cache and moving slow work "
            f"to {queue} consumers. Handled about {10 + n} thousand requests a minute. "
            f"Wrote the migration plan for {store} and ran the on-call rotation. "
            f"Reviewed about {20 + n % 15} pull requests a month and mentored two "
            f"junior developers. Left because the {domain} product was sold.\n"
        )
        parts.append(block)
        used += estimate_tokens(block)
    return "".join(parts)


def _active(document: Document, tokens: int, images: int) -> ActiveProfile:
    file = ProfileFile("f1", document.name, tokens, images, None)
    profile = Profile("p1", "Measure", "", "all", (), None, (file,))
    return ActiveProfile(profile, (document,))


def question_prompt(active: ActiveProfile, lang: str, text: str) -> Prompt:
    asked = Utterance("them", 1, text, lang, 0, 0)
    return build_prompt(active, (), (asked,))


def matrix_profile(tokens: int) -> ActiveProfile:
    text = profile_text(tokens)
    return _active(Document("resume.txt", (TextPart(text),)), estimate_tokens(text), 0)


def uncached(prompt: Prompt) -> Prompt:
    """The same request with a start no earlier request had: the provider finds
    nothing in its cache and writes the profile again."""
    nonce = TextPart(f"<run>{uuid.uuid4().hex}</run>\n")
    return replace(prompt, stable=(nonce, *prompt.stable))


def make_scan_pages(count: int) -> tuple[ImagePart, ...]:
    """Pages that look like scans: grey noise, lines of text, JPEG. About 400 KB each,
    like a real scan, so that the upload costs what it would."""
    from PIL import Image, ImageDraw

    pages: list[ImagePart] = []
    white = Image.new("L", SCAN_SIZE, 255)
    for n in range(count):
        page = Image.blend(white, Image.effect_noise(SCAN_SIZE, 40), 0.25)
        draw = ImageDraw.Draw(page)
        for line in range(62):
            draw.text(
                (70, 60 + 24 * line),
                f"Page {n + 1} line {line + 1} " + "lorem ipsum " * 6,
                fill=30,
            )
        out = io.BytesIO()
        page.save(out, "JPEG", quality=85)
        pages.append(ImagePart("image/jpeg", out.getvalue()))
    return tuple(pages)


def variants(model: LlmModel) -> list[tuple[str, LlmModel]]:
    """The model as the engine asks (thinking turned off) and with its usual thinking
    at low effort."""
    usual = replace(model, thinking_off=None)
    if model.thinking_off is None:
        return [("default", usual)]
    return [(model.thinking_off, model), ("default", usual)]


# --- the estimate ---------------------------------------------------------


def _tokens(prompt: Prompt) -> tuple[int, int]:
    """(repeating part, new part), with the margin for the newer tokenizer; pictures
    are counted by their size, which is exact."""
    text = estimate_tokens(prompt.system) + sum(
        estimate_tokens(p.text) for p in prompt.stable if isinstance(p, TextPart)
    )
    pictures = sum(
        image_tokens(*SCAN_SIZE) for p in prompt.stable if isinstance(p, ImagePart)
    )
    return margined(text) + pictures, margined(estimate_tokens(prompt.volatile))


def worst_answer(model_id: str, prompt: Prompt) -> float:
    """No cache hit (a cache write is the dearest way to read the start) and the
    engine's whole limit on the reply."""
    prefix, new = _tokens(prompt)
    return cost_usd(model_id, cache_write=prefix, input=new, output=ANSWER_MAX_TOKENS)


def worst_warm_up(model_id: str, prompt: Prompt) -> float:
    prefix, new = _tokens(prompt)
    return cost_usd(model_id, cache_write=prefix, input=new)


def chosen_sections(args: argparse.Namespace) -> list[str]:
    return [s for s in args.sections.split(",") if s]


def count_requests(args: argparse.Namespace) -> int:
    model = find_model(args.model)
    kinds = len(variants(model)) if model else 2
    total = 0
    sections = chosen_sections(args)
    if "matrix" in sections:
        total += kinds * (1 + len(LANGS) * (args.questions + args.cold_questions))
    if "scan" in sections:
        total += 1 + args.scan_questions
    if "reconnect" in sections:
        total += 1 + 3 * args.reconnect_runs
    return total


def _scan_prompt_tokens(args: argparse.Namespace, sample: str) -> tuple[int, int]:
    system = margined(estimate_tokens(build_prompt(None, (), ()).system))
    return system + args.scan_pages * image_tokens(*SCAN_SIZE), margined(
        estimate_tokens(sample) + 20
    )


def estimate(args: argparse.Namespace) -> Estimate:
    model = find_model(args.model)
    assert model is not None
    sections = chosen_sections(args)
    typical = 0.0
    at_most = 0.0
    sample = QUESTIONS["en"][0]
    if "matrix" in sections or "reconnect" in sections:
        prompt = question_prompt(matrix_profile(args.profile_tokens), "en", sample)
        prefix, new = _tokens(prompt)
        worst = worst_answer(model.id, prompt)
        warm_up = worst_warm_up(model.id, prompt)
        if "matrix" in sections:
            for _, m in variants(model):
                out = ESTIMATED_ANSWER_TOKENS + (
                    ESTIMATED_THINKING_TOKENS if m.thinking_off is None else 0
                )
                n_warm = len(LANGS) * args.questions
                n_cold = len(LANGS) * args.cold_questions
                typical += cost_usd(model.id, cache_write=prefix, input=new)
                typical += n_warm * cost_usd(
                    model.id, cache_read=prefix, input=new, output=out
                )
                typical += n_cold * cost_usd(
                    model.id, cache_write=prefix, input=new, output=out
                )
                at_most += warm_up + (n_warm + n_cold) * worst
        if "reconnect" in sections:
            typical += cost_usd(model.id, cache_write=prefix, input=new)
            full = cost_usd(
                model.id,
                cache_read=prefix,
                input=new,
                output=ESTIMATED_ANSWER_TOKENS,
            )
            cut = cost_usd(
                model.id,
                cache_read=prefix,
                input=new,
                output=ESTIMATED_CANCELLED_TOKENS,
            )
            typical += args.reconnect_runs * (2 * full + cut)
            at_most += warm_up + 3 * args.reconnect_runs * worst
    if "scan" in sections:
        prefix, new = _scan_prompt_tokens(args, sample)
        typical += cost_usd(model.id, cache_write=prefix, input=new)
        typical += args.scan_questions * cost_usd(
            model.id,
            cache_read=prefix,
            input=new,
            output=ESTIMATED_ANSWER_TOKENS,
        )
        at_most += cost_usd(model.id, cache_write=prefix, input=new)
        at_most += args.scan_questions * cost_usd(
            model.id, cache_write=prefix, input=new, output=ANSWER_MAX_TOKENS
        )
    return Estimate(typical, at_most)


def estimate_usd(args: argparse.Namespace) -> float:
    return estimate(args).typical


# --- running --------------------------------------------------------------


@dataclass
class Run:
    question: str
    first_s: float | None = None
    end_s: float | None = None
    usage: LlmUsage | None = None
    error: str | None = None
    text: str = ""
    miss: bool = False  # a warm answer that read nothing from the cache


@dataclass
class Context:
    llm: LlmClient
    key: str
    clock: Callable[[], float]
    args: argparse.Namespace
    model: LlmModel
    budget: Budget
    streak: Streak = field(default_factory=Streak)
    cells: dict[tuple[str, str, str], list[Run]] = field(default_factory=dict)
    warm_ups: list[str] = field(default_factory=list)
    checked: set[str] = field(default_factory=set)
    requests: int = 0
    at_most_requests: int = 0
    misses: int = 0
    miss_streak: int = 0
    errors: int = 0
    stopped: str | None = None

    def stop(self, reason: str) -> None:
        if self.stopped is None:
            self.stopped = reason

    def reserve(self, worst: float) -> bool:
        """Before every request: it is sent only if its worst case still fits."""
        if self.stopped is not None:
            return False
        if not self.budget.reserve(worst):
            self.stop(f"the limit of ${self.budget.limit:g} would be passed")
            return False
        self.requests += 1
        return True

    def fail(self, e: Exception) -> str:
        """Count a failure. A key or balance that does not work, or three rejected
        requests in a row, stop the run."""
        self.errors += 1
        kind = e.kind if isinstance(e, LlmError) else type(e).__name__
        if isinstance(e, LlmError) and e.blocks_answers:
            self.stop(kind)
        why = self.streak.note(kind)
        if why:
            self.stop(why)
        return kind

    def settle(self, worst: float, actual: float, *, at_most: bool = False) -> None:
        self.budget.settle(worst, actual)
        if at_most:
            self.at_most_requests += 1


async def timed_answer(
    ctx: Context, model: LlmModel, prompt: Prompt, question: str
) -> Run | None:
    """One answer, timed from sending the request to the first text the app would
    show and to the end. Nothing is repeated: a failure is a result. None: not sent,
    the limit or an earlier failure forbids it."""
    worst = worst_answer(model.id, prompt)
    if not ctx.reserve(worst):
        return None
    run = Run(question)
    started = ctx.clock()
    parts: list[str] = []
    parser = AnswerParser()
    try:
        async with aclosing(ctx.llm.answer(ctx.key, model, prompt)) as stream:
            async for piece in stream:
                if isinstance(piece, LlmUsage):
                    run.usage = piece
                else:
                    parts.append(piece)
                    if run.first_s is None and parser.feed(piece):
                        run.first_s = ctx.clock() - started
        run.end_s = ctx.clock() - started
        if run.first_s is None:
            run.first_s = run.end_s
        ctx.streak.note(None)
    except BaseException as e:
        if not isinstance(e, Exception):  # Ctrl+C or a cancel: the provider may bill it
            ctx.settle(worst, worst, at_most=True)
            raise
        run.error = ctx.fail(e)
        billed = maybe_billed(e) or bool(parts)
    else:
        billed = False
    run.text = "".join(parts)
    if run.usage is not None:
        ctx.settle(worst, cost_usd(model.id, run.usage))
    else:
        # No usage came: unless the error is clearly one that bills nothing, the
        # provider may bill the cache write and the thinking, so the worst case counts.
        ctx.settle(worst, worst if billed else 0.0, at_most=billed)
    return run


async def warm_up(ctx: Context, name: str, model: LlmModel, prompt: Prompt) -> bool:
    worst = worst_warm_up(model.id, prompt)
    if not ctx.reserve(worst):
        return False
    started = ctx.clock()
    try:
        usage = await ctx.llm.warm_up(ctx.key, model, prompt)
    except BaseException as e:
        if not isinstance(e, Exception):
            ctx.settle(worst, worst, at_most=True)
            raise
        kind = ctx.fail(e)
        ctx.settle(worst, worst if maybe_billed(e) else 0.0, at_most=maybe_billed(e))
        ctx.warm_ups.append(f"{name}: warm-up failed ({kind})")
        ctx.stop(f"the warm-up failed ({kind}); numbers without a cache are worthless")
        return False
    price = cost_usd(model.id, usage)
    ctx.settle(worst, price)
    ctx.warm_ups.append(
        f"{name}: cache written in {ctx.clock() - started:.2f} s, written "
        f"{usage.cache_write} read {usage.cache_read} in {usage.input} tokens, "
        f"${price:.4f}"
    )
    return True


def check_cache(ctx: Context, name: str, run: Run) -> None:
    """The first answer after a warm-up must read the cache: otherwise every warm
    answer is really a cold one, and costs as much."""
    if run.usage is None:
        return
    first = name not in ctx.checked
    ctx.checked.add(name)
    if run.usage.cache_read > 0:
        ctx.miss_streak = 0
        return
    run.miss = True  # not in the medians of the warm row
    ctx.misses += 1
    ctx.miss_streak += 1
    if first:
        ctx.stop(
            "the first answer after the warm-up read nothing from the cache "
            "(profile too short for caching, or a changed prompt)"
        )
    elif ctx.miss_streak >= 2:
        ctx.stop("2 warm answers in a row read nothing from the cache")


def _record(ctx: Context, label: tuple[str, str, str], run: Run) -> None:
    ctx.cells.setdefault(label, []).append(run)


async def run_matrix(ctx: Context) -> None:
    """Rounds: in each, every language, the app's setting first, warm before cold.
    A run that stops early still has all languages, and the app's own setting."""
    args = ctx.args
    active = matrix_profile(args.profile_tokens)
    kinds = variants(ctx.model)
    first = question_prompt(active, "ru", QUESTIONS["ru"][0])
    for name, model in kinds:
        if not await warm_up(ctx, f"{name} (matrix profile)", model, first):
            return
    for r in range(max(args.questions, args.cold_questions)):
        for name, model in kinds:
            for kind, count in (
                ("warm", args.questions),
                ("cold", args.cold_questions),
            ):
                if r >= count:
                    continue
                for lang in LANGS:
                    text = QUESTIONS[lang][r % len(QUESTIONS[lang])]
                    prompt = question_prompt(active, lang, text)
                    if kind == "cold":
                        prompt = uncached(prompt)
                    run = await timed_answer(ctx, model, prompt, text)
                    if run is None:
                        return
                    _record(ctx, (name, kind, lang), run)
                    if kind == "warm":
                        check_cache(ctx, name, run)
                    if ctx.stopped:
                        return
        print(f"  round {r + 1} done", flush=True)


async def run_scan(ctx: Context) -> None:
    args = ctx.args
    pages = await asyncio.to_thread(make_scan_pages, args.scan_pages)
    tokens = args.scan_pages * image_tokens(*SCAN_SIZE)
    active = _active(Document("scan.pdf", pages), tokens, len(pages))
    first = question_prompt(active, "ru", QUESTIONS["ru"][0])
    size_mb = sum(len(p.data) for p in pages) / 1e6
    ok = await warm_up(
        ctx, f"scan of {args.scan_pages} pages ({size_mb:.0f} MB)", ctx.model, first
    )
    if not ok:
        return
    for i in range(args.scan_questions):
        lang = LANGS[i % len(LANGS)]
        text = QUESTIONS[lang][i % 10]
        run = await timed_answer(
            ctx, ctx.model, question_prompt(active, lang, text), text
        )
        if run is None:
            return
        _record(ctx, ("scan", "warm", f"{args.scan_pages}p"), run)
        check_cache(ctx, "scan", run)
        if ctx.stopped:
            return
    print("  scan: done", flush=True)


async def cancelled_answer(ctx: Context, prompt: Prompt) -> bool:
    """Reads up to the first words the app would show and drops the request, as the
    engine does. Its usage never arrives, so it is priced at most."""
    worst = worst_answer(ctx.model.id, prompt)
    if not ctx.reserve(worst):
        return False
    parser = AnswerParser()
    try:
        async with aclosing(ctx.llm.answer(ctx.key, ctx.model, prompt)) as stream:
            async for piece in stream:
                if isinstance(piece, str) and parser.feed(piece):
                    break
    except Exception as e:
        ctx.fail(e)
    except BaseException:
        ctx.settle(worst, worst, at_most=True)
        raise
    ctx.settle(worst, worst, at_most=True)
    return True


async def run_reconnect(ctx: Context) -> None:
    args = ctx.args
    active = matrix_profile(args.profile_tokens)
    first = question_prompt(active, "ru", QUESTIONS["ru"][0])
    if not await warm_up(ctx, "reconnect (matrix profile)", ctx.model, first):
        return
    for i in range(args.reconnect_runs):
        for step in ("normal", "cancel", "after"):
            lang = LANGS[i % len(LANGS)]
            text = QUESTIONS[lang][(i + 1) % 10]
            prompt = question_prompt(active, lang, text)
            if step == "cancel":
                if not await cancelled_answer(ctx, prompt):
                    return
            else:
                run = await timed_answer(ctx, ctx.model, prompt, text)
                if run is None:
                    return
                _record(ctx, ("reconnect", step, lang), run)
                if step == "normal":
                    check_cache(ctx, "reconnect", run)
            if ctx.stopped:
                return
    print("  reconnect: done", flush=True)


# --- the report -----------------------------------------------------------

TARGET_S, LIMIT_S = 2, 3


def _stats(values: Sequence[float]) -> str:
    if not values:
        return "-"
    return f"{median(values):.2f}/{max(values):.2f}"


def _row(model_id: str, label: tuple[str, str, str], runs: Sequence[Run]) -> str:
    variant, cache, lang = label
    done = [r for r in runs if r.error is None and r.usage is not None and not r.miss]
    errors = sum(1 for r in runs if r.error is not None)
    misses = sum(1 for r in runs if r.miss)
    hits = sum(1 for r in done if r.usage and r.usage.cache_read > 0)

    def avg(pick: Callable[[LlmUsage], int]) -> int:
        n = len(done)
        return round(sum(pick(r.usage) for r in done if r.usage) / n) if n else 0

    first = [r.first_s for r in done if r.first_s is not None]
    end = [r.end_s for r in done if r.end_s is not None]
    price = sum(cost_usd(model_id, r.usage) for r in done if r.usage)
    note = (f" errors={errors}" if errors else "") + (
        f" miss={misses}" if misses else ""
    )
    return (
        f"{variant:<13} {cache:<5} {lang:<3} n={len(done)} hit={hits}{note}"
        f" | first {_stats(first)} s | end {_stats(end)} s"
        f" | in {avg(lambda u: u.input)} cached {avg(lambda u: u.cache_read)}"
        f" written {avg(lambda u: u.cache_write)} out {avg(lambda u: u.output)}"
        f" | ${price:.4f}"
    )


def report(ctx: Context, show_text: bool) -> None:
    sections = chosen_sections(ctx.args)
    print(
        f"\nModel {ctx.model.id}. Times: seconds from sending the request to the first "
        "text the app would show (the engine's own parser) / to the end, median/worst "
        "of n answers. Tokens: average per answer. hit: answers that read the cache."
    )
    for line in ctx.warm_ups:
        print(f"Warm-up {line}")
    for label, runs in ctx.cells.items():
        if label[0] != "reconnect":
            print(_row(ctx.model.id, label, runs))
    _compare_with_target(ctx)
    if "reconnect" in sections:
        print("\nNew connection after a cancelled answer:")
        normal = _firsts(ctx, "normal")
        after = _firsts(ctx, "after")
        print(
            f"  normal answer:  first words median {_med(normal)}, worst {_worst(normal)}"
        )
        print(
            f"  after a cancel: first words median {_med(after)}, worst {_worst(after)}"
        )
        if normal and after:
            extra = (median(after) - median(normal)) * 1000
            print(f"  a new connection costs about {extra:+.0f} ms (median difference)")
        print("  (the cancelled answers' own tokens are not known; priced at most)")
    if show_text:
        print("\nTexts (first answer of each row):")
        for label, runs in ctx.cells.items():
            if runs and label[0] != "reconnect":
                print(
                    f"  {' '.join(label)}\n    Q: {runs[0].question}\n    A: {runs[0].text}"
                )
    print_total(ctx)


def _compare_with_target(ctx: Context) -> None:
    detector_ms = ctx.args.detector_median_ms
    groups: dict[tuple[str, str], list[float]] = {}
    for (variant, cache, _), runs in ctx.cells.items():
        if variant != "reconnect":
            groups.setdefault((variant, cache), []).extend(
                r.first_s
                for r in runs
                if r.first_s is not None and r.error is None and not r.miss
            )
    if not groups:
        return
    print(
        "\nAgainst the target (the app asks the detector and the answer at once and "
        "shows the answer after the verdict: the wait is between the larger of the "
        "two and their sum; the sum is shown):"
    )
    for (variant, cache), firsts in groups.items():
        if not firsts:
            continue
        line = f"  {variant} {cache}: first words {median(firsts):.2f} s median from sending the request"
        if detector_ms is not None:
            total = median(firsts) + detector_ms / 1000
            line += (
                f", plus the detector's median {detector_ms:g} ms: {total:.2f} s "
                f"(target {TARGET_S} s, limit {LIMIT_S} s)"
            )
        print(line)
    if detector_ms is None:
        print(
            "  (give --detector-median-ms from eval_detector to add the detector's time)"
        )


def print_total(ctx: Context) -> None:
    print(
        f"\nTotal: ${ctx.budget.spent:.4f} for {ctx.requests} requests, {ctx.errors} errors "
        "(prices from the usage of each request)."
    )
    if ctx.at_most_requests:
        print(
            f"{ctx.at_most_requests} of them failed (or were cut short) before their usage arrived "
            "and may be billed: they are priced at most."
        )
    if ctx.misses:
        print(
            f"{ctx.misses} warm answers read nothing from the cache; they are left out "
            "of the warm rows' medians (miss=n in the row)."
        )
    if ctx.stopped:
        left = max(0, count_requests(ctx.args) - ctx.requests)
        print(f"Stopped: {ctx.stopped}. {left} requests were left out.")


def _firsts(ctx: Context, step: str) -> list[float]:
    return [
        r.first_s
        for label, runs in ctx.cells.items()
        if label[0] == "reconnect" and label[1] == step
        for r in runs
        if r.first_s is not None and r.error is None and not r.miss
    ]


def _med(values: Sequence[float]) -> str:
    return f"{median(values):.2f} s" if values else "-"


def _worst(values: Sequence[float]) -> str:
    return f"{max(values):.2f} s" if values else "-"


# --- entry ----------------------------------------------------------------


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="measure_answers", description=__doc__)
    p.add_argument("--yes", action="store_true", help="send the requests (paid)")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--sections", default="matrix", help=",".join(SECTIONS))
    p.add_argument("--questions", type=int, default=10, help="per language, cached")
    p.add_argument(
        "--cold-questions", type=int, default=1, help="per language, cache miss"
    )
    p.add_argument("--profile-tokens", type=int, default=10_000)
    p.add_argument("--scan-pages", type=int, default=40)
    p.add_argument("--scan-questions", type=int, default=3)
    p.add_argument("--reconnect-runs", type=int, default=3)
    p.add_argument(
        "--max-usd",
        type=float,
        default=DEFAULT_MAX_USD,
        help="stop before a request that could take the spent money past this",
    )
    p.add_argument(
        "--detector-median-ms",
        type=float,
        default=None,
        help="the detector's median from eval_detector, to add to the first words",
    )
    p.add_argument(
        "--show-text", action="store_true", help="print questions and answers"
    )
    return p.parse_args(argv)


async def run(
    argv: Sequence[str],
    *,
    llm_factory: Callable[[], LlmClient] = ClaudeClient,
    read_key: Callable[[], str | None] = read_anthropic_key,
    clock: Callable[[], float] = time.perf_counter,
) -> int:
    args = parse_args(argv)
    bad = [s for s in chosen_sections(args) if s not in SECTIONS]
    if bad:
        print(f"Unknown section {', '.join(bad)}. Known: {', '.join(SECTIONS)}")
        return 2
    model = find_model(args.model)
    if model is None:
        print(f"Unknown model {args.model}. Known: {known_models()}")
        return 2
    announce(
        estimate(args),
        f"{count_requests(args)} requests to {model.id} ({args.sections})",
        args.yes,
        args.max_usd,
    )
    if not args.yes:
        return 0
    key = await get_key(read_key)
    if not key:
        print("No Claude key in Credential Manager (service Suflyor, name anthropic).")
        return 2
    llm = llm_factory()
    ctx = Context(llm, key, clock, args, model, Budget(args.max_usd))
    done = False
    try:
        await llm.preload()
        # Free, and it opens the connection, so that the first answer does not pay for it.
        await llm.check_key(key)
        for name, section in (
            ("matrix", run_matrix),
            ("scan", run_scan),
            ("reconnect", run_reconnect),
        ):
            if name in chosen_sections(args) and not ctx.stopped:
                await section(ctx)
        report(ctx, args.show_text)
        done = True
    except LlmError as e:
        print(f"The key check failed ({e.kind}); nothing was measured.")
        done = True
        return 1
    finally:
        await llm.aclose()
        if not done:
            print(
                f"Interrupted. Spent ${ctx.budget.spent:.4f} (plus "
                f"${ctx.budget.reserved:.4f} reserved) for {ctx.requests} "
                "requests (at most for those that were cut short)."
            )
    return 1 if ctx.errors or ctx.stopped or ctx.misses else 0


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(asyncio.run(run(sys.argv[1:])))


if __name__ == "__main__":
    main()
