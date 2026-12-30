/**
 * Genuine 3D math & HTML5 Canvas renderer for SentinelFlow's five-service
 * hexagonal constellation (Services Page).
 *
 * Uses a 3x3 orthonormal rotation matrix updated directly from pointer deltas
 * so horizontal, vertical, and diagonal drags rotate smoothly in screen space
 * with zero gimbal lock, zero angular clamping, zero inertia, and zero auto-spin.
 */
import {
  CONSTELLATION_SERVICES,
  type ConstellationServiceConfig,
  type ConstellationServiceId,
} from "../types/constellation";

export interface Vec3 {
  x: number;
  y: number;
  z: number;
}

/** Row-major 3x3 rotation matrix. */
export type Mat3 = [
  number, number, number,
  number, number, number,
  number, number, number,
];

export interface ProjectedPoint {
  x: number;
  y: number;
  z: number; // camera-space depth (positive = closer to viewer)
  scale: number;
}

export interface ProjectedNodeInfo {
  service: ConstellationServiceConfig;
  center: ProjectedPoint;
  radiusPx: number;
  occludedByHub: boolean;
}

export const HUB_RADIUS = 1.05;
export const HUB_HEIGHT = 0.86;
export const NODE_RADIUS = 0.44;
export const NODE_HEIGHT = 0.48;
export const RING_DISTANCE = 2.95;

// World-space azimuth angles placing node 01 (Authentication) straight up at
// the initial isometric viewpoint matching SFPG2CONTELLATION-jpg-frames.
const NODE_AZIMUTHS: Record<ConstellationServiceId, number> = {
  identity: -Math.PI / 2,
  core_api: -Math.PI / 2 + (2 * Math.PI) / 5,
  query: -Math.PI / 2 + (4 * Math.PI) / 5,
  worker: -Math.PI / 2 + (6 * Math.PI) / 5,
  heavy_compute: -Math.PI / 2 + (8 * Math.PI) / 5,
};

export function nodeWorldPosition(id: ConstellationServiceId): Vec3 {
  const angle = NODE_AZIMUTHS[id];
  return {
    x: Math.cos(angle) * RING_DISTANCE,
    y: 0,
    z: Math.sin(angle) * RING_DISTANCE,
  };
}

export function mat3Identity(): Mat3 {
  return [1, 0, 0, 0, 1, 0, 0, 0, 1];
}

export function mat3Multiply(a: Mat3, b: Mat3): Mat3 {
  return [
    a[0] * b[0] + a[1] * b[3] + a[2] * b[6],
    a[0] * b[1] + a[1] * b[4] + a[2] * b[7],
    a[0] * b[2] + a[1] * b[5] + a[2] * b[8],
    a[3] * b[0] + a[4] * b[3] + a[5] * b[6],
    a[3] * b[1] + a[4] * b[4] + a[5] * b[7],
    a[3] * b[2] + a[4] * b[5] + a[5] * b[8],
    a[6] * b[0] + a[7] * b[3] + a[8] * b[6],
    a[6] * b[1] + a[7] * b[4] + a[8] * b[7],
    a[6] * b[2] + a[7] * b[5] + a[8] * b[8],
  ];
}

export function mat3RotateX(angle: number): Mat3 {
  const c = Math.cos(angle);
  const s = Math.sin(angle);
  return [1, 0, 0, 0, c, -s, 0, s, c];
}

export function mat3RotateY(angle: number): Mat3 {
  const c = Math.cos(angle);
  const s = Math.sin(angle);
  return [c, 0, s, 0, 1, 0, -s, 0, c];
}

/** Initial orientation matching the reference isometric perspective. */
export function createInitialRotation(): Mat3 {
  return mat3RotateX(-0.62);
}

/**
 * Apply an unrestricted screen-space pointer drag delta to the current matrix.
 * Pre-multiplying keeps horizontal drag always rotating left/right around
 * screen-Y and vertical drag always tilting up/down around screen-X.
 */
export function applyDragRotation(current: Mat3, dx: number, dy: number, sensitivity = 0.0085): Mat3 {
  const rotY = mat3RotateY(-dx * sensitivity);
  const rotX = mat3RotateX(-dy * sensitivity);
  const delta = mat3Multiply(rotX, rotY);
  return mat3Multiply(delta, current);
}

