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

import { smoothed, type MeshPart, type ScanMesh } from "./mesh";
import { EDEMA_COLOUR, MASK_COLOUR } from "./render";

const VIEW_ANGLE = 30; // degrees
const HALF = (VIEW_ANGLE / 2) * (Math.PI / 180);
/** Between the model and a letter's middle, and between that and the window's edge, in pixels. */
const LETTER_GAP = 18;
const LETTER_EDGE = 16;
/** Two letters nearer than this would cover each other: the one that points more sideways stays. */
const LETTER_APART = 26;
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

/** How much of the outline is seen where it faces the viewer, and at its rim. */
const GLASS = { middle: 0.3, rim: 0.95 };

/** Clear in the middle and denser at the rim, as glass is: the shape shows, and what is in it too. */
function likeGlass(material: MeshLambertMaterial): void {
  material.onBeforeCompile = (shader) => {
    shader.fragmentShader = shader.fragmentShader.replace(
      "#include <opaque_fragment>",
      `float facing = abs(dot(normalize(vViewPosition), normal));
      diffuseColor.a = mix(${GLASS.rim.toFixed(2)}, ${GLASS.middle.toFixed(2)}, smoothstep(0.0, 0.85, facing));
      #include <opaque_fragment>`,
    );
  };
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
  // Mostly even light: the colours stay those of the legend, with just enough shade to see the shape.
  const light = new DirectionalLight(0xffffff, 1.3);
  light.position.set(0.4, 0.6, 1); // from beside the viewer, whichever way the model is turned
  camera.add(light, light.target);
  light.target.position.set(0, 0, -1);
  scene.add(camera, new AmbientLight(0xffffff, 2));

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
  if (model.edema) tumor.push(veil(model.edema, { color: colour(EDEMA_COLOUR), opacity: 0.93 }, 1));
  // Only the outline is smoothed: the tumor keeps the shape that was measured (D236).
  const outline = model.outline ? veil(smoothed(model.outline), { color: 0xe6edfa, opacity: GLASS.middle }, 0) : null;
  if (outline) likeGlass(outline.material as MeshLambertMaterial);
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
  let shown = everything;

  const controls = new OrbitControls(camera, canvas);
  controls.enablePan = false;
  controls.minDistance = tumorBall.radius * 1.2;

  function draw() {
    const { clientWidth: width, clientHeight: height } = canvas;
    if (width === 0 || height === 0) return; // the other tab is open
    renderer.render(scene, camera);
    onLetters(letterPlaces(width, height));
  }

  /**
   * Beside the model, never on it: each letter lies on the circle round the shown part, in the
   * direction its axis has on the screen. Zoomed in, it stops at the window's edge.
   */
  function letterPlaces(width: number, height: number): LetterPlaces {
    const places: LetterPlaces = { R: null, L: null, A: null, P: null, S: null, I: null };
    const away = camera.position.distanceTo(shown.center);
    const angle = Math.asin(Math.min(shown.radius / away, 0.99));
    const circle = ((Math.tan(angle) / Math.tan(HALF)) * height) / 2 + LETTER_GAP;
    const turned = camera.quaternion.clone().invert();
    const seen = (Object.keys(DIRECTIONS) as Letter[])
      .map((letter) => ({ letter, at: new Vector3(...DIRECTIONS[letter]).applyQuaternion(turned) }))
      .filter(({ at }) => Math.abs(at.z) <= FACING)
      // Head and feet first when two are equal: they say which way up the model is.
      .map((one) => ({ ...one, sideways: Math.hypot(one.at.x, one.at.y) + ("SI".includes(one.letter) ? 0.01 : 0) }))
      .sort((a, b) => b.sideways - a.sideways);
    for (const { letter, at } of seen) {
      const length = Math.hypot(at.x, at.y);
      const [x, y] = [at.x / length, -at.y / length];
      const far = Math.min(
        circle,
        (width / 2 - LETTER_EDGE) / Math.max(Math.abs(x), 1e-6),
        (height / 2 - LETTER_EDGE) / Math.max(Math.abs(y), 1e-6),
      );
      const place = { x: width / 2 + x * far, y: height / 2 + y * far };
      const covered = Object.values(places).some(
        (other) => other && Math.hypot(other.x - place.x, other.y - place.y) < LETTER_APART,
      );
      if (!covered) places[letter] = place;
    }
    return places;
  }

  /**
   * The distance from which the shown part fills the window, with room for the letters, also in a
   * narrow one. A ball round it is fitted, so that it still fits when it is turned.
   */
  function fitting(): number {
    const { clientWidth: width, clientHeight: height } = canvas;
    const room = Math.max(Math.min(width, height) - 2 * (LETTER_GAP + LETTER_EDGE), 60);
    return shown.radius / Math.sin(Math.atan((Math.tan(HALF) * room) / Math.max(height, 1)));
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
  camera.position.copy(shown.center).add(FROM_THE_FEET);
  controls.target.copy(shown.center);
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
