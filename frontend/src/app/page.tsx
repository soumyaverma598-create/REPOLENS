"use client";

import Link from "next/link";
import { useState, type KeyboardEvent } from "react";

type FlowStepId = "get" | "request" | "session";

interface FlowStep {
  id: FlowStepId;
  file: string;
  call: string;
  detail: string;
}

const FLOW_STEPS: FlowStep[] = [
  { id: "get", file: "client.py", call: "get", detail: "→ request(url)" },
  { id: "request", file: "transport.py", call: "request", detail: "→ Session.request(...)" },
  { id: "session", file: "session.py", call: "Session.request", detail: "CALL TARGET" },
];

const CAPABILITIES = [
  {
    number: "01",
    title: "Codebase understanding",
    description: "Browse analyzed Python files, symbols, and repository structure.",
  },
  {
    number: "02",
    title: "Dependencies",
    description: "Inspect file imports, circular groups, and the most-imported files.",
  },
  {
    number: "03",
    title: "Execution flow",
    description: "Trace statically resolved function calls, with uncertain and unresolved calls identified.",
  },
  {
    number: "04",
    title: "Code health",
    description: "Review complexity, function length, file coupling, circular dependencies, and duplicate functions.",
  },
  {
    number: "05",
    title: "AI Q&A",
    description: "Ask about relevant functions and their direct callers and callees. Requires a configured Gemini API key.",
    note: "OPTIONAL · API KEY REQUIRED",
  },
];

function SourceNode({
  step,
  x,
  y,
  width,
  height,
  active,
  selected,
  onHover,
  onFocus,
  onSelect,
}: {
  step: FlowStep;
  x: number;
  y: number;
  width: number;
  height: number;
  active: boolean;
  selected: boolean;
  onHover: (id: FlowStepId | null) => void;
  onFocus: (id: FlowStepId | null) => void;
  onSelect: (id: FlowStepId) => void;
}) {
  const onKeyDown = (event: KeyboardEvent<SVGGElement>) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    onSelect(step.id);
  };

  return (
    <g
      aria-label={`${step.file}, ${step.call}`}
      aria-pressed={selected}
      className={`flow-node${active ? " is-active" : ""}`}
      onBlur={() => onFocus(null)}
      onClick={() => onSelect(step.id)}
      onFocus={() => onFocus(step.id)}
      onKeyDown={onKeyDown}
      onPointerEnter={() => onHover(step.id)}
      onPointerLeave={() => onHover(null)}
      role="button"
      tabIndex={0}
    >
      <rect className="flow-node-panel" height={height} rx="2" width={width} x={x} y={y} />
      <text className="flow-file" x={x + 18} y={y + 27}>{step.file}</text>
      <line className="flow-node-rule" x1={x + 18} x2={x + width - 18} y1={y + 42} y2={y + 42} />
      <text className="flow-code" x={x + 18} y={y + 79}>{step.call}</text>
      <text className="flow-detail" x={x + 18} y={y + 105}>{step.detail}</text>
    </g>
  );
}

