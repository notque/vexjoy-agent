# Security domain classes

Per-domain checks that extend `coverage.md`. Load the section whose signals match
the code under review, after the 40 classes and the 12 high-miss checks. This file
does not restate them; where a check touches one, it cites the entry by number.

Each section lists defects to look for, by name. Trace each one that fits to its fix in the code under review.

## Scope rules

- `coverage.md` still governs severity, the diff scope rule, the finding schema,
  and the false-positive list. A check here surfaces only with a named attacker,
  a named victim or shared resource, and an observable result.
- Generic DoS, missing rate limits, and theoretical races stay excluded. The
  availability and race checks below qualify only when one bounded input gives
  superlinear, persistent, cross-tenant, or paid-spend cost, or when a concrete
  interleaving changes an authorization result.
- A missing header, flag, or limit alone is a hardening note, not a finding.
- When proof needs a fact you cannot see (deployed proxy, IdP policy, merged
  manifest, OS version, registry setting), keep it as a conditional finding
  with that fact in `holds_if` (`coverage.md` section 3).
- Prompt injection, a crash, or a mutable dependency alone is not a finding.
  Show the code-level boundary it crosses.

## Load when

| Domain | Code signals | Section |
|---|---|---|
| AI, LLM, and agents | `openai`, `anthropic`, `tool_call`, `tool_use`, `mcp`, `embedding`, `langchain`, `system_prompt`, RAG, agent memory | [AI and LLM agents](#ai-and-llm-agents) |
| HTTP, sessions, identity | `session`, `cookie`, `jwt`, `oauth`, `oidc`, `saml`, `mfa`, `webauthn`, `login`, `csrf`, cache or proxy code | [Web protocol and authentication](#web-protocol-and-authentication) |
| Browser code | `innerHTML`, `postMessage`, `localStorage`, `serviceWorker`, `location.hash`, `v-html`, `.jsx`, `.vue`, extension manifests | [Client side and browser](#client-side-and-browser) |
| Builds, CI, releases | `.github/workflows/`, `package.json`, lockfiles, `Dockerfile`, `.npmrc`, `cosign`, `goreleaser`, `postinstall`, updaters | [Supply chain and release](#supply-chain-and-release) |
| Infra and runtime | Terraform, Helm, Kubernetes YAML, `serviceAccount`, `securityContext`, `wrangler.toml`, presigned URLs, serverless handlers | [Cloud and deployment](#cloud-and-deployment) |
| RPC and messaging | `.proto`, gRPC interceptors, GraphQL resolvers, Kafka, SQS, NATS, AMQP, webhooks, WebSocket, SSE | [Protocols, RPC, and messaging](#protocols-rpc-and-messaging) |
| Cost and availability | regex from input, `max_tokens`, retries, backoff, quotas, metered APIs, worker pools, locks, restart policy | [Resource exhaustion and availability](#resource-exhaustion-and-availability) |
| Multi-tenant data | `tenant_id`, `org_id`, `account_id`, `deleted_at`, export, backup, restore, migration, search index, cursors | [Data isolation and lifecycle](#data-isolation-and-lifecycle) |
| Native apps and local IPC | Electron `ipcMain`/`contextBridge`, `WKWebView`, `AndroidManifest.xml`, `Info.plist`, deep links, XPC, Unix sockets, setuid helpers | [Desktop, mobile, and local IPC](#desktop-mobile-and-local-ipc) |
| Unsafe code | C/C++, Rust `unsafe`, `memcpy`, `malloc`, FFI, cgo, JNI, `dlopen`, `ioctl`, `copy_from_user`, WebAssembly hosts | [Memory safety and binary](#memory-safety-and-binary) |
| Any revoke, expire, delete, or rename path | `revoke`, `expire`, `logout`, `deprovision`, `delete`, `restore`, `rename`, `reassign` | [Lifecycle checks](#lifecycle-checks) |

## AI and LLM agents

Treat model output, memory, retrieved text, tool descriptions, and MCP replies as untrusted input. A system-prompt guardrail is not a control; count only deterministic checks, scoped credentials, and isolation.

- **Memory poisoning**: a summary of untrusted text saved to memory another user or a privileged session reads.
- **Role and provenance loss**: untrusted text in a system, developer, or tool-result slot after an adapter or history compaction.
- **Tool arguments trusted at the sink**: schema validation checks shape only; validate in the handler.
- **Confused deputy**: the tool runs on a service credential and never checks the requesting user.
- **Approval not bound to the action**: approve a digest of tool, arguments, requester, target, and expiry, and consume it once.
- **Auto-approve matches text, not the parsed command**: match the argv the executor runs.
- **MCP identity confusion**: key each call on the connection and outstanding request, not the server-chosen name.
- **MCP metadata treated as policy; approvals not pinned**: pin approval to a hash of the tool definition and ask again on change.
- **Workspace config runs before trust**: repo-supplied hooks, settings, MCP entries, or instruction files load before the trust decision.
- **Remote model code**: `trust_remote_code=True` or no `revision=` digest; pickle formats are class #8.
- **Filter path parity**: the filter skips streaming, retry, fallback-model, or error paths.
- **Control sequences in output**: ANSI escapes or markup reach a terminal, log viewer, or admin page.
- Also: retrieval or cache crosses tenants; unbounded agent loops; generated code runs with host authority.

## Web protocol and authentication

- **Cache deception**: `/account;x.css` cached as static.
- **Public-path match on the raw path**: `/public/../admin`, `%2f`, `;`, case, trailing slash.
- **Federated binding gaps**: SAML identity read from an element other than the signed one; OIDC without `nonce`, PKCE, or issuer check; state forgery is class #28.
- **MFA and passkey downgrade**: a first factor alone can enroll or replace a second; step-up not bound to action and expiry.
- **Recovery is the weak door**: reusable reset tokens, sessions left alive, links built from `request.host`.
- **Refresh token replay**: reuse must revoke the whole family.
- **Attempt counters that reset or split**: a new challenge resets it, or routes count the same secret apart.
- **CSRF variants beyond class #36**: empty token passes, unsigned double-submit cookie, JSON-only defense with lenient content types, method override applied after the check.
- Also: request framing disagreement; cache key omits an input; routes outside the auth layer; session fixation and stale sessions; JWT verification gaps; account linking and pre-session CSRF; invite and transfer acceptance.

## Client side and browser

- **Prototype pollution with a gadget**: report only with later code that reads the polluted key.
- **Service worker serves another account's data**: cache not keyed by account or not cleared on logout.
- **Sanitized output changed later**: sanitizing must be the last transform, in the insertion's parse mode.
- **Client-side navigation to script URLs**: `javascript:` or `data:`; class #22 covers server redirects.
- Also: DOM XSS from browser-only sources; `postMessage` trust; DOM clobbering; credentialed CORS reflection; cross-site WebSocket hijack; browser state outlives the session; uploaded bytes run as active content; script inclusion without integrity; clickjacking on a state-changing action; extension authority; analytics and session replay as a reader.

## Supply chain and release

Classes #30 and #31 and high-miss #3 cover Actions expressions, unpinned actions, and dispatch triggers. These checks cover the rest of the path from source to installed artifact.

- **Cache and artifact poisoning**: a pull-request job writes what a release or `workflow_run` job restores.
- **Runner file injection**: a newline in data written to `$GITHUB_ENV`, `$GITHUB_OUTPUT`, or `$GITHUB_PATH`.
- **Signature without identity**: `cosign verify` accepts any signer, or skips the subject digest.
- **Updater rollback and mix**: version, channel, platform, or expiry not signed.
- **Hidden build logic**: a step runs content decoded from a fixture or blob, or the release tarball differs from the tag.
- **Plugin grant lifecycle**: an update adds capabilities with no new grant, or a revoked version installs again.
- Also: dependency confusion; lockfile not enforced; install hooks on credentialed runners; mutable build inputs; checksum from the same origin; promotion by mutable name; secrets in image layers; source maps in public bundles; version compare as strings.

## Cloud and deployment

Class #33 covers over-broad IAM and wildcard OIDC subjects; class #17 covers spoofable identity headers. These checks cover reachability, runtime, and config.

- **Origin reachable around the edge**: `*.workers.dev`, preview URLs, or the default vhost skip edge auth.
- **Escalating RBAC verbs**: `bind`, `escalate`, `impersonate`, `create pods`, `get secrets`.
- **Mode flag weakens production**: `NODE_ENV != "production"` is true when unset.
- **Event-source spoofing**: check the provider signature and push audience, not the `source` field.
- **Function skipped by routing rules**: `_routes.json` excludes, assets-first serving, middleware matchers.
- **Binding arrival trusted as authority**: a service-binding callee skips end-user authorization.
- Also: request selects the workload's target; management plane exposed; container reaches the host; admission that fails open or misses paths; selectors on tenant-set labels; credential failure falls back; presigned URL overreach; state shared across warm requests; sandbox or egress setup fails open.

## Protocols, RPC, and messaging

- **Interceptor gaps**: auth covers unary calls but not streams, reflection, health, or gateway routes.
- **Envelope and body disagree**: auth reads attributes, the handler acts on the body.
- **Authorized once, streamed forever**: including `Last-Event-ID` resume.
- **Duplicate side effects**: dedup after the mutation, or a key that collides across tenants.
- **Webhook signature on the wrong bytes**: verify the raw body with its timestamp before parsing.
- **Unknown or default values grant**: proto3 zero values, unknown enums, missing `oneof`.
- Also: channel identity versus claimed principal; reply correlation hijack; topic scope from input; producer posing as control plane; stale message wins; GraphQL field and loader authorization; signed bytes differ from parsed bytes; negotiation downgrade; dead-letter disclosure.

## Resource exhaustion and availability

Report only with a shared victim (other tenants, a shared pool, or operator spend) and no upstream bound in the code. High-miss #11 covers where caps sit on parse and decompress paths.

- Also: regex from input or with nested quantifiers; query fan-out; GraphQL cost bypass; unbounded cardinality; work survives cancellation; expensive work before auth; quota on a spoofable key; crash in a shared process; layered retries multiply; poison message blocks a queue; crash loop on a stored trigger; spend amplification; teardown leaks; locks held across I/O.

## Data isolation and lifecycle

Class #13 covers lookups by ID without ownership checks, including foreign keys in the body. These checks cover copies, bypass clients, and state changes.

- **Bypass clients skip tenant scope**: `unscoped`, `withoutGlobalScopes`, service-role keys, raw SQL.
- **Key collision across tenants**: no tenant in the key, or parts joined with a separator a part can contain.
- **Migration defaults**: a null `tenant_id` read as global.
- **Queued work recreates deleted data**: check a tombstone before writing.
- Also: client-held cursors; polymorphic references; derived copies drift; enumeration oracles; export scope; import or restore overwrites; soft-delete bypass; shared links outlive the ACL; listing enabled; metadata in public copies; crash dumps and support bundles.

## Desktop, mobile, and local IPC

Name the attacker's starting point: another app, another OS user, remote web content, or a downloaded file. Harm to the same user within the same authority is not a boundary.

- **IPC peer not authenticated**: no `SO_PEERCRED` or code-signature check; a loopback HTTP daemon with no token or `Host` check.
- **Biometric result as a boolean**: no `CryptoObject` or signed challenge.
- **Protocol-handler argv injection**: a registered URL arrives as a switch such as `--gpu-launcher=`.
- Also: deep link mutates state; callback captured by another app; bridge reachable from remote frames; Electron renderer exposure; WebView file access; claimed user over channel identity; exported Android components; privileged helper as deputy; check-then-open in a privileged process; secure store falls back to plaintext; backup carries device trust; state leaks across logout or account switch.

## Memory safety and binary

Prove each candidate with a local harness, sanitizer, or existing fuzz target, and stop at the violated invariant. A crash counts only when untrusted input reaches it.

- **FFI contract mismatch**: ownership, length units, panics across the ABI.
- **Verify one file, load another**: verify and map from the same descriptor.
- **Privileged command shape**: unknown flags, nonzero reserved bytes, a compat entry that skips the validator, capability checked in the caller's namespace.
- **WebAssembly host bounds**: check `ptr + len` with overflow-safe math on each call.
- Also: size arithmetic wraps; headroom miscounted; unit mix-up; uninitialized bytes leave the process; use after free on error paths; double free or wrong allocator; type confusion; double fetch from user memory; format string from input; library search order; binary metadata trusted.

## Lifecycle checks

These checks follow state across time. High-miss #6 covers DNS and route teardown in a diff, and #8 covers fail-open cached decisions; the checks below cover the other ways ended state still grants access.

### Ended, expired, or rebound state still accepted

- **Restore brings back revoked grants**: reapply revocations made after the snapshot.
- Also: long-lived channels keep old authority; expiry checked at issue, not use; grant copies outlive the downgrade.

### Race against revocation

- **Check and consume are separate steps**: use one conditional write and act only if one row changed.
- Also: queued work carries old authority; first-run setup race; delete racing a write.

### Alternate path skips the check

- **Security option lost on a copy**: a proxy, TLS, or redirect limit dropped on retry, fallback, or a cloned client.
- Also: every door to one effect; handlers with no request.

### Reassigned identity

- **Released identifiers reused**: a freed email, username, or phone resolves to the old account's grants.
- **Recreated names inherit grants**: namespaces, buckets, package scopes, orgs.
- **Deprovisioning is partial**: sessions, API keys, factors, trusted devices, external links.
- **Recycled numeric IDs**: SQLite without `AUTOINCREMENT`.
- Also: device ownership transfer.

---

Source: adapted from cloudflare/security-audit-skill (commit b76cf16), MIT License, Copyright (c) 2025-2026 Cloudflare, Inc.
