"use client";

import { useEffect, useRef, useState } from "react";

const LINES = [
  "Initializing RepoLens...",
  "Loading repository structure...",
  "Scanning source files...",
  "Extracting functions and classes...",
  "Mapping dependencies...",
  "Tracing execution flows...",
  "Building architecture graph...",
  "ANALYSIS COMPLETE",
];

type DemoStatus = "typing" | "line-pause" | "holding" | "fading";

export default function HeroTerminalDemo() {
  const terminalRef = useRef<HTMLDivElement | null>(null);
  const [inView, setInView] = useState(false);
  const [tabVisible, setTabVisible] = useState(false);
  const [reducedMotion, setReducedMotion] = useState(false);
  const [playing, setPlaying] = useState(true);
  const [lineIndex, setLineIndex] = useState(0);
  const [characterCount, setCharacterCount] = useState(0);
  const [status, setStatus] = useState<DemoStatus>("typing");

  useEffect(() => {
    const terminal = terminalRef.current;
    if (!terminal) return undefined;

    const observer = typeof IntersectionObserver === "undefined"
      ? null
      : new IntersectionObserver((entries) => {
        setInView(entries.some((entry) => entry.isIntersecting));
      }, { threshold: 0.15 });

    if (observer) observer.observe(terminal);
    else setInView(true);

    return () => observer?.disconnect();
  }, []);

  useEffect(() => {
    const synchronizeVisibility = () => setTabVisible(!document.hidden);
    synchronizeVisibility();
    document.addEventListener("visibilitychange", synchronizeVisibility);
    return () => document.removeEventListener("visibilitychange", synchronizeVisibility);
  }, []);

  useEffect(() => {
    const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
    const synchronizePreference = () => setReducedMotion(preference.matches);
    synchronizePreference();
    preference.addEventListener("change", synchronizePreference);
    return () => preference.removeEventListener("change", synchronizePreference);
  }, []);

  useEffect(() => {
    if (!playing || !inView || !tabVisible || reducedMotion) return undefined;

    let timer: number;
    if (status === "typing") {
      const line = LINES[lineIndex];
      const delay = 28 + ((characterCount * 7 + lineIndex * 11) % 5) * 8;
      timer = window.setTimeout(() => {
        const nextCount = characterCount + 1;
        setCharacterCount(nextCount);
        if (nextCount === line.length) setStatus("line-pause");
      }, delay);
    } else if (status === "line-pause") {
      const delay = 180 + ((lineIndex * 97) % 4) * 55;
      timer = window.setTimeout(() => {
        if (lineIndex === LINES.length - 1) {
          setStatus("holding");
          return;
        }
        setLineIndex(lineIndex + 1);
        setCharacterCount(0);
        setStatus("typing");
      }, delay);
    } else if (status === "holding") {
      timer = window.setTimeout(() => setStatus("fading"), 3000);
    } else {
      timer = window.setTimeout(() => {
        setLineIndex(0);
        setCharacterCount(0);
        setStatus("typing");
      }, 480);
    }

    return () => window.clearTimeout(timer);
  }, [
    characterCount,
    inView,
    lineIndex,
    playing,
    reducedMotion,
    status,
    tabVisible,
  ]);

  const visibleLines = reducedMotion ? LINES : LINES.slice(0, lineIndex + 1);
  const completedLines = reducedMotion
    ? LINES.length
    : Math.min(lineIndex + (status === "typing" ? 0 : 1), LINES.length);

  return (
    <div className="hero-terminal">
      <div
        className={`hero-terminal-window${status === "fading" && !reducedMotion ? " is-fading" : ""}`}
        ref={terminalRef}
      >
        <div className="hero-terminal-header">
          <span aria-hidden="true" className="hero-terminal-title">
            <span className="hero-terminal-dots">
              <span />
              <span />
              <span />
            </span>
            Demo
          </span>
          <button
            aria-label={playing ? "Pause demo animation" : "Play demo animation"}
            aria-pressed={!playing}
            className="hero-terminal-toggle"
            onClick={() => setPlaying((current) => !current)}
            type="button"
          >
            <span aria-hidden="true">{playing ? "Ⅱ" : "▶"}</span>
          </button>
        </div>
        <div aria-hidden="true" className="hero-terminal-lines">
          {visibleLines.map((line, index) => {
            const isActive = !reducedMotion &&
              index === lineIndex &&
              status === "typing";
            const isComplete = reducedMotion ||
              index < lineIndex ||
              (index === lineIndex && status !== "typing");
            const isAnalysisComplete = index === LINES.length - 1 && isComplete;
            const text = reducedMotion || index < lineIndex
              ? line
              : line.slice(0, characterCount);

            return (
              <div
                className={`hero-terminal-line${isAnalysisComplete ? " is-analysis-complete" : ""}`}
                key={line}
              >
                <span className="hero-terminal-check">
                  {isComplete ? "✓" : ""}
                </span>
                <span className={isActive ? "is-active" : ""}>
                  {text}
                  {isActive && <span className="hero-terminal-cursor">▍</span>}
                </span>
              </div>
            );
          })}
        </div>
        <div aria-hidden="true" className="hero-terminal-progress">
          <span style={{ width: `${(completedLines / LINES.length) * 100}%` }} />
        </div>
      </div>
      <p className="sr-only">
        Demo: RepoLens analyzes repository structure, source files, functions, dependencies, and execution flows to build an architecture graph.
      </p>
    </div>
  );
}
