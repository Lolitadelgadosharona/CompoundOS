/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // A committee review by Claude can take a few minutes; the default is 30 seconds.
  experimental: { proxyTimeout: 300_000 },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${process.env.API_INTERNAL_URL ?? "http://127.0.0.1:8000"}/api/:path*` }];
  },
};

export default nextConfig;
