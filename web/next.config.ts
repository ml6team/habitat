import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

// Production builds are a static export served by the control app (design note 008).
// In development only, /api is rewritten to a local `habitat replay`.
export default function config(phase: string): NextConfig {
  if (phase === PHASE_DEVELOPMENT_SERVER) {
    return {
      reactStrictMode: true,
      rewrites: async () => [
        { source: "/api/:path*", destination: "http://127.0.0.1:8080/api/:path*" },
      ],
    };
  }
  return {
    output: "export",
    reactStrictMode: true,
    images: { unoptimized: true },
    trailingSlash: false,
  };
}
