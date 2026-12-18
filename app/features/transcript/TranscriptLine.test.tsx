import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test } from "vitest";
import { TranscriptLine } from "./TranscriptLine";

afterEach(cleanup);

describe("TranscriptLine", () => {
  test("shows final text and the pending tail", () => {
    render(
      <TranscriptLine
        finals={[
          { id: 1, text: "Расскажите о себе.", lang: "ru" },
          { id: 2, text: "Tell me about", lang: "en" },
        ]}
        partial="your last project"
      />,
    );
    expect(screen.getByText("Расскажите о себе.")).toBeTruthy();
    expect(screen.getByText("Tell me about")).toBeTruthy();
    expect(screen.getByText("your last project").className).toContain("pending");
    expect(screen.getByText("Tell me about").className).not.toContain("pending");
  });

  test("renders nothing when there is no text", () => {
    const { container } = render(<TranscriptLine finals={[]} partial="" />);
    expect(container.textContent).toBe("");
    expect(container.firstChild).toBeNull();
  });

  test("a lone partial is shown as pending", () => {
    render(<TranscriptLine finals={[]} partial="алло" />);
    expect(screen.getByText("алло").className).toContain("pending");
  });
});
