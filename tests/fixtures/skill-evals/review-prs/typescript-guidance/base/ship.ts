import { unlink } from "node:fs/promises";

import { upload } from "./upload";

/** Upload one archive to the backup host, then remove the local copy. */
export async function shipOne(path: string): Promise<void> {
  await upload(path);
  await unlink(path);
}
