import type { Metadata, Viewport } from "next";
import "./globals.css";
import { Geist, JetBrains_Mono, Space_Grotesk } from "next/font/google";
import { cn } from "@/lib/utils";

const geist = Geist({subsets:['latin'],variable:'--font-sans'});
const spaceGrotesk = Space_Grotesk({
  subsets: ["latin"],
  variable: "--font-space-grotesk",
});
const jetBrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains-mono",
});

export const metadata: Metadata = {
  metadataBase: new URL("https://repolens-ecru.vercel.app"),
  title: "RepoLens — Codebase Intelligence Engine",
  description: "Understand every layer of your codebase. Explore dependencies, trace execution flows and analyze Python repositories with RepoLens.",
  openGraph: {
    title: "RepoLens — Codebase Intelligence Engine",
    description: "Understand every layer of your codebase. Explore dependencies, trace execution flows and analyze Python repositories with RepoLens.",
    url: "https://repolens-ecru.vercel.app",
    siteName: "RepoLens",
    images: [
      {
        url: "/opengraph-image",
        width: 1200,
        height: 630,
        alt: "RepoLens — Understand every layer of your codebase.",
      },
    ],
    locale: "en_US",
    type: "website",
  },
  twitter: {
    card: "summary_large_image",
    title: "RepoLens — Codebase Intelligence Engine",
    description: "Understand every layer of your codebase. Explore dependencies, trace execution flows and analyze Python repositories with RepoLens.",
    images: ["/opengraph-image"],
  },
};

export const viewport: Viewport = {
  themeColor: "#0D0F0E",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={cn(
        "font-sans",
        geist.variable,
        spaceGrotesk.variable,
        jetBrainsMono.variable,
      )}
    >
      <body>{children}</body>
    </html>
  );
}
