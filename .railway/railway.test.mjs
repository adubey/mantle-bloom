import assert from "node:assert/strict";
import test from "node:test";
import { preserve } from "railway/iac";
import railway from "./railway.ts";

const { resources } = railway();
const service = resources.find(resource => resource.address === "service.mantle-bloom");

test("Railway preserves operator settings, including optional overrides", () => {
  for (const name of [
    "MANTLE_BLOOM_GITHUB_CLIENT_ID",
    "MANTLE_BLOOM_GITHUB_CLIENT_SECRET",
    "MANTLE_BLOOM_GITHUB_OWNER_ID",
    "MANTLE_BLOOM_GOOGLE_CLIENT_ID",
    "MANTLE_BLOOM_GOOGLE_CLIENT_SECRET",
    "MANTLE_BLOOM_MICROSOFT_CLIENT_ID",
    "MANTLE_BLOOM_MICROSOFT_CLIENT_SECRET",
    "MANTLE_BLOOM_SESSION_SECRET",
    "MANTLE_BLOOM_PUBLIC_URL",
    "POLAR_ACCESS_TOKEN",
    "POLAR_WEBHOOK_SECRET",
    "POLAR_PRODUCT_ID",
    "POLAR_ENVIRONMENT",
    "MANTLE_BLOOM_EMAIL_FROM",
    "RESEND_API_KEY",
    "RAILPACK_SHELL_SCRIPT",
    "MANTLE_BLOOM_MAX_WORLDS",
    "MANTLE_BLOOM_IDLE_SECONDS",
    "MANTLE_BLOOM_LESSON_DIR",
  ]) {
    assert.deepEqual(service.variables[name], preserve(), name);
  }
});

test("accounts and world checkpoints stay on the existing Railway volume", () => {
  assert.deepEqual(service.variables.MANTLE_BLOOM_USER_DB_PATH, {
    type: "literal",
    value: "/data/users.db",
  });
  assert.deepEqual(Object.keys(service.volumeAttachments), ["mantle-bloom-volume"]);
  const attachment = service.volumeAttachments["mantle-bloom-volume"];
  assert.equal(attachment.volume, "volume.mantle-bloom-volume");
  assert.equal(attachment.mountPath, "/data");
  // Railway plans to clear both fields if the existing volume is declared by name alone (#1025).
  const volume = resources.find(resource => resource.address === attachment.volume);
  assert.equal(volume.config.region, "iad");
  assert.equal(volume.config.sizeMB, 500);
});
