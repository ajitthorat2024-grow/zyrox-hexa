import nextVitals from "eslint-config-next/core-web-vitals";
import nextTypescript from "eslint-config-next/typescript";
import { defineConfig, globalIgnores } from "eslint/config";

export default defineConfig([
  ...nextVitals,
  ...nextTypescript,
  globalIgnores([
    ".next/**",
    "test-results/**",
    "next-env.d.ts",
    "src/api/schema.ts",
    "public/mockServiceWorker.js",
  ]),
]);
