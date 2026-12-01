import path from "node:path";

import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Stops `next dev` writing its own AGENTS.md into the app.
  agentRules: false,
  poweredByHeader: false,
  reactStrictMode: true,
  // The design tokens live outside this folder, so Turbopack's root is the repository.
  turbopack: { root: path.join(import.meta.dirname, "../..") },
  // Without mocks, API calls are passed to the FastAPI server.
  async rewrites() {
    const api = process.env.API_ORIGIN ?? "http://localhost:8000";
    return [{ source: "/api/:path*", destination: `${api}/api/:path*` }];
  },
};

export default nextConfig;
