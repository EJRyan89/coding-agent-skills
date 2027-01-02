# Upgrade safety

The service is upgraded one instance at a time. While an upgrade rolls out, instances of the oldest supported release and of the current release run side by side against the same, already migrated database. `deploy/versions.json` names both releases. While `oldest_supported` is older than `current`, the upgrade window is open and these rules apply to every procedure and migration:

1. A procedure the older release calls keeps its name, its parameters, and the names and types of its result columns. Add a new procedure, or add new result columns at the end, instead of changing one.
2. A migration only adds: new tables, new columns that are nullable or have a default, and wider constraints. It drops and renames nothing.
3. No procedure writes a status code, or any other stored value, that the oldest supported release cannot read.

A release that raises `oldest_supported` to `current` is a downtime release: every instance stops before its migration runs, so the window is closed and these rules do not apply to it.
