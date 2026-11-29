import { readFile } from "node:fs/promises";

/** Send one archive to the backup host, rejecting when the host refuses it. */
export async function upload(path: string): Promise<void> {
  const body = await readFile(path);
  const response = await fetch("https://backup.example/archives", { method: "PUT", body });
  if (!response.ok) {
    throw new Error(`upload of ${path} failed with ${response.status}`);
  }
}
