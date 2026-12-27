import Link from "next/link";

export default function NotFound() {
  return (
    <main className="not-found-page">
      <div className="not-found-content">
        <h1>404 — Page not found</h1>
        <p>Looks like this route doesn&rsquo;t exist.</p>
        <Link href="/">Return home</Link>
      </div>
    </main>
  );
}
