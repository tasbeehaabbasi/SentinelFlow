/** Intro: the camera dives into a neural cluster, flies through its fibres and enters one cell. Temporary WebGL canvas. */
export const FLIGHT_MS = 5000;
export const FLIGHT_FADE_MS = 700;

const VS = `attribute vec3 a;attribute vec2 e;uniform float travel,aspect,px,time,size;varying float v;
void main(){vec3 q=vec3(a.xy,-(a.z-travel));float d=max(-q.z,.1);
float head=fract(time*.55+e.y)*3.-e.x;float pulse=head>0.?exp(-head*9.)*step(.55,fract(e.y*7.3)):0.;
float fog=smoothstep(95.,18.,d)*smoothstep(.3,4.,d);
if(size>0.){v=(.35+.5*fract(e.y*3.7))*fog;}else{v=(.17+pulse*1.1)*fog;}
float f=1.7;gl_Position=vec4(q.x*f/aspect,q.y*f,0.,-q.z);gl_PointSize=clamp(size*px*22./d,1.,px*14.);}`;
const FS = `precision highp float;uniform float points;varying float v;
void main(){float k=1.;if(points>.5){float r=length(gl_PointCoord-.5)*2.;if(r>1.)discard;k=(1.-r)*(1.-r*.3);}gl_FragColor=vec4(vec3(v*k),1.);}`;

export interface SpaceFlight {
  render: (elapsedMs: number) => void;
  dispose: () => void;
}

export function createSpaceFlight(): SpaceFlight | null {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl", { antialias: true, alpha: false });
  if (!gl) return null;

  const program = (vs: string, fs: string) => {
    const prog = gl.createProgram()!;
    for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]] as const) {
      const shader = gl.createShader(type)!;
      gl.shaderSource(shader, src);
      gl.compileShader(shader);
      gl.attachShader(prog, shader);
    }
    gl.linkProgram(prog);
    return gl.getProgramParameter(prog, gl.LINK_STATUS) ? prog : null;
  };
  const dots = program(VS, FS);
  if (!dots) {
    console.warn("Neural intro unavailable: shader failed to link.");
    return null;
  }

  const END = 190;
  const rnd = Math.random;
  const nodes: number[][] = [];
  // A compact cluster seen from outside, then the tissue inside it.
  for (let i = 0; i < 650; i++) {
    const u = rnd() * 2 - 1;
    const an = rnd() * Math.PI * 2;
    const r = 13 * Math.pow(rnd(), 0.4);
    const k = Math.sqrt(1 - u * u);
    nodes.push([Math.cos(an) * k * r, u * r * 0.8, 38 + Math.sin(an) * k * r]);
  }
  for (let i = 0; i < 2100; i++) {
    const an = rnd() * Math.PI * 2;
    const r = 2.5 + Math.pow(rnd(), 0.8) * 24;
    nodes.push([Math.cos(an) * r, Math.sin(an) * r * 0.75, 50 + rnd() * (END - 40)]);
  }
  // The single cell the camera finally enters.
  const core = [0, 0, END + 5];
  const lines: number[] = [];
  const addFibre = (from: number[], to: number[], phase: number) => {
    let prev = from;
    const bend = [rnd() - 0.5, rnd() - 0.5, rnd() - 0.5];
    const len = Math.hypot(to[0] - from[0], to[1] - from[1], to[2] - from[2]);
    for (let s = 1; s <= 8; s++) {
      const t = s / 8;
      const sag = Math.sin(t * Math.PI) * len * 0.22;
      const next = from.map((c, j) => c + (to[j] - c) * t + bend[j] * sag + (s < 8 ? (rnd() - 0.5) * 0.35 : 0));
      lines.push(...prev, (s - 1) / 8, phase, ...next, t, phase);
      prev = next;
    }
  };
  nodes.forEach((n, i) => {
    nodes
      .map((m, j) => [j, (m[0] - n[0]) ** 2 + (m[1] - n[1]) ** 2 + (m[2] - n[2]) ** 2])
      .filter(([j, d2]) => j > i && d2 < 90)
      .sort((x, y) => x[1] - y[1])
      .slice(0, 3)
      .forEach(([j, d2]) => {
        if (d2 > 0) addFibre(n, nodes[j], rnd());
      });
    // short dendrites around each cell
    for (let k = 0; k < 4; k++) addFibre(n, n.map((c) => c + (rnd() - 0.5) * 2.6), rnd());
  });
  for (let i = 0; i < 260; i++) {
    const dir = [rnd() - 0.5, rnd() - 0.5, rnd() - 0.5];
    const l = (2 + rnd() * 7) / Math.hypot(...dir);
    addFibre(core, core.map((c, j) => c + dir[j] * l), rnd());
  }
  const cells: number[] = [];
  nodes.forEach((n) => cells.push(...n, 0, rnd()));
  for (let i = 0; i < 900; i++) {
    cells.push(...core.map((c) => c + (rnd() - 0.5) * (rnd() * 2.4)), 0, rnd());
  }

  const buffer = (data: number[]) => {
    const b = gl.createBuffer()!;
    gl.bindBuffer(gl.ARRAY_BUFFER, b);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW);
    return b;
  };
  const lineBuffer = buffer(lines);
  const cellBuffer = buffer(cells);
  const U = Object.fromEntries(
    ["travel", "aspect", "px", "time", "size", "points"].map((n) => [n, gl.getUniformLocation(dots, n)]),
  );
  const aA = gl.getAttribLocation(dots, "a");
  const aE = gl.getAttribLocation(dots, "e");

  canvas.setAttribute("aria-hidden", "true");
  canvas.style.cssText = "position:fixed;inset:0;width:100%;height:100%;z-index:30;pointer-events:none";
  document.body.appendChild(canvas);

  const ease = (x: number) => x * x * x * (x * (x * 6 - 15) + 10);

  const render = (elapsed: number) => {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    const w = Math.round(window.innerWidth * dpr);
    const h = Math.round(window.innerHeight * dpr);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    const p = Math.min(1, elapsed / FLIGHT_MS);
    const fadeOut = Math.max(0, (elapsed - FLIGHT_MS) / FLIGHT_FADE_MS);
    canvas.style.opacity = String(Math.min(1, elapsed / 650) * Math.max(0, 1 - fadeOut * fadeOut));
    gl.viewport(0, 0, w, h);
    gl.clearColor(0, 0, 0, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.useProgram(dots);
    gl.uniform1f(U.travel, END * (0.92 * ease(p) + 0.08 * p) + fadeOut * 4);
    gl.uniform1f(U.aspect, w / h);
    gl.uniform1f(U.px, dpr);
    gl.uniform1f(U.time, elapsed / 1000);

    const draw = (b: WebGLBuffer, mode: number, count: number, size: number) => {
      gl.bindBuffer(gl.ARRAY_BUFFER, b);
      gl.enableVertexAttribArray(aA);
      gl.vertexAttribPointer(aA, 3, gl.FLOAT, false, 20, 0);
      gl.enableVertexAttribArray(aE);
      gl.vertexAttribPointer(aE, 2, gl.FLOAT, false, 20, 12);
      gl.uniform1f(U.size, size);
      gl.uniform1f(U.points, size > 0 ? 1 : 0);
      gl.drawArrays(mode, 0, count);
    };
    draw(lineBuffer, gl.LINES, lines.length / 5, 0);
    draw(cellBuffer, gl.POINTS, cells.length / 5, 2.4);
  };

  const dispose = () => {
    canvas.remove();
    gl.getExtension("WEBGL_lose_context")?.loseContext();
  };

  return { render, dispose };
}
