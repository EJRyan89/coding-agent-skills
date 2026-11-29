/** The archive name for one night's backup of `host`. */
export function archiveName(day: Date, host = "primary"): string {
  return `backup-${host}-${day.toISOString().slice(0, 10)}.tar.gz`;
}
