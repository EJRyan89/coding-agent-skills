# TypeScript and JavaScript

These add to your protocol for the TypeScript and JavaScript files in your scope; they change nothing else it says. Each is a place a defect hides in these languages, with the evidence a finding needs. Report one only with that evidence.

- **Timing and ordering.** A claim that code runs before or after something else (a browser global being defined, the DOM being ready, an event having fired, a promise having settled, a module's top level having run) holds only where the caller shows it. Read the caller, the script's load order, or the `await` chain that decides it before reporting; with none of them in view, the claim is not a finding.
- **Promises.** A promise that is neither awaited, returned, nor given a rejection handler loses its error. A finding names the call and the caller that drops it. An `async` callback passed to `forEach`, `map`, or an event listener is not awaited by its caller.
- **Type escapes.** `any`, a non-null assertion (`!`), and a cast (`as`) turn off the check that would have caught a wrong value. Report one only with the value that reaches it wrong: the input, the path, and what then fails.
- **Equality and truthiness.** `==`, a truthiness test on a value that may be `0`, `""`, or `NaN`, and `||` where `??` was meant change behavior for those values. Name the value and where it comes from.
- **Mutation through shared references.** An object or array passed in, returned, or held as a default is shared. A change to it reaches every holder; name the holder that sees the change.
- **Untrusted text.** A value from a request, a URL, storage, or a message reaching `innerHTML`, `eval`, `new Function`, a shell, a file path, or a query unescaped is a finding with that path named, from the source to the sink.
- **Resources.** A listener, timer, interval, subscription, or abort controller started without the matching stop leaks when its owner is torn down. Name the owner and where it ends.
