import type { ModelInfo } from "../../lib/ws/protocol";
import type { Option } from "../../ui/Dropdown";

/** `chosen` is always in the list, by its id if nothing more is known: the engine does not
 * save the list of models, and a model may be gone from it. */
export function modelOptions(
  models: ModelInfo[],
  chosen: string | null,
  hint: (line: string | null) => string,
): Option[] {
  const options = models.map((m) => ({ value: m.id, label: m.name, hint: hint(m.line) }));
  if (chosen !== null && !models.some((m) => m.id === chosen)) {
    options.push({ value: chosen, label: chosen, hint: hint(null) });
  }
  return options;
}
