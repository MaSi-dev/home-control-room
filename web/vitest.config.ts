import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["tests/unit/**/*.test.ts"],
    // Own processes, because the tests of the time axes change the time zone.
    pool: "forks",
  },
});
