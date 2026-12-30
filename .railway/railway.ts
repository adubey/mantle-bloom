// The hosted mantle-bloom (#376): one Railway service built from the root Dockerfile, serving
// the frontend and the API from one origin, with a volume for the world checkpoint.
// Run `railway config plan` from the repo root. Check docs/hosting.md before applying (#1025).
import { defineRailway, github, preserve, project, service, volume } from "railway/iac";

// checkpoint.py finds the volume through RAILWAY_VOLUME_MOUNT_PATH, which Railway sets to this.
const CHECKPOINT_MOUNT = "/data";

export default defineRailway(() => {
  // Match the existing /data volume. Omitting its region or size plans a destructive change (#1025).
  const checkpoint = volume("mantle-bloom-volume", { region: "iad", sizeMB: 500 });

  const app = service("mantle-bloom", {
    source: github("adubey/mantle-bloom", { branch: "main" }),
    build: { dockerfilePath: "Dockerfile" },
    deploy: {
      // The world lives in one process's memory and its checkpoint on one volume, which
      // Railway can't attach to more than one replica anyway.
      numReplicas: 1,
      // The app retires its simulation worker on idle and keeps the public snapshot
      // available. Platform sleep would also stop a local-only Play session.
      sleepApplication: false,
      restartPolicyType: "ON_FAILURE",
      limitOverride: { containers: { cpu: 6, memoryBytes: 10_000_000_000 } },
    },
    volumeMounts: { [CHECKPOINT_MOUNT]: checkpoint },
    // Secrets are set with `railway variables --set` (docs/hosting.md), never in this file.
    env: {
      // SQLite creates an empty database if the filename changes, losing ownership links (#1025).
      MANTLE_BLOOM_USER_DB_PATH: `${CHECKPOINT_MOUNT}/users.db`,
      MANTLE_BLOOM_GITHUB_CLIENT_ID: preserve(),
      MANTLE_BLOOM_GITHUB_CLIENT_SECRET: preserve(),
      MANTLE_BLOOM_GITHUB_OWNER_ID: preserve(),
      MANTLE_BLOOM_GOOGLE_CLIENT_ID: preserve(),
      MANTLE_BLOOM_GOOGLE_CLIENT_SECRET: preserve(),
      MANTLE_BLOOM_MICROSOFT_CLIENT_ID: preserve(),
      MANTLE_BLOOM_MICROSOFT_CLIENT_SECRET: preserve(),
      POLAR_ACCESS_TOKEN: preserve(),
      POLAR_WEBHOOK_SECRET: preserve(),
      POLAR_PRODUCT_ID: preserve(),
      POLAR_ENVIRONMENT: preserve(),
      MANTLE_BLOOM_SESSION_SECRET: preserve(),
      MANTLE_BLOOM_PUBLIC_URL: preserve(),
      MANTLE_BLOOM_EMAIL_FROM: preserve(),
      RESEND_API_KEY: preserve(),
      RAILPACK_SHELL_SCRIPT: preserve(),
      // Keep application defaults unless the operator has set an override.
      MANTLE_BLOOM_MAX_WORLDS: preserve(),
      MANTLE_BLOOM_IDLE_SECONDS: preserve(),
      MANTLE_BLOOM_LESSON_DIR: preserve(),
    },
  });

  return project("mantle-bloom", { resources: [app, checkpoint] });
});
