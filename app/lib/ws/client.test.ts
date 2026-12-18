import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { EngineClient, type ConnState, type WebSocketLike } from "./client";

class FakeWs implements WebSocketLike {
  readyState = 0;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onclose: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  constructor(public url: string) {}
  send(d: string) {
    this.sent.push(d);
  }
  close() {
    this.readyState = 3;
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  drop() {
    this.readyState = 3;
    this.onclose?.();
  }
}

function setup(opts: { url?: string | (() => Promise<string>); retryMs?: number[] } = {}) {
  const sockets: FakeWs[] = [];
  const client = new EngineClient({
    url: opts.url ?? "ws://x",
    retryMs: opts.retryMs,
    wsFactory: (u) => {
      const ws = new FakeWs(u);
      sockets.push(ws);
      return ws;
    },
  });
  return { client, sockets };
}

describe("EngineClient", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  test("sends only when open", () => {
    const { client, sockets } = setup();
    client.connect();
    expect(client.send({ type: "ping" })).toBe(false);
    sockets[0].open();
    expect(client.send({ type: "ping" })).toBe(true);
    expect(sockets[0].sent).toEqual([JSON.stringify({ type: "ping" })]);
  });

  test("delivers parsed events and ignores garbage", () => {
    const { client, sockets } = setup();
    const got: unknown[] = [];
    client.onEvent((e) => got.push(e));
    client.connect();
    sockets[0].open();
    sockets[0].onmessage?.({ data: "not json" });
    sockets[0].onmessage?.({ data: JSON.stringify({ type: "pong" }) });
    expect(got).toEqual([{ type: "pong" }]);
  });

  test("reports connection states", () => {
    const { client, sockets } = setup();
    const states: ConnState[] = [];
    client.onState((s) => states.push(s));
    client.connect();
    sockets[0].open();
    sockets[0].drop();
    expect(states).toEqual(["connecting", "open", "closed"]);
  });

  test("reconnects_after_close", () => {
    const { client, sockets } = setup();
    client.connect();
    sockets[0].open();
    sockets[0].drop();
    expect(sockets).toHaveLength(1);
    vi.advanceTimersByTime(249);
    expect(sockets).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(sockets).toHaveLength(2);
    sockets[1].drop();
    vi.advanceTimersByTime(499);
    expect(sockets).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(sockets).toHaveLength(3);
  });

  test("retry delay caps at the last value and resets after open", () => {
    const { client, sockets } = setup({ retryMs: [10, 20] });
    client.connect();
    sockets[0].drop();
    vi.advanceTimersByTime(10);
    sockets[1].drop();
    vi.advanceTimersByTime(20);
    sockets[2].drop();
    vi.advanceTimersByTime(20);
    expect(sockets).toHaveLength(4);
    sockets[3].open();
    sockets[3].drop();
    vi.advanceTimersByTime(10);
    expect(sockets).toHaveLength(5);
  });

  test("close() stops reconnecting", () => {
    const { client, sockets } = setup();
    client.connect();
    sockets[0].open();
    sockets[0].drop();
    client.close();
    vi.advanceTimersByTime(10_000);
    expect(sockets).toHaveLength(1);
  });

  test("url factory is re-read on every reconnect", async () => {
    let n = 0;
    const { client, sockets } = setup({ url: async () => `ws://x/?token=t${++n}` });
    client.connect();
    await vi.advanceTimersByTimeAsync(0);
    expect(sockets.map((s) => s.url)).toEqual(["ws://x/?token=t1"]);
    sockets[0].drop();
    await vi.advanceTimersByTimeAsync(250);
    expect(sockets.map((s) => s.url)).toEqual(["ws://x/?token=t1", "ws://x/?token=t2"]);
  });

  test("failed url resolution follows retryMs", async () => {
    let n = 0;
    const url = async () => {
      if (++n < 3) throw new Error("not ready");
      return "ws://x";
    };
    const { client, sockets } = setup({ url });
    client.connect();
    await vi.advanceTimersByTimeAsync(0);
    expect(n).toBe(1);
    await vi.advanceTimersByTimeAsync(250);
    expect(n).toBe(2);
    await vi.advanceTimersByTimeAsync(500);
    expect(n).toBe(3);
    expect(sockets).toHaveLength(1);
  });

  test("close() during pending url resolution creates no socket", async () => {
    let resolve!: (u: string) => void;
    const { client, sockets } = setup({ url: () => new Promise<string>((r) => (resolve = r)) });
    client.connect();
    client.close();
    resolve("ws://x");
    await vi.advanceTimersByTimeAsync(0);
    expect(sockets).toHaveLength(0);
  });
});
