"use client";

/**
 * Particle scatter hero: a stack of document "strata" made of ~45k points.
 * The top sheet carries lines of text, one of them amber (the retrieved
 * passage). Moving the cursor blows particles away like wind; they drift
 * back into shape when it stops.
 *
 * All motion runs in the vertex shader: the CPU only updates a few uniforms
 * per frame (time, pointer position, pointer velocity, gust strength), so
 * 45k points cost about as much as one.
 */

import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { useMemo, useRef, type RefObject } from "react";
import * as THREE from "three";

const vertexShader = /* glsl */ `
  uniform float uTime;
  uniform vec2 uPointer;      // NDC
  uniform vec2 uPointerVel;   // NDC per second, smoothed
  uniform float uStrength;    // 0..1 gust, decays when the pointer rests
  uniform float uAspect;
  uniform float uPixelRatio;
  uniform float uSize;
  attribute vec3 aRandom;
  attribute vec3 color;
  varying vec3 vColor;
  varying float vAlpha;

  void main() {
    vec3 p = position;
    // Idle breathing, different for every particle.
    p.y += sin(uTime * 0.7 + aRandom.x * 6.2831) * 0.012;
    p.x += cos(uTime * 0.5 + aRandom.y * 6.2831) * 0.008;

    vec4 world = modelMatrix * vec4(p, 1.0);
    vec4 view = viewMatrix * world;
    vec4 clip = projectionMatrix * view;
    vec2 ndc = clip.xy / clip.w;

    vec2 delta = (ndc - uPointer) * vec2(uAspect, 1.0);
    float dist = length(delta);
    float force = uStrength * (1.0 - smoothstep(0.0,0.34,dist));
    vec2 away = dist > 0.0001 ? delta / dist : vec2(0.0);

    // Blow outwards, along the pointer's motion, and a little towards the camera.
    view.xy += away * force * (0.55 + aRandom.z * 0.9);
    view.xy += uPointerVel * force * (0.25 + aRandom.x * 0.5);
    view.z += force * (aRandom.y - 0.3) * 1.2;

    gl_Position = projectionMatrix * view;
    gl_PointSize = uSize * uPixelRatio * (0.6 + aRandom.z * 0.8) / -view.z;
    vColor = color;
    vAlpha = 0.55 + aRandom.y * 0.45 - force * 0.25;
  }
`;

const fragmentShader = /* glsl */ `
  varying vec3 vColor;
  varying float vAlpha;
  void main() {
    float d = length(gl_PointCoord - 0.5);
    if (d > 0.5) discard;
    float a = (1.0 - smoothstep(0.05,0.5,d)) * vAlpha;
    gl_FragColor = vec4(vColor, a);
  }
`;

const PAPER = new THREE.Color("#ede8df");
const AMBER = new THREE.Color("#e0a85a");
const MUTED = new THREE.Color("#8f877c");

/** Five stacked sheets; the top one has lines of "text". Deterministic. */
function buildStrata(count: number) {
  let seed = 7;
  const rand = () => {
    seed = (seed * 16807) % 2147483647;
    return (seed - 1) / 2147483646;
  };
  const positions = new Float32Array(count * 3);
  const colors = new Float32Array(count * 3);
  const randoms = new Float32Array(count * 3);
  const W = 3.4;
  const D = 2.3;
  const sheets = 5;
  const topShare = 0.42; // share of particles drawing the top sheet's text
  let i = 0;
  const put = (x: number, y: number, z: number, c: THREE.Color) => {
    positions.set([x, y, z], i * 3);
    colors.set([c.r, c.g, c.b], i * 3);
    randoms.set([rand(), rand(), rand()], i * 3);
    i++;
  };

  // Text lines on the top sheet: rows of words, one amber row.
  const lines = 11;
  const textCount = Math.floor(count * topShare);
  const words: { x0: number; x1: number; z: number; amber: boolean }[] = [];
  for (let l = 0; l < lines; l++) {
    const z = -D / 2 + 0.3 + (l / (lines - 1)) * (D - 0.6);
    let x = -W / 2 + 0.3 + (l === 0 ? 0 : rand() * 0.1);
    const end = l === 0 ? -W / 2 + 1.6 : W / 2 - 0.3 - (l % 4 === 3 ? rand() * 1.2 : 0);
    while (x < end) {
      const len = 0.15 + rand() * 0.45;
      words.push({ x0: x, x1: Math.min(x + len, end), z, amber: l === 5 });
      x += len + 0.07;
    }
  }
  for (let n = 0; n < textCount; n++) {
    const w = words[Math.floor(rand() * words.length)];
    const thick = w.z === words[0].z ? 0.05 : 0.025; // a heading line, then body text
    put(
      w.x0 + rand() * (w.x1 - w.x0),
      0.002,
      w.z + (rand() - 0.5) * thick,
      w.amber ? AMBER : PAPER,
    );
  }

  // The sheets themselves: sparse fill, dense edges, fading downwards.
  const perSheet = Math.floor((count - textCount) / sheets);
  for (let s = 0; s < sheets && i < count; s++) {
    const y = -s * 0.32;
    const shift = (s % 2 ? 1 : -1) * 0.05 * s;
    const tone = s === 0 ? PAPER : MUTED.clone().lerp(PAPER, 0.5 - s * 0.08);
    for (let n = 0; n < perSheet && i < count; n++) {
      let x: number;
      let z: number;
      if (rand() < 0.45) {
        // edge
        const t = rand();
        const side = Math.floor(rand() * 4);
        x = side < 2 ? -W / 2 + t * W : side === 2 ? -W / 2 : W / 2;
        z = side < 2 ? (side === 0 ? -D / 2 : D / 2) : -D / 2 + t * D;
      } else {
        x = -W / 2 + rand() * W;
        z = -D / 2 + rand() * D;
      }
      put(x + shift, y + (rand() - 0.5) * 0.015, z + shift * 0.6, tone);
    }
  }
  while (i < count) put(0, 0, 0, PAPER); // pad (never visible in practice)
  return { positions, colors, randoms };
}

