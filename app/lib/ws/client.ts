import type { Command, Event } from "./protocol";

export interface WebSocketLike {
  readyState: number;
  send(d: string): void;
  close(): void;
  onopen: (() => void) | null;
  onclose: (() => void) | null;
  onmessage: ((e: { data: string }) => void) | null;
}

export type ConnState = "connecting" | "open" | "closed";

const OPEN = 1;

export class EngineClient {
  private readonly url: string | (() => Promise<string>);
  private readonly wsFactory: (url: string) => WebSocketLike;
  private readonly retryMs: number[];
  private ws: WebSocketLike | null = null;
  private state: ConnState | null = null;
  private attempts = 0;
  private generation = 0;
  private active = false;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private readonly eventHandlers = new Set<(e: Event) => void>();
  private readonly stateHandlers = new Set<(s: ConnState) => void>();

  constructor(opts: {
    url: string | (() => Promise<string>);
    wsFactory?: (url: string) => WebSocketLike;
    retryMs?: number[];
  }) {
    this.url = opts.url;
    this.wsFactory = opts.wsFactory ?? ((u) => new WebSocket(u) as unknown as WebSocketLike);
    this.retryMs = opts.retryMs && opts.retryMs.length > 0 ? opts.retryMs : [250, 500, 1000, 2000];
  }

  connect(): void {
    if (this.active) return;
    this.active = true;
    this.attempt();
  }

  close(): void {
    this.active = false;
    this.generation++;
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      ws.onopen = ws.onclose = ws.onmessage = null;
      ws.close();
    }
    this.setState("closed");
  }

  send(cmd: Command): boolean {
    if (!this.ws || this.ws.readyState !== OPEN) return false;
    this.ws.send(JSON.stringify(cmd));
    return true;
  }

  onEvent(h: (e: Event) => void): () => void {
    this.eventHandlers.add(h);
    return () => this.eventHandlers.delete(h);
  }

  onState(h: (s: ConnState) => void): () => void {
    this.stateHandlers.add(h);
    return () => this.stateHandlers.delete(h);
  }

  private attempt(): void {
    const gen = ++this.generation;
    this.setState("connecting");
    if (typeof this.url === "string") {
      this.open(this.url, gen);
      return;
    }
    this.url().then(
      (u) => {
        if (gen === this.generation && this.active) this.open(u, gen);
      },
      () => {
        if (gen === this.generation && this.active) this.scheduleRetry();
      },
    );
  }

  private open(url: string, gen: number): void {
    let ws: WebSocketLike;
    try {
      ws = this.wsFactory(url);
    } catch {
      this.scheduleRetry();
      return;
    }
    this.ws = ws;
    ws.onopen = () => {
      if (gen !== this.generation) return;
      this.attempts = 0;
      this.setState("open");
    };
    ws.onmessage = (e) => {
      if (gen !== this.generation) return;
      let ev: Event;
      try {
        ev = JSON.parse(e.data) as Event;
      } catch {
        return;
      }
      for (const h of [...this.eventHandlers]) h(ev);
    };
    ws.onclose = () => {
      if (gen !== this.generation) return;
      this.ws = null;
      this.scheduleRetry();
    };
  }

  private scheduleRetry(): void {
    this.setState("closed");
    const delay = this.retryMs[Math.min(this.attempts, this.retryMs.length - 1)];
    this.attempts++;
    this.timer = setTimeout(() => {
      this.timer = null;
      if (this.active) this.attempt();
    }, delay);
  }

  private setState(s: ConnState): void {
    if (this.state === s) return;
    this.state = s;
    for (const h of [...this.stateHandlers]) h(s);
  }
}
