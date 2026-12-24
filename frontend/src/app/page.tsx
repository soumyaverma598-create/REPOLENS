"use client";

import { FormEvent, useState } from "react";
import type { CSSProperties } from "react";
import { useRouter } from "next/navigation";
import { useReducedMotion } from "motion/react";
import BlurText from "@/components/BlurText";
import DotGrid from "@/components/DotGrid";
import SpotlightCard from "@/components/SpotlightCard";

const FEATURES = [
  {
    title: "Trace calls",
    description: "Follow statically resolved function calls.",
  },
  {
    title: "Map dependencies",
    description: "See file imports and circular groups.",
  },
  {
    title: "Ask the code",
    description: "Ask questions about relevant functions and their callers.",
  },
];

function ExampleCallChain() {
  return (
    <div
      aria-label="Example call chain: get calls request, which calls Session.request"
      className="call-chain"
    >
      <span className="call-chain-label">Example call chain</span>
      <div className="call-chain-flow">
        <code>get</code>
        <svg aria-hidden="true" className="call-chain-link" viewBox="0 0 40 14">
          <path d="M1 7h29m-6-5 6 5-6 5" />
        </svg>
        <code>request</code>
        <svg aria-hidden="true" className="call-chain-link call-chain-link-late" viewBox="0 0 40 14">
          <path d="M1 7h29m-6-5 6 5-6 5" />
        </svg>
        <code>Session.request</code>
      </div>
    </div>
  );
}

export default function Home() {
  const [repositoryUrl, setRepositoryUrl] = useState("");
  const router = useRouter();
  const reduceMotion = useReducedMotion();

  const openDashboard = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = repositoryUrl.trim();
    if (!value) return;
    router.push(`/dashboard?repo=${encodeURIComponent(value)}`);
  };

  return (
    <main className="landing-home">
      <section aria-labelledby="landing-title" className="landing-hero">
        <div aria-hidden="true" className="landing-dot-layer">
          <DotGrid
            activeColor="#23352c"
            baseColor="#23352c"
            clickShock={false}
            glow={0}
            intro={false}
            mouseInteraction={false}
            opacity={0.32}
            paused
            proximity={0}
            shockStrength={0}
            stretch={0}
            swell={0}
          />
        </div>
        <div className="landing-hero-content">
          <h1 id="landing-title">Welcome to RepoLens</h1>
          {reduceMotion ? (
            <p className="landing-tagline">Follow every call.</p>
          ) : (
            <BlurText
              animateBy="words"
              blur={4}
              className="landing-tagline"
              delay={90}
              distance={12}
              loop={false}
              text="Follow every call."
              trigger="load"
            />
          )}
          <p className="landing-description">
            Analyze Python repositories, map imports, and trace function calls.
          </p>
          <form className="landing-repository-form" onSubmit={openDashboard}>
            <label className="sr-only" htmlFor="landing-repository-url">
              Public GitHub repository URL
            </label>
            <input
              autoComplete="url"
              id="landing-repository-url"
              onChange={(event) => setRepositoryUrl(event.target.value)}
              placeholder="https://github.com/owner/repo"
              required
              type="url"
              value={repositoryUrl}
            />
            <button disabled={!repositoryUrl.trim()} type="submit">
              Analyze repository
            </button>
          </form>
          <ExampleCallChain />
        </div>
      </section>

      <section aria-label="RepoLens features" className="landing-features">
        {FEATURES.map((feature) => (
          <SpotlightCard
            ambient={false}
            borderGlow={0}
            flare={false}
            intensity={0}
            key={feature.title}
            spotlightColor="#36d98b"
            style={{
              "--spotlight-card-surface": "var(--panel)",
              "--spotlight-card-border": "var(--border)",
              "--spotlight-card-shadow": "none",
            } as CSSProperties}
          >
            <h2>{feature.title}</h2>
            <p>{feature.description}</p>
          </SpotlightCard>
        ))}
      </section>

      <section aria-labelledby="how-it-works-heading" className="landing-steps">
        <h2 id="how-it-works-heading">How it works</h2>
        <ol>
          <li><span>01</span>Paste a public GitHub repository URL.</li>
          <li><span>02</span>RepoLens analyzes Python files and dependencies.</li>
          <li><span>03</span>Explore call traces or ask questions about the code.</li>
        </ol>
      </section>
    </main>
  );
}
