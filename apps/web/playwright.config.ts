import { defineConfig, devices } from "@playwright/test";
import { FAKE_MICROPHONE } from "./tests/fake-microphone";

// Set E2E_BASE_URL to test a deployment that already runs in mock mode, such as the Docker one.
const DEPLOYED = process.env.E2E_BASE_URL;
const WEB = DEPLOYED ?? "http://localhost:3100";
const API = "http://localhost:8100";

/** By default, runs the real API in mock mode on its own ports and the test database. */
export default defineConfig({
  testDir: "tests",
  globalSetup: "./tests/fake-microphone.ts",
  timeout: 90_000,
  expect: { timeout: 15_000 },
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: WEB, trace: "retain-on-failure" },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        channel: process.env.PLAYWRIGHT_CHANNEL,
        launchOptions: {
          args: [
            "--use-fake-device-for-media-stream",
            "--use-fake-ui-for-media-stream",
            `--use-file-for-fake-audio-capture=${FAKE_MICROPHONE}`,
            "--autoplay-policy=no-user-gesture-required",
          ],
        },
      },
    },
  ],
  webServer: DEPLOYED ? undefined : [
    {
      command:
        ".venv/bin/alembic -x url=postgresql+psycopg://localhost:5432/samvadah_test upgrade head && " +
        ".venv/bin/uvicorn app.main:create_app --factory --port 8100",
      cwd: "../../services/api",
      url: `${API}/api/health`,
      env: {
        INFERENCE_MODE: "mock",
        DATABASE_URL: "postgresql://localhost:5432/samvadah_test",
        SECRET_KEY: "end-to-end-test-secret-key-0123456789",
        ALLOWED_ORIGINS: WEB,
        TRANSCRIPT_AUTO_SUBMIT_SECONDS: "2",
        ANSWER_SILENCE_SECONDS: "1.5",
        ANSWER_COUNTDOWN_SECONDS: "2",
      },
    },
    { command: "npx next dev --port 3100", url: WEB, env: { NEXT_PUBLIC_API_URL: API }, timeout: 60_000 },
  ],
});
