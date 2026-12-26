import type { Metadata } from "next";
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
  title: "RepoLens — Codebase Intelligence",
  description: "Explore dependencies, trace function calls and uncover the hidden architecture of any repository.",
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
