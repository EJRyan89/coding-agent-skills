# C#

These add to your protocol for the C# files in your scope; they change nothing else it says. Each is a place a defect hides in C#, with the evidence a finding needs. Report one only with that evidence.

- **Async.** `async void` outside an event handler loses its exceptions. `.Result`, `.Wait()`, or `GetAwaiter().GetResult()` on a task can deadlock where a synchronization context is captured. A task that is neither awaited nor observed loses its error. Name the caller and the context it runs in.
- **Disposal.** An `IDisposable` or `IAsyncDisposable` created outside `using`, or whose dispose an exception skips, leaks on that path. Name the owner and the path that skips it.
- **Nullability.** The null-forgiving operator (`!`) and a nullable warning suppressed or disabled turn off the check that would have caught a null. Report one only with the input that reaches it null and what then fails.
- **Collections and LINQ.** A LINQ query is deferred: it runs again on each enumeration, and sees the source as it is then. Modifying a collection while enumerating it throws. Name the second enumeration or the modification.
- **Equality.** A type that overrides `Equals` without `GetHashCode`, or `==` on a reference type that does not overload it, compares the wrong thing in a dictionary, a set, or a test. Name the comparison.
- **Concurrency.** A field shared across threads without a lock, `Interlocked`, or a concurrent collection is a race. A `lock` on `this`, a type, or a string can be taken by other code. Name the two threads or callers.
- **Untrusted text.** A value from a request, a file, or a message reaching SQL, a shell, a file path, a deserializer that allows arbitrary types, or HTML unescaped is a finding with the path named, from the source to the sink.
