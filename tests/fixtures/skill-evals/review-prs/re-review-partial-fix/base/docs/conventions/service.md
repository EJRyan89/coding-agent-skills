# Service conventions

The service is a set of ASP.NET Core minimal API endpoints over a data layer that calls stored procedures.

1. Endpoints validate their input and answer 400 for a value they refuse; the services behind them assume valid input.
2. Page numbers in the public API start at 1. Page `p` of size `n` starts after the first `(p - 1) * n` rows.
3. Every asynchronous method takes a `CancellationToken` and passes it to each call that accepts one.
4. Data access goes through `LoanStore`, which calls stored procedures only; no SQL text is written in C#.
5. A loan's status crosses the database boundary as its numeric code and is converted only by `LoanStatusCodes`.
6. Result columns are read by name, never by position.
