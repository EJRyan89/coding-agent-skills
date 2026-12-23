# Client conventions

The browser client is TypeScript and talks to the service only through `request` in `client/src/api.ts`.

1. Every promise is awaited, returned, or ended with a `.catch` that reports the error.
2. Query parameter names match the service's, which are camelCase.
3. Responses are typed with the interfaces in `client/src/loans.ts`, never `any`.