export function transformPoint(p: Vec3, m: Mat3): Vec3 {
  return {
    x: m[0] * p.x + m[1] * p.y + m[2] * p.z,
    y: m[3] * p.x + m[4] * p.y + m[5] * p.z,
    z: m[6] * p.x + m[7] * p.y + m[8] * p.z,
  };
}

export function projectPoint(
  p: Vec3,
  rotation: Mat3,
  width: number,
  height: number,
): ProjectedPoint {
  const r = transformPoint(p, rotation);
  const cameraDist = 10.4;
  // Positive z faces the viewer (right-handed camera looking down -Z).
  const perspective = cameraDist / Math.max(2.2, cameraDist - r.z);
  const unitScale = Math.min(width / 8.8, height / 6.8);
  const scale = unitScale * perspective;
  return {
    x: width * 0.5 + r.x * scale,
    y: height * 0.5 - r.y * scale,
    z: r.z,
    scale,
  };
}

function hexRing(center: Vec3, radius: number, y: number, rotationOffset = 0): Vec3[] {
  const pts: Vec3[] = [];
  for (let i = 0; i < 6; i += 1) {
    const a = rotationOffset + (i * Math.PI) / 3;
    pts.push({
      x: center.x + Math.cos(a) * radius,
      y,
      z: center.z + Math.sin(a) * radius,
    });
  }
  return pts;
}

interface DrawItem {
  depth: number;
  draw: (ctx: CanvasRenderingContext2D) => void;
}

function polygonPath(ctx: CanvasRenderingContext2D, pts: ProjectedPoint[]) {
  ctx.beginPath();
  pts.forEach((p, i) => {
    if (i === 0) ctx.moveTo(p.x, p.y);
    else ctx.lineTo(p.x, p.y);
  });
  ctx.closePath();
}

function normalize(v: Vec3): Vec3 {
  const len = Math.hypot(v.x, v.y, v.z) || 1;
  return { x: v.x / len, y: v.y / len, z: v.z / len };
}

function dot(a: Vec3, b: Vec3): number {
  return a.x * b.x + a.y * b.y + a.z * b.z;
}

function cross(a: Vec3, b: Vec3): Vec3 {
  return {
    x: a.y * b.z - a.z * b.y,
    y: a.z * b.x - a.x * b.z,
    z: a.x * b.y - a.y * b.x,
  };
}

const LIGHT_DIR = normalize({ x: -0.35, y: 0.78, z: 0.55 });

