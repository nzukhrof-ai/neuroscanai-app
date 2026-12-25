// The 3D view's scene (three.js). Loaded only when the view is opened, because three.js is large.
// Draws when something changes, not all the time.

import {
  AmbientLight,
  Box3,
  BufferAttribute,
  BufferGeometry,
  Color,
  DirectionalLight,
  Mesh,
  MeshLambertMaterial,
  PerspectiveCamera,
  Scene,
  Sphere,
  Spherical,
  Vector3,
  WebGLRenderer,
  type MeshLambertMaterialParameters,
} from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

import type { MeshPart, ScanMesh } from "./mesh";
import { EDEMA_COLOUR, MASK_COLOUR } from "./render";

const VIEW_ANGLE = 30; // degrees
/** Room round the tumor or the head, for the letters. */
const MARGIN = 1.35;
const LETTERS_AT = 1.18;
/** A letter whose axis points (almost) at the viewer would lie on the tumor: not shown. */
const FACING = 0.85;

/** Where each letter lies, along the scan's axes (x to the right, y to the front, z to the head). */
export const DIRECTIONS = {
  R: [1, 0, 0],
  L: [-1, 0, 0],
  A: [0, 1, 0],
  P: [0, -1, 0],
  S: [0, 0, 1],
  I: [0, 0, -1],
} as const;
export type Letter = keyof typeof DIRECTIONS;

/** Position in the viewer in pixels from its top left corner, or null when it is not shown. */
export type LetterPlaces = Record<Letter, { x: number; y: number } | null>;

/**
 * From the patient's feet with the front at the top, like the axial slices (D51, D217): the
 * patient's left is on the right of the screen. From above, left and right would be swapped.
 * Barely in front of the vertical axis: that decides that the front is at the top.
 */
const FROM_THE_FEET = new Vector3(0, 1e-4, -1).normalize();

export interface ModelScene {
  showOutline: (show: boolean) => void;
  reset: () => void;
  /** Turns the model, in radians: sideways and up or down. */
  turn: (sideways: number, upwards: number) => void;
  zoom: (factor: number) => void;
  dispose: () => void;
}

/** Asked first, because three.js logs an error of its own when it cannot start. */
export function hasWebGl(): boolean {
  try {
    const context = document.createElement("canvas").getContext("webgl2");
    context?.getExtension("WEBGL_lose_context")?.loseContext(); // browsers allow only a few at a time
    return context !== null;
  } catch {
    return false;
  }
}

function solid(part: MeshPart, look: MeshLambertMaterialParameters, order: number): Mesh {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(part.points, 3));
  geometry.setIndex(new BufferAttribute(part.triangles, 1));
  geometry.computeVertexNormals();
  const mesh = new Mesh(geometry, new MeshLambertMaterial(look));
  mesh.renderOrder = order;
  return mesh;
}

function colour([red, green, blue]: readonly [number, number, number]): Color {
  return new Color(`rgb(${red}, ${green}, ${blue})`);
}

