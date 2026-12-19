import { useEffect, useRef, useState } from "react";
import type { PointerEvent } from "react";
import { cancelRegion, finishRegion, onRegionStart } from "../../lib/tauri/engine";
import type { CaptureRect } from "../../lib/tauri/engine";
import { strings } from "../../ui/strings";
import "./region.css";

type Point = { x: number; y: number };

const pointOf = (e: PointerEvent): Point => ({ x: e.clientX, y: e.clientY });

function between(a: Point, b: Point): CaptureRect {
  return {
    x: Math.min(a.x, b.x),
    y: Math.min(a.y, b.y),
    width: Math.abs(a.x - b.x),
    height: Math.abs(a.y - b.y),
  };
}

// The shell ends a selection without this page too: Esc, the hotkey, 30 seconds of rest.
const cancel = () => void cancelRegion().catch(() => {});

/** The dimmed monitor on which the user drags a frame around the task. The shell owns the
 * window: it shows it, hides it and drops a rectangle that is only a click. */
export function RegionSelect() {
  // where the drag began; null means that moves and a release mean nothing
  const start = useRef<Point | null>(null);
  const [frame, setFrame] = useState<CaptureRect | null>(null);

  const reset = () => {
    start.current = null;
    setFrame(null);
  };
  useEffect(
    () =>
      onRegionStart(() => {
        start.current = null;
        setFrame(null);
      }),
    [],
  );

  return (
    <div
      className={frame ? "region region-dragging" : "region"}
      data-testid="region"
      onPointerDown={(e) => {
        if (e.button !== 0 || !e.isPrimary) return;
        // keeps the drag going over the edge of the monitor
        e.currentTarget.setPointerCapture?.(e.pointerId);
        start.current = pointOf(e);
        setFrame(between(start.current, start.current));
      }}
      onPointerMove={(e) => {
        if (start.current) setFrame(between(start.current, pointOf(e)));
      }}
      onPointerUp={(e) => {
        if (!start.current) return;
        const rect = between(start.current, pointOf(e));
        reset();
        // with several buttons held this comes once, for the last one released
        if (e.button === 0) finishRegion(rect).catch(cancel);
      }}
      onPointerCancel={reset}
      // The press of the right button already drops the drag: the left one may be released
      // first. That press reaches the page as a mouse event only, there is no second pointerdown.
      onMouseDown={(e) => {
        if (e.button === 2) reset();
      }}
      // On the release, not the press: the window goes at once, and a release that lands in
      // the program below would open its menu, which is seen in the share.
      onMouseUp={(e) => {
        if (e.button !== 2) return;
        reset();
        cancel();
      }}
    >
      {frame && (
        <div
          className="region-frame"
          data-testid="region-frame"
          style={{ left: frame.x, top: frame.y, width: frame.width, height: frame.height }}
        />
      )}
      {/* gone during a drag: the task may be under it */}
      {!frame && <p className="region-hint">{strings.regionHint}</p>}
    </div>
  );
}
