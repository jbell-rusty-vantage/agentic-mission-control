# Architecture

## 3. Language

<a id="s3-rulings"></a>
### 3.3 The six rulings

**R-B. The call context's type and its builder are this specification's.**
- What the texts say: "Every act records its subject, its actor chain with each actor's kind, and the authority that let it through" (SD-136); a command is accepted once by its request id (SD-43). 03 asked 01, 04 and 22 for the context's shape (O-03-24). No text gives it one owner.
- Ruling: 01 owns the type and the Request verifier, which builds it from the verified credential and the principal
  row ([7.2](#s7-types), [7.5](#s7-verifier)). 22 owns what `authority` holds; 04 owns the principal row.
- Reason: every specification consumes the context from build step 2, so it needs one owner at build step 1.
- Ids: SD-136; SD-150; SD-43; SD-135; O-03-24.

## 18. Tests and acceptance

<a id="s18-acceptance"></a>
### 18.3 The acceptance list

**AC-5. No credential, on each surface.**

1. `POST /v1/reads/show_status` with no `Authorization` header.
2. `POST /mcp` with no `Authorization` header: a request that lists the tools, then a call of `show_status`.
3. `missionctl show_status --json` with a home that holds no `missionctl` profile.

Passes when each result is an envelope with a request id and one refusal `UNAUTHENTICATED`, of kind
`needs_person`, `retry_safe` false, `see` `refusal:UNAUTHENTICATED`, whose `what` begins with the name of what was
called (`show_status`, `tools/list`, `missionctl`); the API and `/mcp` answer 401, and `/mcp` answers on the
transport and not as a tool result; and `missionctl` exits 3. Proves R-01-51, R-01-55, R-01-58, R-01-59,
R-01-60.
