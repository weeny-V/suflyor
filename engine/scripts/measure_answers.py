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
    announce,
    cost_usd,
    find_model,
    get_key,
    known_models,
    median,
    read_anthropic_key,
)
from suflyor_engine.adapters.llm.claude import ClaudeClient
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
    """(repeating part, new part) by the engine's estimate."""
    stable = estimate_tokens(prompt.system) + sum(
        estimate_tokens(p.text) for p in prompt.stable if isinstance(p, TextPart)
    )
    return stable, estimate_tokens(prompt.volatile)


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


def estimate_usd(args: argparse.Namespace) -> float:
    model = find_model(args.model)
    assert model is not None
    sections = chosen_sections(args)
    total = 0.0
    sample = QUESTIONS["en"][0]
    if "matrix" in sections or "reconnect" in sections:
        prompt = question_prompt(matrix_profile(args.profile_tokens), "en", sample)
        prefix, new = _tokens(prompt)
        if "matrix" in sections:
            for _, m in variants(model):
                out = ESTIMATED_ANSWER_TOKENS + (
                    ESTIMATED_THINKING_TOKENS if m.thinking_off is None else 0
                )
                n_warm = len(LANGS) * args.questions
                n_cold = len(LANGS) * args.cold_questions
                total += cost_usd(model.id, cache_write=prefix, input=new)
                total += n_warm * cost_usd(
                    model.id, cache_read=prefix, input=new, output=out
                )
                total += n_cold * cost_usd(
                    model.id, cache_write=prefix, input=new, output=out
                )
        if "reconnect" in sections:
            out = ESTIMATED_ANSWER_TOKENS
            total += cost_usd(model.id, cache_write=prefix, input=new)
            full = cost_usd(model.id, cache_read=prefix, input=new, output=out)
            cut = cost_usd(
                model.id,
                cache_read=prefix,
                input=new,
                output=ESTIMATED_CANCELLED_TOKENS,
            )
            total += args.reconnect_runs * (2 * full + cut)
    if "scan" in sections:
        system = estimate_tokens(build_prompt(None, (), ()).system)
        prefix = system + args.scan_pages * image_tokens(*SCAN_SIZE)
        new = estimate_tokens(sample) + 20
        total += cost_usd(model.id, cache_write=prefix, input=new)
        total += args.scan_questions * cost_usd(
            model.id,
            cache_read=prefix,
            input=new,
            output=ESTIMATED_ANSWER_TOKENS,
        )
    return total


# --- running --------------------------------------------------------------


@dataclass
class Run:
    question: str
    first_s: float | None = None
    end_s: float | None = None
    usage: LlmUsage | None = None
    error: str | None = None
    text: str = ""


@dataclass
class Context:
    llm: LlmClient
    key: str
    clock: Callable[[], float]
    args: argparse.Namespace
    model: LlmModel
    cells: dict[tuple[str, str, str], list[Run]] = field(default_factory=dict)
    warm_ups: list[str] = field(default_factory=list)
    usd: float = 0.0
    requests: int = 0
    errors: int = 0
    stopped: str | None = None

    def fail(self, e: Exception, what: str) -> str:
        """Count a failure; a key or balance that does not work stops the run."""
        self.errors += 1
        if isinstance(e, LlmError):
            if e.blocks_answers and self.stopped is None:
                self.stopped = f"{what}: {e.kind}"
            return e.kind
        return type(e).__name__


async def timed_answer(
    ctx: Context, model: LlmModel, prompt: Prompt, question: str
) -> Run:
    """One answer, timed from sending to the first words and to the end. Nothing is
    repeated: a failure is a result."""
    run = Run(question)
    ctx.requests += 1
    started = ctx.clock()
    parts: list[str] = []
    try:
        async with aclosing(ctx.llm.answer(ctx.key, model, prompt)) as stream:
            async for piece in stream:
                if isinstance(piece, LlmUsage):
                    run.usage = piece
                else:
                    if run.first_s is None:
                        run.first_s = ctx.clock() - started
                    parts.append(piece)
        run.end_s = ctx.clock() - started
        if run.first_s is None:
            run.first_s = run.end_s
    except Exception as e:  # a script's boundary: report it, go on
        run.error = ctx.fail(e, "answer")
    run.text = "".join(parts)
    if run.usage is not None:
        ctx.usd += cost_usd(model.id, run.usage)
    return run


async def warm_up(ctx: Context, name: str, model: LlmModel, prompt: Prompt) -> bool:
    ctx.requests += 1
    started = ctx.clock()
    try:
        usage = await ctx.llm.warm_up(ctx.key, model, prompt)
    except Exception as e:
        kind = ctx.fail(e, "warm-up")
        ctx.warm_ups.append(f"{name}: warm-up failed ({kind})")
        return False
    seconds = ctx.clock() - started
    price = cost_usd(model.id, usage)
    ctx.usd += price
    ctx.warm_ups.append(
        f"{name}: cache written in {seconds:.2f} s, written {usage.cache_write} "
        f"read {usage.cache_read} in {usage.input} tokens, ${price:.4f}"
    )
    return True


def _record(ctx: Context, label: tuple[str, str, str], run: Run) -> None:
    ctx.cells.setdefault(label, []).append(run)


