# Working in this repository

## Architecture

New code, and old code you rewrite, follows clean architecture, in the module of its context (`product/contexts.md`):

- `domain`: the rules and decisions. No files, no network, no import of the old code.
- `application`: the use cases. What they need from outside is declared as an interface (`Protocol`).
- `adapters`: only the connection to the outside world. No decisions.

Other code calls a module only through its `application`; an entry point may start its `adapters`.

A small fix of old code stays where it is. The file a task or a comment names says where the behaviour is today, not where new
code goes. When no module fits, ask.

In a review a breach of this is a `must`.
