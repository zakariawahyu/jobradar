import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // Emit a self-contained server for the production Docker image (web/Dockerfile).
  // `next start` continues to work locally; this only adds build artifacts.
  output: "standalone",
};

export default nextConfig;