async def run_matrix(ctx: Context) -> None:
    args = ctx.args
    active = matrix_profile(args.profile_tokens)
    for name, model in variants(ctx.model):
        if ctx.stopped:
            return
        first = question_prompt(active, "ru", QUESTIONS["ru"][0])
        await warm_up(ctx, f"{name} (matrix profile)", model, first)
        for kind, count in (("warm", args.questions), ("cold", args.cold_questions)):
            for lang in LANGS:
                for i in range(count):
                    if ctx.stopped:
                        return
                    text = QUESTIONS[lang][i % len(QUESTIONS[lang])]
                    prompt = question_prompt(active, lang, text)
                    if kind == "cold":
                        prompt = uncached(prompt)
                    _record(
                        ctx,
                        (name, kind, lang),
                        await timed_answer(ctx, model, prompt, text),
                    )
        print(f"  {name}: done", flush=True)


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
        if ctx.stopped:
            return
        lang = LANGS[i % len(LANGS)]
        text = QUESTIONS[lang][i % 10]
        run = await timed_answer(
            ctx, ctx.model, question_prompt(active, lang, text), text
        )
        _record(ctx, ("scan", "warm", f"{args.scan_pages}p"), run)
    print("  scan: done", flush=True)


async def cancelled_answer(ctx: Context, prompt: Prompt) -> None:
    """Reads the first words and drops the request, as the engine does."""
    ctx.requests += 1
    try:
        async with aclosing(ctx.llm.answer(ctx.key, ctx.model, prompt)) as stream:
            async for piece in stream:
                if isinstance(piece, str):
                    break
    except Exception as e:
        ctx.fail(e, "cancelled answer")


async def run_reconnect(ctx: Context) -> None:
    args = ctx.args
    active = matrix_profile(args.profile_tokens)
    first = question_prompt(active, "ru", QUESTIONS["ru"][0])
    if not await warm_up(ctx, "reconnect (matrix profile)", ctx.model, first):
        return
    for i in range(args.reconnect_runs):
        for step in ("normal", "cancel", "after"):
            if ctx.stopped:
                return
            lang = LANGS[i % len(LANGS)]
            text = QUESTIONS[lang][(i + 1) % 10]
            prompt = question_prompt(active, lang, text)
            if step == "cancel":
                await cancelled_answer(ctx, prompt)
            else:
                run = await timed_answer(ctx, ctx.model, prompt, text)
                _record(ctx, ("reconnect", step, lang), run)
    print("  reconnect: done", flush=True)


# --- the report -----------------------------------------------------------


def _stats(values: Sequence[float]) -> str:
    if not values:
        return "-"
    return f"{median(values):.2f}/{max(values):.2f}"


def _row(model_id: str, label: tuple[str, str, str], runs: Sequence[Run]) -> str:
    variant, cache, lang = label
    done = [r for r in runs if r.error is None and r.usage is not None]
    errors = sum(1 for r in runs if r.error is not None)
    hits = sum(1 for r in done if r.usage and r.usage.cache_read > 0)

    def avg(pick: Callable[[LlmUsage], int]) -> int:
        return (
            round(sum(pick(r.usage) for r in done if r.usage) / len(done))
            if done
            else 0
        )

    first = [r.first_s for r in done if r.first_s is not None]
    end = [r.end_s for r in done if r.end_s is not None]
    price = sum(cost_usd(model_id, r.usage) for r in done if r.usage)
    note = f" errors={errors}" if errors else ""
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
        f"\nModel {ctx.model.id}. Times: seconds from sending to the first words / to "
        "the end, median/worst of n answers. Tokens: average per answer. hit: answers "
        "that read the cache."
    )
    for line in ctx.warm_ups:
        print(f"Warm-up {line}")
    for label, runs in ctx.cells.items():
        if label[0] != "reconnect":
            print(_row(ctx.model.id, label, runs))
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
        print("  (the cancelled answers' own tokens are not known and not priced)")
    if show_text:
        print("\nTexts (first answer of each row):")
        for label, runs in ctx.cells.items():
            if runs and label[0] != "reconnect":
                print(
                    f"  {' '.join(label)}\n    Q: {runs[0].question}\n    A: {runs[0].text}"
                )
    n_errors = ctx.errors
    print(
        f"\nTotal: ${ctx.usd:.4f} for {ctx.requests} requests, {n_errors} errors "
        f"(prices from the usage of each request)."
    )
    if ctx.stopped:
        print(f"Run stopped early: {ctx.stopped}. Fix the key or the balance first.")


def _firsts(ctx: Context, step: str) -> list[float]:
    return [
        r.first_s
        for label, runs in ctx.cells.items()
        if label[0] == "reconnect" and label[1] == step
        for r in runs
        if r.first_s is not None and r.error is None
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
        "--cold-questions", type=int, default=2, help="per language, cache miss"
    )
    p.add_argument("--profile-tokens", type=int, default=10_000)
    p.add_argument("--scan-pages", type=int, default=40)
    p.add_argument("--scan-questions", type=int, default=3)
    p.add_argument("--reconnect-runs", type=int, default=3)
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
        estimate_usd(args),
        f"{count_requests(args)} requests to {model.id} ({args.sections})",
        args.yes,
    )
    if not args.yes:
        return 0
    key = await get_key(read_key)
    if not key:
        print("No Claude key in Credential Manager (service Suflyor, name anthropic).")
        return 2
    llm = llm_factory()
    ctx = Context(llm, key, clock, args, model)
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
    except LlmError as e:
        print(f"The key check failed ({e.kind}); nothing was measured.")
        return 1
    finally:
        await llm.aclose()
    report(ctx, args.show_text)
    return 1 if ctx.errors or ctx.stopped else 0


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(asyncio.run(run(sys.argv[1:])))


if __name__ == "__main__":
    main()
