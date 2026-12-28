"use client";

import { RotateCcw, ZoomIn, ZoomOut } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { cn } from "@/lib/utils";
import type { ScanMesh } from "@/lib/viewer/mesh";
import type { Letter, LetterPlaces, ModelScene } from "@/lib/viewer/scene";

import { useBesideTabs, VIEWPORT, ViewerFrame, ViewerMessage } from "./viewer-frame";

const ZOOM_STEP = 1.25;
const TURN_STEP = Math.PI / 12; // 15 degrees a key press

export const NO_3D_GRAPHICS = "Open this page in a browser with 3D graphics turned on to rotate the model.";

/** One line of the legend. Without a colour it only gives a measured volume. */
export interface ModelLegend {
  name: string;
  colour?: "bg-tumor" | "bg-edema";
  ml: number | null;
}

type Loaded =
  | { state: "loading" }
  | { state: "failed"; message: string }
  | { state: "no-graphics" }
  | { state: "ready"; mesh: ScanMesh; create: typeof import("@/lib/viewer/scene").createScene };

/**
 * The tumor as a solid that can be turned (D217). Only for looking at: the volumes in the legend are
 * the measured ones. The brain (or head) round it is there from the start and can be switched off (D236).
 */
export function ModelViewer({
  load,
  oriented,
  legend,
}: {
  /** Fetches the model. Fails with a text to show. */
  load: (signal: AbortSignal) => Promise<ScanMesh>;
  /** The file records its orientation; otherwise no direction is marked (D104). */
  oriented: boolean;
  legend: ModelLegend[];
}) {
  const [loaded, setLoaded] = useState<Loaded>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const leaving = new AbortController();
    const start = async () => {
      const { createScene, hasWebGl } = await import("@/lib/viewer/scene");
      if (leaving.signal.aborted) return;
      if (!hasWebGl()) {
        setLoaded({ state: "no-graphics" });
        return;
      }
      const mesh = await load(leaving.signal);
      if (!leaving.signal.aborted) setLoaded({ state: "ready", mesh, create: createScene });
    };
    start().catch((error: unknown) => {
      if (leaving.signal.aborted) return;
      setLoaded({ state: "failed", message: error instanceof Error ? error.message : "" });
    });
    return () => leaving.abort();
  }, [load, attempt]);

  if (loaded.state === "loading") {
    return (
      <ViewerMessage>
        <p role="status" className="text-muted">
          Loading the 3D model
        </p>
      </ViewerMessage>
    );
  }
  if (loaded.state === "no-graphics") {
    return (
      <ViewerMessage>
        <p role="alert">{NO_3D_GRAPHICS}</p>
      </ViewerMessage>
    );
  }
  if (loaded.state === "failed") {
    return (
      <ViewerMessage>
        <p role="alert">{loaded.message}</p>
        <Button
          variant="secondary"
          onClick={() => {
            setLoaded({ state: "loading" });
            setAttempt((n) => n + 1);
          }}
        >
          Try again
        </Button>
      </ViewerMessage>
    );
  }
  return <Model mesh={loaded.mesh} create={loaded.create} oriented={oriented} legend={legend} />;
}

