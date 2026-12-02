import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Stops `next dev` writing its own AGENTS.md into the app.
  agentRules: false,
  poweredByHeader: false,
  reactStrictMode: true,
};

export default nextConfig;