function pushPrismFaces(
  items: DrawItem[],
  center: Vec3,
  radius: number,
  height: number,
  rotation: Mat3,
  width: number,
  heightPx: number,
  opts: {
    isHub: boolean;
    hovered: boolean;
    dimmed?: boolean;
  },
) {
  const halfH = height * 0.5;
  const topY = center.y + halfH;
  const botY = center.y - halfH;
  const rotOffset = Math.PI / 6;

  const topOuter = hexRing(center, radius, topY, rotOffset);
  const botOuter = hexRing(center, radius, botY, rotOffset);
  const topInner = hexRing(center, radius * 0.72, topY + 0.015, rotOffset);
  const botInner = hexRing(center, radius * 0.72, botY - 0.015, rotOffset);

  const pTopOuter = topOuter.map((v) => projectPoint(v, rotation, width, heightPx));
  const pBotOuter = botOuter.map((v) => projectPoint(v, rotation, width, heightPx));
  const pTopInner = topInner.map((v) => projectPoint(v, rotation, width, heightPx));
  const pBotInner = botInner.map((v) => projectPoint(v, rotation, width, heightPx));

  const glowBoost = opts.hovered ? 1 : 0;

  // Vertical side glass/metal walls
  for (let i = 0; i < 6; i += 1) {
    const next = (i + 1) % 6;
    const w0 = transformPoint(topOuter[i], rotation);
    const w1 = transformPoint(topOuter[next], rotation);
    const w2 = transformPoint(botOuter[next], rotation);
    const e1 = { x: w1.x - w0.x, y: w1.y - w0.y, z: w1.z - w0.z };
    const e2 = { x: w2.x - w0.x, y: w2.y - w0.y, z: w2.z - w0.z };
    const normal = normalize(cross(e1, e2));
    const facing = Math.max(0, Math.abs(dot(normal, { x: 0, y: 0, z: 1 })));
    const shade = Math.max(0.15, Math.min(1, 0.35 + 0.65 * Math.abs(dot(normal, LIGHT_DIR))));

    const quad = [pTopOuter[i], pTopOuter[next], pBotOuter[next], pBotOuter[i]];
    const avgDepth = (quad[0].z + quad[1].z + quad[2].z + quad[3].z) * 0.25;

    items.push({
      depth: avgDepth,
      draw(ctx) {
        polygonPath(ctx, quad);
        const minY = Math.min(quad[0].y, quad[1].y, quad[2].y, quad[3].y);
        const maxY = Math.max(quad[0].y, quad[1].y, quad[2].y, quad[3].y);
        const grad = ctx.createLinearGradient(0, minY, 0, maxY);
        const alpha = 0.72 + facing * 0.2;
        if (opts.hovered) {
          grad.addColorStop(0, `rgba(14, 96, 148, ${alpha})`);
          grad.addColorStop(0.5, `rgba(0, 178, 232, ${0.46 + shade * 0.2})`);
          grad.addColorStop(1, `rgba(8, 56, 92, ${alpha})`);
        } else {
          const r = Math.round(10 + 18 * shade);
          const g = Math.round(52 + 65 * shade);
          const b = Math.round(82 + 95 * shade);
          grad.addColorStop(0, `rgba(${r}, ${g}, ${b}, ${alpha})`);
          grad.addColorStop(0.52, `rgba(0, ${Math.round(125 + 45 * shade)}, ${Math.round(175 + 50 * shade)}, ${0.26 + shade * 0.18})`);
          grad.addColorStop(1, `rgba(${Math.round(r * 0.7)}, ${Math.round(g * 0.78)}, ${Math.round(b * 0.85)}, ${alpha})`);
        }
        ctx.fillStyle = grad;
        ctx.fill();

        ctx.strokeStyle = opts.hovered
          ? "rgba(110, 238, 255, 0.92)"
          : `rgba(120, 206, 238, ${0.46 + shade * 0.28})`;
        ctx.lineWidth = opts.isHub ? 1.45 : opts.hovered ? 1.6 : 1.05;
        ctx.stroke();

        // Inner vertical glass frame highlight
        const innerInset = 0.14;
        const cx = (quad[0].x + quad[1].x + quad[2].x + quad[3].x) * 0.25;
        const cy = (quad[0].y + quad[1].y + quad[2].y + quad[3].y) * 0.25;
        ctx.beginPath();
        quad.forEach((p, idx) => {
          const ix = p.x + (cx - p.x) * innerInset;
          const iy = p.y + (cy - p.y) * innerInset;
          if (idx === 0) ctx.moveTo(ix, iy);
          else ctx.lineTo(ix, iy);
        });
        ctx.closePath();
        ctx.strokeStyle = opts.hovered
          ? "rgba(0, 230, 255, 0.55)"
          : "rgba(0, 214, 255, 0.24)";
        ctx.lineWidth = 0.85;
        ctx.stroke();
      },
    });
  }

  // Top & Bottom bevel caps with recessed glowing cyan hexagonal core
  const caps = [
    { outer: pTopOuter, inner: pTopInner, yCenter: topY, isTop: true },
    { outer: pBotOuter, inner: pBotInner, yCenter: botY, isTop: false },
  ];

  for (const cap of caps) {
    const avgDepth = cap.outer.reduce((acc, p) => acc + p.z, 0) / 6;
    const pCenter = projectPoint({ x: center.x, y: cap.yCenter, z: center.z }, rotation, width, heightPx);

    items.push({
      depth: avgDepth + (cap.isTop ? 0.02 : -0.02),
      draw(ctx) {
        // Metallic outer hexagonal bezel
        polygonPath(ctx, cap.outer);
        const bezelGrad = ctx.createLinearGradient(
          cap.outer[0].x,
          cap.outer[0].y,
          cap.outer[3].x,
          cap.outer[3].y,
        );
        if (opts.hovered) {
          bezelGrad.addColorStop(0, "#1c6282");
          bezelGrad.addColorStop(0.5, "#0f3f58");
          bezelGrad.addColorStop(1, "#258cb8");
        } else {
          bezelGrad.addColorStop(0, "#1d465c");
          bezelGrad.addColorStop(0.5, "#0c2533");
          bezelGrad.addColorStop(1, "#235c78");
        }
        ctx.fillStyle = bezelGrad;
        ctx.fill();
        ctx.strokeStyle = opts.hovered ? "#8cf4ff" : "rgba(154, 224, 248, 0.82)";
        ctx.lineWidth = opts.isHub ? 1.8 : opts.hovered ? 1.8 : 1.25;
        ctx.stroke();

        // Glowing recessed inner cyan chamber
        polygonPath(ctx, cap.inner);
        const coreR = Math.max(12, Math.hypot(cap.inner[0].x - pCenter.x, cap.inner[0].y - pCenter.y));
        const coreGrad = ctx.createRadialGradient(
          pCenter.x,
          pCenter.y,
          coreR * 0.08,
          pCenter.x,
          pCenter.y,
          coreR,
        );
        if (opts.hovered) {
          coreGrad.addColorStop(0, "#a8faff");
          coreGrad.addColorStop(0.55, "#00c8ff");
          coreGrad.addColorStop(1, "#005596");
        } else {
          coreGrad.addColorStop(0, opts.isHub ? "#7cefff" : "#5ce6ff");
          coreGrad.addColorStop(0.55, "#00a2dc");
          coreGrad.addColorStop(1, "#04385c");
        }
        ctx.fillStyle = coreGrad;
        ctx.fill();

        ctx.save();
        ctx.shadowColor = "#00D6FF";
        ctx.shadowBlur = opts.hovered ? 18 : opts.isHub ? 14 : 9;
        ctx.strokeStyle = glowBoost ? "#c8fbff" : "#4ee8ff";
        ctx.lineWidth = opts.isHub ? 2.2 : opts.hovered ? 2.2 : 1.5;
        ctx.stroke();
        ctx.restore();
      },
    });
  }
}

