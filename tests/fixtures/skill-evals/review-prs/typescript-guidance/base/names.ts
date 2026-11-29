/** The archive name for one night's backup. */
export function archiveName(day: Date): string {
  return `backup-${day.toISOString().slice(0, 10)}.tar.gz`;
}
