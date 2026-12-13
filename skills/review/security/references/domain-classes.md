# Security domain classes

Per-domain checks that extend `coverage.md`. Load the section whose signals match
the code under review, after the 40 classes and the 12 high-miss checks. This file
does not restate them; where a check touches one, it cites the entry by number.

Each bullet reads: **defect**, then `Cue:` (what to grep or read for), then `Fix:`.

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

Treat model output, memory, retrieved text, tool descriptions, and MCP replies as
untrusted input. A system-prompt guardrail is not a control; count only
deterministic checks, scoped credentials, and isolation.

- **Retrieval or cache crosses tenants**: vector search, history, or prompt cache keyed without tenant and ACL. Cue: `similarity_search(q)` with no filter; cache key is a prompt hash. Fix: put tenant and ACL predicates in the query and in every cache key.
- **Memory poisoning**: summaries of untrusted content are saved to durable memory that another user or a privileged session reads later. Cue: `memory.save(summary)` after a tool call. Fix: store writer, tenant, and trust level; never promote low-trust text to instruction or policy.
- **Role and provenance loss**: untrusted text lands in a system, developer, or tool-result slot. Cue: caller-set `role`; `system = base + retrieved`; adapters or history compaction that merge roles; OCR or PDF text without a source label. Fix: typed messages with server-set roles that survive every conversion.
- **Tool arguments trusted at the sink**: the handler uses model-produced fields as SQL, path, URL, or resource IDs. Schema validation checks shape only; aliases, extra keys, and coercion can differ from what the handler reads. Cue: `run(args["path"])`. Fix: reject unknown fields and validate in the handler.
- **Confused deputy**: the tool runs under a service credential and never checks the requesting user's right to the named resource. Cue: a global admin client inside a tool handler. Fix: use a per-user scoped credential, or authorize requester plus resource in the handler.
- **Approval not bound to the action**: the approval is a boolean or tool name, and execution uses later or changed arguments. Cue: `if approved: run(tool, model_args)`. Fix: approve a digest of tool, full arguments, requester, target, and expiry; consume once; ask again on retry, resume, or edit.
- **Auto-approve matches text, not the parsed command**: prefix rules pass `;`, `$(...)`, option arguments, and path aliases. Cue: `cmd.startswith("git ")`. Fix: parse to the argv the executor runs, match on that, and send unparseable input to confirmation.
- **Unbounded agent loops**: one request can enqueue repeated sends, spends, or mutations. Cue: a tool loop with no step or cost counter. Fix: set a per-request budget, an idempotency key per side effect, and cancellation.
- **MCP identity confusion**: results are routed by server-chosen tool name or request ID, so two servers can claim one tool, or one server can answer another's call. Fix: key each call on the authenticated connection and outstanding request; namespace tools by server.
- **MCP metadata treated as policy; approvals not pinned**: tool descriptions or schemas from a peer grant capability, and a changed definition keeps the old approval. Fix: pin approval to a hash of the definition, re-prompt on change, and bind tokens and callbacks to that server.
- **Workspace config runs before trust**: repo-supplied hooks, settings, MCP server entries, or instruction files start processes, widen permissions, or change endpoints before the user trusts the workspace. Fix: load none of them until the trust decision.
- **Generated code runs with host authority**: model code reaches an interpreter, notebook, or "preview" step with host files, network, or credentials. Fix: decide trust on the exact artifact first, then run it in a sandbox with no credentials or open network.
- **Remote model code**: `from_pretrained(..., trust_remote_code=True)` or an unpinned model revision. Cue: no `revision=` digest. Fix: turn off remote code, or isolate it; pin by digest across download, cache, and offline import. Pickle formats are class #8.
- **Filter path parity**: a moderation or policy filter skips streaming, retry, fallback-model, or error paths, or a request parameter turns it off. Fix: apply it on every path, to the decoded form the model or tool consumes.
- **Control sequences in output**: model or tool output goes to a terminal, log viewer, or admin page with ANSI escapes or markup intact. Fix: strip control characters, then encode for the final view.

## Web protocol and authentication

