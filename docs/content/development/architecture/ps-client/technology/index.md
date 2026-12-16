---
title: Technology selection
description: The decisions to make, the criteria for them and the tests that settle them.
---

No technology is chosen for [ps-client](../) yet. A decision closes only when the test named for it has given evidence, not because a candidate is liked. The
candidates are described in the [exploration of a native client](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/research/ps-native-client-exploration.md).

## Decisions

| ID | Decision | Question |
| --- | --- | --- |
| TD-1 | Harness core | Build, adopt or fork the core of an agent harness? |
| TD-2 | Shell and packaging | Web technology in a desktop shell, or native? macOS comes first and web follows |
| TD-3 | Engine for local models | Which engine runs a local model, and can one engine serve desktop and web? |
| TD-4 | Browser or WASM | Must the core run in a browser, which a TypeScript harness does, or be compiled to WASM, which implies a core in another language? |
| TD-5 | Client and server topology | [Decided for authentication](#authentication-td-5), to be confirmed by SP-3 and SP-5 |

They are taken in this order:

1. TD-4, because it limits the candidates for TD-1. It is decided by argument and SP-1.
2. TD-1 and TD-5 together, with the evidence from SP-1, SP-3 and SP-5. The backend for the web client affects where the harness runs.
3. TD-2. SP-4 and SP-5 must pass inside the chosen shell.
4. TD-3, with the numbers from SP-2. Hosted models must already work by then, so this decision can come late, or be provisional, without blocking v1.

## Authentication (TD-5)

The web client uses a backend for frontend (BFF), as the IETF best practice *OAuth 2.0 for Browser-Based Applications* describes, which builds on RFC 9700. The BFF runs the OIDC flow and holds the tokens.
The browser holds only a session cookie that is `HttpOnly`, `Secure` and `SameSite`, so no script on the page can read a token.

Because only the BFF has the token, it carries all traffic to PS Service: REST, MCP and document sync. The calls have the same origin, so CORS is not needed.

The BFF is deployed beside PS Service from the same Helm chart, and also serves the static files of the client. It is built on an existing OIDC proxy, such as oauth2-proxy, not on our own code. It is not part
of PS Service, which stays a stateless resource server that works with any provider, and it is not tied to one provider. Everything is served under one
host, because the origin of the page must match the relying party of the signing passkey.

The desktop client follows RFC 8252. It logs in through the system browser, never an embedded web view, keeps its tokens in the keychain of the operating system, and calls
PS Service directly.

## Criteria

A candidate that fails a gate is out, whatever its other merits.

| Criterion | From | Type |
| --- | --- | --- |
| Has or cleanly hosts the tool loop, streaming and context management | H-1 to H-3 | Gate |
| Its provider interface accepts a local model, not only hosted APIs | H-6, [the assumption about local models](../#the-assumption-about-local-models) | Gate |
| Runs in the environment that TD-4 chooses | NFR-1 | Gate |
| Can show the two panes with live updates of artifacts | [Principles](../#principles-of-interaction), PSC-5 | Gate |
| Supports login with PKCE and a signing ceremony inside the client | PSC-9 | Gate |
| Has a compatible licence | NFR-5 | Gate |
| Can be extended with our panes and approvals without a fork | [Surfaces](../#surfaces), H-4 | Weighted |
| Maturity: how often it breaks compatibility, and how many maintain it | none | Weighted |
| Effort to reach v1 | [What v1 covers](../#what-v1-covers) | Weighted |
| Quality of a local model on the dominant work, at acceptable speed and size | SP-2 | Weighted, for TD-3 only. Hosted models must work in any case |

## Tests

| ID | Test | Informs | Passes when |
| --- | --- | --- | --- |
| SP-1 | Put the leading harness core in an empty web page, call a hosted model and run one MCP tool of PS Service end to end | TD-1, TD-4, TD-5 | A tool call works from a page in the browser, with streaming |
| SP-2 | Compare a small local model with hosted Claude on the same input: does it choose the right tool with the right arguments, does `source_ref` survive the phrasing, and how many rounds does a rubric take to reach `pass_threshold`? | TD-3 | The measured differences are small enough that the assumption about local models holds |
| SP-3 | Edit a document by hand in one session and watch another session | TD-5, PSC-5 | The change reaches the pane and the model of the other session in less than a second, without polling the whole document |
| SP-4 | Sign with a passkey inside the candidate shell, against the relying party of PS Service | TD-2, PSC-9 | The ceremony completes without leaving the client |
| SP-5 | Log in with OIDC code and PKCE from the candidate shell and from a plain web page | TD-2, TD-5, PSC-9 | Login completes in both, and the token is stored securely |
