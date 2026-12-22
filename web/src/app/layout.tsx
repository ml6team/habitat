import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";
import "./workbench.css";

// Design notes 146 and 147: the workbench, and the map beside it.
export const metadata: Metadata = {
  title: "Habitat",
  description:
    "Habitat shows what an organisation's agents learned, case by case, and the map of its processes.",
};

export default function RootLayout({ children }: { readonly children: ReactNode }) {
  return (
    <html lang="en">
      <head>
        {/* The map's one type family, from the app's own files, ready before the first paint. */}
        <link
          rel="preload"
          href="/fonts/BricolageGrotesque.woff2"
          as="font"
          type="font/woff2"
          crossOrigin="anonymous"
        />
      </head>
      <body>{children}</body>
    </html>
  );
}