function SourceFlow() {
  const [hoveredStep, setHoveredStep] = useState<FlowStepId | null>(null);
  const [focusedStep, setFocusedStep] = useState<FlowStepId | null>(null);
  const [selectedStep, setSelectedStep] = useState<FlowStepId | null>(null);
  const activeStep = focusedStep ?? hoveredStep ?? selectedStep;

  const selectStep = (id: FlowStepId) => {
    setSelectedStep((current) => current === id ? null : id);
  };

  const renderNode = (
    step: FlowStep,
    x: number,
    y: number,
    width: number,
    height: number,
  ) => (
    <SourceNode
      active={activeStep === step.id}
      height={height}
      key={step.id}
      onFocus={setFocusedStep}
      onHover={setHoveredStep}
      onSelect={selectStep}
      selected={selectedStep === step.id}
      step={step}
      width={width}
      x={x}
      y={y}
    />
  );

  const edgeClass = (from: FlowStepId, to: FlowStepId) =>
    `flow-edge${activeStep === null || activeStep === from || activeStep === to ? " is-active" : ""}`;

  return (
    <figure aria-labelledby="flow-caption" className="source-flow">
      <figcaption className="source-flow-caption" id="flow-caption">
        <span>ILLUSTRATIVE EXAMPLE</span>
        <span>SELECT A FILE TO TRACE THE PATH</span>
      </figcaption>
      <svg
        aria-label="Illustrative call trace: get in client.py calls request in transport.py, which calls Session.request in session.py."
        className="source-flow-desktop"
        role="group"
        viewBox="0 0 1080 250"
      >
        <title>Illustrative call trace across three source files</title>
        <desc>get in client.py leads to request in transport.py, then Session.request in session.py.</desc>
        <defs>
          <marker id="flow-arrow-desktop" markerHeight="8" markerWidth="8" orient="auto" refX="6" refY="4">
            <path d="M0 0 7 4 0 8z" fill="context-stroke" />
          </marker>
        </defs>
        <path className={edgeClass("get", "request")} d="M320 125H378" markerEnd="url(#flow-arrow-desktop)" />
        <path className={edgeClass("request", "session")} d="M686 125H744" markerEnd="url(#flow-arrow-desktop)" />
        {renderNode(FLOW_STEPS[0], 20, 48, 300, 155)}
        {renderNode(FLOW_STEPS[1], 386, 48, 300, 155)}
        {renderNode(FLOW_STEPS[2], 752, 48, 300, 155)}
      </svg>
      <svg
        aria-label="Illustrative call trace: get in client.py calls request in transport.py, which calls Session.request in session.py."
        className="source-flow-mobile"
        role="group"
        viewBox="0 0 360 492"
      >
        <title>Illustrative call trace across three source files</title>
        <desc>get in client.py leads to request in transport.py, then Session.request in session.py.</desc>
        <defs>
          <marker id="flow-arrow-mobile" markerHeight="8" markerWidth="8" orient="auto" refX="4" refY="6">
            <path d="M0 0 8 0 4 7z" fill="context-stroke" />
          </marker>
        </defs>
        <path className={edgeClass("get", "request")} d="M180 134V178" markerEnd="url(#flow-arrow-mobile)" />
        <path className={edgeClass("request", "session")} d="M180 304V348" markerEnd="url(#flow-arrow-mobile)" />
        {renderNode(FLOW_STEPS[0], 18, 18, 324, 116)}
        {renderNode(FLOW_STEPS[1], 18, 188, 324, 116)}
        {renderNode(FLOW_STEPS[2], 18, 358, 324, 116)}
      </svg>
    </figure>
  );
}

export default function Home() {
  return (
    <main className="landing-page">
      <div className="landing-inner">
        <header className="landing-nav">
          <a aria-label="RepoLens home" className="landing-brand" href="/">
            REPOLENS <span>—</span> CODEBASE INTELLIGENCE
          </a>
          <nav aria-label="Main navigation">
            <a href="#capabilities">Capabilities</a>
            <a href="#how-it-works">How it works</a>
            <Link href="/dashboard">Dashboard</Link>
          </nav>
        </header>

        <section aria-labelledby="landing-title" className="landing-hero">
          <p className="landing-eyebrow">PYTHON REPOSITORY ANALYSIS</p>
          <h1 id="landing-title">Understand every layer of your codebase.</h1>
          <p className="landing-description">
            Explore dependencies, trace function calls and uncover the hidden architecture of any repository.
          </p>
          <div className="landing-actions">
            <Link className="landing-button landing-button-primary" href="/dashboard">
              Explore RepoLens
              <span aria-hidden="true">↗</span>
            </Link>
            <a className="landing-button landing-button-secondary" href="#how-it-works">
              See how it works
            </a>
          </div>
        </section>

        <SourceFlow />

        <section aria-labelledby="capabilities-title" className="landing-capabilities" id="capabilities">
          <div className="landing-section-heading">
            <p className="landing-eyebrow">01 / CAPABILITIES</p>
            <h2 id="capabilities-title">A closer read of your code.</h2>
          </div>
          <ol className="capability-list">
            {CAPABILITIES.map((capability) => (
              <li className="capability-row" key={capability.number}>
                <span className="capability-number">{capability.number}</span>
                <div className="capability-heading">
                  <h3>{capability.title}</h3>
                  {capability.note && <span className="capability-note">{capability.note}</span>}
                </div>
                <p>{capability.description}</p>
              </li>
            ))}
          </ol>
        </section>

        <section aria-labelledby="how-it-works-title" className="landing-how" id="how-it-works">
          <div className="landing-section-heading">
            <p className="landing-eyebrow">02 / WORKFLOW</p>
            <h2 id="how-it-works-title">How it works</h2>
          </div>
          <ol className="how-list">
            <li>
              <span>01</span>
              <h3>Connect</h3>
              <p>Choose a public GitHub repository from the dashboard.</p>
            </li>
            <li>
              <span>02</span>
              <h3>Analyze</h3>
              <p>Tree-sitter parses Python source and RepoLens builds its file dependency graph.</p>
            </li>
            <li>
              <span>03</span>
              <h3>Explore</h3>
              <p>Search, compare, trace calls, review code health, or ask questions about the code.</p>
            </li>
          </ol>
        </section>

        <footer className="landing-footer">
          <span>REPOLENS</span>
          <p>Analysis supports Python.</p>
          <Link href="/dashboard">Open dashboard <span aria-hidden="true">↗</span></Link>
        </footer>
      </div>
    </main>
  );
}
