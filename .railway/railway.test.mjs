import assert from "node:assert/strict";
import test from "node:test";
import { preserve } from "railway/iac";
import railway from "./railway.ts";

const service = railway().resources.find(resource => resource.address === "service.mantle-bloom");

test("Railway preserves Google sign-in and Polar billing settings", () => {
  for (const name of [
    "MANTLE_BLOOM_GOOGLE_CLIENT_ID",
    "MANTLE_BLOOM_GOOGLE_CLIENT_SECRET",
    "POLAR_ACCESS_TOKEN",
    "POLAR_WEBHOOK_SECRET",
    "POLAR_PRODUCT_ID",
    "POLAR_ENVIRONMENT",
  ]) {
    assert.deepEqual(service.variables[name], preserve(), name);
  }
});

test("accounts and world checkpoints share the declared persistent volume", () => {
  assert.deepEqual(service.variables.MANTLE_BLOOM_USER_DB_PATH, {
    type: "literal",
    value: "/data/database.db",
  });
  assert.equal(service.deploy.requiredMountPath, "/data");
  const attachment = service.volumeAttachments["mantle-bloom-checkpoint"];
  assert.equal(attachment.volume, "volume.mantle-bloom-checkpoint");
  assert.equal(attachment.mountPath, "/data");
});
