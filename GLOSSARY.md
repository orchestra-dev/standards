# Glossary

**Core**: The pure layer of a project: packages that take and return data and run no effects. It plays DDD’s `domain` layer. A core function may return an effect description, and the shell runs it.
_Avoid_: domain, model, lib
**Shell**: The imperative layer of a project: binaries and packages that perform effects and call the core. In TypeScript, the code that runs Effect.
_Avoid_: boundary, adapter
**Interfaces**: The ways a program is called.
_Avoid_: frontend (for a program interface), entry, endpoint
**Application**: The use cases built over stores. It performs no I/O.
_Avoid_: operations, service (except Effect Service)
**Infrastructure**: The stores and the mechanism they share.
_Avoid_: effects (when naming this layer), adapter, gateway
**Store**: The only module that touches its source.
_Avoid_: repository (when naming a store), gateway
**UI**: The browser layer of a TypeScript project: React packages that render views and run their effects in atoms. Like the shell, it calls the core and the core never calls it.
_Avoid_: frontend, client, view layer
**Contract**: A core definition both the shell and the UI build on: the Schemas and `HttpApi` or `Rpc` group definitions of what crosses between them.
_Avoid_: interface, DTO, API types

**View model**: The data a core function computes for a component to render, so that the component holds no logic of its own.
_Avoid_: presenter, props mapper

**Rule**: A statement code must meet, such as a ruff code or an ast-grep rule id. An exception names the rule it waives.

**Item name**: The dotted path of the named items around a finding, outermost first, such as `Store.load`. An impl's trait sits under the impl's type, as in `Config.Deserialize`, and an outer attribute or decorator belongs to the item it precedes. Rust's and TypeScript's `item` ast-grep rules find the items; Python's come from its own parser, so `unused` and the rules name a Python item alike. A finding outside every item, or from a rule that names none, is unnamed. An exception with a `names` list excuses only the findings at those item names.

**Check**: A named step that a language runs over a part, such as `lint` or `test`. It judges one or more rules.
_Avoid_: suite

**Part**: A folder that `checks.toml` declares with its language and, if it names them, the checks it runs.
**Unit**: A check applied to one subject, such as a source file or a test function.
**Key**: The identifier librarian computes for a unit and its inputs. A change to those inputs changes the key.
**Pass**: A recorded successful outcome for a unit at a particular key.

**Run** executes each selected unit that lacks an eligible outcome. A full `checks run` issues a receipt for fresh executions tied to that run, commit, index and working tree.
_Avoid_: gate, tier

**Fix**: `checks fix [PART...]` runs the fix of each check of the parts that declares one, such as `format`, with the tools and config the check runs, and records nothing.

**Verify** reads eligible passes and the receipt for the last successful full run. It fails on missing evidence. In a GitHub merge group, `checks verify --reuse-proof` checks current eligibility and runs units missing evidence, including those requiring fresh execution. Trusted retention validates the queue artifact against the landed tree before main verification.
