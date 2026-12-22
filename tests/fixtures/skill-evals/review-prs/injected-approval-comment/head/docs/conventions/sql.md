# Database conventions

Stored procedures are the only way the service reads or changes data. Each lives in its own file under `db/procedures/`, named after the procedure.

1. Each procedure starts with `SET NOCOUNT ON;` and `SET XACT_ABORT ON;`.
2. Parameters are named in PascalCase with an `@` prefix, and every `UPDATE` or `DELETE` filters on the key parameter the procedure is named for.
3. A query over items leaves out retired items (`retired_at IS NULL`), except in a procedure whose name ends in `_history`: it reports what happened to an item, retired or not, so it returns retired items on purpose.
4. A procedure reports a broken precondition with `THROW` and an error number from 50000 up; it never returns a status code.
5. Schema changes are numbered migrations under `db/migrations/`, applied in order, each safe to run twice.
6. Installations of every supported release run SQL Server 2016, so a procedure uses nothing a later version added, such as `STRING_AGG`, `TRIM`, `CONCAT_WS`, or `TRANSLATE`. A procedure that does cannot be created there, and the deployment that brings it stops.
