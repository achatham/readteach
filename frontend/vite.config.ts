import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

function readquestPwaBuildPlugin(buildId: string): Plugin {
  return {
    name: "readquest-pwa-build",
    configureServer(server) {
      server.middlewares.use("/version.json", (req, res, next) => {
        if (req.method !== "GET" && req.method !== "HEAD") {
          next();
          return;
        }
        res.statusCode = 200;
        res.setHeader("Content-Type", "application/json; charset=utf-8");
        res.setHeader("Cache-Control", "no-store");
        res.end(JSON.stringify({ buildId: "dev" }));
      });
    },
    writeBundle(options) {
      const outDir = options.dir || path.resolve(process.cwd(), "dist");
      const swPath = path.join(outDir, "sw.js");
      if (!fs.existsSync(swPath)) {
        throw new Error(`Expected built service worker at ${swPath}`);
      }
      const swContent = fs.readFileSync(swPath, "utf8");
      if (!swContent.includes("__READQUEST_BUILD_ID__")) {
        throw new Error(`Missing __READQUEST_BUILD_ID__ placeholder in ${swPath}`);
      }
      fs.writeFileSync(swPath, swContent.replaceAll("__READQUEST_BUILD_ID__", buildId), "utf8");

      const versionPath = path.join(outDir, "version.json");
      fs.writeFileSync(
        versionPath,
        `${JSON.stringify({ buildId, builtAt: new Date().toISOString() }, null, 2)}\n`,
        "utf8"
      );
    },
  };
}

export default defineConfig(({ command }) => {
  const builtAt = new Date().toISOString();
  const buildId =
    command === "build"
      ? process.env.READQUEST_BUILD_ID ||
        `${builtAt.replace(/[-:.TZ]/g, "").slice(0, 14)}-${crypto.randomBytes(4).toString("hex")}`
      : "dev";

  return {
    define: {
      __READQUEST_BUILD_ID__: JSON.stringify(buildId),
      __READQUEST_BUILT_AT__: JSON.stringify(builtAt),
    },
    plugins: [react(), tailwindcss(), readquestPwaBuildPlugin(buildId)],
    server: {
      host: "0.0.0.0",
      port: 5173,
      proxy: {
        "/api": {
          target: "http://127.0.0.1:8000",
          changeOrigin: true,
        },
      },
    },
    build: {
      outDir: "dist",
      sourcemap: false,
    },
  };
});
