"""What the tests of the answer service work with: time, a sink and a whole service."""

import asyncio
import re
from collections.abc import Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from typing import Any

from suflyor_engine.adapters.llm.fake import FakeLlm
from suflyor_engine.adapters.screen.fake import FakeGrabber
from suflyor_engine.adapters.storage.keys import MemoryKeyStore
from suflyor_engine.core.answer_service import (
    AnswerConfig,
    AnswerService,
)
from suflyor_engine.core.llm_types import DEFAULT_MODELS, ImagePart, TextPart
from suflyor_engine.core.profile import ActiveProfile, Document, Profile, ProfileFile
from suflyor_engine.core.transcript import Utterance

SONNET, OPUS, HAIKU = DEFAULT_MODELS
KEY = "sk-ant-test"
QUESTION = "расскажите о вашем последнем проекте"
QUESTION_2 = "А сколько человек было в команде?"
STATEMENT = "мы вам потом перезвоним"
HALF_1 = "Расскажите, пожалуйста, как вы"
HALF_2 = "решали конфликт в команде?"
SHORT = "Почему так"  # too short to start an answer before the verdict
ANSWER = "- **пункт**\n---\nтело ответа\n@@ general"
IMAGE = ImagePart("image/png", b"PICTURE")


class Clock:
    """Time moves only in `advance`; sleepers wake in the order they are due."""

    def __init__(self) -> None:
        self.t = 0.0
        self._sleepers: list[tuple[float, asyncio.Future[None]]] = []

    def __call__(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        wake = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.t + seconds, wake))
        await wake

    async def advance(self, seconds: float) -> None:
        end = self.t + seconds
        await settle()
        while True:
            self._sleepers = [s for s in self._sleepers if not s[1].done()]
            due = min((at for at, _ in self._sleepers), default=end + 1)
            if due > end:
                break
            self.t = max(self.t, due)
            for at, wake in self._sleepers:
                if at <= due and not wake.done():
                    wake.set_result(None)
            await settle()
        self.t = end
        await settle()


async def settle(turns: int = 30) -> None:
    for _ in range(turns):
        await asyncio.sleep(0)


async def until(done: Callable[[], bool]) -> None:
    """For work in a thread (reading the key), which `settle` does not wait for."""
    async with asyncio.timeout(5):
        while not done():  # noqa: ASYNC110  (nothing tells us that a thread is done)
            await asyncio.sleep(0)
    await settle()


@dataclass
class Sink:
    events: list[tuple[Any, ...]] = field(default_factory=list)
    broken: bool = False

    def _add(self, name: str, *args: Any) -> None:
        self.events.append((name, *args))
        if self.broken:
            raise RuntimeError(f"cannot send {args}")

    def started(self, id, utterance_ids, question, lang, forced, replaces) -> None:
        self._add("started", id, utterance_ids, question, lang, forced, replaces)

    def screen_started(self, id, replaces) -> None:
        self._add("screen_started", id, replaces)

    def delta(self, id, part, text) -> None:
        self._add("delta", id, part, text)

    def check(self, id, state, result, why) -> None:
        self._add("check", id, state, result, why)

    def slow(self, id) -> None:
        self._add("slow", id)

    def done(self, id, sources) -> None:
        self._add("done", id, sources)

    def failed(self, id, code) -> None:
        self._add("failed", id, code)

    def skipped(self, utterance_id, reason, addressee) -> None:
        self._add("skipped", utterance_id, reason, addressee)

    def state(self, state, code) -> None:
        self._add("state", state, code)

    def of(self, name: str) -> list[tuple[Any, ...]]:
        return [e[1:] for e in self.events if e[0] == name]

    def text(self, id: int, part: str) -> str:
        return "".join(t for i, p, t in self.of("delta") if (i, p) == (id, part))

    @property
    def about_answers(self) -> list[tuple[Any, ...]]:
        return [e for e in self.events if e[0] != "state"]


def verdict(
    kind: str = "question",
    question: str = "Вопрос?",
    *,
    continues: bool = False,
    reason: str = "none",
    addressee: str = "",
) -> dict[str, Any]:
    return {
        "verdict": kind,
        "continues_previous": continues,
        "reason": reason,
        "addressee": addressee,
        "question": question,
        "lang": "ru",
    }


SKIP = verdict("skip", "", reason="not_question")


