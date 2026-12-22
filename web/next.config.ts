import type { NextConfig } from "next";

/**
 * What a page may load, whatever ends up in it (15.8): pictures, styles, fonts and frames from
 * the console itself only. A diagram is drawn from another system's source inside the page, so
 * the browser, not only the source filter, keeps it from calling out. Scripts and API calls are
 * not limited here.
 */
export const CONTENT_POLICY = [
  "img-src 'self' data: blob:",
  "style-src 'self' 'unsafe-inline'",
  "font-src 'self' data:",
  "media-src 'self'",
  "frame-src 'self'",
  "object-src 'none'",
].join("; ");

const nextConfig: NextConfig = {
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [{ key: "Content-Security-Policy", value: CONTENT_POLICY }],
      },
    ];
  },
  output: "standalone",
  cacheComponents: true,
  partialPrefetching: true,
  // Settings has sub-pages; its old address (and GitHub's install return, with its query) opens
  // the first one.
  async redirects() {
    return [{ source: "/settings", destination: "/settings/integrations", permanent: false }];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