export interface RenderConstellationOptions {
  ctx: CanvasRenderingContext2D;
  width: number;
  height: number;
  dpr: number;
  rotation: Mat3;
  timeSeconds: number;
  hoveredId: ConstellationServiceId | null;
  reducedMotion: boolean;
}

export function renderConstellationScene({
  ctx,
  width,
  height,
  dpr,
  rotation,
  timeSeconds,
  hoveredId,
  reducedMotion,
}: RenderConstellationOptions): ProjectedNodeInfo[] {
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  // Seamless dark backdrop matching SFPG2CONTELLATION-jpg-frames & #071318
  const bg = ctx.createRadialGradient(
    width * 0.5,
    height * 0.5,
    Math.min(width, height) * 0.05,
    width * 0.5,
    height * 0.5,
    Math.max(width, height) * 0.72,
  );
  bg.addColorStop(0, "#051921");
  bg.addColorStop(0.65, "#020E13");
  bg.addColorStop(1, "#01090C");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, height);

  const items: DrawItem[] = [];
  const hubOrigin: Vec3 = { x: 0, y: 0, z: 0 };
  const hubCenter = projectPoint(hubOrigin, rotation, width, height);
  const hubScreenRadius = HUB_RADIUS * hubCenter.scale;

  // Central hub prism (strictly static behaviour; rotates with whole structure)
  pushPrismFaces(items, hubOrigin, HUB_RADIUS, HUB_HEIGHT, rotation, width, height, {
    isHub: true,
    hovered: false,
  });

  // Five peripheral nodes + five illuminated 3D energy conduits
  const projectedNodes: ProjectedNodeInfo[] = [];
  const particleCountPerLink = 10;

  for (let nIdx = 0; nIdx < CONSTELLATION_SERVICES.length; nIdx += 1) {
    const service = CONSTELLATION_SERVICES[nIdx];
    const worldCenter = nodeWorldPosition(service.id);
    const dir = normalize(worldCenter);
    const start3D: Vec3 = {
      x: dir.x * (HUB_RADIUS * 0.92),
      y: 0,
      z: dir.z * (HUB_RADIUS * 0.92),
    };
    const end3D: Vec3 = {
      x: worldCenter.x - dir.x * (NODE_RADIUS * 0.85),
      y: 0,
      z: worldCenter.z - dir.z * (NODE_RADIUS * 0.85),
    };

    const pStart = projectPoint(start3D, rotation, width, height);
    const pEnd = projectPoint(end3D, rotation, width, height);
    const pNode = projectPoint(worldCenter, rotation, width, height);
    const nodeRadiusPx = NODE_RADIUS * pNode.scale;
    const isHovered = hoveredId === service.id;

    // Check if the node rotated behind the central hub silhouette.
    const distFromHubPx = Math.hypot(pNode.x - hubCenter.x, pNode.y - hubCenter.y);
    const occludedByHub =
      pNode.z < hubCenter.z - 0.35 && distFromHubPx < hubScreenRadius * 0.95;

    projectedNodes.push({
      service,
      center: pNode,
      radiusPx: nodeRadiusPx,
      occludedByHub,
    });

    // Connection energy beam (depth-sorted along its midpoint)
    const midDepth = (pStart.z + pEnd.z) * 0.5;
    items.push({
      depth: midDepth,
      draw(c) {
        c.save();
        // Outer soft cyan/blue aura
        c.beginPath();
        c.moveTo(pStart.x, pStart.y);
        c.lineTo(pEnd.x, pEnd.y);
        c.strokeStyle = isHovered ? "rgba(0, 214, 255, 0.55)" : "rgba(0, 130, 255, 0.3)";
        c.lineWidth = isHovered ? 7.5 : 5.5;
        c.lineCap = "round";
        c.stroke();

        // Crisp illuminated core filament
        c.beginPath();
        c.moveTo(pStart.x, pStart.y);
        c.lineTo(pEnd.x, pEnd.y);
        c.strokeStyle = isHovered ? "#a8faff" : "#35dfff";
        c.lineWidth = isHovered ? 2.6 : 1.9;
        c.stroke();

        // Hub port collar
        c.beginPath();
        c.arc(pStart.x, pStart.y, Math.max(3, pStart.scale * 0.11), 0, Math.PI * 2);
        c.fillStyle = "#16506c";
        c.fill();
        c.strokeStyle = "#5eeeff";
        c.lineWidth = 1.1;
        c.stroke();
        c.restore();

        // Subtle travelling energy particles along the 3D connection vector
        if (!reducedMotion) {
          for (let i = 0; i < particleCountPerLink; i += 1) {
            const phase = ((timeSeconds * 0.42 + i / particleCountPerLink + nIdx * 0.17) % 1 + 1) % 1;
            const px3: Vec3 = {
              x: start3D.x + (end3D.x - start3D.x) * phase,
              y: Math.sin(phase * Math.PI * 2 + nIdx) * 0.025,
              z: start3D.z + (end3D.z - start3D.z) * phase,
            };
            const pp = projectPoint(px3, rotation, width, height);
            const fade = Math.sin(phase * Math.PI);
            const r = Math.max(1.2, (isHovered ? 3.0 : 2.3) * (pp.scale / 95));
            c.beginPath();
            c.arc(pp.x, pp.y, r, 0, Math.PI * 2);
            c.fillStyle = isHovered
              ? `rgba(186, 250, 255, ${0.45 + fade * 0.55})`
              : `rgba(82, 232, 255, ${0.28 + fade * 0.6})`;
            c.fill();
          }
        }
      },
    });

    // Controlled outer cyan glow strictly around the hovered peripheral node
    if (isHovered) {
      items.push({
        depth: pNode.z - 0.15,
        draw(c) {
          const haloR = nodeRadiusPx * 1.95;
          const halo = c.createRadialGradient(
            pNode.x,
            pNode.y,
            nodeRadiusPx * 0.3,
            pNode.x,
            pNode.y,
            haloR,
          );
          halo.addColorStop(0, "rgba(0, 214, 255, 0.42)");
          halo.addColorStop(0.5, "rgba(0, 128, 255, 0.16)");
          halo.addColorStop(1, "rgba(0, 214, 255, 0)");
          c.fillStyle = halo;
          c.beginPath();
          c.arc(pNode.x, pNode.y, haloR, 0, Math.PI * 2);
          c.fill();
        },
      });
    }

    pushPrismFaces(items, worldCenter, NODE_RADIUS, NODE_HEIGHT, rotation, width, height, {
      isHub: false,
      hovered: isHovered,
    });
  }

  // Painter's algorithm: farthest first, closest last
  items.sort((a, b) => a.depth - b.depth);
  for (const item of items) {
    item.draw(ctx);
  }

  return projectedNodes;
}
