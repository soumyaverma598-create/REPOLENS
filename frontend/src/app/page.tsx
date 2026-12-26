import Link from "next/link";
import { ArrowUpRight } from "lucide-react";
import Logo from "@/components/Logo";
import DependencyHeroGraph from "./DependencyHeroGraph";
import HeroTerminalDemo from "./HeroTerminalDemo";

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
    title: "API architecture",
    description: "Discover API endpoints and follow them to the code and database models behind them.",
  },
  {
    number: "04",
    title: "Execution flow",
    description: "Trace statically resolved function calls, with uncertain and unresolved calls identified.",
  },
  {
    number: "05",
    title: "Code health",
    description: "Review complexity, function length, file coupling, circular dependencies, and duplicate functions.",
  },
  {
    number: "06",
    title: "Change impact",
    description: "See what could be affected before you delete, rename or change a function, class or file.",
  },
  {
    number: "07",
    title: "Code search and compare",
    description: "Find files and symbols by name, and compare two analyzed repositories.",
  },
  {
    number: "08",
    title: "AI Q&A",
    description: "Ask about relevant functions and their direct callers and callees. Requires a configured Gemini API key.",
    note: "OPTIONAL · API KEY REQUIRED",
  },
];

export default function Home() {
  const currentYear = new Date().getFullYear();

  return (
    <main className="landing-page">
      <div className="landing-inner">
        <header className="landing-nav">
          <Link className="landing-brand" href="/">
            <Logo />
            <span aria-hidden="true" className="landing-brand-separator">—</span>
            CODEBASE INTELLIGENCE
          </Link>
          <nav aria-label="Main navigation">
            <a href="#capabilities">Capabilities</a>
            <a href="#how-it-works">How it works</a>
            <Link href="/dashboard">Dashboard</Link>
          </nav>
        </header>

        <section aria-labelledby="landing-title" className="landing-hero">
          <div className="landing-hero-copy">
            <p className="landing-eyebrow">PYTHON REPOSITORY ANALYSIS</p>
            <h1 className="landing-wordmark" id="landing-title">
              <Logo animated />
            </h1>
            <h2>Understand every layer of your codebase.</h2>
            <p className="landing-description">
              Explore dependencies, trace function calls and uncover the hidden architecture of any repository.
            </p>
            <div className="landing-actions">
              <Link className="landing-button landing-button-primary" href="/dashboard">
                Explore RepoLens
                <ArrowUpRight aria-hidden="true" size={16} strokeWidth={1.8} />
              </Link>
              <a className="landing-button landing-button-secondary" href="#how-it-works">
                See how it works
              </a>
            </div>
          </div>
          <div className="landing-hero-visuals">
            <DependencyHeroGraph />
            <HeroTerminalDemo />
          </div>
        </section>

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
                  {capability.note && (
                    <span className="capability-note">{capability.note}</span>
                  )}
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

        <section aria-labelledby="project-cta-title" className="landing-project-cta">
          <div className="landing-project-cta-copy">
            <h2 id="project-cta-title">Curious about what&rsquo;s under the hood?</h2>
            <p>Explore the project, inspect the implementation and follow its development.</p>
          </div>
          <a
            className="landing-button landing-button-secondary landing-project-cta-button"
            href="https://github.com/soumyaverma598-create/REPOLENS"
            rel="noopener noreferrer"
            target="_blank"
          >
            View on GitHub
            <ArrowUpRight aria-hidden="true" size={16} strokeWidth={1.8} />
          </a>
        </section>

        <footer className="landing-footer">
          <div className="landing-footer-main">
            <div className="landing-footer-brand">
              <Logo />
              <p>Understand every layer of your codebase.</p>
              <p>Static analysis for Python repositories.</p>
            </div>
            <nav aria-label="Footer product links" className="landing-footer-column">
              <h2>Product</h2>
              <Link href="/#capabilities">Features</Link>
              <Link href="/#how-it-works">How It Works</Link>
              <Link href="/dashboard">Explore Dashboard</Link>
            </nav>
            <div className="landing-footer-column">
              <h2>Resources</h2>
              <a href="https://github.com/soumyaverma598-create/REPOLENS" rel="noreferrer" target="_blank">
                GitHub Repository
              </a>
              <a href="https://github.com/soumyaverma598-create/REPOLENS/issues" rel="noreferrer" target="_blank">
                Report an Issue
              </a>
              <a href="https://github.com/soumyaverma598-create/REPOLENS#readme" rel="noreferrer" target="_blank">
                Documentation
              </a>
            </div>
          </div>
          <div className="landing-footer-bottom">
            <span>© {currentYear} RepoLens</span>
            <span>Built with Next.js and FastAPI</span>
            <a
              aria-label="GitHub"
              className="landing-footer-github"
              href="https://github.com/soumyaverma598-create/REPOLENS"
              rel="noreferrer"
              target="_blank"
            >
              <svg aria-hidden="true" focusable="false" height="16" viewBox="0 0 24 24" width="16">
                <path
                  d="M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.58.11.79-.25.79-.56v-2.16c-3.2.7-3.88-1.36-3.88-1.36-.53-1.33-1.28-1.68-1.28-1.68-1.05-.72.08-.71.08-.71 1.16.08 1.77 1.19 1.77 1.19 1.03 1.77 2.71 1.26 3.37.96.1-.75.4-1.26.73-1.55-2.55-.29-5.24-1.28-5.24-5.69 0-1.26.45-2.29 1.19-3.1-.12-.29-.52-1.47.11-3.06 0 0 .97-.31 3.17 1.18a11.04 11.04 0 0 1 5.77 0c2.2-1.49 3.17-1.18 3.17-1.18.63 1.59.23 2.77.11 3.06.74.81 1.19 1.84 1.19 3.1 0 4.42-2.7 5.39-5.27 5.68.41.35.78 1.04.78 2.1v3.12c0 .31.21.68.8.56A11.5 11.5 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5Z"
                  fill="currentColor"
                />
              </svg>
            </a>
          </div>
        </footer>
      </div>
    </main>
  );
}