export function createScene(
  canvas: HTMLCanvasElement,
  model: ScanMesh,
  onLetters: (places: LetterPlaces) => void,
): ModelScene {
  const renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  const scene = new Scene();
  const camera = new PerspectiveCamera(VIEW_ANGLE, 1, 1, 10_000);
  camera.up.set(0, 0, 1); // turning keeps the head up; must be set before the controls are made
  const light = new DirectionalLight(0xffffff, 2.2);
  light.position.set(0.4, 0.6, 1); // from beside the viewer, whichever way the model is turned
  camera.add(light, light.target);
  light.target.position.set(0, 0, -1);
  scene.add(camera, new AmbientLight(0xffffff, 1.1));

  // Drawn from the outside in: the head, the edema, then the core over them in its full colour. The
  // core always lies inside the other two. Seen through the yellow it would be green, not the
  // legend's cyan. ("transparent" also for the core, because three.js draws all others first.)
  // Each starts with an empty depth buffer, so none hides the next.
  const alone = (mesh: Mesh) => {
    mesh.onBeforeRender = () => {
      renderer.state.buffers.depth.setMask(true); // clearing does nothing while writing is off
      renderer.clearDepth();
    };
    return mesh;
  };
  /**
   * A see-through surface, only its nearest layer: first its depth alone, then its colour. Where
   * folds lie behind each other the colour would add up, and look like something in the tissue.
   */
  const veil = (part: MeshPart, look: MeshLambertMaterialParameters, order: number): Mesh => {
    const mesh = solid(part, { ...look, transparent: true, depthWrite: false }, order + 0.5);
    const depth = new Mesh(mesh.geometry, new MeshLambertMaterial({ transparent: true, colorWrite: false }));
    depth.renderOrder = order;
    mesh.add(alone(depth));
    return mesh;
  };
  const tumor: Mesh[] = [];
  if (model.core) tumor.push(alone(solid(model.core, { color: colour(MASK_COLOUR), transparent: true }, 2)));
  if (model.edema) tumor.push(veil(model.edema, { color: colour(EDEMA_COLOUR), opacity: 0.55 }, 1));
  const outline = model.outline ? veil(model.outline, { color: 0xe2e8f0, opacity: 0.2 }, 0) : null;
  if (outline) outline.visible = false;
  scene.add(...tumor, ...(outline ? [outline] : []));

  const around = (meshes: Mesh[]) => {
    const box = new Box3();
    for (const mesh of meshes) box.expandByObject(mesh);
    const ball = new Sphere(box.getCenter(new Vector3()), 0);
    const point = new Vector3();
    for (const { geometry } of meshes) {
      const points = geometry.getAttribute("position");
      for (let i = 0; i < points.count; i += 1) {
        ball.radius = Math.max(ball.radius, point.fromBufferAttribute(points, i).distanceTo(ball.center));
      }
    }
    return ball;
  };
  const tumorBall = around(tumor);
  const everything = outline ? around([...tumor, outline]) : tumorBall;
  let shown = tumorBall;

  const controls = new OrbitControls(camera, canvas);
  controls.enablePan = false;
  controls.minDistance = tumorBall.radius * 1.2;

  function draw() {
    const { clientWidth: width, clientHeight: height } = canvas;
    if (width === 0 || height === 0) return; // the other tab is open
    renderer.render(scene, camera);
    const towards = camera.getWorldDirection(new Vector3());
    const place = (axis: readonly [number, number, number]) => {
      const direction = new Vector3(...axis);
      if (Math.abs(direction.dot(towards)) > FACING) return null;
      const at = direction.multiplyScalar(shown.radius * LETTERS_AT).add(shown.center).project(camera);
      return { x: ((at.x + 1) / 2) * width, y: ((1 - at.y) / 2) * height };
    };
    onLetters(
      Object.fromEntries(Object.entries(DIRECTIONS).map(([letter, axis]) => [letter, place(axis)])) as LetterPlaces,
    );
  }

  /** The distance from which the shown part fits, also in a narrow window. */
  function fitting(): number {
    const half = (VIEW_ANGLE / 2) * (Math.PI / 180);
    const narrow = Math.atan(Math.tan(half) * Math.min(1, camera.aspect));
    return (shown.radius * MARGIN) / Math.sin(narrow);
  }

  function lookFrom(direction: Vector3) {
    controls.maxDistance = Math.max(fitting(), everything.radius * 8);
    controls.target.copy(shown.center);
    camera.position.copy(shown.center).addScaledVector(direction, fitting());
    controls.update();
    draw();
  }

  function move(change: (at: Spherical) => void) {
    // Spherical measures from the y axis; here the vertical axis is z.
    const { x, y, z } = camera.position.clone().sub(controls.target);
    const at = new Spherical().setFromVector3(new Vector3(x, z, -y));
    change(at);
    at.makeSafe();
    const next = new Vector3().setFromSpherical(at);
    camera.position.set(next.x, -next.z, next.y).add(controls.target);
    controls.update();
    draw();
  }

  let touched = false;
  controls.addEventListener("start", () => {
    touched = true;
  });
  controls.addEventListener("change", draw);
  const observer = new ResizeObserver(() => {
    const { clientWidth: width, clientHeight: height } = canvas;
    if (width === 0 || height === 0) return;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    if (touched) draw();
    else lookFrom(camera.position.clone().sub(controls.target).normalize());
  });
  camera.position.copy(tumorBall.center).add(FROM_THE_FEET);
  controls.target.copy(tumorBall.center);
  observer.observe(canvas);

  return {
    showOutline(show) {
      if (!outline || outline.visible === show) return;
      outline.visible = show;
      shown = show ? everything : tumorBall;
      touched = false;
      lookFrom(camera.position.clone().sub(controls.target).normalize());
    },
    reset() {
      touched = false;
      lookFrom(FROM_THE_FEET);
    },
    turn(sideways, upwards) {
      touched = true;
      move((at) => {
        at.theta += sideways;
        at.phi += upwards;
      });
    },
    zoom(factor) {
      touched = true;
      move((at) => {
        at.radius = Math.min(Math.max(at.radius / factor, controls.minDistance), controls.maxDistance);
      });
    },
    dispose() {
      observer.disconnect();
      controls.dispose();
      for (const mesh of outline ? [...tumor, outline] : tumor) {
        mesh.geometry.dispose();
        for (const { material } of [mesh, ...(mesh.children as Mesh[])]) (material as MeshLambertMaterial).dispose();
      }
      renderer.dispose();
    },
  };
}