function Strata({ count, animate }: { count: number; animate: boolean }) {
  const group = useRef<THREE.Group>(null);
  const { size, viewport } = useThree();
  const { positions, colors, randoms } = useMemo(() => buildStrata(count), [count]);
  const pointer = useRef({ x: 10, y: 10, vx: 0, vy: 0, strength: 0, lastX: 10, lastY: 10 });

  const uniforms = useMemo(
    () => ({
      uTime: { value: 0 },
      uPointer: { value: new THREE.Vector2(10, 10) },
      uPointerVel: { value: new THREE.Vector2() },
      uStrength: { value: 0 },
      uAspect: { value: 1 },
      uPixelRatio: { value: 1 },
      uSize: { value: 26 },
    }),
    [],
  );

  const material = useRef<THREE.ShaderMaterial>(null);

  useFrame((state, delta) => {
    // Uniforms are mutated through the material, outside React's render.
    const u = material.current?.uniforms;
    if (!u) return;
    const p = pointer.current;
    const dt = Math.max(0.001, Math.min(delta, 0.05));
    u.uTime.value = animate ? state.clock.elapsedTime : 0;
    u.uAspect.value = size.width / size.height;
    u.uPixelRatio.value = viewport.dpr;

    if (animate) {
      const { x, y } = state.pointer; // NDC, maintained by R3F
      const moved = p.lastX === 10 ? 0 : Math.hypot(x - p.lastX, y - p.lastY);
      if (p.lastX !== 10) {
        p.vx += ((x - p.lastX) / dt - p.vx) * 0.15;
        p.vy += ((y - p.lastY) / dt - p.vy) * 0.15;
      }
      p.lastX = x;
      p.lastY = y;
      // A moving pointer builds a gust; a resting one lets particles drift home.
      p.strength = Math.min(1, p.strength + moved * 6);
      p.strength *= Math.pow(0.18, dt);
      u.uPointer.value.set(x, y);
      u.uPointerVel.value.set(
        THREE.MathUtils.clamp(p.vx, -3, 3),
        THREE.MathUtils.clamp(p.vy, -3, 3),
      );
      u.uStrength.value = p.strength;
    }
    if (group.current) {
      // Beside the headline on wide screens, behind it (dimmed by layout) on narrow ones.
      const aspect = size.width / size.height;
      const wide = size.width >= 900 && aspect > 1.18;
      u.uSize.value = wide ? 15 : 10;
      group.current.position.x = wide ? Math.min(aspect * 1.11, 2.65) : 0.12;
      group.current.position.y = wide ? 0.52 : 1.32;
      group.current.scale.setScalar(
        wide ? Math.min(0.69, aspect * 0.39) : Math.min(aspect * 0.76, 0.45),
      );
      group.current.rotation.y = animate
        ? Math.sin(state.clock.elapsedTime * 0.15) * 0.35 - 0.5
        : -0.5;
    }
  });

  return (
    <group ref={group} rotation={[0.55, -0.5, 0.08]} position={[0, 0.35, 0]}>
      <points>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" args={[positions, 3]} />
          <bufferAttribute attach="attributes-color" args={[colors, 3]} />
          <bufferAttribute attach="attributes-aRandom" args={[randoms, 3]} />
        </bufferGeometry>
        <shaderMaterial
          ref={material}
          vertexShader={vertexShader}
          fragmentShader={fragmentShader}
          uniforms={uniforms}
          transparent
          depthWrite={false}
          blending={THREE.AdditiveBlending}
        />
      </points>
    </group>
  );
}

export default function ParticleHero({
  animate = true,
  eventSource,
}: {
  animate?: boolean;
  /** Element whose pointer moves drive the wind (the whole hero, not just the canvas). */
  eventSource?: RefObject<HTMLElement | null>;
}) {
  return (
    <Canvas
      eventSource={eventSource as RefObject<HTMLElement> | undefined}
      eventPrefix="client"
      camera={{ position: [0, 0.6, 5.2], fov: 45 }}
      dpr={[1, 1.75]}
      gl={{ antialias: false, alpha: true, powerPreference: "high-performance" }}
      frameloop={animate ? "always" : "demand"}
    >
      <Strata count={45_000} animate={animate} />
    </Canvas>
  );
}
