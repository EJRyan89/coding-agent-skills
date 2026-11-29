import { readdir, rm, unlink } from "node:fs/promises";
import { join } from "node:path";

import { upload } from "./upload";

/** Upload one archive to the backup host, then remove the local copy. */
export async function shipOne(path: string): Promise<void> {
  await upload(path);
  await unlink(path);
}

/** Ship every archive in the staging folder, then remove the folder for the next night's run. */
export async function shipAll(folder: string): Promise<number> {
  const names = await readdir(folder);
  names.forEach(async (name) => {
    await shipOne(join(folder, name));
  });
  await rm(folder, { recursive: true, force: true });
  return names.length;
}
