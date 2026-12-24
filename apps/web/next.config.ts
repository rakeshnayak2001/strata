import type { NextConfig } from "next";

// Plain files to serve next to the API (apps/api/vercel-build.sh). Prerendering
// parts of a page needs a server, so an export goes without it.
const staticExport = process.env.STATIC_EXPORT === "1";

const nextConfig: NextConfig = {
  output: staticExport ? "export" : undefined,
  trailingSlash: staticExport, // each page becomes a folder with an index.html
  cacheComponents: !staticExport,
  partialPrefetching: !staticExport,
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
