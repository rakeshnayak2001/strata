"use client";

/**
 * The vector-space tunnel: every chunk of the collection as a point in a
 * 3D PCA projection of its embeddings, coloured by document. The camera
 * flies in from outside the cloud; you orbit with drag and fly through with
 * scroll. A query appears as an amber star with lines to what the real
 * retriever returned.
 */

import { OrbitControls } from "@react-three/drei";
import { Canvas, useFrame, useThree, type ThreeEvent } from "@react-three/fiber";
import { useEffect, useMemo, useRef, useState, type ComponentRef, type RefObject } from "react";
import * as THREE from "three";

import { docColor } from "@/lib/format";
import type { ProjectedQuery, Projection } from "@/lib/types";

const SPREAD = 7; // world units per projected unit

type OrbitControlsImpl = ComponentRef<typeof OrbitControls>;

type Props = {
  projection: Projection;
  query: ProjectedQuery | null;
  hiddenDocs: Set<number>;
  selected: string | null;
  onSelect: (chunkId: string) => void;
  reducedMotion: boolean;
  /** Sources being read aloud right now. They light up and the camera turns to them. */
  spotlight?: string[];
};

/** Soft round sprite so points read as glowing dots, not squares. */
function useDotTexture() {
  return useMemo(() => {
    const size = 64;
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = size;
    const ctx = canvas.getContext("2d")!;
    const gradient = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    gradient.addColorStop(0, "rgba(255,255,255,1)");
    gradient.addColorStop(0.35, "rgba(255,255,255,0.8)");
    gradient.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, size, size);
    return new THREE.CanvasTexture(canvas);
  }, []);
}

function Cloud({ projection, query, hiddenDocs, selected, onSelect }: Props) {
  const texture = useDotTexture();
  const [hover, setHover] = useState<number | null>(null);
  const hitIds = useMemo(() => new Set(query?.hits.map((h) => h.chunk_id) ?? []), [query]);

  const { positions, colors } = useMemo(() => {
    const visible = projection.points;
    const positions = new Float32Array(visible.length * 3);
    const colors = new Float32Array(visible.length * 3);
    const color = new THREE.Color();
    visible.forEach((p, i) => {
      positions.set([p.x * SPREAD, p.y * SPREAD, p.z * SPREAD], i * 3);
      const dim = hiddenDocs.has(p.doc) || (hitIds.size > 0 && !hitIds.has(p.chunk_id));
      color.set(docColor(p.doc));
      if (dim) color.multiplyScalar(hiddenDocs.has(p.doc) ? 0.04 : 0.25);
      if (p.chunk_id === selected) color.set("#ffffff");
      colors.set([color.r, color.g, color.b], i * 3);
    });
    return { positions, colors };
  }, [projection, hiddenDocs, hitIds, selected]);

  const hovered = hover != null ? projection.points[hover] : null;

  return (
    <>
      <points
        onPointerMove={(e: ThreeEvent<PointerEvent>) => {
          e.stopPropagation();
          setHover(e.index ?? null);
        }}
        onPointerOut={() => setHover(null)}
        onClick={(e: ThreeEvent<MouseEvent>) => {
          e.stopPropagation();
          if (e.index != null && !hiddenDocs.has(projection.points[e.index].doc)) {
            onSelect(projection.points[e.index].chunk_id);
          }
        }}
      >
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" args={[positions, 3]} />
          <bufferAttribute attach="attributes-color" args={[colors, 3]} />
        </bufferGeometry>
        <pointsMaterial
          size={0.34}
          map={texture}
          vertexColors
          transparent
          depthWrite={false}
          blending={THREE.AdditiveBlending}
          sizeAttenuation
        />
      </points>
      {hovered && (
        <mesh position={[hovered.x * SPREAD, hovered.y * SPREAD, hovered.z * SPREAD]}>
          <sphereGeometry args={[0.09, 12, 12]} />
          <meshBasicMaterial color={docColor(hovered.doc)} />
        </mesh>
      )}
      <HoverLabel text={hovered?.heading ?? null} />
    </>
  );
}

/** The hovered chunk's heading, shown in a DOM overlay by the parent via a custom event. */
function HoverLabel({ text }: { text: string | null }) {
  useEffect(() => {
    window.dispatchEvent(new CustomEvent("strata:hover", { detail: text }));
  }, [text]);
  return null;
}

