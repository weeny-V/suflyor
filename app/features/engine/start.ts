import { EngineClient } from "../../lib/ws/client";
import { getEngineConnection, onEngineStatus } from "../../lib/tauri/engine";
import { useEngine } from "./store";

export function startEngine(): { client: EngineClient; stop: () => void } {
  const client = new EngineClient({
    url: async () => {
      const { port, token } = await getEngineConnection();
      return `ws://127.0.0.1:${port}/?token=${encodeURIComponent(token)}`;
    },
  });
  const { apply, setConn, setEngine } = useEngine.getState();
  const offEvent = client.onEvent(apply);
  const offState = client.onState(setConn);
  const offStatus = onEngineStatus(setEngine);
  client.connect();
  return {
    client,
    stop: () => {
      client.close();
      offEvent();
      offState();
      offStatus();
    },
  };
}