function Model({
  mesh,
  create,
  oriented,
  legend,
}: {
  mesh: ScanMesh;
  create: typeof import("@/lib/viewer/scene").createScene;
  oriented: boolean;
  legend: ModelLegend[];
}) {
  const besideTabs = useBesideTabs();
  const canvas = useRef<HTMLCanvasElement>(null);
  const scene = useRef<ModelScene | null>(null);
  const letters = useRef<Partial<Record<Letter, HTMLSpanElement | null>>>({});
  const [outline, setOutline] = useState(true);
  const [problem, setProblem] = useState(false);
  const toggle = useId();

  // Moved directly, not through React: this happens with every step of a drag.
  const placeLetters = useCallback((places: LetterPlaces) => {
    for (const [letter, place] of Object.entries(places)) {
      const element = letters.current[letter as Letter];
      if (!element) continue;
      element.hidden = place === null;
      if (place) element.style.transform = `translate(${place.x}px, ${place.y}px) translate(-50%, -50%)`;
    }
  }, []);

  useEffect(() => {
    if (!canvas.current) return;
    let made: ModelScene;
    try {
      made = create(canvas.current, mesh, placeLetters);
    } catch {
      // The graphics were there a moment ago, but the scene did not start.
      const failed = setTimeout(() => setProblem(true));
      return () => clearTimeout(failed);
    }
    scene.current = made;
    return () => {
      scene.current = null;
      made.dispose();
    };
  }, [create, mesh, placeLetters]);

  function onKeyDown(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const actions: Record<string, () => void> = {
      ArrowLeft: () => scene.current?.turn(TURN_STEP, 0),
      ArrowRight: () => scene.current?.turn(-TURN_STEP, 0),
      ArrowUp: () => scene.current?.turn(0, TURN_STEP),
      ArrowDown: () => scene.current?.turn(0, -TURN_STEP),
      "+": () => scene.current?.zoom(ZOOM_STEP),
      "=": () => scene.current?.zoom(ZOOM_STEP),
      "-": () => scene.current?.zoom(1 / ZOOM_STEP),
      "0": () => scene.current?.reset(),
    };
    const action = actions[event.key];
    if (!action) return;
    event.preventDefault();
    action();
  }

  if (problem) {
    return (
      <ViewerMessage>
        <p role="alert">{NO_3D_GRAPHICS}</p>
      </ViewerMessage>
    );
  }
  return (
    <ViewerFrame>
      <div className={cn("flex flex-wrap items-center gap-x-4 gap-y-2", besideTabs && "xl:min-h-12.5 xl:justify-end short:xl:min-h-10.5")}>
        <div role="group" aria-label="Zoom" className="flex items-center gap-1">
          <Button size="xl" variant="ghost" className="px-3" aria-label="Zoom out" onClick={() => scene.current?.zoom(1 / ZOOM_STEP)}>
            <ZoomOut aria-hidden="true" />
          </Button>
          <Button size="xl" variant="ghost" className="px-3" aria-label="Zoom in" onClick={() => scene.current?.zoom(ZOOM_STEP)}>
            <ZoomIn aria-hidden="true" />
          </Button>
        </div>
        <Button size="xl" variant="ghost" className="font-normal text-muted" onClick={() => scene.current?.reset()}>
          <RotateCcw aria-hidden="true" />
          Reset view
        </Button>
        {mesh.outlineKind ? (
          <div className="flex items-center gap-2 text-13">
            <Checkbox
              id={toggle}
              checked={outline}
              onCheckedChange={(checked) => {
                setOutline(checked === true);
                scene.current?.showOutline(checked === true);
              }}
            />
            <label htmlFor={toggle}>{mesh.outlineKind === "brain" ? "Show brain outline" : "Show head outline"}</label>
          </div>
        ) : null}
      </div>

      <div
        data-testid="model-viewport"
        tabIndex={0}
        role="group"
        aria-label="3D model of the tumor. The arrow keys turn it, plus and minus zoom, 0 resets the view."
        onKeyDown={onKeyDown}
        className={cn(VIEWPORT, "select-none focus-visible:-outline-offset-2")}
      >
        <canvas
          ref={canvas}
          data-testid="model"
          className="absolute inset-0 size-full cursor-grab touch-none active:cursor-grabbing"
        />
        {oriented ? (
          <div aria-hidden="true" className="pointer-events-none">
            {(["R", "L", "A", "P", "S", "I"] as const).map((letter) => (
              <span
                key={letter}
                ref={(element) => {
                  letters.current[letter] = element;
                }}
                hidden
                data-testid={`direction-${letter}`}
                className="absolute top-0 left-0 rounded-sm bg-viewer/75 px-1.5 text-sm font-medium text-text"
              >
                {letter}
              </span>
            ))}
          </div>
        ) : null}
      </div>

      <ul aria-label="Legend" className="flex flex-wrap gap-x-6 gap-y-1 text-13">
        {legend.map(({ name, colour, ml }) => (
          <li key={name} className="flex items-center gap-1.5">
            {colour ? <span aria-hidden="true" className={cn("size-2.5 rounded-xs", colour)} /> : null}
            <span className="text-muted">{name}</span>
            {ml === null ? null : <span>{ml.toFixed(1)} ml</span>}
          </li>
        ))}
      </ul>
      <p className="text-13 text-subtle">
        {oriented
          ? "Drag to turn, wheel or pinch to zoom. Opens as seen from the feet, like the axial slices: the patient's left is on the right. A front, P back, S head, I feet."
          : "Drag to turn, wheel or pinch to zoom. Directions are not marked: this file does not record its orientation."}
      </p>
    </ViewerFrame>
  );
}