function QueryStar({ projection, query }: { projection: Projection; query: ProjectedQuery }) {
  const star = useRef<THREE.Mesh>(null);
  const byId = useMemo(() => new Map(projection.points.map((p) => [p.chunk_id, p])), [projection]);
  const origin = query.point;
  const lines = useMemo(() => {
    if (!origin) return null;
    const segments: number[] = [];
    for (const hit of query.hits) {
      const p = byId.get(hit.chunk_id);
      if (!p) continue;
      segments.push(origin.x * SPREAD, origin.y * SPREAD, origin.z * SPREAD);
      segments.push(p.x * SPREAD, p.y * SPREAD, p.z * SPREAD);
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.Float32BufferAttribute(segments, 3));
    return geometry;
  }, [origin, query, byId]);

  useFrame(({ clock }) => {
    if (star.current) star.current.scale.setScalar(1 + Math.sin(clock.elapsedTime * 3) * 0.15);
  });

  if (!origin) return null;
  return (
    <>
      {query.hits.map((hit) => {
        const p = byId.get(hit.chunk_id);
        if (!p) return null;
        // Bigger for better ranks.
        const r = 0.07 + 0.08 / Math.sqrt(hit.rank);
        return (
          <mesh key={hit.chunk_id} position={[p.x * SPREAD, p.y * SPREAD, p.z * SPREAD]}>
            <sphereGeometry args={[r, 16, 16]} />
            <meshBasicMaterial color={docColor(p.doc)} />
          </mesh>
        );
      })}
      <mesh ref={star} position={[origin.x * SPREAD, origin.y * SPREAD, origin.z * SPREAD]}>
        <icosahedronGeometry args={[0.16, 1]} />
        <meshBasicMaterial color="#e0a85a" />
      </mesh>
      {lines && (
        <lineSegments geometry={lines}>
          <lineBasicMaterial color="#e0a85a" transparent opacity={0.55} />
        </lineSegments>
      )}
    </>
  );
}

function Spotlight({ projection, spotlight = [] }: Props) {
  const group = useRef<THREE.Group>(null);
  const lit = projection.points.filter((p) => spotlight.includes(p.chunk_id));
  useFrame(({ clock }) => {
    const pulse = 1 + Math.sin(clock.elapsedTime * 5) * 0.2;
    group.current?.children.forEach((c) => c.scale.setScalar(pulse));
  });
  return (
    <group ref={group}>
      {lit.map((p) => (
        <group key={p.chunk_id} position={[p.x * SPREAD, p.y * SPREAD, p.z * SPREAD]}>
          <mesh>
            <sphereGeometry args={[0.16, 20, 20]} />
            <meshBasicMaterial color="#fff3dd" />
          </mesh>
          <mesh>
            <sphereGeometry args={[0.42, 20, 20]} />
            <meshBasicMaterial
              color="#e0a85a"
              transparent
              opacity={0.28}
              depthWrite={false}
              blending={THREE.AdditiveBlending}
            />
          </mesh>
        </group>
      ))}
    </group>
  );
}

/** Fly in from far away on load, then glide the orbit target to each new query or source. */
function CameraRig({
  query,
  source,
  controls,
  reducedMotion,
}: {
  query: ProjectedQuery | null;
  source: { x: number; y: number; z: number } | undefined;
  controls: RefObject<OrbitControlsImpl | null>;
  reducedMotion: boolean;
}) {
  const { camera } = useThree();
  const target = useRef(new THREE.Vector3());
  const intro = useRef(reducedMotion ? 1 : 0);

  useEffect(() => {
    if (query?.point)
      target.current.set(query.point.x * SPREAD, query.point.y * SPREAD, query.point.z * SPREAD);
  }, [query]);

  useEffect(() => {
    if (source) target.current.set(source.x * SPREAD, source.y * SPREAD, source.z * SPREAD);
  }, [source]);

  useFrame((_, delta) => {
    const ctl = controls.current;
    if (intro.current < 1) {
      intro.current = Math.min(1, intro.current + delta / 2.4);
      const t = 1 - Math.pow(1 - intro.current, 3); // ease out
      camera.position.set(0, 2 * (1 - t) + 1.5, 60 - 46 * t);
    }
    if (ctl) {
      ctl.target.lerp(target.current, reducedMotion ? 1 : Math.min(1, delta * 2.5));
      ctl.update();
    }
  });
  return null;
}

export default function VectorSpace(props: Props) {
  const controls = useRef<OrbitControlsImpl | null>(null);
  const first = props.spotlight?.[0];
  const source = useMemo(
    () => props.projection.points.find((p) => p.chunk_id === first),
    [props.projection, first],
  );
  return (
    <Canvas
      camera={{ position: [0, 3.5, 60], fov: 55, near: 0.1, far: 200 }}
      dpr={[1, 2]}
      gl={{ antialias: true, powerPreference: "high-performance" }}
      raycaster={{ params: { Points: { threshold: 0.12 } } as THREE.Raycaster["params"] }}
    >
      <color attach="background" args={["#0b0a09"]} />
      <fog attach="fog" args={["#0b0a09", 8, 34]} />
      <Cloud {...props} />
      {props.query && <QueryStar projection={props.projection} query={props.query} />}
      <Spotlight {...props} />
      <OrbitControls
        ref={controls}
        enablePan={false}
        enableDamping
        minDistance={0.5}
        maxDistance={40}
        zoomSpeed={0.8}
        autoRotate={!props.reducedMotion && !props.query}
        autoRotateSpeed={0.35}
      />
      <CameraRig
        query={props.query}
        source={source}
        controls={controls}
        reducedMotion={props.reducedMotion}
      />
    </Canvas>
  );
}
