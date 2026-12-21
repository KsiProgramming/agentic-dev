import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

import { request, type FullConfig } from "@playwright/test";

import { ensureE2eWorkspace, STORAGE_STATE, storageState } from "./workspace";

export default async function setup(config: FullConfig) {
  const api = await request.newContext();
  const id = await ensureE2eWorkspace(api);
  const baseURL = config.projects[0]?.use.baseURL ?? "http://localhost:3000";
  mkdirSync(path.dirname(STORAGE_STATE), { recursive: true });
  writeFileSync(STORAGE_STATE, JSON.stringify(storageState(id, baseURL), null, 2));
  await api.dispose();
}
