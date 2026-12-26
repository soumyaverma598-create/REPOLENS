"use client";

import BlurText from "@/components/BlurText";

interface LogoProps {
  animated?: boolean;
  className?: string;
}

function LensMark() {
  return (
    <svg
      aria-hidden="true"
      className="repolens-logo__lens-mark"
      focusable="false"
      preserveAspectRatio="xMidYMid meet"
      viewBox="0 0 16 16"
    >
      <circle
        cx="6.4"
        cy="6.4"
        fill="none"
        r="5.6"
        stroke="currentColor"
        strokeWidth="1.5"
      />
      <path
        d="m10.4 10.4 4.3 4.3"
        fill="none"
        stroke="currentColor"
        strokeLinecap="round"
        strokeWidth="1.7"
      />
      <path
        d="M3.8 4.4a3.7 3.7 0 0 1 2.9-1.7"
        fill="none"
        opacity="0.85"
        stroke="currentColor"
        strokeLinecap="round"
        strokeWidth="1"
      />
    </svg>
  );
}

export default function Logo({ animated = false, className = "" }: LogoProps) {
  const renderCharacter = (character: string, index: number) => {
    if (index === 3 && character === "o") return <LensMark />;
    if (index >= 4) {
      return <span className="repolens-logo__lens">{character}</span>;
    }
    return character;
  };

  return (
    <span
      aria-label="RepoLens"
      className={`repolens-logo ${className}`}
      role="img"
    >
      {animated ? (
        <BlurText
          animateBy="letters"
          ariaHidden
          as="span"
          blur={7}
          className="repolens-logo__animated"
          delay={30}
          direction="bottom"
          distance={14}
          effect="blur"
          loop={false}
          renderCharacter={renderCharacter}
          stepDuration={0.32}
          text="RepoLens"
          trigger="load"
        />
      ) : (
        <span aria-hidden="true" className="repolens-logo__visual">
          <span className="repolens-logo__rep">Rep</span>
          <LensMark />
          <span className="repolens-logo__lens">Lens</span>
        </span>
      )}
    </span>
  );
}
