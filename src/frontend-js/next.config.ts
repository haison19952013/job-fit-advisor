import type { NextConfig } from "next";

const config: NextConfig = {
  poweredByHeader: false,
  reactStrictMode: true,
  // A gzip layer can buffer a server-sent stream, so the chat reply would arrive in one piece.
  compress: false,
  // No "N" badge in `next dev` (it only exists in dev). Compile errors still show in their own overlay.
  devIndicators: false,
  async headers() {
    // The Content-Security-Policy needs a fresh nonce per request, so src/proxy.ts sets it.
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-Frame-Options", value: "DENY" },
          {
            key: "Permissions-Policy",
            value: "camera=(), microphone=(), geolocation=(), payment=()",
          },
        ],
      },
    ];
  },
};

export default config;