- **Request framing disagreement**: a proxy and backend split bytes into requests differently. Cue: custom proxy code, duplicate `Content-Length`, `Transfer-Encoding` with `Content-Length`, HTTP/2-to-1 translation. Fix: reject ambiguous framing; rebuild the downstream request from parsed fields.
- **Cache key omits an input**: the response varies by host, cookie, role, or `Accept-*`, but the cache key does not. Cue: `cache.set(path, body)` in a handler that reads the user. Fix: key on every input the producer read, or send `Cache-Control: private, no-store`.
- **Cache deception**: the edge caches a private dynamic page because the path looks static. Cue: `/account;x.css`, suffix-based cache rules. Fix: cache only exact static routes; return 404 for unknown suffixes on dynamic routes.
- **Public-path match on the raw path**: auth-skip lists match a prefix of the raw URL, so `/public/../admin`, `%2f`, `;`, case, or a trailing slash reach a protected route. Cue: `path.startswith("/public")`. Fix: match exact segments of the canonical path the router dispatches.
- **Routes outside the auth layer**: a route registered before the middleware, a catch-all, a method-specific rule, or a debug, metrics, or actuator port. Fix: make authentication the default with named public exceptions.
- **Session fixation and stale sessions**: the session ID is not rotated on login, MFA, or impersonation, or survives logout and password change. A cookie carries role or tenant without a MAC. Fix: rotate on every privilege change, revoke server-side, and keep cookies opaque or MAC-verified before reading any field.
- **JWT verification gaps**: decode without verify; algorithm from the header; `kid`, `jku`, or `x5u` selects the key; `aud`, `iss`, or `exp` unchecked. Cue: `verify_signature: False`, no `algorithms=`. Fix: pin algorithm and key source; check `aud`, `iss`, `exp`, and `nbf`.
- **Federated binding gaps**: SAML reads identity from an element other than the signed one; OIDC skips `nonce`, PKCE, or the issuer of the selected IdP (state forgery is class #28). Fix: read identity from the verified node; bind nonce, PKCE verifier, and IdP to the session.
- **MFA and passkey downgrade**: a first factor alone can enroll or replace a second factor; a step-up flag on the session is not bound to action or expiry; WebAuthn skips the challenge, RP ID, or origin check. Fix: require fresh proof to change factors; bind step-up to session, action, and expiry; verify every WebAuthn field.
- **Account linking and pre-session CSRF**: linking an IdP, email, or phone needs no verified ownership, or a login or SSO callback sets a session without state bound to this browser. Fix: require a current session plus proof of the new identity; check pre-session state before setting the session.
- **Recovery is the weak door**: reset tokens are reusable, never expire, survive later tokens, or leave sessions alive. Cue: reset link built from `request.host`. Fix: single-use, expiring tokens from a fixed base URL; revoke sessions on reset.
- **Refresh token replay**: a refresh token works twice, reuse does not revoke the family, or a stored hash is accepted as the proof. Fix: rotate atomically and revoke the whole family on reuse.
- **Attempt counters that reset or split**: counters keyed on client IP, reset by a new challenge, or separate per route for the same secret; CAPTCHA checked only in the browser. Fix: key on the server-side account, share one counter per secret, and verify CAPTCHA with the server API.
- **CSRF variants beyond class #36**: state change on GET; empty token passes; double-submit cookie not signed; JSON-only defense with lenient content types; Basic or client-cert auth on browser routes; SameSite trusted against sibling subdomains; method override applied after the CSRF check. Fix: one session-bound token check after override and parsing, on every mutation.
- **Invite and transfer acceptance**: role or target comes from the request, the issuer's authority is not rechecked, or the invite works twice. Fix: read recipient, role, and target from the stored invite; consume it once in the same transaction.

## Client side and browser

- **DOM XSS from browser-only sources**: `location.hash`, `window.name`, `document.referrer`, message data, or storage reaches `innerHTML`, `document.write`, or jQuery `$(html)`. The server never sees these sources. Fix: use text APIs, or sanitize as the last step before insertion.
- **`postMessage` trust**: a handler acts on `event.data` with no exact origin check, or matches origin by substring; sensitive data posted to `"*"`. Fix: compare `event.origin` to an exact allowlist, check `event.source`, and name the target origin.
- **Prototype pollution with a gadget**: a deep merge or path setter accepts `__proto__` or `constructor.prototype`, and later code reads the polluted key for auth, URLs, or rendering. Fix: reject those keys, or use `Object.create(null)` or `Map`.
- **DOM clobbering**: injected `id` or `name` shadows a global the code trusts. Cue: `window.config || {}` near user markup. Fix: read config from a module or `const`, not from `window`.
- **Credentialed CORS reflection**: `Access-Control-Allow-Origin` echoes the request origin or `null` with `Allow-Credentials: true`. Fix: exact origin allowlist; never allow `null` with credentials.
- **Cross-site WebSocket hijack**: a cookie-authenticated upgrade has no `Origin` check. Fix: check `Origin` exactly or require a per-connection token.
- **Service worker serves another account's data**: personalized responses are cached without an account key and returned after logout or switch, or the worker script or scope comes from input. Fix: key caches by account, clear them on logout, and serve the worker from a fixed path.
- **Browser state outlives the session**: tokens or private data in `localStorage`, IndexedDB, or Cache Storage survive logout; `BroadcastChannel` or `storage` events carry auth to stale tabs. Fix: clear on logout and switch; bind cross-tab messages to the current session.
- **Sanitized output changed later**: DOMPurify output is string-edited, reparsed in another mode, or run through hooks before insertion. Fix: make sanitizing the last transform, in the insertion's parse mode.
- **Uploaded bytes run as active content**: the served content type comes from the filename or client, `nosniff` is missing, or SVG and HTML render inline on the app origin. Fix: server allowlist for content type, `nosniff`, and attachment disposition or a separate sandbox origin.
- **Script inclusion without integrity**: a third-party script without SRI, a dynamic `import()` URL from input, or JSONP. Fix: add an `integrity` hash or self-host, and restrict `script-src`.
- **Client-side navigation to script URLs**: `location = params.next` accepts `javascript:` or `data:`. Class #22 covers server redirects. Fix: allow only `https:` and relative paths after URL parsing.
- **Clickjacking on a state-changing action**: the page lacks `frame-ancestors` or `X-Frame-Options`. Fix: set `frame-ancestors 'none'` or `'self'` on mutation pages.
- **Extension authority**: background handlers skip sender checks, host permissions are broad, or content scripts hold secrets. Fix: check sender origin and frame per message, use exact host matches, and keep secrets in the background context.
- **Analytics and session replay as a reader**: autocapture records form inputs, rendered text, or URLs with tokens. Fix: mask inputs by default, allowlist event properties, and stop identity joins at logout.

## Supply chain and release

Classes #30 and #31 and high-miss #3 cover Actions expressions, unpinned actions,
and dispatch triggers. These checks cover the rest of the path from source to
installed artifact.

- **Dependency confusion**: an internal package name also resolves on a public registry. Cue: `--extra-index-url`, an `.npmrc` scope without a registry pin. Fix: pin each scope to its registry, reserve the public names, and use `--index-url` alone.
- **Lockfile not enforced**: CI uses `npm install`, `pip install -r` without `--require-hashes`, or `--no-frozen-lockfile`, or a build step rewrites the lock. Fix: use `npm ci`, `uv sync --frozen`, or the equivalent, and fail when manifest and lock differ.
- **Install hooks on credentialed runners**: new or look-alike dependencies run `postinstall` where secrets exist. Fix: `--ignore-scripts` on credentialed jobs; check each new name and publisher letter by letter.
- **Mutable build inputs**: `curl | sh` in a Dockerfile or job, `FROM image:latest`, floating submodules, or remote includes. Fix: pin by digest or commit and verify a checksum from an independent root.
- **Checksum from the same origin**: the hash is downloaded beside the artifact it checks. Fix: commit the expected digest, or verify a signature against a pinned key.
- **Cache and artifact poisoning**: a pull-request job writes a cache key or artifact that a release or `workflow_run` job restores and executes. Fix: separate cache scopes by trust level; pass artifacts by digest from a trusted producer.
- **Runner file injection**: event data written to `$GITHUB_ENV`, `$GITHUB_OUTPUT`, or `$GITHUB_PATH` can hold a newline that defines more variables. Fix: reject line breaks, or write with a random heredoc delimiter.
- **Promotion by mutable name**: tests, signing, and release refer to a tag or filename, not one digest. Fix: promote by the digest that was tested and signed.
- **Signature without identity**: `cosign verify` or attestation checks pass any valid signer, or skip the subject digest. Fix: require issuer, repository, workflow, and ref, and match the subject digest to the artifact in hand.
- **Updater rollback and mix**: the updater checks payload bytes but not version, channel, platform, or expiry, or extracts before verifying. Fix: sign metadata that binds those fields; verify before any write; refuse lower versions.
- **Secrets in image layers**: `ARG TOKEN`, or `COPY .env` followed by `RUN rm`; the build context includes `.git` or `.env`. Fix: use `--mount=type=secret`, a strict `.dockerignore`, and an explicit include list.
- **Source maps in public bundles**: production maps with `sourcesContent`, internal paths, or env values. Fix: turn off public maps or upload them privately, and deny `*.map` on the static host.
- **Hidden build logic**: a build, install, or test step decodes and runs content from a fixture, blob, or base64 string, or the release tarball differs from the tagged tree. Fix: build from the tagged tree, and diff release contents against it.
- **Plugin grant lifecycle**: an update adds capabilities without a new grant, a revoked version installs again, or a disabled plugin keeps live handles. Fix: re-prompt on new capabilities, refuse revoked versions, and invalidate handles on disable.
- **Version compare as strings**: an allow, deny, or update decision compares `"1.10" < "1.9"` as text or ignores prerelease and epoch rules. Fix: use the ecosystem's own version parser.

## Cloud and deployment

Class #33 covers over-broad IAM and wildcard OIDC subjects; class #17 covers
spoofable identity headers. These checks cover reachability, runtime, and config.

- **Request selects the workload's target**: a body field picks the account, bucket, role ARN, or binding name that the workload credential acts on. Fix: map tenant to resource on the server side; ignore client-supplied resource names.
- **Origin reachable around the edge**: the origin accepts direct traffic, or alternate hostnames (`*.workers.dev`, preview URLs, default vhost) skip edge auth and edge-set headers. Fix: admit only the edge (authenticated pull or private network), and deny unknown hosts.
- **Management plane exposed**: admin, `pprof`, metrics, or actuator on a public listener, a `LoadBalancer` service, or a wildcard bind. Fix: bind to loopback or an internal network; put auth on every management route.
- **Container reaches the host**: `privileged: true`, `hostPath: /`, a mounted `docker.sock`, `hostNetwork`, `hostPID`, `CAP_SYS_ADMIN`, or an auto-mounted service-account token in an untrusted pod. Fix: drop each one, and set `automountServiceAccountToken: false`.
- **Escalating RBAC verbs**: `bind`, `escalate`, `impersonate`, `create pods`, `get secrets`, or `*` granted to a lower-trust subject. Fix: name resources and namespaces; keep these verbs for admins.
- **Admission that fails open or misses paths**: `failurePolicy: Ignore`, or a webhook that skips UPDATE, ephemeral containers, or some API versions. Fix: `failurePolicy: Fail` and full operation and version coverage.
- **Selectors on tenant-set labels**: network, admission, or identity policy matches labels or namespaces a tenant can set. Fix: select on fields only admins set.
- **Mode flag weakens production**: auth, TLS, or tenant scope turned off by a dev overlay, a feature gate, or a check such as `NODE_ENV != "production"` that is true when unset. Fix: render each deployed environment, and default the flag to the strict mode.
- **Credential failure falls back**: a failed secret mount, rotation, or KMS call falls back to static keys, a local key, or anonymous mode. Fix: fail startup or readiness instead.
- **Presigned URL overreach**: long expiry, an object key from user input, or a PUT without bound content type and length. Fix: short expiry; server-built key under the tenant prefix; sign type and length.
- **Event-source spoofing**: a function trusts `source` or `account` fields in the event body without checking the provider signature (SNS signature, Pub/Sub push JWT audience). Fix: verify the envelope, subscription, and replay window before handling.
- **State shared across warm requests**: a module-level variable, memoized client, or cache holds user or tenant data in a reused isolate, warm instance, or pooled worker. Fix: keep request data in request scope; clear per-request identity on every exit.
- **Function skipped by routing rules**: `_routes.json` excludes, assets-first serving, or a middleware matcher serves paths without the auth function. Fix: diff the matched paths against the paths that need auth.
- **Binding arrival trusted as authority**: a service-binding or internal callee skips end-user authorization; preview environments bind production resources. Fix: authorize the end principal on each call; give previews their own resources.
- **Sandbox or egress setup fails open**: seccomp, namespace, or cgroup setup errors are ignored before exec, or an egress proxy failure falls back to a direct connection. Fix: abort the launch on any setup error; deny egress when the proxy fails.

## Protocols, RPC, and messaging

- **Interceptor gaps**: auth applies to unary calls but not streams, reflection, health, or gateway-transcoded routes. Fix: register auth for every method type and route; gate reflection and introspection by environment.
- **Channel identity versus claimed principal**: mTLS or a broker credential authenticates a service, but `request.user_id` picks the user or tenant. Fix: derive the principal from the channel, or check the service may act for that user.
- **Envelope and body disagree**: auth reads topic or message attributes while the handler acts on the tenant or object in the body. Fix: name one source of truth and reject a mismatch.
- **Authorized once, streamed forever**: a stream, subscription, or batch is checked at open; later items name other resources or continue after revocation, including on `Last-Event-ID` resume. Fix: check each item and recheck on resume.
- **Reply correlation hijack**: predictable or shared correlation IDs let one peer answer, cancel, or ack another's call. Fix: random IDs bound to peer, tenant, and operation.
- **Topic scope from input**: the tenant builds a topic, routing key, or consumer group from a request, or subscribes with a wildcard. Fix: build names on the server from the authenticated tenant; enforce broker ACLs.
- **Producer posing as control plane**: a message with `type: "admin.*"` or a migration command on a shared topic is trusted without producer authentication. Fix: verify producer identity and event type, or use a separate topic with write ACLs.
- **Duplicate side effects**: dedup runs after the mutation, uses a key that collides across tenants, or the ack comes before commit. Fix: a tenant-scoped idempotency key in the same transaction as the effect; use an outbox.
- **Stale message wins**: an older version, revoked membership, or canceled job arrives late and overwrites newer state. Fix: compare a version or sequence number before writing; keep tombstones.
- **Webhook signature on the wrong bytes**: HMAC is checked after JSON parsing or re-serialization, without a timestamp window, or with `==`. Fix: verify the raw body with the timestamp using a constant-time compare, before parsing.
- **GraphQL field and loader authorization**: only the root field checks access; nested resolvers, `node(id)`, federation entity resolvers, or a DataLoader cache without the principal in its key leak data. Fix: authorize each object and field; key loaders by principal.
- **Verified bytes differ from parsed bytes**: the signature covers one encoding, and the handler parses another or a duplicate key. Fix: verify and parse the same buffer with one decoder.
- **Unknown or default values grant**: proto3 zero values, unknown enum variants, or a missing `oneof` reach a permissive default branch. Fix: reserve 0 as invalid, and reject unknown values in an exhaustive switch.
- **Negotiation downgrade**: the auth mechanism or protocol version comes from the peer's offer, or a failed STARTTLS retries in plaintext. Fix: choose from a server allowlist with a floor; close on failure.
- **Dead-letter disclosure**: DLQs, error topics, or traces keep secrets or cross-tenant payloads readable by a wider group. Fix: redact before the failure path, and put the same ACL on the DLQ.

## Resource exhaustion and availability

Report only with a shared victim (other tenants, a shared pool, or operator spend)
and no upstream bound in the code. High-miss #11 covers where caps sit on parse
and decompress paths.

- **Regex from input or with nested quantifiers**: `new RegExp(user)` or `(a+)+` on request data in a backtracking engine. Fix: escape input, use RE2 or a linear engine, and cap input length.
- **Query fan-out**: `limit`, `expand=*`, include depth, or filter count comes from the caller with no ceiling, or one request makes N downstream calls. Fix: clamp page size and expansion on the server.
- **GraphQL cost bypass**: aliases, fragments, or batched operations defeat a depth limit or a per-HTTP-request limit. Fix: compute cost over the expanded operation before resolvers run.
- **Unbounded cardinality**: metric labels, cache keys, or sessions keyed by caller-chosen strings. Fix: fixed label sets; bounded LRU caches; per-principal caps.
- **Work survives cancellation**: a client disconnect or timeout does not stop the database, model, or worker job. Fix: pass the request context or deadline into every call.
- **Expensive work before auth**: password hashing, decompression, signature checks, or outbound calls run before the first rate or size gate; HTTP/2 stream open and reset loops. Fix: authenticate and throttle first; cap per-connection work.
- **Quota on a spoofable key**: limits keyed on `X-Forwarded-For`, a key prefix, or a reconnect-reset counter. Fix: key on the authenticated principal and shared storage.
- **Crash in a shared process**: `unwrap()`, `panic`, `assert`, or an unhandled rejection on input kills a multi-tenant server. Fix: return an error, and isolate the parser.
- **Layered retries multiply**: client, handler, queue, and workflow each retry without jitter or a total budget. Fix: one retry layer, and a total attempt and time budget.
- **Poison message blocks a queue**: no max-delivery count or dead-letter route; a startup scan re-reads the bad record. Fix: quarantine after N failures.
- **Crash loop on a stored trigger**: restarts without backoff replay the same job or config. Fix: backoff with a restart budget; quarantine the trigger.
- **Spend amplification**: each request calls a paid API (LLM, SMS, email, render) with no per-principal cap, or the recipient list comes from the request. Fix: hard per-principal and global caps checked before the call, covering retries.
- **Teardown leaks**: a cancel or timeout leaves child processes, descriptors, temp files, or run credentials. Fix: kill the process group or cgroup, wait, then free the worker.
- **Locks held across I/O**: a mutex or lease held across `await` or network I/O, or a lease with no expiry. Fix: release before I/O; give leases a deadline and recovery.

## Data isolation and lifecycle

Class #13 covers lookups by ID without ownership checks, including foreign keys in
the body. These checks cover copies, bypass clients, and state changes.

- **Bypass clients skip tenant scope**: background jobs or admin paths use `unscoped`, `withoutGlobalScopes`, a service-role key, or raw SQL that omits the tenant predicate. Fix: pass the tenant explicitly to these clients, or deny without it.
- **Key collision across tenants**: cache, lock, idempotency, or object-path keys lack the tenant, or join parts with a separator a part can contain. Case folding and truncation have the same effect. Fix: include tenant and type, and use an unambiguous encoding.
- **Client-held cursors**: a base64 JSON page cursor carries tenant, filter, or sort that the server trusts. Fix: sign the cursor, or rebind it to the principal and the original filter.
- **Polymorphic references**: `commentable_type` and `id` from the request load any model without that type's policy. Fix: allowlist types, and run the resolved type's policy.
- **Derived copies drift**: an ACL change or delete does not update the search index, thumbnails, embeddings, or feeds. Fix: filter by ACL at query time, and invalidate on change.
- **Enumeration oracles**: counts, sort by a hidden field, or unique-constraint errors reveal objects the caller cannot read. Fix: compute on the authorized set; give the same response for "missing" and "forbidden".
- **Export scope**: an export includes soft-deleted rows, other tenants' children, or secret fields, or the download link is not authorized. Fix: authorize each item after selection, and the final download.
- **Import or restore overwrites**: import matches by global ID across tenants, or skips validation. Fix: assign new IDs in the caller's tenant, and validate each row as untrusted.
- **Migration defaults**: a new `tenant_id` column is nullable, and code treats null as global or visible. Fix: backfill, then add `NOT NULL`; deny null in reads.
- **Soft-delete bypass**: direct lookups, relations, or jobs ignore `deleted_at`. Fix: apply the predicate in the default scope and in raw queries.
- **Queued work recreates deleted data**: a retry, export, or analytics job writes the record back after deletion. Fix: check a tombstone in the job before writing.
- **Shared links outlive the ACL**: attachment or signed links stay valid after unshare or role change. Fix: short expiry, and a server-side check of the current ACL.
- **Listing enabled**: autoindex, bucket `ListObjects`, or registry catalog is open even though object reads are scoped. Fix: deny listing by default, and authorize it on its own.
- **Metadata in public copies**: EXIF location, original filenames, internal paths, or tenant prefixes in URLs and headers. Fix: strip metadata to an allowlist; use opaque names.
- **Crash dumps and support bundles**: they capture memory, config, or data stores with secrets and are stored world-readable. Fix: disable dumps for secret-holding processes, redact before collection, and set private permissions.

## Desktop, mobile, and local IPC

Name the attacker's starting point: another app, another OS user, remote web
content, or a downloaded file. Harm to the same user within the same authority is
not a boundary.

- **Deep link mutates state**: `myapp://transfer?to=` or an import or login link acts without a current session and a one-time token. Fix: confirm in the UI, and bind to session and nonce.
- **Callback captured by another app**: OAuth or magic-link callbacks use a custom scheme any app can claim, or app-link files use wildcard hosts or paths. Fix: claimed HTTPS links with exact hosts and paths, plus PKCE.
- **Bridge reachable from remote frames**: `addJavascriptInterface` or a WebView message handler checks origin only at first load. Fix: check origin on each call, after every navigation and in subframes.
- **Electron renderer exposure**: `nodeIntegration: true`, `contextIsolation: false`, `sandbox: false`, or a preload that exposes `ipcRenderer` or a generic `invoke(channel)`. Fix: turn on isolation and sandbox; expose narrow, argument-checked functions.
- **WebView file access**: `setAllowUniversalAccessFromFileURLs(true)`, file access on remote content, or a custom protocol that joins origins. Fix: turn these off; serve local content from a dedicated origin.
- **IPC peer not authenticated**: a Unix socket or named pipe with a world-writable path or default ACL and no `SO_PEERCRED` or code-signature check; a loopback HTTP daemon with no auth or `Host` check. Fix: check OS peer credentials; restrict socket mode; require a token and an exact `Host` on loopback.
- **Claimed user over channel identity**: the IPC request carries `uid` or `profile` that selects the target. Fix: take identity from the peer credential.
- **Exported Android components**: `exported="true"` without a permission, a component that forwards a caller's intent, or a mutable `PendingIntent`. Fix: set `exported` on each component, use signature permissions, and use `FLAG_IMMUTABLE` with an explicit target.
- **Privileged helper as deputy**: a setuid, polkit, or XPC helper runs a caller-chosen path, command, or user. Fix: authorize each operation, and validate the final normalized arguments in the helper.
- **Check-then-open in a privileged process**: `access()` then `open()`, or writes into a shared temp directory that follow symlinks. Fix: use `openat` with `O_NOFOLLOW`, and check ownership on the open descriptor.
- **Secure store falls back to plaintext**: a failed Keychain or Keystore write saves to SharedPreferences or a file; items use `kSecAttrAccessibleAlways` or sync. Fix: fail closed; use device-only, lock-state item classes.
- **Backup carries device trust**: `allowBackup="true"` includes tokens or trusted-device state, and restore trusts them on a new device. Fix: exclude them, and require reauth after restore.
- **State leaks across logout or account switch**: caches, notifications, WebView cookies, widgets, clipboard, or app-switcher snapshots keep the previous account's data. Fix: clear each on logout; mark sensitive views and clipboard entries.
- **Biometric result as a boolean**: `onAuthenticationSucceeded` sets a flag the code trusts, with no `CryptoObject` or signed challenge. Fix: release a key operation bound to the action.
- **Protocol-handler argv injection**: a registered URL arrives as a switch (`--gpu-launcher=`) or through a shell; second-instance arguments are trusted. Fix: pass the URL as one argument after `--`, and authorize the final route.

## Memory safety and binary

Prove each candidate with a local harness, sanitizer, or existing fuzz target, and
stop at the violated invariant. A crash counts only when untrusted input reaches it.

- **Size arithmetic wraps**: `count * size`, `a - b` with `b > a`, a 64-bit length narrowed to 32 bits, or `-1` used as a size. Fix: checked arithmetic (`__builtin_mul_overflow`, `checked_mul`) before allocation and copy.
- **Headroom miscounted**: a copy ignores prefix, padding, or terminator space, or reads input before checking its declared length. Cue: `strncpy` with no terminator. Fix: recompute remaining space at each step, and check length before reading.
- **Unit mix-up**: bytes, elements, and UTF-16 code units mixed between check, allocation, and copy. Fix: name the unit in the variable, and convert once.
- **Uninitialized bytes leave the process**: struct padding sent through `copy_to_user` or the network, or `Vec::with_capacity` plus `set_len`. Fix: zero-initialize, and copy only written bytes.
- **Use after free on error paths**: callbacks, timers, iterators, or cached pointers outlive the object on cancel, close, or `realloc`. Fix: single ownership; detach observers before free.
- **Double free or wrong allocator**: two error labels free the same pointer, or memory crosses runtimes (C `malloc`, Rust `drop`). Fix: null the handle after release; free with the allocator that allocated.
- **Type confusion**: a tag or discriminator is checked, then a different variant is read; unchecked `static_cast` on a peer-chosen kind. Fix: read through the checked variant only.
- **Double fetch from user memory**: a kernel or driver reads a length from user memory, then reads it again. Fix: copy the request once, and use only the kernel copy.
- **Format string from input**: `printf(msg)`, `syslog(LOG_ERR, msg)`, or a wrapper that forwards input as the format. Fix: use a constant format with input as an argument.
- **FFI contract mismatch**: ownership, lifetime, or length units differ across `extern "C"`, cgo, or JNI; `slice::from_raw_parts` with an unchecked length; a panic unwinds across the ABI; variadic arguments are not promoted. Fix: document and assert the contract; `catch_unwind` at the boundary.
- **Library search order**: a privileged process uses `dlopen("libx.so")`, `LoadLibrary` from the working directory, or an `RPATH` into a user-writable directory. Fix: absolute paths in root-owned directories, and safe DLL search mode.
- **Verify one file, load another**: a signature is checked on a path, then the file is reopened or another architecture slice is mapped. Fix: verify and map from the same open descriptor.
- **Binary metadata trusted**: ELF, PE, or font offsets, counts, and relocations are used before range and overlap checks. Fix: validate every offset against the file size with overflow-safe math.
- **Privileged command shape**: an `ioctl` or netlink handler accepts unknown flags, non-zero reserved bytes, or a short size; a compat entry skips the validator; the capability is checked in the caller's namespace, not the object's. Fix: one validator for every entry; `ns_capable` on the owning namespace.
- **WebAssembly host bounds**: a host function uses a guest pointer and length without an overflow-safe check against current memory size. Fix: check `ptr + len <= memory.size` with checked math on each call.

## Lifecycle checks

These checks follow state across time. High-miss #6 covers DNS and route teardown
in a diff, and #8 covers fail-open cached decisions; the checks below cover the
other ways ended state still grants access.

### Ended, expired, or rebound state still accepted

- **Long-lived channels keep old authority**: WebSocket, gRPC streams, SSE, and pooled connections keep working after revoke, logout, or role downgrade. Fix: close them on the revoke event, or recheck per message.
- **Expiry checked at issue, not use**: tokens without `exp` from a legacy path, off-by-one boundaries (`<=` against `<`), or clock skew between services. Fix: check expiry at every use against one clock source.
- **Grant copies outlive the downgrade**: plan, seat, or role changes leave entitlements in token claims, edge config, or precomputed tables. Fix: list every copy and its maximum staleness; shorten claim lifetime or push revocation.
- **Restore brings back revoked grants**: undo, undelete, or backup restore reinstates memberships, keys, or sessions that were revoked after the snapshot. Fix: reapply revocations made after the snapshot, and re-authorize restored state.

### Race against revocation

- **Check and consume are separate steps**: coupons, invites, one-time tokens, and refresh tokens are checked, then marked used. Fix: one conditional write (`UPDATE ... SET used = true WHERE id = ? AND used = false`) and act only if one row changed.
- **Queued work carries old authority**: a job queued before the revoke runs later with captured credentials or a captured principal. Fix: recheck the principal's current rights when the job runs.
- **First-run setup race**: two requests both see "not set up" and both create an admin. Fix: a unique constraint or lock on the setup record; close the route after setup.
- **Delete racing a write**: a concurrent update recreates a deleted record or child. Fix: write a tombstone, and check it in the write transaction.

### Alternate path skips the check

- **Every door to one effect**: compare UI, API versions, batch, import, GraphQL, webhooks, admin tools, and retry or resume paths that reach the same mutation. Fix: put the check in the shared service layer, not one controller.
- **Security option lost on a copy**: a proxy, TLS, redirect-limit, or timeout option set on the main client is dropped on retry, fallback, or a cloned options object. Fix: build every client from one factory, and test the fallback path.
- **Handlers with no request**: cron jobs, queue consumers, and socket events run as the system identity and act on tenant data from the payload. Fix: carry the original principal in the job, and authorize against it.

### Reassigned identity

- **Released identifiers reused**: a freed email, username, or phone resolves to the old account's OAuth links, grants, or API keys. Fix: key identity on an immutable ID (`iss` plus `sub`, or an internal UUID); unlink everything on release.
- **Recreated names inherit grants**: a deleted and recreated namespace, project, bucket, package scope, or org inherits bindings, or install scripts still reference a released name. Fix: delete grants with the resource; pin references by account ID or digest.
- **Deprovisioning is partial**: disable or SCIM delete leaves sessions, API keys, factors, trusted devices, or external links active. Fix: revoke all of them in one transaction.
- **Device ownership transfer**: factory reset or resale leaves the previous holder's credentials active, or bootstrap secrets derive from a serial number. Fix: unique, single-use bootstrap credentials; revoke the previous holder on claim.
- **Recycled numeric IDs**: SQLite without `AUTOINCREMENT`, or sequence resets, reuse IDs that caches, links, or audit rows still point to. Fix: never reuse IDs; use UUIDs for external references.

---

Source: adapted from cloudflare/security-audit-skill (commit b76cf16), MIT License, Copyright (c) 2025-2026 Cloudflare, Inc.