class Rig:
    def __init__(self, llm: FakeLlm, clock: Clock, key: str | None) -> None:
        self.llm = llm
        self.clock = clock
        self.keys = MemoryKeyStore()
        if key:
            self.keys.set("anthropic", key)
        self.sink = Sink()
        self.config = AnswerConfig(SONNET, HAIKU, None, OPUS)
        self.grabber = FakeGrabber(IMAGE)
        self.svc = AnswerService(
            llm,
            self.keys,
            lambda: self.config,
            self.sink,
            clock,
            clock.sleep,
            grabber=self.grabber,
        )
        self._ids = {"them": 0, "me": 0}

    def expect_warm_up(self) -> None:
        """The detector's warm-up takes a verdict from the script as well."""
        self.llm.verdicts.insert(0, SKIP)

    async def start(self) -> None:
        if self.keys.get("anthropic"):
            self.expect_warm_up()
        await self.svc.start()
        await settle()

    def say_now(
        self, text: str = QUESTION, source: Any = "them", latency_ms: int = 0
    ) -> Utterance:
        self._ids[source] += 1
        end = round(self.clock.t * 1000)
        u = Utterance(source, self._ids[source], text, "ru", end, end)
        self.svc.final(u, latency_ms)
        return u

    async def say(
        self, text: str = QUESTION, source: Any = "them", latency_ms: int = 0
    ) -> Utterance:
        u = self.say_now(text, source, latency_ms)
        await settle()
        return u

    @property
    def answers(self):
        return self.llm.calls_to("answer")

    @property
    def checks(self):
        """Detector requests without the warm-up ones."""
        return [c for c in self.llm.calls_to("classify") if c.timeout_s != 15]

    def volatile(self, n: int = -1) -> str:
        prompt = self.answers[n].prompt
        assert prompt is not None
        return prompt.volatile

    def asked(self, n: int = -1) -> list[str]:
        return lines_of("question", self.volatile(n))


def lines_of(tag: str, text: str) -> list[str]:
    found = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", text, re.DOTALL)
    return found[1].split("\n") if found else []


MakeRig = Callable[..., Rig]


def profile(
    *names: str, problems: Sequence[str | None] = (), **changes: Any
) -> ActiveProfile:
    files = tuple(
        ProfileFile(n, n, 1, 0, p)
        for n, p in zip(names, problems or [None] * len(names), strict=True)
    )
    base = Profile("p", "Профиль", "", "all", (), None, files)
    documents = tuple(Document(n, (TextPart(f"text of {n}"),)) for n in names)
    return ActiveProfile(replace(base, **changes), documents)


class StubbornLlm(FakeLlm):
    """Does not stop when cancelled; delivers its reply once `release` is set."""

    stubborn = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.release = asyncio.Event()

    async def _hold(self) -> None:
        while self.stubborn and not self.release.is_set():
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                pass

    async def answer(self, key, model, prompt, thorough=False):
        await self._hold()
        async with aclosing(super().answer(key, model, prompt, thorough)) as reply:
            async for item in reply:
                yield item

    async def classify(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        await self._hold()
        return await super().classify(*args, **kwargs)


class CheckedSink(Sink):
    """Notes every event that a client could not make sense of."""

    def __init__(self, clock: Clock) -> None:
        super().__init__()
        self.clock = clock
        self.problems: list[str] = []
        self.said: set[int] = set()  # in this session
        self.writing: dict[int, float] = {}  # cards without an end: when shown
        self.cards: set[int] = set()  # on screen
        self.last_id = 0
        self.last_state: tuple[str, str | None] = ("off", None)

    def new_session(self) -> None:
        self.said.clear()
        self.writing.clear()
        self.cards.clear()

    def _expect(self, ok: bool, event: tuple[Any, ...]) -> None:
        if not ok:
            self.problems.append(f"t={self.clock.t} {event}")

    def _add(self, name: str, *args: Any) -> None:
        event = (name, *args)
        if name == "started":
            id, ids, _, _, _, replaces = args
            self._expect(id > self.last_id, event)
            self._expect(set(ids) <= self.said and [*ids] == sorted({*ids}), event)
            self._expect(replaces is None or replaces in self.cards, event)
            self.cards.discard(replaces)
            if replaces is not None:
                self.writing.pop(replaces, None)
            self.cards.add(id)
            self.writing[id] = self.clock.t
            self.last_id = id
        elif name == "skipped":
            self._expect(args[0] in self.said, event)
            self._expect(self.last_state[0] == "ready", event)
        elif name == "state":
            self._expect(args != self.last_state, event)
            self.last_state = args
        else:
            id = args[0]
            self._expect(id in self.writing, event)
            if name == "slow":
                self._expect(self.clock.t > self.writing.get(id, 0), event)
                self._expect((id,) not in self.of("slow"), event)
                self._expect(id not in [d[0] for d in self.of("delta")], event)
            elif name in ("done", "failed"):
                self.writing.pop(id, None)
        super()._add(name, *args)
