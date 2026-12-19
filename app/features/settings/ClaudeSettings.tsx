import { useShallow } from "zustand/react/shallow";
import type { OverlaySize, SettingsSetCommand } from "../../lib/ws/protocol";
import { Dropdown } from "../../ui/Dropdown";
import { RadioGroup } from "../../ui/RadioGroup";
import { detectorHint, modelHint, overlaySizeNames, strings } from "../../ui/strings";
import { WaitButton } from "../../ui/WaitButton";
import { request, type Send } from "../engine/request";
import { useEngine } from "../engine/store";
import { KeyForm } from "./KeyField";
import { modelOptions } from "./modelOptions";
import { SettingRow } from "./SettingRow";
import { useWantedSettings } from "./useWantedSettings";
import "./settings.css";

/** Everything about the answers: the Claude key, the models and the size of their window. */
export function ClaudeSettings({ send }: { send: Send }) {
  const { models, hasKey, refreshing } = useEngine(
    useShallow((s) => ({
      models: s.models,
      hasKey: s.keys.anthropic,
      refreshing: s.pending.some(({ cmd }) => cmd.type === "models.refresh"),
    })),
  );
  const { answerModel, detectorModel, screenModel, overlaySize } = useWantedSettings();
  const set = (change: Omit<SettingsSetCommand, "type">) => void request(send, { type: "settings.set", ...change });

  return (
    <>
      <section className="section">
        <h3>{strings.claudeTitle}</h3>
        <KeyForm provider="anthropic" send={send} />
        <SettingRow label={strings.answerModelLabel}>
          <Dropdown
            label={strings.answerModelLabel}
            options={modelOptions(models, answerModel, modelHint)}
            value={answerModel ?? ""}
            onChange={(answer_model) => set({ answer_model })}
          />
        </SettingRow>
        <SettingRow label={strings.detectorModelLabel}>
          <Dropdown
            label={strings.detectorModelLabel}
            options={modelOptions(
              models.filter((m) => m.can_detect),
              detectorModel,
              detectorHint,
            )}
            value={detectorModel ?? ""}
            onChange={(detector_model) => set({ detector_model })}
          />
        </SettingRow>
        <SettingRow label={strings.screenModelLabel} hint={strings.screenModelHint}>
          <Dropdown
            label={strings.screenModelLabel}
            options={modelOptions(models, screenModel, modelHint)}
            value={screenModel ?? ""}
            onChange={(screen_model) => set({ screen_model })}
          />
          <WaitButton
            className="refresh"
            waiting={refreshing}
            disabled={!hasKey}
            onClick={() => void request(send, { type: "models.refresh" })}
          >
            {refreshing ? strings.modelsRefreshing : strings.modelsRefresh}
          </WaitButton>
          {!hasKey && <p className="hint">{strings.modelsNeedKey}</p>}
        </SettingRow>
      </section>
      <section className="section">
        <h3>{strings.overlayWindowTitle}</h3>
        <SettingRow label={strings.overlaySizeLabel}>
          <RadioGroup
            label={strings.overlaySizeLabel}
            options={Object.entries(overlaySizeNames) as [OverlaySize, string][]}
            value={overlaySize}
            onChange={(overlay_size) => set({ overlay_size })}
          />
        </SettingRow>
      </section>
    </>
  );
}
