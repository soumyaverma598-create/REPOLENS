"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import {
  desktopHeroGraph,
  mobileHeroGraph,
  type HeroGraphNode,
  type HeroNodeKind,
} from "./dependency-hero-data";

interface GraphData {
  viewBox: string;
  layerCenters: number[];
  layers: string[];
  modules: typeof desktopHeroGraph.modules;
  nodes: HeroGraphNode[];
  edges: typeof desktopHeroGraph.edges;
  pulses: typeof desktopHeroGraph.pulses;
}

function nodeShape(kind: HeroNodeKind, x: number, y: number, mobile: boolean) {
  if (kind === "endpoint") {
    const half = mobile ? 29 : 31;
    return (
      <path
        className="hero-shape hero-shape-endpoint"
        d={`M${x - half + 5} ${y - 11}H${x + half - 5}L${x + half} ${y}L${x + half - 5} ${y + 11}H${x - half + 5}L${x - half} ${y}Z`}
      />
    );
  }
  if (kind === "service") {
    const half = mobile ? 25 : 36;
    return (
      <rect
        className="hero-shape hero-shape-service"
        height="24"
        rx="5"
        width={half * 2}
        x={x - half}
        y={y - 12}
      />
    );
  }
  if (kind === "function") {
    return (
      <circle className="hero-shape hero-shape-function" cx={x} cy={y} r="9" />
    );
  }
  if (kind === "repository") {
    return (
      <path
        className="hero-shape hero-shape-repository"
        d={`M${x} ${y - 12}L${x + 14} ${y}L${x} ${y + 12}L${x - 14} ${y}Z`}
      />
    );
  }
  return (
    <path
      className="hero-shape hero-shape-database"
      d={`M${x - 15} ${y - 9}C${x - 15} ${y - 15} ${x + 15} ${y - 15} ${x + 15} ${y - 9}V${y + 9}C${x + 15} ${y + 15} ${x - 15} ${y + 15} ${x - 15} ${y + 9}ZM${x - 15} ${y}C${x - 15} ${y + 6} ${x + 15} ${y + 6} ${x + 15} ${y}`}
    />
  );
}

function HeroGraphSvg({
  graph,
  mobile,
}: {
  graph: GraphData;
  mobile: boolean;
}) {
  return (
    <svg
      aria-hidden="true"
      className={`dependency-hero-svg${mobile ? " dependency-hero-svg-mobile" : " dependency-hero-svg-desktop"}`}
      focusable="false"
      viewBox={graph.viewBox}
    >
      {graph.modules.map((module) => (
        <g
          className="hero-graph-module"
          key={module.id}
          style={{ "--cluster-delay": `${module.delay}s` } as CSSProperties}
        >
          <rect
            className="hero-graph-module-box"
            height={module.height}
            rx="5"
            width={module.width}
            x={module.x}
            y={module.y}
          />
          <text className="hero-graph-module-label" x={module.x + 11} y={module.y + 17}>
            {module.label}
          </text>
        </g>
      ))}

      {graph.layers.map((layer, index) => (
        <text
          className="hero-graph-layer-label"
          key={layer}
          textAnchor="middle"
          x={graph.layerCenters[index]}
          y="24"
        >
          {layer}
        </text>
      ))}

      {graph.edges.map((edge) => (
        <path
          className="hero-graph-edge"
          d={edge.path}
          key={edge.id}
          pathLength={1}
          style={{ "--edge-delay": `${edge.delay}s` } as CSSProperties}
        />
      ))}

      {graph.pulses.map((pulse) => (
        <path
          className="hero-graph-pulse"
          d={pulse.path}
          key={pulse.id}
          pathLength={100}
          style={{ "--pulse-delay": `${pulse.delay}s` } as CSSProperties}
        />
      ))}

      {graph.nodes.map((node) => (
        <g
          className={`hero-graph-node hero-node-${node.kind}${node.pulseDelay === undefined ? "" : " hero-graph-node-pulsing"}`}
          key={node.id}
          style={{
            "--node-delay": `${node.delay}s`,
            "--node-pulse-delay": `${node.pulseDelay ?? 0}s`,
          } as CSSProperties}
        >
          {nodeShape(node.kind, node.x, node.y, mobile)}
          {node.label && (
            <text
              className="hero-graph-node-label"
              textAnchor="middle"
              x={node.x}
              y={node.y + 26}
            >
              {node.label}
            </text>
          )}
        </g>
      ))}
    </svg>
  );
}

export default function DependencyHeroGraph() {
  const figureRef = useRef<HTMLElement | null>(null);
  const [motion, setMotion] = useState({ started: false, running: false });

  useEffect(() => {
    const figure = figureRef.current;
    if (!figure) return undefined;

    let inView = false;
    const synchronize = () => {
      const running = inView && !document.hidden;
      setMotion((current) => {
        const started = current.started || running;
        return current.started === started && current.running === running
          ? current
          : { started, running };
      });
    };
    const observer = typeof IntersectionObserver !== "undefined"
      ? new IntersectionObserver((entries) => {
        inView = entries.some((entry) => entry.isIntersecting);
        synchronize();
      }, { threshold: 0.15 })
      : null;

    if (observer) observer.observe(figure);
    else {
      inView = true;
      synchronize();
    }
    document.addEventListener("visibilitychange", synchronize);
    return () => {
      observer?.disconnect();
      document.removeEventListener("visibilitychange", synchronize);
    };
  }, []);

  const stateClass = [
    motion.started ? "has-started" : "",
    motion.running ? "is-running" : "is-paused",
  ].filter(Boolean).join(" ");

  return (
    <figure
      aria-label="Illustrative example of a request flowing through a layered application"
      className={`dependency-hero-graph ${stateClass}`}
      ref={figureRef}
    >
      <figcaption className="dependency-hero-caption">
        <span>Illustrative example</span>
        <span className="dependency-hero-caption-note">REQUEST → DATA</span>
      </figcaption>
      <p className="sr-only">
        A request flows from API endpoints through services, functions and repositories to database models across auth, orders, and billing modules.
      </p>
      <HeroGraphSvg graph={desktopHeroGraph} mobile={false} />
      <HeroGraphSvg graph={mobileHeroGraph} mobile />
    </figure>
  );
}
