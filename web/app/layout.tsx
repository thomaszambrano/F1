import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  metadataBase: new URL("https://f1-pit-wall-six.vercel.app"),
  title: "F1 Pit Wall — measuring tyre degradation from public data",
  description:
    "An autonomous agent turns the OpenF1 API into measured tyre-degradation baselines: " +
    "71 races, 79,801 laps, leave-one-race-out validation, and a result that did not " +
    "survive its own test.",
  openGraph: {
    type: "website",
    title: "F1 Pit Wall — measuring tyre degradation from public data",
    description:
      "71 races, 79,801 laps, nine MCP tools, 173 tests — and a headline finding that the " +
      "project's own validation knocked down.",
  },
  robots: { index: true, follow: true },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a className="omitir" href="#contenido">Skip to content</a>
        {children}
      </body>
    </html>
  );
}
