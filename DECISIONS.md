# Decision journal

## 000 — Relay law [P4]

> Read docs/SPEC.md 1 -> 2 -> B -> C before touching dirt. Every entry in this journal cites a Problem Tree node. Local defects follow the Blight Protocol (SPEC 2.1). Features that cannot name their problem do not get built.

## 001 — Bootstrap tooling [P4]

**Decision.** Package the Python 3.12 daemon with Hatchling; expose the
required `harness dev` command as a project script; use Ruff and pytest for
the bootstrap gates; use a minimal Vite + React + TypeScript web scaffold
with npm's committed lockfile and ESLint; validate C.7 envelopes strictly
with Pydantic v2; keep C.4 response shapes that the spec does not define (the
PATCH "unit", PATCH conflict, and paged list) as opaque JSON objects; and
make `harness dev` run the locked web install/build before binding the
development daemon to loopback port 8765.

**Motivation.** These choices keep package metadata, developer commands,
dependency graphs, and CI checks deterministic; provide the literal C.1
React/TS/Vite boundary without implementing H4 behavior; make the literal
C.7 seam executable immediately; avoid manufacturing missing C.4 contract
fields; make the documented developer command sufficient on a fresh clone;
and provide a deterministic local port without encoding localhost into
browser code or messages.

**Rejected alternatives.** A bespoke task runner, an unpinned frontend
dependency graph, and a larger UI framework add bootstrap machinery without
P0 capability. Server rendering would erase the explicit C.1 web boundary.
Requiring a separate undocumented web build would make the P0 developer
command incomplete, while committing generated `dist/` assets would create
source/build drift.
Permissive envelope parsing weakens the relay seam. Inventing pagination or
memory-unit fields would turn an implementation guess into cross-repository
law. Binding publicly by default needlessly enlarges the P0 surface.

## 002 — Tracked M1 scope fence [P4]

**Decision.** Keep a repository-owned pre-commit hook that scans staged files
for the forbidden M1 feature families named by Garden Plan §7, and run the
same check over all tracked files in CI. Exclude the hook itself, frozen law,
decision/report Markdown, lockfiles, and verification artifacts from the
pattern scan; those files necessarily name forbidden concepts while defining
or evidencing the boundary.

**Motivation.** A local-only hook configuration disappears on clone. Tracking
the small POSIX script and repeating it in CI makes the scope boundary visible
and reproducible without adding a hook framework.

**Rejected alternatives.** A dependency-heavy pre-commit framework adds no
useful P0 capability. Scanning `docs/SPEC.md` or the hook's own pattern list
would make every run fail on the words that define the prohibition.

## 003 — Adopt the enacted v1.5 C.4 completion [P1.1]

**Decision.** This is an adoption record, not a local contract choice. The
human-enacted SPEC v1.5 resolution in Garden FLAGS F001–F005 and SPEC D.2
entry 028 supersedes Entry 001's temporary opaque C.4 response models. Mirror
the enacted shared `MemoryUnit`; context-specific `MemoryCard` feature/rank
values; `wrong_removed`; create/PATCH `machine_id`; create `force`; label and
revision conflicts; exact create/PATCH/list responses; and `limit`/`offset`
query fields in the typed Harness seam.

**Motivation.** The two repositories couple through C.4. Recording the
supersession keeps the append-only journal historically honest while making
the current human-approved contract unambiguous to H2 and later readers.

**Rejected alternatives.** Rewriting Entry 001 would erase why P0 originally
refused to invent contract law. Leaving its opaque-model note as the journal's
last word would misdirect H2. Declaring a competing local completion would be
both redundant and beyond P0 authority because v1.5 already supplies the law.

## 004 — Closed-set WebSocket routing without payload invention [P3]

**Decision.** Adopt Garden A-013 for inbound C.7 framing. Parse one strict JSON
text frame at a time, reject binary, invalid, non-object, or schema-invalid
frames with the enacted 1008 close, and dispatch each validated envelope once
through a complete `MessageType` route table. Let the app factory copy optional
handler overrides; each async handler receives the validated envelope and an
envelope-only sender so it may emit zero or multiple C.7 messages. Preserve the
P0 `error: not implemented` response as the default route for every type until
a later packet supplies that type's behavior. Register a final WebSocket-only
catch-all before the root static mount so unknown socket paths close cleanly
instead of entering Starlette's HTTP-only static application.

**Motivation.** The copied table avoids shared mutable connection state while
making routing directly testable. A sender callback is the smallest transport
shape that can carry C.7's streamed `run.delta` messages without coupling a
handler to FastAPI or prematurely defining payloads. Exact outer validation
keeps malformed input out of every later business handler.

**Rejected alternatives.** Per-type payload models, browser-versus-daemon
direction rules, acknowledgements, and correlation semantics are absent from
C.7 and belong to later behavior packets. A global mutable registry would leak
handlers across app instances and tests. Passing the raw WebSocket into
handlers would couple business code to transport, while a one-response return
value would make the named stream type dishonest. Swallowing handler failures
into a new error schema would invent behavior the contract does not define.

## 005 — Literal Spine boundary with a hermetic live contract [P1.1]

**Decision.** Adopt the current C.4 surface, including Garden A-014's positive
prepare-context bound, A-012's search bound, the enacted list bounds, and the
v1.6 `origin_path` fields. Give each `SpineClient` one owned asynchronous HTTP
client; ownership includes any caller-supplied test transport and ends through
`aclose` or the async context manager. Send relative C.4 routes beneath a
validated, credential-free absolute HTTP(S) base URL with bearer auth, no
redirects, no retries, and JSON bodies that omit optional nulls. Validate each
response against its exact status, media type, strict standard-JSON body model,
and RFC7807 semantics without scalar coercion. Surface RFC7807 responses,
create conflicts, and PATCH conflicts as distinct typed exceptions that retain
the raw response without copying its body or credentials into exception text.

Run S1–S2 contract assertions in an unconditional CI job against the production
Spine Dockerfile at commit `9c51c992b6103ee7492961bcb27fb608c4760446`, a
disposable pgvector PostgreSQL service, and both Spine migrations. At test
composition only, mount a Harness-owned app factory that supplies a closed set
of deterministic 1536-dimensional embeddings through Spine's existing
provider-injection seam. Tear down the database, network, containers, volume,
and locally built image after every run.

**Motivation.** Exact status-correlated decoding keeps API drift visible to the
daemon instead of letting structurally similar success and conflict bodies pass
under the wrong semantics. Exercising the public client against a migrated,
real HTTP and pgvector stack proves the cross-repository boundary without cloud
credentials, external model calls, or changes to Spine production code.

**Rejected alternatives.** Mock-only tests cannot detect routing, migration,
serialization, or container-startup drift. Following a mutable Spine branch
would make Harness CI change without a Harness commit. A generated client adds
another build artifact without reducing this seven-route surface. Retrying
mutations risks duplicate decisions, while following redirects could send the
bearer token outside the configured service. Calling OpenAI or the deployed
cloud service would make routine verification depend on credentials, quota,
cost, and mutable external state; adding a fake provider to Spine production
would widen that repository solely for this packet.

## 006 — Owned H3 capability seam at the first real use [P1.2]

**Decision.** Implement ADR-013 with frozen, Harness-owned Pydantic models for
all five named protocol axes: instructions, tools, lifecycle hooks, history
transforms, and event-stream taps. H3's first feature populates only instructions
and tools; the other typed tuples remain empty until first use. Keep the memory
feature and all three handlers free of pydantic-ai imports. Translate that
definition in the sole `pydantic_ai_adapter.py` module through explicit
contextual wrappers, and ship
`MemoryCapability` as a standard capability with stable id `memory` and
`defer_loading=False`. Pin the direct pydantic-ai dependency to the locally
verified 2.12.0 API because CI installs from `pyproject.toml`, not `uv.lock`.

**Motivation.** This is the smallest executable form of the two-module law:
Harness owns the feature contract and pydantic-ai is replaceable adapter
machinery. Explicit wrappers preserve useful model schemas while invoking the
handler carried by the owned definition. The exact pin keeps the Capability,
RunContext, Tool, and Agent APIs from changing underneath an otherwise
unchanged commit.

**Rejected alternatives.** Importing capability machinery directly into the
feature or tools would pierce the grep-friendly seam. Dynamic `**kwargs`
wrappers erase useful tool schemas. Implementing unused lifecycle, history,
event, deferred-loading, CodeMode, or upstream-battery behavior would be
speculative milestone work; the owned axes exist without pretending H3 uses
them. Depending wholesale on pydantic-ai-harness or leaving the direct
dependency floating would surrender the boundary ADR-013 exists to own.

## 007 — Trusted memory context and conservative mutation semantics [P1.4]

**Decision.** Adopt Garden A-015: expose `force=False` on `save_memory`, forward
the model's value once, and never infer or retry it. Supply principal, machine,
agent, thread, project, and path only through frozen run dependencies; agent
writes use `editor=agent:<agent_id>`. A project-scoped save without a current
project stops before Spine, while an unscoped save is global. Search carries
the current project and renders response order as compact deterministic JSON
lines. Resolve edit targets among all ACTIVE rows for the trusted principal by
UUID first, then exact case-sensitive label, paging in 200-row C.4 pages with no
project filter. PATCH only the body and retry exactly once only when Spine
returns a revision conflict, using that response's current revision.

**Motivation.** Model arguments describe memory content and intent, never
authority. Principal-wide exact resolution respects active-label uniqueness
without inventing a GET-by-id route or hiding global/cross-project matches.
Compact cards preserve the C.4 information needed to choose an edit, and the
single compare-and-swap retry implements C.6 without turning a conflict into an
unbounded mutation loop. Similar, duplicate, label, protocol, and transport
outcomes remain visible instead of masquerading as success.

**Rejected alternatives.** Model-supplied identity or scope is an authority
leak. Automatic force would bypass the human/model decision C.6 explicitly
requests. Substring or first-result edit resolution can mutate the wrong unit;
adding a Spine route would disturb a completed contract packet. Retrying label
conflicts or a second revision conflict would exceed the one-retry law. A
guessed secret regex was not added: C.6 supplies a verbatim agent instruction,
not a deterministic storage policy, and silently inventing one would create
false security semantics.

## 008 — Bounded chat and tools-free `/remember` service [P1.2, P1.4]

**Decision.** Correct the development/testing default to
`openrouter:minimax/minimax-m3`; add the C.5 request/token limits, label bound,
and existing Spine URL to Harness settings. Resolve OpenRouter, Anthropic, and
OpenAI models with settings-owned secrets passed to explicit providers rather
than copying secrets into process environment. Reject other direct providers;
OpenRouter is C.5's deliberate any-model escape hatch. Ordinary chat mounts
only `MemoryCapability`, preserves opaque pydantic-ai history for the next turn,
and applies the 40-request/500,000-token walls. `/remember` is a service-level
dispatch seam for later daemon wiring: a separate tools-free agent uses the
same selected model under a one-request wall, then the command validates one
nonblank, single-line label of at most 64 Unicode code points and performs one
global `kind=fact`, `editor=user`, `force=false` create with trusted provenance.
Only a 201 creation receives a generated chat confirmation.

**Motivation.** Settings loaded from `.env` must reach provider constructors
without relying on unrelated global environment state. A separate label agent
prevents a label completion from invoking memory tools, while the one-request
wall makes "one short completion" architectural rather than aspirational.
Returning framework-neutral chat/command results gives H4/H7 a callable seam
without inventing their still-owned WebSocket payload and loop behavior.

**Rejected alternatives.** The stale Sonnet development default contradicted
C.5. Reusing the chat agent for labels exposes three unrelated tools; a second
model call for confirmation spends attention and tokens without adding truth.
Truncating, regenerating, auto-forcing, or silently retrying a bad label or
non-created response could save something other than the explicit command.
Wiring current placeholder daemon routes would pre-empt H7/H4, while adding
prepare/gate/commit behavior would trespass on H5.

## 009 — Authoritative process-local run loop [P3]

**Decision.** Adopt Garden A-016 as the executable C.7 v1.12 completion. Keep
one process-scoped `RunLoop` with independent per-thread transcript, opaque
provider history, active run, memory-gate snapshot, and FIFO. Serialize state
transitions under one lock, but never perform model, tool, or socket work while
holding it. Give every connection one ordered delivery worker with a 256-event
buffer and give its WebSocket writer a second 256-envelope outbox; a subscriber
that cannot stay inside that wall is detached from live delivery and recovers
from the authoritative snapshot rather than consuming unbounded daemon memory.
Confirm snapshot delivery into the connection outbox before later direct-route
responses, shield terminalization from finish/cancel races, and never issue a
second task cancellation while tool cleanup is already in progress. Keep a
small injectable envelope factory for fresh ULIDs, time, and daemon identity.

**Motivation.** Connection-owned state cannot satisfy reconnect hydration or
preserve a run through a dropped socket. A process-local scheduler is the
smallest M1 lifetime that can make cancellation, queue boundaries, and
snapshot-first ordering exact. Separate UI transcript and provider history
let the browser hydrate stable JSON without coupling it to pydantic-ai message
classes. The two bounded queues preserve event order and least-attention
operation for healthy clients while making a stalled client a recoverable
snapshot problem instead of a daemon-wide memory leak.

**Rejected alternatives.** Replaying deltas on reconnect contradicts C.7.
Awaiting the model in the socket reader makes cancel and queue input
unreachable. One delivery task per event and unbounded outboxes fail under a
non-reading client. Holding the state lock across external sends lets one dead
socket stop every run. Cross-process persistence, queue editing, steering,
checkpointing, and retry machinery are later-milestone behavior, not H7.

## 010 — Pydantic run adapter and trusted dev composition [P3, P1.4]

**Decision.** Drive ordinary turns through `Agent.run` with an event-stream
handler, caller-owned cumulative usage, and `capture_run_messages`; translate
text and thinking explicitly and carry every other JSON-safe pydantic event
under C.7's event delta. On cancellation, wait for tool teardown and repair
each unanswered regular tool call using public `ModelRequest` and
`ToolReturnPart(outcome="interrupted")` values before returning the preserved
history. Treat a cleanup exception as cancelled when the asyncio task still
has a cancellation request. Let `/remember` keep its direct-service visible
failure behavior for callers, but let the run adapter request propagation of
label-provider and budget failures so run.done and usage stay truthful.

Make `harness dev` use a separate `create_dev_app` composition: one
lifespan-owned Spine client, one `HarnessAgent`, one `PydanticAITurnRunner`, and
settings-owned single-user `principal_id`, `machine_id`, and `agent_id`
defaults. Parse the C.7 thread ID as a UUID only at the trusted memory-tool
context boundary. Keep `create_app` dependency-injectable with an honest error
runner so transport/loop tests never require credentials or hosted calls.

**Motivation.** The public event and message-capture seams preserve partial
work across model, tool, budget, and provider exits while keeping the owned run
protocol independent of pydantic-ai. Explicit trusted composition makes the
H3 adapter reachable from the actual developer command without accepting
identity from model payloads or manufacturing an authorization system. The
separate test factory keeps all verification hermetic.

**Rejected alternatives.** Serializing pydantic-ai history into snapshots
would turn a pinned framework detail into browser law. Its private dangling-
tool repair helper is not a stable seam. Swallowing label-agent failures makes
budget exhaustion look like a successful turn. Model-supplied identity is an
authority leak; global credential environment mutation and hosted test calls
make behavior non-local; adding another provider retry layer would implement
ADR-014's later retry scope early.

## 011 — Snapshot-first direct chat shell [P2, P3]

**Decision.** Adopt Garden A-017 and A-018 with one Zustand store, one
same-origin WebSocket owner, and no client router. Persist only the browser's
local UUID thread catalog; replace transcript, active run, gate, and usage from
each matching daemon snapshot. Keep successfully sent but unacknowledged
prompts in a volatile overlay so an overlapping attach/request snapshot cannot
erase their only text copy. Recover bounded-delivery close 1013 by reconnecting
and requesting the selected snapshot, never by replay or polling.

Use a restrained near-black, warm-white, steel, and orange two-pane shell on
wide screens and a single-pane thread view at 390×844. Preserve quiet
full-width message rows, explicit queue/stop/usage states, reader-controlled
scroll position, 44px controls, and coral only for errors. Do not render the
future memory gate, Memory panel, Cube, decorative cosmos, or placeholder
controls. NATES_VISION §8 names self-hosted Inter, JetBrains Mono, and extended
display faces, but this checkout contains no licensed font assets. H4 therefore
uses explicit system/local fallbacks rather than adding a network font request
or fabricating font files; adopting committed licensed assets is deferred to a
packet that actually supplies them.

**Motivation.** Snapshot authority and a separate pre-ack overlay make reload,
queue, cancellation, and backpressure behavior coherent without inventing a
server thread-list API. The visual choices keep attention on the conversation,
remain readable and keyboard-operable on the required phone viewport, and
follow the vision's hierarchy and palette with no external runtime dependency.

**Rejected alternatives.** Server-side thread enumeration/persistence, client
replay buffers, polling, route machinery, a component framework, and another
state store add behavior H4 does not need. A font CDN makes the local shell
network-dependent, while fake bundled font files would be dishonest evidence.
Prebuilding H5/H6 surfaces or ornamental scaffolding would violate the M1 scope
fence and least-attention invariant.

## 012 — One-shot first-chat memory gate [P1.2.1a–c, P2, P3]

**Decision.** Adopt Garden A-019 as the executable H5 boundary. Wrap the
framework-neutral turn runner with one process-lifetime gate attempt per thread:
the first ordinary chat prepares against Spine, resolves one `RunLoop`-owned
future from a strictly correlated browser decision, commits with the
server-held injection ID, dismisses, and passes the exact final block as
system-adjacent pydantic-ai instructions. `/remember` neither opens nor consumes
the attempt. Source the context window from positive
`MODEL_CONTEXT_TOKENS=1000000`, aligned with the default M3 model.

Carry the full C.4 scored-card shape over exact `gate.open`/`gate.commit`
extensions and render full bodies, total score, UUID, and all six raw M1 feature
scores in a native modal dialog. A plain × means `not_relevant`; Alt-× or touch
hold exposes Wrong/Never; near misses are explicit add-backs. Keep Stop and
Continue inside the modal, preserve choices only for its mounted lifetime, and
reject Escape, backdrop, queued prompt, malformed cards, stale correlation,
membership drift, duplicate IDs, and double submission. Only a typed Spine
prepare/commit failure fails memory open with a visible warning and a memoryless
chat call; validation and programming faults remain run errors.

Verify the entire path with a fixture that keeps the production SPA, WebSocket,
daemon, run loop, typed client, and deployed Spine, replacing only the
downstream chat model with a streaming deterministic `FunctionModel`. Seed and
clean only retained exact IDs, pin four cards, force one regular near miss with
a one-token fixture context, hash arbitrary prompts in traces, and preserve
separate desktop/mobile traces and rendered evidence. B.6 rule 8 adds a
first-person SOP, fail-open screenshots, and unscripted friction alongside the
deterministic assertions.

**Motivation.** A server-owned future makes the hard pause a lifecycle fact,
not UI timing, while exact correlation and membership validation keep browser
state from becoming authority. Dynamic instructions preserve the user prompt
as user data and place committed memory where the model expects trusted
context. Native dialog/inert behavior, sticky 44px controls, and full raw-score
cards make the one consequential review interrupt legible on desktop and
phone. Deployed-Spine evidence covers the semantic path without spending or
masking a hosted chat call.

**Rejected alternatives.** A timeout or automatic continue violates ADR-005.
Letting `/remember` consume the gate surprises the next ordinary chat. Trusting
the browser's injection ID, retrying stale commits, or caching an offline block
weakens the authority boundary. Rendering M2 weighted contributions would lie
about C.4's raw features. Folding command parsing into the agent adapter couples
service routing to pydantic-ai, so the parser lives in a small framework-free
module. H6 editing, per-prompt rescoring, retry UX, durable gate persistence,
and explanatory training copy remain later work rather than H5 scope creep.

## 013 — Turn-bound removals and conservative save scope [P1.2.1a, P1.4]

**Decision.** Carry committed gate removals into the model adapter as an
immutable, trusted, per-run set of memory IDs. The adapter places that set on
the fresh `MemoryToolContext`; search overfetches only enough to replace
excluded rows within C.4's 50-result wall, removes excluded IDs before
rendering, and then reapplies the requested limit. The exclusion expires with
the run rather than mutating Spine or becoming a thread blacklist. A-023 remains
the authority for resolving `wrong_removed` units under the hard pause before
this model run begins.

When a project-scoped save has no current project, mark that trusted run
context and surface the missing-context result. Reject every later global save
in the same run, and instruct the agent that global fallback requires explicit
user confirmation in a later user turn. A fresh run context is the boundary
after that confirmation; no model argument can clear the guard.

**Motivation.** Gate corrections must bind every memory path visible to the
same answer, not only the precomputed final block. Filtering at the owned tool
boundary closes search re-entry without changing scorer state or the completed
Spine contract. The save guard converts the v2.16 no-silent-broadening rule
from prompt etiquette into a deterministic same-run wall while still allowing
the user to make a different explicit choice later.

**Rejected alternatives.** Prompt-only exclusion can be bypassed by a tool
call, while deleting or tombstoning every rejected unit would change C.4
lifecycle semantics. A persistent thread blacklist would make a one-turn gate
choice outlive its contract. Automatically retrying project saves globally
violates P1.4 authority boundaries; permanently banning later global saves
would ignore an explicit user correction. A second confirmation UI is not
needed for this tool boundary because the later user turn supplies the
confirmation boundary, while A-023 separately owns the typed correction stage.

## 014 — Trusted live-memory panel and frozen thread context [P1.2.1d, P1.3]

**Decision.** Adopt Garden A-024 as the H6 browser boundary. Keep the panel on
the existing bidirectional WebSocket envelope and derive principal, machine,
editor, PATCH reason, and injection ID in the daemon. Page the complete C.4
ACTIVE list, filter it to the configured principal before it crosses the
browser boundary, and correlate every state, conflict, or safe error to the
request envelope.

Bind each successfully committed injection's exact canonical fragments to its
server-held member IDs in a daemon-lifetime per-thread registry. A panel remove
submits `mid_thread_removed` with that registry's injection ID, mutates the
registry only after `{ok:true}`, and persists the removed ID in the thread's
memory-tool exclusions. Serialize that feedback boundary with the complete
model run so a successful removal cannot race a later provider request that
still holds stale instructions or tool context. Before each later turn, remove
historical dynamic memory blocks and supply exactly the registry's current
block. Body edits and manual pins use the displayed revision once, surface the
typed current unit on a validated CAS conflict, and leave the already-committed
thread block frozen.

Render a persistent restrained memory rail on desktop and a focus-contained
drawer at 390×844. Treat daemon state as authoritative: show current-context
versus stored state, permit Remove only for current members, preserve an edit
draft across a conflict, and require the user to retry explicitly. Refresh
after authoritative thread snapshots and completed runs, plus direct user
requests; do not poll.

**Motivation.** Exact fragment retention preserves the committed injection
event rather than reconstructing it from mutable MemoryUnits. The shared
run/feedback boundary makes “next model call” a concurrency guarantee, not a
UI timing assumption. Principal filtering and server-owned provenance keep the
browser useful without making it an authority, while visible CAS replacement
preserves deliberate human control.

**Rejected alternatives.** Browser-supplied identity or injection IDs create
an authority leak. Re-rendering current context after edit or pin violates the
frozen-injection contract. Retrying a 409 silently overwrites concurrent work.
Polling adds traffic and race states that snapshot/run completion already
cover. Callable live instructions and a second persistence layer are not
needed once feedback and provider runs share one narrow serialization
boundary.

## 015 — Composer hit-target correction [P3]

**Decision.** Raise the chat textarea's minimum rendered height from 32px to
44px after the H6 live responsive audit measured the actual interactive
element rather than its larger surrounding form. Keep the existing composer
layout, typography, and auto-growth ceiling unchanged.

**Motivation.** A visually generous wrapper does not make its nested textarea
an adequate phone target. Correcting the deepest local control closes the
observed accessibility defect without redesigning the chat shell.

**Rejected alternatives.** Treating the wrapper as the hit target would make
the evidence untrue. Enlarging every composer dimension or adding a separate
mobile layout would exceed this local P3 remedy.

## 016 — Safe rich text, thread-owned model truth, and keyword-complete remember [P2, P3]

**Decision.** Render assistant content with `react-markdown` plus `remark-gfm`
through a narrow element allowlist covering the H8 headings, emphasis, lists,
tables, and code contract. Keep raw HTML handling disabled so source tags remain
visible inert text, style only through the existing theme tokens, and leave user
messages on React's plain-text path. Carry the daemon-owned resolved model as an
optional nonblank C.7 extension on both `thread.snapshot` and `run.started`;
seed it from the static chat configuration in M1, let the browser refresh its
runtime-only thread state from either authoritative event, and degrade older
daemon frames to an explicit waiting state rather than inventing a model name.

Generate `/remember` metadata with one request-limited, tools-free
`PromptedOutput` completion returning a typed label and keyword list. Normalize
keywords to distinct lowercase terms and reject the draft before persistence
unless two through five nonblank terms survive. Send those terms on the same
user-authored memory create request, and put the SPEC's keyword mandate in the
ordinary memory capability instruction as well.

Ship the local Harness mark as an SVG favicon. It removes the browser's
otherwise automatic missing-favicon request, keeping the product console clean
without adding an asset pipeline or a network dependency.

**Motivation.** A maintained CommonMark/GFM renderer is a smaller security and
correctness surface than a local parser, while the explicit allowlist preserves
the product's restrained typography and keeps provider text out of the DOM
authority boundary. Snapshot/start model state gives the human truthful
per-thread visibility now and one stable display seam for H9 without moving
configuration into the browser or building the M2 selector. One structured
metadata completion closes the live retrieval defect without doubling provider
traffic or allowing a label save to land keyword-less.

**Rejected alternatives.** `dangerouslySetInnerHTML`, `rehype-raw`, and a
handwritten Markdown parser all widen the untrusted-rendering surface. Reading a
Vite environment value would show process configuration rather than the
thread's eventual H9 resolution; implementing the H9 policy resolver or an M2
selector here would cross the packet fence. A second keyword completion wastes a
request, while silently accepting an invalid list recreates the gate-day data
defect H8 exists to close. Suppressing favicon errors in the fixture would hide
a real baseline request instead of closing it in the product.

## 017 — Auditable per-thread model policy and broker-sticky routing [P4, P4.2]

**Decision.** Adopt Garden A-020, A-021, A-025, and A-026 as the executable H9
boundary. Parse exactly `pinned:<model>`, `max`, `elbow`, `slope:<lambda>`, and
`floor:<n>` for the M1 chat role; leave `MODEL_POLICY_CHAT` unset by default so
the existing `CHAT_MODEL` behaves as a pinned route. Resolve immediately before
the first run in each daemon-lifetime thread, retain one immutable resolution,
and pass that exact model/context pair through `run.started`, snapshots, memory
prepare, ordinary chat, and the tools-free `/remember` label call.

Fetch the Artificial Analysis benchmark and model listings as one cache
snapshot, fresh for strictly less than 24 hours, with a single-flight refresh
and no stale reuse. Use `Decimal` prices normalized from dollars per token to
dollars per million tokens. Implement the specified deterministic Pareto,
signed-log elbow, lower-hull slope, max, floor, and tie rules. A zero-priced
elbow frontier and every other unavailable or degenerate table use the existing
static model/context fail-open. Join a selected benchmark canonical to one
executable model-list route under A-026: prefer its single standard route over
explicit variants, accept a sole variant-only route, and otherwise fail open;
take both request ID and context length from that same row.

Every OpenRouter call carries `session_id=thread_id`. Calls selected by a
non-pinned policy additionally sort providers by price; pinned OpenRouter calls
do not. Provider fallbacks remain at broker defaults. Create fresh per-run model
settings, resolve provider clients lazily from the route actually selected,
cache settings-owned Pydantic model objects by resolved route, and retain
broker cache-read and cache-write token counts through the existing usage
envelope and browser state. An explicit pinned policy therefore does not demand
credentials for an unused static `CHAT_MODEL`. Keep the H8 thread-owned model
display seam; the human model selector remains M2 scope.

**Motivation.** One retained resolution prevents the visible model, memory
budget, chat model, and label model from drifting apart as a conversation
grows. Exact decimal policy math and one timestamped broker snapshot make the
economic choice reproducible, while session stickiness preserves the prompt
prefix whose repeated input cost motivated H9. Binding canonical benchmark data
to a concrete standard route avoids silently opting into free, batch, or
extended semantics and makes context accounting truthful.

**Rejected alternatives.** Floats, epsilons, and silently dropping a free
benchmark row make elbow results irreproducible. Reusing an expired table makes
the 24-hour bound false. Selecting a context independently from the request ID
can overstate the actual route. Opaque classifier routing, quantization filters,
disabled fallbacks, an H9 browser selector, and a second label policy all exceed
or contradict the enacted boundary. Closing provider-owned clients through
private Pydantic internals is also rejected; explicit model ownership remains a
small lifecycle follow-up rather than an H9 shutdown hack.

## 018 — Delegate non-default model strings to Pydantic AI [P3]

**Decision.** Keep explicit, settings-owned provider construction for the
OpenRouter, Anthropic, and OpenAI routes exposed in Harness configuration.
For every other provider prefix, delegate provider construction to Pydantic
AI's installed provider registry and normalize its configuration errors at the
Harness boundary. This supersedes Decision 008's rejection of all other direct
providers. The browser still displays one daemon-resolved model per thread;
this does not add a selector or provider-specific Harness settings.
OpenAI's `openai`, `openai-chat`, and `openai-responses` aliases all remain on
the settings-owned credential path. A registry provider whose optional package
is not installed fails as a normalized configuration error rather than leaking
an import exception.

**Motivation.** C.8 requires the cold-start chat path to accept a Pydantic AI
model string, including local providers. Repeating Pydantic AI's provider
matrix in Harness would drift and violate DRY. The three default hosted routes
retain the stronger settings-owned secret boundary, while opt-in providers use
their upstream configuration contract.

**Rejected alternatives.** Keeping the hard-coded three-provider rejection
contradicts C.8. Adding one Harness setting and constructor per upstream
provider duplicates a registry the adapter already depends on. A browser model
selector is M2 scope and is not needed to prove configuration-level model
agnosticism.

## 019 — Journaled model resolution points and cache epochs [P3, P4, P4.2]

**Decision.** Implement SPEC v2.26's `/model <openrouter-model-string>` as a
daemon-owned direct turn on the existing `prompt.submit` lifecycle. This
supersedes Decision 017 only where it called a thread resolution immutable and
required `session_id=thread_id` for every request. Validate the exact broker
model ID with a fresh OpenRouter `/models` request, independently of the
24-hour benchmark cache; take the executable ID and context window from that
exact row. Unknown, unavailable, and blank targets return a visible no-change
result. A valid already-current target still creates a new epoch: the command
is an explicit resolution point, including when the old and new slugs match.

Reserve and acknowledge the command in the existing FIFO before broker I/O,
then fetch its candidate when the turn starts and commit only during successful
terminalization. A successful commit increments the thread's stickiness epoch,
swaps the model/context pair, clears the cacheable-prefix receipt, writes one
`model_change` event into the process-lifetime transcript journal and
structured daemon log, and puts the new daemon-authoritative model on that
event delta before its text acknowledgement and `run.done`. The command's
earlier `run.started` truthfully carries the model that is still active at turn
start. No model or Spine call occurs, provider message history omits the daemon
command, and reconnect snapshots retain the event. Epoch zero preserves
`session_id=thread_id`; later epochs use
`session_id=<thread_id>:epoch:<n>`, so switching back still creates a fresh
cache identity. The sacrificed-prefix field is the final provider response's
own input-plus-output token footprint from the last successful ordinary turn,
not cumulative multi-request run usage.

**Motivation.** The FIFO transaction makes deliberate changes observable and
reproducible without permitting policy drift, while reusing the H8
`run.started`/snapshot display seam keeps one authority for the visible model.
A fresh model-list lookup makes the new context limit truthful even when the
benchmark service or its cache is stale. Terminal-response accounting records
the prefix that can actually seed the next request without double-counting
tool-loop history.

**Rejected alternatives.** Resolving or mutating when `/model` is submitted can
block its immediate acknowledgement and overtake an active turn. Mutating
inside the model task creates cancellation windows between state change and
journaling. Reusing the benchmark cache does not re-fetch context and couples a
human command to an irrelevant benchmark outage. Letting generic nested events
control the browser header creates a second model authority. A new C.7 command
type, browser registry/selector, persistent M1 journal database, or replaying
`/model` into provider history all exceed the v2.26 repair.

## 020 — Installed-wheel local control plane [P4]

**Decision.** Publish the Harness distribution as `nocturne-ai` at product
version 0.1.0 with console command `nocturne`, and pin its local dependency to
the lockstep `nocturne-spine==0.1.0` wheel. Bundle the committed production web
build inside the Harness wheel and compose the installed app against that path;
the existing `harness dev` command remains the only Node-backed path. Store one
generated local config beneath `NOCTURNE_HOME` (default `~/.nocturne`) at mode
0600, ask only for the OpenRouter key, and generate the Spine token, database
password, and machine identity. Use packaged Compose only for a loopback-bound
pgvector container; call Spine's packaged migration seam, then supervise the
installed Spine and Harness processes in the foreground.

**Motivation.** ADR-019 treats onboarding attention as product cost. One wheel
environment, one private config, and one foreground supervisor reach a browser
without exposing repository layout, Node, Alembic paths, or hand-written env
files. Spine remains the sole owner of its migrations and deployable source.

**Rejected alternatives.** A cloned three-repo workspace is the relay's
implementation shape, not a user interface. Shipping Node or building the SPA
at first run violates the prebuilt-assets contract. Duplicating Spine source or
migration logic in Harness violates DRY; containerizing both Python services
adds image distribution to a local path whose wheels already contain them.

## 021 — Fixed-foundation, state-aware cloud reconciliation [P4]

**Decision.** Implement `nocturne deploy` only for the named D1 foundation:
`n8-memory-palace`, `us-central1`, and `n8-memory-palace-db`. Read-only planning
classifies each exact resource as NOOP, CREATE, permitted monotonic UPDATE,
HUMAN, or BLOCKED; apply re-observes and executes only the lawful forward
actions. A missing ACTIVE billed project or PostgreSQL 16 instance blocks
rather than provisioning. Existing credentials and secret versions are never
rotated on a rerun. Images build locally for linux/amd64 from Spine-owned
packaged source; migrations run separately; the runtime identity receives only
Cloud SQL Client and per-secret access. D2 remains a distinct real-TTY gate:
exact armed state is a no-op, complete absence may enter the existing typed
detach confirmation, and partial or drifted state stops for human recovery.

**Motivation.** ADR-019's idempotence is desired-state convergence, not license
to widen D.2 045. Observing before planning makes dry-run truthful and makes a
second apply inert, while the state split preserves D2's deliberate outage
authority and its fail-closed recovery law.

**Rejected alternatives.** Generic project creation, billing/budget changes,
Cloud SQL instance creation, deletes, broad IAM, Cloud Build, automatic D2
cleanup, and non-interactive breaker confirmation all cross explicit human
boundaries. Treating a partial breaker as fresh would adopt unknown identities,
keys, triggers, or queued destructive messages.

## 022 — Broker responses become synchronous receipt batches [P4]

**Decision.** Capture each new Pydantic AI `ModelResponse` at the existing turn
adapter and translate its nonzero usage into A-027 receipt lines before the turn
returns. Request usage explicitly asks OpenRouter for native accounting. The
run loop's emitter exposes its already-owned run and prompt ULIDs; trusted tool
context supplies principal, machine, agent path, and thread. Ordinary chat is
`purpose=building`, the label completion for `/remember` is
`purpose=remember`, and a successfully created memory id is attached when
available. Provider response id is the request `ref`; request-id detail and the
first receipt ULID are the declared fallbacks.

OpenRouter/OpenAI-style prompt totals subtract reported cache reads and writes
to produce fresh input; direct Anthropic input is already its fresh class and
is not subtracted. Reported reasoning at or below output is split from ordinary
output so quantities do not double-count it. Native aggregate USD is allocated
token-pro-rata with a twelve-decimal exact remainder and marked `allocated`;
one-line cost is `measured`, and missing cost remains NULL. Downstream provider
is preferred over the broker name, while the broker and raw billing details
remain in `meta`. A receipt failure emits a sanitized `spend_unavailable` event
and makes the run terminally fail; there is no async retry queue.

**Motivation.** The adapter is the first common point that sees every tool-loop
response, normalized usage, broker-native cost, and daemon lineage. Recording
there avoids provider-specific HTTP forks and preserves A-020's one broker
seam. Exact aggregate preservation is dollar-true; the allocated basis admits
that token-pro-rata is not a claim about the broker's undisclosed class rates.

**Rejected alternatives.** Run-level cumulative usage loses one-ref-per-request
grain and downstream provider detail. Emitting zero cache rows pads the ledger
with non-purchases. Treating all prompt totals alike double-counts direct
Anthropic cache usage or understates OpenRouter fresh input. Background writes
can lose charged work, and silently continuing after a failed receipt would
make Vitals look healthier than the bill.

## 023 — Retire the closed-M1 regex fence [P4]

**Decision.** Remove the repository pre-commit hook and CI step from Decision
002 now that Garden report 035 has closed M1. The hook encoded M1's forbidden
feature ledger; it is not a general product-correctness check, and several of
those feature families are now expressly scheduled M2 work. Packet scope stays
governed by the current Garden board and focused packet law. Lint, tests,
packaging checks, and contract evidence remain CI gates.

**Motivation.** The closed-milestone regex rejected the enacted M2A spend
contract. Leaving a stale guard in place makes lawful work indistinguishable
from scope drift and invites bypassing a check whose premise no longer holds.

**Rejected alternatives.** `--no-verify` would conceal the mismatch and still
leave CI red. A milestone switch whose M2 branch does nothing is ceremonial
machinery. Rewriting the regex for every packet duplicates Garden authority in
two product repositories and cannot express packet dependencies reliably.

## 024 — One isolated bridge for the first-party rack [P2.5]

**Decision.** The rack host owns the sole Zustand/WebSocket adapter and renders
every first-party surface in a sandboxed iframe on `rack.localhost`, an origin
distinct from the local shell. A transferred `MessagePort` exposes exactly the
versioned event, query-plus-`as_of`, and selection surfaces. The frame manifest
scopes readable C.7 streams and permitted C.7 actions; the host rejects an
undeclared action. Both handshake directions pin the expected local origin, so
a navigated frame cannot impersonate a resident and acquire the bridge. Rack
documents are served with `connect-src 'none'`, no
forms, frames, workers, objects, or media, while the main shell refuses to be
framed. The compiled M2 modules are the only loadable residents; M3 still owns
folder loading, hot reload, the public authoring SDK, and the contributor
skill.

Use a twelve-column, twelve-row host grid. The fixed header consumes one row;
the thread, chat, and memory modules share the remaining eleven. A horizontal
resize clamps the selected manifest bounds and trades whole units with its
adjacent module, preserving a twelve-unit row. Drag/drop or Alt+arrow reorders
the modules. The current layout auto-restores locally, and one explicit saved
set can be restored or replaced; this is the sole currently implemented mode.
`ResizeObserver` rectangles cross the same bridge as resize events. NEO-NOIR
is a token-only default layer over the modules, with one semantic danger color.

**Motivation.** P2.5 exists so the shipped interface is a replaceable factory
opinion without privileged first-party plumbing. An isolated origin makes the
iframe boundary real while still allowing the built assets to load; the CSP
turns “no network egress” into a browser wall. Trading units with a neighbor
keeps the rack constrained and deterministic instead of creating overlap or
hidden overflow. Keeping the bridge serializable gives M3 one delivery seam
instead of a second API.

**Rejected alternatives.** An in-process provider shaped like the future API
would not satisfy ADR-023's sandbox law. Same-origin frames can remove their
own sandbox. Freeform pixel windows violate the grid-unit resize law. Loading
arbitrary plugin folders or inventing parameter bindings in M2B would pull M3
and M2J into this packet.

## 025 — Capture-first local transcript journal [P3]

**Decision.** Write one versioned append-only JSONL per opaque thread beneath
`NOCTURNE_HOME/transcripts`. Capture immutable snapshots when each user or
assistant message is created or terminally updated, and capture every
daemon-authored C.7 run event before live delivery; this includes deltas,
usage, gates, errors, terminal events, and the `/model` `model_change` event.
Every captured message carries ADR-016's `parentId` now, including forward
continuity across daemon restarts. A queued prompt initially names the latest
message that already exists; when its predecessor's assistant row lands, the
prompt is re-journaled with that final parent. Each message row also records
the current logical tail, so a revision to an earlier queued message cannot
move restart continuity backward. M2D reads only that durable tail id for the
next link — it never hydrates messages or changes the process-local snapshot
contract. Snapshot resyncs and panel query replies are serving artifacts
rather than new transcript events and are not copied back into the journal.

Map thread ids to SHA-256 filenames instead of trusting them as paths. Create
the transcript directory and files at modes 0700 and 0600, append with
`O_APPEND`, and `fsync` every complete standard-JSON line before the run
advances. An advisory file lock preserves record boundaries if another local
writer touches a file; conversation scheduling and tail ownership remain the
single daemon's single journal. Roll a failed partial append back to its
starting offset, separate any pre-existing incomplete tail before resuming,
and refuse symlinked or non-regular thread files. Open the transcript root as
a no-follow directory before opening a hashed child, and refuse a root beneath
any git worktree. The initialized home is propagated to both local services so
an overridden `NOCTURNE_HOME` cannot split configuration and conversation
state. Any capture failure poisons the run loop, including work already in
flight: later work is refused instead of continuing with an unjournaled or
half-mutated thread.

**Motivation.** Item 4 requires capture now without importing M3's session
table, tree serving, rewind, or Cube query surface. Self-contained message and
event rows preserve everything needed for that later backfill, while seeding
`parentId` honors ADR-016's first-persistent-store requirement without
activating tree behavior early. Synchronous durable appends make a detached
browser or daemon restart irrelevant to capture and make a write failure loud
instead of silently claiming persistence.

**Rejected alternatives.** Loading JSONL into `thread.snapshot` would pull M3
serving into a capture-only packet. SQLite or a `session_message` table would
pre-build the M3 schema. Logging only WebSocket traffic loses events while no
client is attached; logging resync snapshots duplicates old history. Raw
thread ids permit path traversal. Git storage violates the explicit push-leak
wall, and buffered best-effort writes can lose the exact tail this packet
exists to preserve.

## 026 — Vitals crosses the existing rack query bridge [P2.4, P2.5, P4.1]

**Decision.** Adopt Garden A-028 and its collision repair A-029 as the M2C
surface contract. The owner daemon
uses its existing Spine bearer credential to fetch the live Vitals snapshot,
then exposes that typed response only through ADR-023's public rack query
surface. The sandboxed first-party resident receives neither the credential nor
a private transport and keeps `connect-src 'none'`. Non-now requests remain a
typed `historical_unavailable` result; upstream failures become a sanitized
module-local failure and do not disable Chat.

The daemon's typed Spine mirror rejects a snapshot that omits or duplicates
A-028's gauges, changes their enacted availability status, breaks lane order or
A-029 key identity, moves a sample outside the open trailing-hour window, or
fails exact dollar/receipt/unpriced conservation. Required nullable members
remain required on the wire: absence is not interchangeable with an explicit
honest null.

Render the server-grouped exact-string total, purpose, and model lanes in one
full-width bottom rack strip. JavaScript may map values to SVG coordinates but
does not regroup or sum currency. Collapse reallocates whole grid rows to the
existing panels, mobile starts collapsed, and expanding reflows the rack rather
than overlaying Chat's composer. Click or keyboard activation owns lane focus;
hover and touch scrub publish the selected minute with that focus across the
shared selection surface. Selection is a button and its quantitative timeline
is a separate accessible slider, so keyboard value movement is explicit.
Sparse server buckets remain disconnected rather than inventing a trend across
minutes with no receipts. Deterministic fixture data is intrinsically marked by
its own server identity; a query string on the owner app cannot opt into the
fixture banner.

**Motivation.** Reusing the one declared query and selection bridge proves the
first-party module lives within the same public boundary promised to future
residents. Server-owned grouping preserves dollar truth. A rack-resident strip
keeps spend continuously legible without adding another page or sacrificing
the owner's primary conversation surface on a phone.

**Rejected alternatives.** Giving the iframe a Spine token or network access
breaks the isolation contract. A new plugin loader, SDK, registry, or parameter
system pulls M3/M2J into M2C. Browser-side dollar aggregation creates a second
ledger. A fixed overlay can hide the composer, while a separate dashboard page
would not satisfy the resident-rack requirement.

## 027 — Re-score ordinary messages inside the model/feedback boundary [P1.2, P1.4]

**Decision.** Adopt Garden A-030 as the M2G owner-path contract. Keep one
daemon-lifetime registry per thread for current, human-confirmed, explicitly
excluded, and event-source membership. The first ordinary message still opens
the existing gate; its survivors become confirmed. Every later ordinary
message prepares autonomously while serialized with context-changing panel
feedback, replaces the bound model block from Spine's canonical response, and
publishes an unsolicited authoritative panel refresh only when membership
changes. `/remember` remains its own command path and does not re-score.

Remove moves a current member into the thread exclusion set only after Spine
accepts feedback. Re-add resolves the active current MemoryUnit, records
`mid_thread_added` against the same event source, and restores it as a confirmed
lock. The panel exposes Re-add only for an explicitly thread-excluded item. No
post-first prepare opens a modal; an upstream failure remains visible and fails
open with the prior trusted context.

**Motivation.** One serialized boundary ensures the model never races a human
remove or re-add and receives the exact panel membership the owner sees. Spine
owns scoring and frozen rendering; Harness owns ephemeral conversational state
and presentation. This keeps the authority split narrow and testable.

**Rejected alternatives.** Client-side rescoring duplicates the canonical
scorer and leaks authority into an iframe. Treating removal as a corpus edit
loses its thread-local meaning. Polling the panel adds latency and still races
the model boundary. Persisting thread context in a new Harness database would
pre-build later session infrastructure outside M2G.

## 028 — One thread-owned registry seam for the model device [P2.5, P3, P4]

**Decision.** Adopt Garden A-034. Keep descriptor validation, current values,
daemon-lifetime replay history, named-model resolution, and change/refusal
publication behind one RunLoop-owned parameter boundary. The first-party MODEL
DEVICE reaches it only through the public rack query/action API and declares
all six bindings in its control-plugin manifest. Request parameters live on
the thread's immutable model resolution value and are copied into each fresh
broker settings body; a selector change preserves them while starting the
standing new cache epoch. CURRENT follows shared thread selection. GLOBAL is
an honest read-only registry/default view because M2J ships no global writable
descriptor.

**Motivation.** One owner of model truth prevents the header, registry, and
broker request from drifting apart. Publishing accepted and refused writes as
C.7 events makes controls replayable and lets M2D capture them without turning
the capture journal into the forbidden pre-M3 session server. A read-only
GLOBAL view obeys the rack-wide scope law without fabricating a global
temperature whose effect the product cannot define.

**Rejected alternatives.** Browser-owned values or direct provider writes
would bypass descriptor authority and disappear from the journal. A second
settings store would compete with RunLoop's model resolution. Hydrating
parameter state from transcripts would violate M2D's capture-only fence.
Resurrecting MODEL_INTELLIGENCE_FLOOR would reverse A-021; a global floor control
can exist only if later law binds the current policy grammar to the registry.

## 029 — Memory instruments use the public Rack bridge [P2.4, P2.5, P4]

**Decision.** Adopt Garden A-035. Add Memory Graph and Injection Console as
first-party sandboxed Rack overlays with only the public query, action,
selection, and scope surfaces. The daemon owns Spine credentials and translates
GLOBAL to a null corpus/thread filter and CURRENT to the selected thread's
authoritative committed context. Node selection publishes a memory identity;
the existing Memory Palace editor remains the only edit surface.

The Injection Console binds exactly the eleven enacted scorer descriptors.
“Enact version” creates a new version, while learner proposals use their
distinct activation action. Gate and Palace cards read server-recorded weighted
contributions and say “Not scored yet” when no event exists. Vitals applies the
same persisted GLOBAL/CURRENT scope control and routes CURRENT to thread receipt
lanes.

**Motivation.** Reusing the Rack seams keeps credentials and authority out of
residents, while selection joins graph inspection to the already proven CAS
editor instead of creating competing controls. Exact server contributions keep
the UI explanatory without making it an accountant.

**Rejected alternatives.** A second graph editor violates DRY and CAS
ownership. Three-dimensional rendering, bulk graph actions, and cross-Palace
views are M3. A preview button would claim M2P what-if semantics that M2K does
not enact.

## 030 — Isolate fixtures by reachability; spool receipts beside the journal [P3, P4.1]

**Decision.** Adopt Garden A-038. Give every scenario app the same enforced
identity, product-port refusal, root redirect, verified full-viewport banner,
foreground launcher, and temporary browser-profile contract. The owner app
offers a narrow one-time cleanup only for exact titles generated by the known
pre-M2O fixture prompts; it never guesses from arbitrary title text or clears
the catalog wholesale.

Put failed spend batches in an owner-local atomic receipt spool beneath
`NOCTURNE_HOME`, retaining stable event IDs and replaying oldest-first through
the existing Spine endpoint. The running process retains a memory fallback if
the spool itself is unwritable. The daemon enriches the public Rack Vitals
projection with queue state while leaving Spine's canonical A-028 response and
M2M's dollar reconciliation authority unchanged.

**Motivation.** Reachability—not source-directory intent—is what protects the
owner from a fake, so port refusal and server-verified identity belong at the
fixture boundary. Stable event IDs make a tiny file spool sufficient for
exactly-once replay through A-027. Local queue visibility closes the hours-long
gap before scheduled broker reconciliation without inventing dollar drift.

**Rejected alternatives.** A mock-mode flag would violate B.6 rule 10. Merely
changing README ports leaves an accidentally launched fixture reachable on
8765. Clearing all local storage risks real navigation metadata. A second
database or general job queue is unnecessary for a handful of immutable
receipt batches, and marking the turn failed would preserve the bug M2O exists
to remove.

## 031 — Measure context total; disclose the category estimate [P2.2, P2.5]

**Decision.** Adopt Garden A-039. Record the terminal broker response's
per-request input tokens beside the immutable resolved model context length.
Estimate the four owner-facing categories from the exact memory injection and
owned capability definitions, assigning the broker-total remainder to history.
Expose CURRENT and GLOBAL projections only through the public Rack query seam,
and place the compact CONTEXT BARS module beside Palace Vitals.

The 80% line is presentation only and explicitly says compaction is not active.
M2R does not mutate history, warn, block, or add a context-policy service.

**Motivation.** The broker owns the credible total but does not report a
category split. Separating that measured fact from a plainly labelled estimate
gives the owner useful pressure visibility without false precision or a second
token authority.

**Rejected alternatives.** Calling the cumulative run usage the current
context would overcount multi-request tool turns. Presenting locally counted
categories as provider facts would hide uncertainty. Instrumenting provider
internals or building compaction policy now would exceed the packet and create
machinery M3 owns.

## 032 — Syntax-ratcheted test motivation and inverse law index [P4]

**Decision.** Adopt Garden A-040. Ship a repository-local, standard-library
checker that reads Python test docstrings and JavaScript test JSDoc, accepts
only the enacted citation grammar, and grandfathers only an exact normalized
source digest. Run it from both the local pre-commit configuration and CI.
Generate the law-coverage artifact from the same scan rather than maintaining a
second hand-written index.

**Motivation.** A filename exemption would let an old test change forever
without explaining its purpose. A source digest makes the temporary baseline a
real ratchet, while one scanner keeps enforcement and coverage from disagreeing.

**Rejected alternatives.** Enforcing prose quality with keyword heuristics
would manufacture confidence the machine cannot justify. Sharing the script
through a sibling checkout would break installed and standalone repository
operation. Auto-inserting generic docstrings would disguise the human sweep as
completion.

## 033 — Evolve owner config in place before lifecycle commands [P1.3, P4]

**Decision.** Adopt Garden A-041. Move local config to version 2 by atomically
upgrading a private version-1 file in place, preserving the generated secrets
and adding only bounded backup-generation retention. Pin the packaged Compose
database by its multi-platform OCI index rather than an architecture-specific
manifest.

**Motivation.** Backup and restore cannot be durable if a routine package
upgrade strands the owner's existing config or silently changes the database
image beneath it. The first config transition proves that evolution is a
preserving operation before recovery commands depend on it.

**Rejected alternatives.** Reinitializing would rotate secrets and disconnect
the existing Palace. Treating missing fields as permanent implicit defaults
would leave no versioned migration trail. Pinning one architecture would make
the same wheel behave differently on Apple Silicon and cloud build hosts.

## 034 — One verified local backup authority [P1.3, P4]

**Decision.** Adopt Garden A-042. Stream PostgreSQL's custom archive from the
already-running packaged Compose database into a private temporary generation,
verify it with the matching container's `pg_restore`, record its digest, size,
image, revision, reason, and ULID in one receipt, then atomically publish it.
Manual backup and the local pre-migration path call the same writer; retention
deletes only generations that fully validate against that receipt contract.

**Motivation.** Restore, migration safety, pruning, and doctor need one fact to
trust. A receipt that can be checked without secrets makes the archive
self-describing, while temp-then-rename prevents a crash from promoting a
partial dump. Reusing the pinned database image for dump and verification keeps
the installed wheel free of a second PostgreSQL client toolchain.

**Rejected alternatives.** A raw SQL text dump is larger and less suitable for
side-by-side restore. Installing host `pg_dump` creates version drift. Naming a
directory a backup without verifying its archive would make retention capable
of deleting good history in favor of corrupt output. Deleting unfamiliar files
would turn a bounded product cleanup into broad filesystem authority.

## 035 — Read-only lifecycle doctor with an early disk boundary [P1.3, P4]

**Decision.** Adopt Garden A-043. Add `nocturne doctor` as one read-only local
inspection that measures database, journal, backups, and free space; revalidates
every recognized backup against the existing A-042 authority; and warns at the
greater of 5 GiB or ten percent free. Preserve distinct healthy, warning, and
failed exit statuses.

**Motivation.** Mandatory history can fail closed safely only after the owner had
a useful warning. Rechecking the same receipt, digest, permissions, and archive
format used at publication also keeps backup confidence from becoming a stale
claim.

**Rejected alternatives.** A background notifier would create a new attention
channel before the enacted Deck threshold exists. Automatically deleting data
would turn diagnosis into recovery policy. A second backup parser would let
retention and doctor disagree about which generations are real.

## 036 — Split resource observation at the process boundary [P1.3, P2.4, P4]

**Decision.** Adopt Garden A-044. Let Spine report the database bytes it owns,
then enrich that Vitals object at the Harness Rack boundary with current daemon
RSS, monotonic uptime, and owner-local disk, journal, and backup measurements.
Reuse the same local storage reader for doctor and startup warning.

**Motivation.** A useful resource gauge must be honest about where each number
comes from. Harness cannot infer Cloud SQL size from its local disk, and Spine
cannot observe the owner's daemon process or filesystem. The existing Vitals
enrichment seam is the one place those facts can meet without creating another
monitoring service.

**Rejected alternatives.** Adding psutil for one process number expands the
install surface unnecessarily; the supported host already exposes current RSS
through `ps`. Polling Docker for database volume size would be local-only and
false for the owner's cloud Palace. A popup would violate the passive Vitals
and least-attention law.

## 037 — Switch local restore through one durable volume pointer [P1.3, P4]

**Decision.** Adopt Garden A-045. Make the active PostgreSQL volume a private,
versioned config value. Restore and migrate a candidate volume in isolation,
compute the rollback manifest from both live databases, and change that one
pointer only after the exact backup-bound confirmation. Retain the former
volume with a private rollback receipt.

**Motivation.** Docker volumes cannot be renamed. Copying restored files into
the existing volume would be an in-place replacement wearing a safer name, and
changing Compose project identity would orphan every other lifecycle command.
One constrained pointer makes the switch durable and mechanically reversible.

**Rejected alternatives.** Raw filesystem copying bypasses PostgreSQL's restore
semantics. Reusing the live container cannot prove side-by-side validity.
Deleting the former volume would erase the owner's fastest recovery path, and
keeping candidates after cancellation would accumulate ambiguous Palaces.

## 038 — Prove the provider backup before owner-cloud migration [P1.3, P4]

**Decision.** Adopt Garden A-046. Create one uniquely described Cloud SQL
on-demand backup, capture its operation and backup IDs, wait for that operation,
independently describe the completed backup, and atomically persist the safe
metadata under the owner's private Nocturne home before invoking Alembic.

**Motivation.** Submission is not recoverability. A migration can begin only
after the provider says the exact backup is successful and the owner has a
durable locator that survives terminal output and process exit.

**Rejected alternatives.** Treating the latest scheduled backup as this run's
receipt would not prove ordering. Waiting without describing the backup would
prove only operation completion, not a usable backup object. Automating restore
or pruning cloud backups would expand an evidence seam into destructive cloud
lifecycle authority the packet explicitly does not grant.

## 039 — Keep scorer consequence inside the public Rack bridge [P1.2.3, P2.5]

**Decision.** Adopt Garden A-047 and A-048. The Injection Console uses three
explicit public Rack actions: simulate, exact-receipt force, and read-only
proposal audition. The daemon supplies principal and machine identity behind
that boundary; browser requests cannot claim either. Any knob edit clears the
DEEP receipt, while an audition result may be fanned out inside the host only
as a presentation mark on the live Gate and Memory Panel.

**Motivation.** The owner needs to see consequence before authority changes,
but the browser must not become a second scorer or an identity authority. One
typed bridge keeps credentials and replay in the owned services while allowing
all three existing views to explain the same comparison.

**Rejected alternatives.** A private console fetch would bypass Rack
permissions. Persisting audition overlays would contaminate commit and
feedback. A confirmation dialog would add friction without proving that the
displayed evidence still matches the values being forced.

## 040 — Select the Palace rung in one private config [P4]

**Decision.** Add an explicit local-or-remote Palace mode and Spine origin to
the existing versioned Nocturne config. The installed daemon remains the same
on both rungs. Local mode retains Docker, migrations, Spine, and backup
lifecycle; remote mode verifies the configured Spine and starts only the
packaged daemon. Existing version 3 configs upgrade atomically to explicit
local mode.

**Motivation.** The owner's cloud Palace already works, but reaching it through
a sourced checkout env and a developer command makes the more capable rung
harder to start than the local one. One config lets `init` and `up` remain the
whole startup vocabulary without turning a deployment choice into a second
product.

**Rejected alternatives.** Reading the repository `.env` would preserve the
checkout dependency the packet removes. A second remote-only config format or
command would fork the capability ladder. Starting a local Spine as a proxy
would add an unused service and blur which Palace owns the data.

## 041 — Separate credential custody from schema observation [P1.3, P4]

**Decision.** Represent a migration whose revision could not be queried as
`UNOBSERVED`, never drifted. Under D.2 096, ordinary `nocturne deploy` recognizes
only the exact fixed-owner shape (foundation, database, built-in user, and
managed secret all exact; authentication fails), offers one plain consent, and
then calls the narrow alignment operation inline. That operation first persists
a verified Cloud SQL backup receipt, resets the user through a private flags
file, adds one secret version through stdin, and disables superseded enabled
versions. The same receipt remains bound to the same run's later migration.
After the reset and secret rewrite both succeed, publish a private non-secret
custody receipt in the Nocturne home. Its absence is the one-time alignment
signal; its exact fixed-target fields prevent future software updates from
rotating credentials again.

**Motivation.** Credential disagreement says nothing about `alembic_version`.
Treating it as schema drift hid the real remedy, while teaching every deploy to
reset credentials on broader drift would turn a one-use recovery grant into
standing authority. One enabled secret version gives the runtime an unambiguous
`latest` value without deleting the audit history. Accepting `nocturne up`'s
version prompt passes that consent into deploy so the owner answers once.
Successful authentication alone is not durable proof that this deployer minted
the credential, because the hand-built password happened to remain valid.

**Rejected alternatives.** Adopting an unknown hand-built password cannot prove
custody. Printing or passing the password in argv leaks it. Deleting the old
secret version discards useful history. Rotating on any mismatch could break a
recoverable service during an ordinary dry-run/apply cycle. Asking again inside
deploy after `nocturne up` already received consent would make the promised
one-step update two steps.

## 042 — Isolate registry credentials without hiding Docker routing [P1.3, P4]

**Decision.** Give registry login and Buildx one temporary Docker configuration
that retains only `currentContext`, `cliPluginsExtraDirs`, and links to the
existing Buildx, plugin, and context state. Persistent registry auth,
credential stores, and credential helpers never enter that configuration.
Preflight runs both `docker buildx version` and `docker info` through this exact
environment before an owner-cloud receipt can be minted. A post-custody owner
update still begins with its own fresh verified receipt and preserves the
image → service → migration → authenticated-verification order.

**Motivation.** An empty `DOCKER_CONFIG` protected registry credentials but also
hid Homebrew Buildx and the Colima context. The first exact-path proof therefore
passed in one environment and the real build failed in another after consuming
the receipt. Credential isolation is useful only if the preflight and build see
the same non-secret routing facts. The post-custody ordering remains explicit
because a completed reset must not silently turn a resumed owner update back
into migration-first execution.

**Rejected alternatives.** Copying the whole Docker configuration would copy
persistent registry credentials and helpers into the build sandbox. Logging in
through the owner's persistent configuration and logging out afterward could
erase an existing credential. Invoking a Homebrew plugin path directly would
hard-code one workstation layout and bypass Docker's configured plugin seam.
Treating the consumed receipt as reusable would violate D.2 096/097.

## 043 — Resolve one web build without synthesizing package files [P4]

**Decision.** The packaged factory serves the wheel's private `_web` directory
when it exists. In the canonical editable checkout it instead serves the
existing `web/dist` directly, or invokes the existing web builder once when
Node.js is available. It never copies checkout output into the package tree.
When no build can be materialized, the daemon stays reachable long enough to
return one plain 503 with the remedy, and startup treats that first refusal as
terminal instead of polling it again.

**Motivation.** Hatch creates `_web` only while building a wheel, but the owner
runs the same command from an editable checkout. Both layouts already have one
canonical copy of the same compiled rack; selecting the copy that belongs to
the active layout keeps the two startup paths equivalent. A permanent refusal
is actionable state, not liveness noise, so repeating it spends attention
without adding information.

**Rejected alternatives.** Recreating the gate's hand-copy would leave stale,
ignored package files that can mask a changed canonical build. Rebuilding on
every startup would add needless Node work when either valid build already
exists. Continuing to poll a deterministic 503 would preserve the wall of log
lines and hide the response's exact remedy.

## 044 — Bind immutable releases to source and reuse verified backup custody [P1.3, P4]

**Decision.** Hash the exact packaged Spine build context by relative path,
mode, and bytes. Publish that digest as a companion immutable Artifact Registry
tag on the same image as the semantic version. Observation accepts an existing
version only when its image also owns the expected digest tag; otherwise the
planner refuses until the Spine version is bumped. Rung 2 `nocturne backup`
uses the existing verified Cloud SQL on-demand receipt path with the ambient
human-owner gcloud identity and does not enter deployment discovery or grant
reconciliation. `up` and read-only `doctor` share one daemon dependency
inspector; only `up` may materialize a buildable web app.

**Motivation.** An immutable version tag prevents overwriting bytes but cannot
by itself reveal that local packaged source changed without a version bump. A
digest companion makes that comparison observable before Buildx tries the
forbidden push. The cloud migration path already proves provider completion and
persists private recovery evidence, so using it for an explicit owner backup
keeps one recovery authority. Sharing the startup inspector makes doctor's
promise mechanically cover the same assets, port, and rung-specific toolchain
that startup will use without turning diagnosis into mutation.

**Rejected alternatives.** Rebuilding and comparing image bytes would consume
work before the version guard and would make a dry-run depend on Docker.
Mutable metadata outside the immutable repository could drift away from the
image it describes. A second Cloud SQL backup implementation would duplicate
verification and receipt rules. Letting doctor run npm would violate its
read-only contract, while separate readiness checks would invite parity drift.

## 045 — Annotate mis-stamped decisions without inventing learner state [P1.2.2, P4]

**Decision.** Preserve an explicit evidence annotation for the two M2X seed
decisions stamped `harness-browser`, classifying them under their authoritative
`m2x-sop-verification` session identity. Do not mutate append-only decision
history or add a training-exclusion column. Queue decisions remain outside the
enacted learner input, which is `injection_event`; their floor eligibility is
therefore false by source boundary. The owner API now removes identity from the
browser contract and stamps the daemon's configured identity at the trusted
boundary.

**Motivation.** F023 combined a real provenance defect with an apparent learner
contamination. Fixing the authority inversion prevents recurrence. Recording
the historical classification preserves the scout observation and makes its
intended treatment reviewable if learner inputs expand, while stating the
current source boundary proves the 25-signal floor was never contaminated.

**Rejected alternatives.** Rewriting stored decision provenance would destroy
the observed failure. Adding a database migration or learner exclusion path for
rows the learner never reads would create dormant policy and imply a false
contamination. Leaving only prose in the relay report would make the two exact
records and their classification difficult to audit later.

## 046 — Let rack documents shrink below the owner shell floor [P2.2, P2.4, P2.5]

**Decision.** Keep the owner shell's 320-pixel minimum, but remove that minimum
inside documents loaded as rack modules. At internal module widths of 20rem or
less, stack the Context and Vitals controls, reflow each Vitals lane into a
label/readout row above its scrubber, and retain horizontal scrolling only for
the explicitly bounded gauge rail.

**Motivation.** The rack deliberately assigns Context and Vitals rectangles
narrower than 320 pixels at the 390-pixel owner viewport. Applying the shell's
minimum to each embedded document created a false 320-pixel canvas, causing
both F024 and F025. The module boundary must honor the width the rack actually
owns, while the important facts—the measured context total, explicit category
estimate, and exact dollar readout—remain immediately visible.

**Rejected alternatives.** Hiding overflow would conceal owner truth. Widening
the rack modules would move the overflow disease to the shell. Making every
gauge fit by compressing its long rail would destroy its watchable scale, while
allowing the whole Vitals document to scroll would hide the exact current value.

## 047 — Rebuild current conversation truth from the durable tail [P1, ADR-016]

**Decision.** On daemon construction, scan the private journal files and rebuild
each thread by taking the latest immutable snapshot of every message, then walking
parent links backward from the last durable tail. Refuse startup when that branch
has a gap or cycle. Restore completed ordinary user/assistant text pairs as model
recency; keep `/model`, `/remember`, failed turns, gates, and active-run state out
of reconstructed provider history. Re-resolve the last journaled model through the
normal named-model boundary before the next run.

**Motivation.** F030 showed that durable bytes alone did not preserve a usable
conversation: restart rendered the transcript empty and the next model turn had no
past. The journal already records a branch tail and repeated immutable snapshots,
so replaying that structure restores the exact readable branch without making the
browser cache authoritative. Completed plain text is the smallest honest provider
history available in the existing journal; local controls deliberately never
entered provider history before restart either.

**Rejected alternatives.** Treating file order as the transcript would surface
every intermediate snapshot and non-tail revision. Restoring an active run or gate
would invent live work after process death. Replaying control turns into the model
would change their established semantics. Expanding the journal format to serialize
opaque provider internals would not repair the owner's existing files and belongs
to a separate migration, not M2Z1.

## 048 — Stop a similar split without inventing a force path [P1.5]

**Decision.** When an atomic `/remember` split finds a near-similar existing
memory, say that none of the family was saved, identify the first existing
memory, and give the only complete retry path: review or update that memory as
needed, remove its already-covered claim from the source, then remember the
remaining facts. Never reuse the ordinary create copy that offers `force=true`;
the split operation deliberately exposes no force switch.

**Motivation.** A near-similar response is neither a successful family nor an
invalid semantic draft. Atomicity means Harness cannot quietly keep the other
children, while telling the owner merely to update and retry would turn the
same child into a hard duplicate. Naming the overlap and the source edit keeps
the no-write result honest and leaves the owner a path that can actually pass.

**Rejected alternatives.** Adding force to the family would reopen A-049's
enacted request contract and let one override hide overlap across a whole
batch. Reusing the single-create renderer would advertise a control that does
not exist. Returning the generic split guidance would falsely imply that the
model could not preserve meaning and conceal the real similarity decision.

## 049 — Define standalone at the candidate boundary [P1.5]

**Decision.** Tell the semantic splitter that a reference resolved inside the
same candidate remains independently comprehensible, and that source-order
markers such as First, Second, and Third do not make an otherwise independent
fact unsafe. State the witness mechanics literally: instruction-only text must
remain byte-for-byte in operation coverage even though it is excluded from
candidate bodies, while any durable ordinal marker must remain byte-for-byte
in its candidate body. State the enacted 64-code-point label and 128-token body
limits in the model instruction instead of referring to limits that were never
actually supplied. Put the same label and nonblank-coverage constraints on the
structured-output schema, where providers receive them beside the fields they
govern. Describe labels as short retrieval handles (prefer 2-5 words and under
40 characters) while retaining 64 as the hard law. Keep the exact extractive
witness, limits, and
deterministic validator unchanged.

**Motivation.** The M2Z2 recovery replayed its checked-in three-fact source
through two real OpenRouter models. Both returned the safe no-write outcome
because the prompt's bare "stand alone" phrase encouraged them to reject
ordinary local anaphora such as "the ledger ... its purpose" and "the eastern
shelf ... returned there." That conservatism prevented the guided split the
exit criterion exists to prove even though each antecedent lives in the same
candidate. A diagnostic full-model draft then found the three correct facts
but omitted the operation-only head/tail from coverage and removed ordinal
markers from candidate bodies; the unchanged validator correctly rejected it.
The same draft also emitted labels beyond 64 code points, exposing that the
instruction never stated A-049's literal configured bounds. The verification
dossier's ordinal markers were structural rather than durable meaning, so its
checked-in source now expresses the same three claims without them; this keeps
the proof focused on semantic splitting and exact qualifier retention.
Another diagnostic preserved all source bytes but emitted separator spaces as
standalone coverage rows despite the prose prohibition. Schema-local wording
closes that provider-facing ambiguity without accepting a response A-050 says
to reject.
Because a later draft then omitted those boundary spaces entirely, the schema
also names leading and trailing whitespace as source text and gives the literal
`. ` boundary example. This remains instruction at the model boundary; the
validator still accepts only byte-exact reconstruction.

**Rejected alternatives.** Weakening validation would trade visible refusal
for silent meaning loss. Rewriting bodies would violate A-050's exact witness.
Changing the verification paragraph would evade the product boundary instead
of fixing it. Model-specific retries would add cost and nondeterminism while
leaving the shared instruction ambiguous.

## 050 — Converge every seed entrance at the daemon boundary [P1.4, ADR-019]

**Decision.** File choice, drag/drop, pasted files, pasted text, and the
`nocturne seed` command all mint ordinary seed-upload requests and converge on
the existing daemon `/v1/seeds` endpoint. Pasted text becomes a named Markdown
document; the CLI expands path patterns but performs only cheap local format
checks before calling the daemon. None of these entrances decides a batch.

**Motivation.** M2Y5 exists because the native file dialog is not operable by
agents and is unnecessary friction for humans. The durable split, dedup,
idempotency, and consent rules already live behind one daemon operation, so a
new transport should only deliver Markdown to that authority.

**Rejected alternatives.** Running splitters inside the CLI would create a
second pipeline and require credentials there. Auto-approving CLI documents
would violate corpus-born explicit consent. A global paste listener would
steal ordinary chat text; paste is accepted only while the visible seed target
has focus.

## 051 — Measure reviewed normative-bearing headings, not prose tone [P4]

**Decision.** Classify every current SPEC/ADR catalog heading through one
exhaustive reviewed registry as CONTRACT, RULE, MIXED_GUARDRAIL, or
REFERENCE_ONLY. The first three classes form a heading-level coverage
denominator; the report keeps contextual references and all test-to-statute
mention links visible outside that denominator. `D.2` is reference-only for
this measurement because the citation grammar collapses accepted and proposed
rows into one heading token. Any new, removed, or invalidly classified heading
fails the ordinary motivation check until the registry is consciously updated.

**Motivation.** SPEC B.6 rule 12 asks which executable tests defend law, while
SPEC 1.4 deliberately gives contracts, guidance, and horizon guardrails
different force. A reviewed heading inventory makes that denominator
reproducible and exposes its granularity without pretending that one heading
citation proves every clause beneath it.

**Rejected alternatives.** Inferring force from `MUST`, `NEVER`, or
`FORBIDDEN` would elevate examples, rejected alternatives, and historical
prose while missing contracts written without modal words. Calling the result
clause coverage would manufacture precision the current citation grammar does
not contain. Treating all accepted `D.2` history as one covered law would hide
the exact-row ambiguity rather than resolve it.

## 052 — Bind each thread to one artificial project path [P1, ADR-005, ADR-023; PROVISIONAL-TASTE]

**Decision.** Treat a project as a canonical relative POSIX artificial path of
at most 256 Unicode code points. Paths are nonblank, use forward slashes, and
contain neither empty nor `.` or `..` segments; slash-prefix ancestry makes
`build-test/api` a descendant of `build-test` without a second project
database. Seed `build-test` as the first usable path.

Bind each thread to its project once, durably, by appending a `thread_context`
row to that thread's existing transcript journal before exposing the binding.
Hydrate the same identity on restart and never rebind a thread: a project jump
selects the newest thread already in that project or creates another thread.
Legacy journals without a binding retain `None`; the owner surface renders
that state separately as **Unscoped**, never as a project value, wildcard, or
global match.

Carry the daemon-owned binding through project-scoped saves and both first-turn
and autonomous injection preparation. Expose each memory's project provenance
in the Graph inspector, but leave A-035 unchanged: Graph CURRENT is still the
set of injected memory ids, not a project-filtered query. **PROVISIONAL-TASTE:**
place one compact Project path control beside Model in the Active Channel
header, with the separate Unscoped status visible; the owner may overrule that
placement or feel at the M2X gate.

**Motivation.** F028 showed that constructing the owner app with
`project_key=None` collapses distinct work into one undifferentiated Palace and
makes `f_proj` impossible to prove. Thread identity is already the durable
boundary for conversation continuity, so journal-backed project identity keeps
the browser a navigation surface rather than an authority and survives daemon
restart without a new store. Artificial slash ancestry prefigures ADR-023's M3
movement law: a future agent location can become the project without migrating
opaque ids. The bounded shared grammar prevents wire drift, while an explicit
legacy state preserves what old journals actually know. The header control is
the smallest visible intervention at the point where the owner is already
choosing a thread and model.

**Rejected alternatives.** Browser-only or local-storage project state would
drift from the daemon and disappear across restart. Rebinding an existing
thread would mix durable conversation and memory provenance. A project table,
second database, or prebuilt tree browser would duplicate the journal and pull
M3 forward. Absolute filesystem paths or the daemon's working directory would
confuse artificial location with one machine's layout. Treating `None` as a
global project match would leak scoped memory, while placing the word
`Unscoped` in the editable path value would collide with a valid path. Changing
Graph CURRENT to mean current project would silently replace A-035's injected-
membership contract. A separate project screen or permanent sidebar would add
navigation before owner use has earned it.

## 053 — Give one learning truth two cockpit scales [P1.2.3, P2.2, ADR-005, ADR-009, A-051; PROVISIONAL-TASTE]

**Decision.** Consume the scorer console's one server-authored learning view in
two densities. Vitals gets an always-legible authentic-signal and right/wrong
scoreboard with a compact held-out generation trace. The Injection Console gets
the full scoreboard, live-agreement and generation series on one fixed
0–100-percent timeline, and server-authored activation, force-values, and
retrain annotations. Plot coordinates may convert exact percentage strings to
numbers for SVG geometry; labels always retain the server strings, and the
browser never classifies a disposition or calculates a score.

Place the sole **FORCE RETRAIN** control beside authentic learning status, while
the evidence-backed manual scorer control reads **Force values**. A background
proposal enters as a distinct card carrying its held-out measurement and the
existing **Audition** and **Activate** acts. Poll the scorer console every five
seconds while the Console is mounted so proposals arrive without reopening it,
but treat a poll as a quiet telemetry refresh: preserve the owner's draft,
preview, exact DEEP receipt, and audition unless scope is explicitly reloaded or
the active scorer version changes. The server remains responsible for rejecting
a receipt invalidated by changed evidence.

Keep already-polluted fixture catalogs cleanable by recognizing the retired
title through a stable migration fingerprint, and mask that one title as
**Verification thread** wherever catalog titles render. The retired phrase is
therefore absent from the shipped bundle without abandoning old local data.
**PROVISIONAL-TASTE:** the information density, cyan/pink series treatment,
annotation chips, five-second refresh interval, and proposal-card placement are
composition choices for owner evaluation, not new contract law.

**Motivation.** A-051 deliberately creates one read model so Vitals and the
Console cannot disagree. Reusing one presentation model at two scales keeps the
everyday strip glanceable while leaving investigation detail in the instrument
that already owns scorer control. Separating retraining from forcing values
removes a dangerous naming collision, and quiet polling makes background work
visible without stealing the controls currently under the owner's hand.

**Rejected alternatives.** Recomputing agreement or floor progress in React
would create a second learner. Resetting controls on every poll would erase
work merely because a proposal arrived. Putting retrain in Vitals as well would
create a second visible act. Auto-activating a proposal would bypass audition
and human promotion. Deleting the old fixture-title literal without migration
recognition would strand the exact catalogs the cleanup affordance exists to
repair, while continuing to render it would leave the customer-visible leak in
place.

## 054 — Journal one image once, then move compact references [P3, ADR-019, C.7, A-052]

**Decision.** Accept exactly one bounded local image on an ordinary chat turn,
as enacted by A-052, rather than introducing a generic upload abstraction. The
daemon validates the bytes, writes them once as an immutable attachment record
in the existing append-only conversation journal, and binds the user message to
that record. Later message revisions, thread snapshots, queue views, and Rack
broadcasts carry only the attachment identity, media type, byte count, and
SHA-256 digest. The browser renders the attachment through a daemon-owned,
same-origin URL backed by that journal record; the URL is a view over journal
authority, never a second copy or store. The accepted turn sends those exact
validated bytes; restart reopens the journal bytes to reconstruct the same
image content part.

Authorize that broker send only when the current thread's resolved OpenRouter
catalog row positively lists `image` in its input modalities. A known
non-image route or missing capability evidence completes as a normal durable
assistant refusal with the model-switch remedy and no provider attempt. Images
attached to `/model` or `/remember` also refuse normally: model switching must
happen first, and image memory is outside this rung. Transcript extraction sees
the attachment's compact metadata only, never its bytes or an inferred image
description.

**Motivation.** ADR-019's first multimodal rung exists so the owner can paste a
screenshot and have the active agent review it. C.7 makes snapshots
authoritative and the journal makes history mandatory, but copying base64 into
every evolving message and Rack snapshot would turn one bounded owner action
into repeated disk, memory, and WebSocket amplification. One immutable byte
record preserves exactly what was sent across restart; compact digest-bearing
references preserve visible identity and integrity everywhere the conversation
is projected. Catalog-positive capability prevents a silent drop or a paid
provider failure, while a durable local refusal leaves an honest transcript
and a concrete recovery path. Keeping extraction metadata-only prevents input
passthrough from accidentally becoming multimodal memory or a second paid
vision pass.

**Non-goals.** This decision does not create remote-URL ingestion, multiple
attachments, arbitrary file uploads, an object store, image output, image
memory or embeddings, OCR, transcoding, or multimodal extraction. It does not
change model selection policy beyond retaining the catalog capability required
by A-052.

**Rejected alternatives.** Inline base64 in every snapshot would satisfy
literal availability by repeatedly broadcasting and journaling the same large
value. Keeping only a browser Blob would lose the image on restart and make the
browser, not the mandatory journal, authoritative. Sending first and learning
capability from provider success or failure would spend money, produce opaque
errors, and make refusal nondeterministic. A generic uploader or external
object store would add lifecycle, authorization, cleanup, and distribution
problems that one local image-input rung does not have.

## 055 — Preserve the provider's refusal, not a guessed failure [P2.2, C.7, A-054]

**Decision.** Carry a structured provider HTTP failure from the model adapter
through `TurnOutcome` and terminal `run.done`, and record the same bounded
detail as a durable assistant event. Classify a context ceiling only from an
explicit provider code or narrow context/token-limit wording. That class gets
one plain archive-and-continue sentence. Other provider HTTP failures retain
the provider's normalized words and a retry-or-switch remedy. Exceptions that
are not structured provider HTTP failures keep the existing generic runtime
error semantics.

Keep Context Bars on its existing last-successful-response authority. A failed
request has no new measured usage and therefore cannot replace that
observation with zero. No retry is introduced at either the adapter or run-loop
layer.

**Motivation.** F034 showed that the provider's only useful diagnostic was
discarded exactly when the owner needed it, while the last honest pressure
measurement vanished with it. The adapter is the one place that still has the
typed provider exception; preserving it there prevents both browser inference
and generic error copy from erasing the remedy.

**Rejected alternatives.** Parsing arbitrary assistant text in React would
make the browser classify provider behavior. Calling every exception a
provider refusal would hide product bugs. Treating any mention of `context` as
a ceiling would create false guidance. Retrying could duplicate spend and does
not make an overfull thread smaller. Resetting the gauge to zero would invent a
measurement, while adding compaction or automatic archiving would pull M3 into
this bounded repair.

## 056 — Project text is a draft; the daemon binding is the view [P2.5, ADR-023 clause 5, F035]

**Decision.** Keep the Project control's local text only while the owner edits
or while a submitted project jump awaits its authoritative thread snapshot.
When that snapshot settles—or the selected thread or daemon project changes—
derive the rendered value from the daemon-owned binding and discard the local
draft. Apply the same projection after acceptance, refusal, reload, and thread
switch; the control does not infer success from dispatch completion.

**Motivation.** A project dispatch completes when navigation starts, before the
daemon accepts or refuses the requested binding. Treating that dispatch as an
acknowledgement can leave one visible Project name pointing somewhere other
than the journal, injection, and every CURRENT module. A small reconciliation
state keeps typing responsive while restoring ADR-023's one-selection law at
the only boundary that knows the accepted value: the authoritative snapshot.

**Rejected alternatives.** Remounting the control from a React key hides some
state transitions but does not model daemon acknowledgement. Making the local
catalog or text field authoritative would duplicate the journal's project
truth. Rebinding threads, adding a project database, or weakening scoped
isolation would solve a display race by changing the product's data model.

## 057 — Reserve one cross-frame lane; audit rendered boxes [P2.5, M2UX1]

**Decision.** The Header module reserves an inert grid lane for the Rack host's
Save, Restore, and Factory controls. The host overlay occupies that same lane;
neither side guesses around the other with an unowned margin. At phone widths
both the reserve and the desktop controls disappear together. Thread titles
wrap to their full height, including unbroken identifiers, instead of being
line-clamped. The deliberately bounded prompt-derived title ends at its last
complete word before the ellipsis instead of cutting through that word.
Every ordinary Rack drawer begins below the live Header; the memory Gate alone
retains its intentional modal cover. Programmatic file inputs stay outside the
visual and keyboard geometry while their visible chooser owns activation.
Graph labels remain visible and named by SVG title, but sit outside the node's
interactive hit box so adjacent labels cannot create ambiguous click regions.
The phone drawer already fills its entire available stage and owns a visible
Close action, so its fully occluded host scrim is removed instead of leaving an
unreachable button beneath every drawer action.

The standing mechanical audit uses one shared rectangle rule at the exact
390-to-1920 viewport ladder. Its rendered driver translates interactive boxes
from each sandboxed module into host coordinates before testing positive-area
overlap, so a host control colliding with an iframe button cannot hide behind
the isolation boundary. Visible text nodes fail when their horizontal scroll
box exceeds their visible box; intentional screen-reader-only labels are
outside visual geometry. SVG text uses its rendered bounding box rather than
HTML scroll metrics, whose values are incommensurate under a viewBox. Pure
geometry and source invariants remain in the ordinary
unit suite; the browser driver is the real-layout proof because CI cannot
truthfully synthesize browser geometry.

**Motivation.** M2UX1's two owner-visible defects share one cause: layout
ownership stopped at an iframe edge, while tests stopped at source structure.
One reserved lane fixes the ownership error; one translated-coordinate audit
turns that class of failure into evidence across the entire Rack.

**Rejected alternatives.** Moving the floating controls to another guessed
offset merely changes which header action they can cover. A tooltip would leave
thread words visibly missing. Per-module collision checks cannot see a host
overlay cover iframe content. Making the default unit suite launch a system
browser would turn an environment dependency into false red ground; keeping
the pure rule there and the executable browser sweep beside it preserves both
speed and rendered truth.

## 058 — The Rack host owns the way back to the stage [P2.5, ADR-021, M2UX2]

**Decision.** Every dismissible full-screen Rack module is rendered inside one
host-owned shell with one visible **Back to stage** action. Thread End, Palace
Queue, Model Device, Memory Graph, and Injection Console inherit that shell;
the modules do not each invent their own close control. The memory Gate is
excluded because its explicit Continue/Stop decision is the governing hard
pause, while the phone Threads and Memory surfaces keep their existing visible
Back actions.

The thread catalog exposes **Archive** on each row. That action carries the
row's exact thread identity into the existing `/v1/threads/{thread_id}/archive`
endpoint, selects that thread in the ordinary client state when necessary, and
opens the existing Thread End extraction review. It does not delete the
catalog row or create a second archive lifecycle.

**Motivation.** The owner finding was not five unrelated missing buttons. The
Rack host could replace the stage with a full-screen child without retaining a
route home, so every new overlay could repeat the dead end. Owning the return
path at the same layer that owns the overlay makes reachability structural.
Thread lifecycle had the same shape: the extraction/archive behavior already
existed, but the catalog did not expose it where the owner chooses a thread.

**Rejected alternatives.** Adding a different close button inside each iframe
would duplicate policy and let future modules regress independently. Making the
Header's active launcher the only toggle would hide the remedy behind a control
whose meaning changes by view. Deleting or hiding archived rows would add a new
retention policy that the owner did not ask for. A separate archive endpoint or
queue would fork ADR-021's existing consent and extraction path.

## 059 — One template governs every composable stage module [P2.5, ADR-023, M2UX3]

**Decision.** Channel Stack, Active Channel, Memory Palace, Palace Vitals, and
Context Bars are the complete set of modules simultaneously composed in the
constrained stage grid. They all inherit one host frame: title-chrome pointer
drag with iframe-safe capture, keyboard dock movement, manifest-bounded whole-
grid-unit resizing, visible edge and corner handles with directional cursors,
resize telemetry, and persisted order and geometry. A conformance assertion
enumerates that set against the production manifests and refuses a missing
module, a non-movable module, invalid bounds, or a frame family without both an
edge and a corner affordance.

The current grid retains its two layout bands: panels trade width with panels,
and the two instrument strips trade width with each other while their shared
boundary trades height with the panels. This makes Palace Vitals genuinely
movable and two-axis resizable without inventing empty cells or freeform
coordinates. Full-screen modules retain Decision 058's host-owned lifecycle,
and the memory Gate retains its governing hard pause; neither is presented as a
floating stage module. The Header remains the fixed host rail that owns those
launch and layout controls. M3 still owns the zoomable infinite canvas where
all module families can move through arbitrary stage coordinates.

**Motivation.** The owner-observed failures—grabs dying at iframe boundaries,
invisible single-axis resize, and fixed Vitals/Context Bars—came from separate
handling paths, not from module internals. One host template fixes that seam
once and gives later UI packets a stable boundary. Keeping docking inside the
existing grid answers the M2 defect while preserving the explicit M3 horizon.

**Rejected alternatives.** Merely marking the old strips draggable would leave
two chrome systems and the iframe crossing failure intact. Treating collapse as
resize would still provide no chosen grid geometry. Giving every overlay fake
drag handles would imply movement that a full-screen lifecycle cannot honor.
Adding free x/y positions, gaps, zoom, or cross-band floating now would smuggle
the Infinite Stage into M2UX3 and make this repair much larger than its proof.

## 060 — One literal seam carries three complete faces [P2, ADR-018, M2UX4]

**Decision.** The exact Cobalt Seraph plate named by Garden is copied into the
web source tree and reduced by one deterministic, standard-library extractor:
seeded weighted OKLab k-means plus explicit accent masks, a percentile chrome
ramp, and a checked-in part-to-material map. Generated JSON and CSS are build
inputs, and normal generation is a byte-for-byte drift check. The plate hash,
dimensions, seed, cluster count, and generated outputs are pinned by tests.

Every raw color literal formerly present in `base.css`, `shell.css`, and
`rack.css` now crosses one generated token seam. NEO-NOIR preserves those
literal values exactly. SERAPH DRESSED and GOLD LINES supply complete alternate
values for the same seam: the frozen R4A/R5B pairs are exact, while later Rack
colors absent from those auditions use a deterministic semantic-family map.
Theme choice is presentation state under the separate
`nocturne.theme.v1` local-storage key. It is neither a Rack layout parameter nor
an entry in the server-owned parameter registry. Sandboxed module frames receive
the closed theme name as a query parameter; this conveys no new bridge action.

The packet's previously undefined "dataviz six checks" means six mechanical
palette assertions for each complete face: ink contrast, muted-text contrast,
fleet-to-ground contrast, semantic-pair separation, deuteranopia-projected pair
separation, and exactly one danger family. Retained rendered evidence adds three
orthogonal checks: unchanged NEO pixels outside the new control and volatile
fixture rows, palette-family distance from the plate, and a bimodal chrome rim.
The emulation distance ceiling is 0.395, recorded from the first honest retained
Rack render before closeout; it is a regression bound, not a claim that a flat
UI can reproduce the plate's photographed material distribution.

SERAPH DRESSED applies the two-sky wash and viewport-fixed banded chrome only to
the ambient field and module rims. Idle rims stay one pixel, hover/focus may
blaze to two, and interactive fills remain dark. GOLD LINES remains a separate
day face. NEO-NOIR is the worn default. The responsive host reserves a dedicated
theme-control lane, including a separate row at phone width.

**Motivation.** Three usable faces fail as a product if each stylesheet owns a
private approximation of the UI. A single literal seam makes selection complete
across the host and every sandboxed module, preserves the worn skin exactly, and
turns later color additions into a visible build failure. The extractor makes
the reference plate provenance reproducible instead of relying on hand-picked
swatches, while the material rules keep the most visually aggressive face from
turning every control into chrome.

**Rejected alternatives.** Three forked stylesheets would drift at every new
module. Runtime image sampling would make startup and screenshots nondeterministic.
Copying the plate as a background would imitate subject matter rather than
material grammar. A generic theme marketplace, user-authored tokens, server
storage, or Rack-manifest parameter would add product surface with no M2 need.
Applying chrome to panel fills would erase hierarchy and violate the plate's
rare-shine law.

## 061 — The startup matrix characterizes the real command [P4, SPEC D.2 112]

**Decision.** Keep the lifecycle matrix as an exhaustive table-driven test of
the real `up_nocturne` entrypoint, with each physical dimension supplied
through its existing authority: daemon preflight for assets and port state,
the journal preflight for writability, the authenticated API-contract relation
for Palace skew, and the exact read-only deploy path for the release guard.
Only released/pass and development-drifted/block guard pairs are reachable;
the matrix asserts the inverse pairs are impossible instead of inventing a
second source-state detector. Clean-room and host rows must produce the same
voice and action.

**Motivation.** The incidents behind M2LC were not independent bugs. Startup
made sequential decisions from partial state, so a later authority could
contradict an earlier offer. Exercising the actual command keeps one behavioral
authority while the independent expected table makes every combination and
precedence explicit. Reusing the deploy dry-run makes the prompt and guard one
mind without copying immutable-release logic into onboarding.

**Rejected alternatives.** A second product state machine would duplicate the
existing port, asset, journal, contract, and deploy authorities. Hashing source
inside onboarding would create a second release guard. Listing only the seven
historical rows would regress the next unanticipated combination; the full
Cartesian table is cheap and is the point of the packet.

## 062 — Startup asks two bounded questions, not for a deployment plan [P4, SPEC D.2 112, M2LC2]

**Decision.** Before an older or legacy remote Palace may produce an update
offer, `nocturne up` reads exactly two external facts: one authenticated
`/health` response for API-contract compatibility and one Artifact Registry
image listing for the existing immutable version/source guard. The registry
result is classified by the deploy backend's existing image-tag authority; the
onboarding path does not reproduce source hashing or tag semantics. The full
20-stage dry-run remains the operator's deployment diagnostic and begins only
after an affirmative update choice enters the normal deploy command.

Remote startup prints `Checking your Palace — a few seconds…` and flushes it
before either potentially slow fact. The health request has a four-second
boundary and the registry command has a six-second boundary calibrated against
the real warmed CLI; an unreadable guard refuses with the full
dry-run remedy and never prompts. The lifecycle matrix records the first
owner-visible line and the two-second speaking budget for every reachable row,
and names the silent-preflight incident explicitly.

**Motivation.** Compatibility and immutable-source drift are the only facts
that decide whether the prompt itself is truthful. Asking the whole cloud
topology to answer that small question made ordinary startup inherit SQL, IAM,
Secret Manager, billing, Cloud Run, Docker, and network latency it did not need,
turning a safety check into minutes of unexplained silence.

**Rejected alternatives.** Keeping the full dry-run and adding a spinner would
only narrate disproportionate work. Copying source-tag logic into onboarding
would split the release authority again. Running the full observation in a
background thread would still spend resources the startup decision does not
need and create cancellation races. Removing the guard would revive the exact
prompt-then-refusal dead end M2LC fixed.

## 063 — One persistent camera model replaces the screen-sized Rack [P2, ADR-023, M2ST1]

**Decision.** The host stores a version-2 Stage set whose unit is
layer → camera → module rectangles. Every layer has its own pan offset and zoom;
every module keeps integer grid-unit x/y/width/height coordinates on a 32×22
canvas. The existing Rack manifests, sandboxed frames, public plugin surfaces,
scope state, and grid-unit bounds remain the only module authorities. The old
version-1 docked layout migrates into the Work layer once; new factory state
adds Graph and Injection layers whose Memory Graph and Injection Console are
ordinary framed modules, not host overlays.

Removing a module moves its complete rectangle into that layer's library.
Removing a layer moves its complete camera, active rectangles, and removed
rectangles into the same library. Recall restores the retained state, and a
compact off-screen list recenters the camera without moving the module. If the
last visible layer is removed, the host creates one empty replacement canvas so
the library remains reachable. Save, Restore, Factory, and local persistence
operate on the complete Stage set.

The factory cameras, 0.25–1.6 zoom range, background-drag/trackpad feel, layer
bar placement, and initial module composition are **PROVISIONAL-TASTE** for the
next owner pass. Mechanical behavior—one model, layer-local persistence,
grid-unit geometry, exact recovery, and no fixed Graph/Injection tabs—is not
provisional.

**Motivation.** The previous host made every resize trade pixels with a
neighbor because its entire world was one viewport. That caused layout work to
be a zero-sum fight and made off-screen placement impossible. A camera over a
larger coordinate space removes the false scarcity while preserving the Rack's
existing module and plugin contracts. Retaining removed state makes “everything
removable” safe instead of turning customization into deletion.

**Rejected alternatives.** Scaling each old tab independently would preserve
three page shells instead of creating layers. A second freeform plugin registry
would duplicate ADR-023. CSS-only transforms without a persisted camera would
reset on every switch and reload. Deleting removed modules or layers and
recreating factory defaults would lose owner layout. Infinite coordinates,
overlap resolution, minimaps, arbitrary layer creation, and collaborative
layouts are not needed for this packet.

## 064 — Exact values stay authoritative; human numbers are a shared projection [P2.3, P2.4, M2ST3]

**Decision.** The browser keeps exact decimal strings and measured values at
the transport, snapshot, geometry, receipt, and inspector seams. A single
presentation utility projects ordinary rack copy into human numbers: money is
cents at or above one cent and three significant digits below one cent;
percentages and measured quantities use one decimal; token counts use compact
notation. Missing gauges render one em dash in a narrower cell with the reason
in the native tooltip. The production manifest names the former Palace Vitals
module **Spend**; its internal IDs and ledger contracts do not change.

Memory Graph labels are a lossy visual index over lossless node titles and the
inspector. Selected, current-context, and pinned nodes outrank injection count;
labels are shortened, placed inside the viewbox, and admitted only when their
estimated boxes do not collide. Hidden labels retain the node's complete SVG
`title`, keyboard target, selection identity, and inspector text.

**Motivation.** Raw accounting precision made P2.4 less truthful in practice:
the owner could not distinguish the important number from its serialization.
Long missing-state prose consumed the same width as observations, and colliding
Graph labels hid P2.3's meaning. One projection prevents each module from
inventing its own rounding while leaving the durable truth available where
precision changes a decision.

**Rejected alternatives.** Rounding the API or ledger would destroy evidence.
Keeping exact strings in every glance surface would preserve bytes while
discarding comprehension. Hiding every Graph label would avoid collisions by
removing meaning; rendering all labels smaller would repeat the same failure at
a different scale. A dynamic canvas text engine is unnecessary for the current
deterministic grid and would expand M2ST3 into the M3 Graph rework.

## 065 — A pressed colorway is one local data record projected through the existing theme seam [P2.5, ADR-018, M2UX5]

**Decision.** The file picker runs the ratified deterministic extraction in the
host browser, hashes the original image bytes for identity, and samples at most
a 512-pixel long edge before clustering so large plates cannot stall the Rack.
The result is one versioned local record: clusters and their area shares,
accent and percentile evidence, raw-to-worn repairs, validation results, and
CSS custom-property values. Only PNG, JPEG, and WebP input is admitted. Stored
token names and values cross a narrow data grammar; executable CSS forms fail
closed when reloaded.

The existing theme selector remains the one control. A valid record joins it
under `PLATE <hash>` and can be removed there. The host sends that same record
through the existing structured-clone Rack bridge so sandboxed module frames
wear the colorway without gaining file or storage access. Fonts, data
encodings, plugin manifests, and module behavior remain outside the record.

**Motivation.** The owner wants the audition recipe to become a zero-ceremony
personal colorway feature. One inspectable data object preserves the proof of
how the picture became a palette while keeping ADR-018's code boundary real.
Bounded sampling protects the glance surface; reusing the selector and bridge
keeps persistence, removal, and module propagation in one theme path.

**Rejected alternatives.** Persisting the source image would retain private
material the feature does not need. Generating a stylesheet or accepting
arbitrary CSS would turn user input into code. A second colorway panel or a
second iframe storage protocol would duplicate the theme authority. Server-side
or LLM extraction would add latency, spend, and private-image movement to a
fully deterministic local operation.

## 066 — Rare choices belong to one host setting surface; module gears expose only real actions [P2, ADR-023, M2ST2]

**Decision.** One gear beside the Nocturne identity owns app-level choices that
do not help with the immediate work: the existing theme selector, local plate
pressing, and Stage Save/Restore/Factory actions. The work toolbar keeps only
layer, camera, and library controls. Every ordinary module frame and
dismissible full-screen module gets the same host-owned settings slot.

That slot offers Palace/thread scope only when the module manifest declares the
existing `rack.scope.set` action. Choosing a scope dispatches that action and
remounts the sandboxed frame at the persisted scope. A fixed-scope module shows
one sentence explaining whether it follows the selected thread or the whole
Palace; it does not render a disabled or decorative switch. The Palace queue's
unused scope declarations are removed. Implementation labels and redundant
headers that do not change an owner decision are removed from the visible
surfaces while accessible names and authoritative state remain intact.

The gear glyph, popout composition, compact-phone title/navigation treatment,
and exact surviving labels are **PROVISIONAL-TASTE** for the next owner pass.
The single host authority, manifest-gated controls, real action binding, and
absence of dead controls are not provisional.

**Motivation.** The Stage had accumulated permanent controls and labels for
rare configuration, internal boundaries, and scope behavior. That chrome made
the owner scan system vocabulary before reaching the work, and one queue scope
switch did nothing at all. Moving rare app choices behind one obvious door and
deriving module controls from declared capabilities makes the interface quieter
without hiding a choice that actually changes state.

**Rejected alternatives.** A settings protocol inside every iframe would
duplicate ADR-023's host authority. Keeping internal scope switches beside the
shared gear would create two controllers for one value. Giving every module a
scope action would invent behavior the underlying queries do not support.
Disabled controls and geometry readouts would preserve visible chrome without
giving the owner a decision. A broader copy rewrite, settings search, plugin
preferences schema, or cloud-synced preferences are not needed for this packet.

## 067 — One data-bearing rendered canon inherits every gate-day finding [P4, M2ST4]

**Decision.** One foreground runner starts one fixture-isolated, populated Rack
and executes the existing M2UX1, M2ST1, M2ST2, and M2ST3 browser proofs in
sequence. The sweep measures iframe descendants at their rendered scale, clips
nodes to visible overflow ancestors, and treats same-surface SVG/canvas text
overlap as a failure alongside interactive collisions and clipped DOM text.
Occluded Stage controls are inert while a full-screen module owns the work
surface. The Stage shell assigns its header, toolbar, status, and viewport to
explicit grid rows so an empty status cannot collapse the viewport.

The fixture carries deliberately crowded Graph data, over-precise accounting,
and live control state. Its Thread End response is isolated at the fixture seam
because archive verification must not manufacture or mutate owner transcript
history. Evidence lives in a temporary directory. The same command runs after
a clean Harness and pinned Spine install in CI; the owner gate and M2XF scout
remain real-app, real-provider passes.

**Motivation.** Four useful rendered proofs were individually runnable but not
one standing release barrier. Worse, the old collision collector compared
unscaled iframe coordinates and invisible overflow content, so it could both
invent collisions and miss visual-text failures. A single command makes today's
eyes durable while keeping deterministic regression evidence separate from
owner truth.

**Rejected alternatives.** Four new duplicate suites would drift from the
proofs they claim to preserve. Static empty screenshots would miss the dense
states that caused the findings. Weakening collision tolerances would hide both
measurement bugs and product bugs. Running the canon against the owner Palace
would spend, mutate history, and violate fixture isolation. A second formatter,
label engine, or Stage model is outside this packet.

## 068 — A write is visible only after its authoritative acknowledgement [P1, F038, F040, F041]

**Decision.** Treat each owner memory write as incomplete until the daemon or
Spine returns the exact state it accepted. A hard-duplicate `/remember`
increments the reinforcement statistic and records the deliberate re-derivation
through the existing user-authored CAS lineage with reason
`remember/reinforce`, then confirms it in one plain sentence. A
near-similar result writes nothing and points to the existing Memory edit path;
scores, transport JSON, and `force=true` never reach the owner command surface.

Memory Edit compares the submitted body with the current authoritative body
before PATCH, refuses an exact no-op without a revision, and accepts success
only when the typed PATCH result carries the requested body and next revision.
That returned unit is the immediate panel authority, and the editor remains
open on its Saved or refusal state until the owner dismisses or retries it.

The local thread catalog may retain the project requested for a new thread so
the snapshot request survives connection setup, but Rack projections treat it
as unacknowledged while that thread awaits its daemon snapshot. Only the
snapshot-updated catalog value renders as the current project binding.

**Motivation.** The three M2XF findings looked unrelated, but all let a local
request state impersonate a durable result: a create conflict became raw copy,
a nominal PATCH response hid the unchanged body, and a catalog request looked
like a journal binding. One acknowledgement rule makes the write surface tell
the same truth as lineage, the current MemoryUnit, and the thread journal.

**Rejected alternatives.** Auto-forcing near duplicates weakens the dedup
decision and creates content the owner did not choose. A second reinforcement
endpoint duplicates the existing CAS/revision authority. Optimistic project
labels repeat F041 even if they later self-correct. Polling after every edit is
both weaker than the PATCH result and unnecessary attention/traffic.

## 069 — Nullable provider detail is absence at the browser boundary [P1, F039, F043]

**Decision.** The browser's typed provider-error decoder accepts `null` for the
optional status, code, and provider-code fields emitted by the server and
normalizes those values to absence. Present non-null values retain the existing
strict number and nonblank-string validation. The enclosing `run.done` event
then follows the one existing terminal reducer; neither the split path nor the
context-limit path gets its own timer, retry, or state-clearing exception.

**Motivation.** Both incidents had already reached a server terminal and a
lawful owner voice. The server journal contained `run.done`, but its ordinary
JSON serialization included null optional provider codes. The browser rejected
the whole envelope and therefore kept the run active forever. Normalizing the
wire representation at its typed boundary repairs the shared state machine
without changing provider policy, atomic split law, or the Context observation.

**Rejected alternatives.** A client timeout could hide a genuinely running
turn and race late output. Clearing Streaming when refusal text appears would
make prose into protocol. Per-flow patches would duplicate the same bug. A
provider retry would violate F043 and could spend twice. Relaxing validation for
non-null malformed values would turn one interoperability repair into a weaker
wire contract.

## 070 — Split planning ends at the server boundary [P1.3, F039, F047]

**Decision.** Give the tools-free semantic `/remember` splitter one configurable
server-side wall, `REMEMBER_SPLIT_TIMEOUT_SECONDS`, defaulting to 30 seconds.
When that wall expires, or the provider completes with `incomplete`, `suspended`,
or `interrupted` state, cancel the planning call and return the existing
lossless no-write guidance through the ordinary `end_turn` path exactly once.
Keep completed drafts on the existing exact-source validator and atomic family
write path. Keep genuine provider transport failures on the ordinary error path.

**Motivation.** Request and token limits bound how much work a split may buy,
but they do not bound how long a provider may leave the owner in Working. F047
recurred because the splitter had no wall-clock terminal boundary. Treating a
provider's own nonterminal state like an invalid split proposal gives every
bounded planning outcome one honest voice while preserving the source and
writing nothing unless a complete draft passes every standing witness check.

**Rejected alternatives.** A browser timer would only pretend the server run
ended and could race late writes or output. Retrying could spend twice and still
hang. Saving a partial provider result would violate exact-source lineage and
atomicity. A timeout on every chat/model call would broaden this local repair
beyond the split-planning defect. Converting transport failures into split
guidance would hide an operational failure rather than classify a planning
outcome.

## 071 — A project opens on one correlated durable acknowledgement [P1.2.2, F041, F046]

**Decision.** Echo the browser's `thread.snapshot` request id only on the
authoritative snapshot produced after that request has validated and durably
appended any new thread context. Keep the browser snapshot barrier closed until
the same thread returns that exact request id; automatic reconnect snapshots and
older request responses cannot release the composer. A direct single-memory
`/remember` save takes `project_key` and `origin_path` from the same trusted
thread context. An honestly unscoped thread continues to write a null project.

**Motivation.** F046 showed two local states impersonating one accepted project:
an uncorrelated snapshot could end the UI wait, and the direct save path then
discarded the daemon's project even when it was bound. Correlating the existing
request/response seam makes the journal append happen-before acknowledgement;
carrying that daemon-owned value into the existing create makes save, injection,
search, and CURRENT Graph agree without another source of project truth.

**Rejected alternatives.** A new project endpoint or project database would
duplicate the journal. Optimistic catalogue acknowledgement repeats F041. A
client timer cannot prove a durable append. Rebinding a populated thread would
mix conversation and memory provenance. Inferring the project from visible text
would make the browser authoritative again.

## 072 — The Stage template has one host-owned control language [P2, F016, F020, F022, F023, M2TC]

**Decision.** Every mounted Stage module, including Spend and Context Bars, uses
the same host-owned title, drag affordance, round settings gear beside remove,
and edge/corner resize handles. Every module gear opens the same real dialog;
scope choices appear only when the manifest declares the existing scope action,
and fixed scope is explained instead of imitated with a dead control. The gate
overlay receives the same settings launcher without creating a second lifecycle.

The current finite Stage grid is the only resize bound: any Stage module may be
one cell or the full `32 x 22` grid, while its preferred manifest size remains
the factory layout. M2SP still owns any later change to the canvas or grid
itself. One formatted host tooltip system covers every approachable control,
and each sandboxed module installs the same system locally because iframe event
boundaries cannot share hover state. Archive becomes a compact icon with its
accessible name and extraction explanation intact. Model Device is a visibly
bordered action with an explicit `Open` cue.

**Motivation.** The remaining template defects had one cause: nearby controls
looked or behaved as separate dialects. Spend and Context Bars retained special
chrome and size caps, settings looked like an incidental popout, archive spent
more attention than the thread work, and the model label hid a real navigation
action. One control language lets an owner approach once, learn once, and then
move, resize, configure, or remove any module without discovering exceptions.

**Rejected alternatives.** Per-module tooltip components would duplicate copy,
positioning, and accessibility behavior. Native `title` attributes cannot carry
the calm title-plus-explanation format. A settings protocol inside each iframe
would duplicate the host authority from Decision 066. Expanding the Stage or
inventing an infinite canvas here would cross into M2SP. Keeping manifest caps
would preserve exactly the grow/shrink exception this packet removes. A second
archive lifecycle or a second model chooser would violate the existing
authorities instead of clarifying them.

## 073 — The Stage grows around the work, not away from it [P2, M2SP]

**Decision.** Expand the Stage to a `256 x 176` coordinate space whose
`48 x 36` units preserve the prior module dimensions at twice the coordinate
resolution. Center the former `32 x 22` work area within it, and migrate both
live and saved v2 layouts to v3 by doubling module coordinates and dimensions,
adding the centered origin, and offsetting each camera so its on-screen
composition moves by less than one pixel. The resulting canvas is four times
larger on each physical axis while an owner's existing arrangement still opens
where they left it.

Render a quiet 12-pixel dot field beneath the unit lines. The fine field supplies
the near-continuous ComfyUI-like sense of motion; the stronger unit lattice
retains exact drag and resize truth. Every module frame carries opposing corner
cuts, and the Stage-owned floating shells use the same chamfer depth, following
NATES_VISION sections 8 and 18 without changing any theme's semantic colors.
Place one accented `+ Layer` action immediately beside the tabs. It creates and
selects the next empty layer in one click, inherits only the current camera, and
never copies modules or asks for a name.

**Motivation.** A larger rectangle alone would leave the work against its old
top-left wall, so two directions would still feel bounded immediately. Moving
the work without migration would erase an owner's spatial memory. Centered
coordinate expansion solves both problems, while a subordinate dot field makes
panning feel continuous without hiding the grid that governs module geometry.
The direct layer action finally gives the existing layer model a visible door.

**Rejected alternatives.** Unbounded coordinates would make whole-stage fit,
off-screen recall, persistence validation, and resize limits dishonest. A
decorative grid that changed only CSS would preserve the coarse movement space.
Resetting saved layouts would discard owner state. A creation dialog would
spend attention before an empty layer exists, and cloning the current layer
would make creation destructive by surprise. Clipping whole module elements
would also clip settings dialogs and resize affordances, so chamfers are drawn
at the shared shell seam instead.

## 074 — Agent files enter through one visible consent door [P1.5, M2MI]

**Decision.** Turn the existing corpus queue resident into the ordinary movable,
resizable, removable Stage module named **Memory Ingest**, and remove its header
launcher and dismissible-overlay lifecycle. Place it beside the existing Work
composition in the factory set. When a saved v3 layout predates the module, add
it to the Work layer exactly once without moving existing modules; once an owner
removes it, the retained removed-module record prevents it from being re-added
on reload. Keep the established internal `palace_queue` identity so persisted
scope and the one queue action surface do not fork merely to rename owner copy.

At daemon start, treat the launch directory as the workspace discovery boundary.
The jump-start read walks it deterministically without following symlinks, skips
hidden and dependency/build trees, and offers at most 64 nonblank UTF-8
`AGENTS.md` or `CLAUDE.md` documents that already fit the ordinary 24 KiB seed
contract. Exact duplicate named documents collapse to one offer. An offer
carries the existing deterministic seed-batch identity and exact Markdown, but
performs no model, Palace, or queue work. Only **Queue for review** invokes the
existing seed action; the resulting corpus-born document still needs the
standing explicit approve or reject action before any child becomes active.

**Motivation.** The agent files are the best cold-start knowledge because they
already encode how work should happen, but discovery is not consent. One
read-only offer followed by the existing seed pipeline preserves the chain
`local guidance → semantic children → pending document → explicit decision`
without creating a second ingest lifecycle or spending attention in the header.
The launch directory is the narrow place where the owner already chose to run
Nocturne, so discovery stays useful without turning the product into a home-disk
indexer.

**Rejected alternatives.** Auto-queueing discovered files would spend model
calls and create pending data without an owner act; auto-approval would directly
violate the unified queue. Scanning the home directory would be slow, invasive,
and poorly scoped. A new agent-file endpoint that writes memories would fork the
seed contract. Renaming the internal module id would force a persistence and
plugin migration for no owner-visible gain. A dedicated layer or dialog would
add navigation ceremony to a module that already fits the Work stage.

## 075 — Conversation resurrection projects the journal; it does not replace it [A-057, P4, M2RR]

**Decision.** Keep the private append-only JSONL journal as the only local
conversation authority. When the owner enables transcript backup, a retrying
daemon worker sends its exact fsynced lines, SHA-256 digests, and physical
per-thread sequence to Spine in bounded batches. A cloud failure never turns a
durable local turn into a failed turn; settings and doctor expose the waiting
state. On an empty home, startup may restore exact Palace lines and must validate
them through the ordinary journal hydrator before the daemon starts. It never
overwrites or merges existing local files. Browser thread navigation is derived
from that hydrated journal, while local-only empty threads remain browser-local.

Config v5 records the default-off choice. Init asks every owner and, without an
explicit remote URL, may offer exactly one conservatively discovered Cloud Run
Spine. Discovery is read-only; Secret Manager is read only after consent, using
one ambient human gcloud identity. The app settings gear persists the same value
atomically and changes the worker live.

**Motivation.** P4 asks the owner to lose code or a machine without losing the
conversation that carries the work. Copying the journal's exact bytes makes
that promise testable while retaining the existing fail-closed durability law.
One derived catalog prevents navigation metadata from becoming a competing
history store.

**Rejected alternatives.** A bucket duplicates storage and custody. A separate
cloud catalog introduces reconciliation and deletion semantics. Blocking turns
on a remote copy makes network health stronger than local durability. Merging
two divergent journals guesses at conversation lineage. Broad project scans,
service-account credentials, or pre-consent secret reads widen owner authority
for no resurrection benefit.

## 076 — One bounded warm-up policy governs every Palace read [P4, SPEC D.2 112, M2CP]

**Decision.** Route both onboarding Palace reads through one JSON probe helper.
The first request retains the four-second warm-path timeout. Only a transport
timeout or connection failure prints `warming up your Palace — a few more
seconds…` and earns one 30-second retry. A server HTTP refusal or unreadable
JSON is already a completed response, so it keeps the existing plain failure
without pretending that the Palace is merely asleep. The contract handshake,
transcript resurrection, and transcript-status doctor read all pass their
owner-facing output stream into that same helper.

Model PALACE-COLD as a lifecycle-matrix probe dimension rather than a new API
contract relation. Cold and warm Palaces have the same compatibility and
startup action; the cold row differs only by its visible intermediate voice and
the single longer second attempt.

**Motivation.** Cloud Run scale-to-zero is a normal Palace state, but a second
ad hoc retry at only one caller would leave resurrection and doctor with the
same false failure. One helper keeps the retry count, timeout pair, voice, and
refusal boundary identical at every read while the matrix makes the incident a
permanent startup state instead of a one-off timeout test.

**Rejected alternatives.** Raising the first timeout to 30 seconds would make
every genuine failure slow. Retrying forever would turn startup into an
unbounded wait. Retrying HTTP and parse failures would mislabel authentication,
server, or contract defects as cold starts. A second Palace compatibility state
machine would duplicate the existing API-contract authority.

## 077 — Adopt PI as one pinned process dependency behind the toolset seam [P4, M3D]

**Decision.** Consume `@earendil-works/pi-coding-agent` 0.84.2 as one intact
npm dependency, resolved by a committed lockfile and accompanied by its exact
MIT notice and a machine-readable provenance receipt. GitHub permanently
redirects `badlogic/pi-mono` to `earendil-works/pi`; both names resolve the same
current repository and release tag; npm's 0.84.2 `gitHead` equals the canonical
`v0.84.2` commit; and the publisher set still includes PI creator `badlogic`.
Treat a future publisher-set or tag/artifact mismatch as a custody boundary
that stops the mechanical updater for owner review.

Keep PI out of the Python process. `harness.toolset` owns the typed interface;
one private adapter launches PI's published JSONL RPC mode with no persistent
session, no project-resource trust, and no startup network work. No caller
knows PI commands or response fields. The first adopted operation is the
bounded state probe needed to prove the package/process seam. M3E extends this
same interface with movement-enforced file operations before the live turn
runner can use PI's hands. Missing package state refuses plainly and never
installs from the network during an owner turn.

**Motivation.** P4 needs institutional implementations without creating a
second standard-tool maintenance job. The verified repository transfer and
npm/tag continuity make the published dependency more trustworthy and much
cheaper to update than a copied source tree. A process wire honors the
Python-runtime lock and ADR-013's import fence while preserving PI as a whole,
upstream-owned toolset. Waiting for M3E to activate file tools avoids a
zero-regression violation: unwrapped PI tools do not yet enforce Nocturne's
move-then-act law.

**Rejected alternatives.** Vendoring PI source would duplicate a healthy
publisher and turn every upstream bump into source archaeology. Forking or
selectively copying tools violates the whole-unit ruling. Importing the
TypeScript SDK in-process violates the Python runtime boundary. Code Puppy
remains the named fallback but is unnecessary while PI custody is continuous,
and its incompatible Pydantic AI line would add another adapter problem.
Auto-installing PI on first owner use would hide a network and supply-chain
mutation inside an ordinary turn; installation stays an explicit build/update
ritual.

## 078 — One location truth fences every active PI file mutation [P2.1, ADR-010, SPEC D.2 103, M3E]

**Decision.** Give each opened standard toolset one immutable workspace root,
one always-defined current directory, one agent/machine/session identity, and
one append-only session presence journal. Load exactly one explicit Nocturne
extension into PI's published RPC process. Its `move` tool changes location only
to a real directory inside the workspace, emits `cwd_change`, and deliberately
finishes before a later tool act. The extension resolves every read/discovery/
edit/write path relative to that current directory, canonicalizes existing
symlink prefixes, and blocks every edit or write outside the location subtree
with `Move to <directory> first.` Reads remain unfenced by default and share the
same optional `TOOLSET_FENCE_READS` switch in config.

Carry spawn, movement, successful read/write, idle, and exit facts over PI's
existing JSONL extension-event channel as ADR-006-shaped records. The Python
adapter validates identity and location continuity, appends every record to the
toolset's in-process journal, updates the typed current-location view, and may
fan each record into a caller-owned sink. This establishes the one location
source that M3F can feed into `f_loc`; it does not mint a second presence
transport or durable store before the enacted Spine presence packet exists.

Keep PI's unfenced `bash` inactive. Read, grep, find, list, edit, write, and move
are the complete active set for this rung. A shell command can redirect, rename,
or script writes that argument inspection cannot prove, so exposing it before an
OS-level subtree sandbox would make the location fence advisory. PI remains one
intact pinned dependency; only its active surface is narrowed at the owned seam.

**Motivation.** Location is both attention and authority: the Ant Farm, memory
relevance, and the write fence must observe the same fact or they will disagree.
Canonical tool-layer refusal turns move-then-act into a wall with a direct
remedy, while one append-only event stream makes the wall watchable without
asking the owner for per-file approval.

**Rejected alternatives.** Prompt instructions rely on model goodwill and do
not implement D.2 103. Wrapping only edit/write while leaving bash active keeps
an immediate write escape. Forking PI's tools creates the maintenance surface
M3D rejected; the explicit extension uses PI's own hook and custom-tool seams.
Hard-fencing reads by default would narrow useful inspection beyond the owner's
ruling. Building the Spine presence table/API here would widen M3E into a second
repository and pre-empt ADR-006's later transport packet.

## 079 — The owner loop borrows PI's hands without yielding turn authority [P3, P4, ADR-015, ADR-024, M3H]

**Decision.** Keep the existing Pydantic AI turn runner as the sole owner-model
loop because it already owns memory gating, transcript events, cancellation,
provider usage, and spend receipts. Add one workspace capability at that seam;
each model tool call crosses the Harness-owned typed interface to PI's published
tool implementation in the already pinned RPC process. The daemon owns one lazy
toolset rooted at its launch project and closes it at shutdown. PI does not run a
second model loop and does not gain memory, journal, provider, or spend authority.
Source checkouts use the exact lock-installed package. Clone-free `nocturne init`
is the explicit installed-owner materialization point: it downloads the matching
standalone PI 0.84.2 release asset, verifies the committed platform SHA-256, and
stores the executable plus receipt in the private Nocturne home. Ordinary startup
and owner turns never install or update it.

Activate PI's bash tool only behind macOS `sandbox-exec`: processes and reads are
available, network and writes outside the current location are denied. Strip the
owner process environment to a small non-secret allowlist before launch. Remote
push/deploy/network command shapes and credential-shaped paths or shell commands
return a plain owner-facing wall; they do not open a permission ladder. Direct
read/discovery tools retain the adopted reads-free policy except for credential
paths. Successful and refused tool calls flow through the turn runner's existing
function-tool event stream, so the fail-closed transcript journal records them;
provider usage continues through the existing ADR-024 `building` spend lane.

Keep Context Bars' measured provider total and exact model limit unchanged. Its
Tools lane now includes the serialized tool-call and tool-return traffic observed
in the completed provider exchange, plus the still-estimated static tool schemas.
The Rack labels that mixed basis plainly. Memory injection, exclusion, consent,
and `/remember` behavior are unchanged.

**Motivation.** The owner needed the adopted institutional toolset to act on a
real project without creating a second agent with competing custody. Joining at
the capability seam makes a PI edit an ordinary, journaled owner turn and reuses
the memory and spend controls already proven there. The OS sandbox supplies the
missing enforcement that kept bash inactive in Decision 078, while the scrubbed
environment prevents a local command from turning process credentials into model
context.

**Rejected alternatives.** Replacing the current loop with PI would force memory
gating, event durability, and spend accounting to move or be duplicated. Nesting
a second PI model loop would double provider decisions and obscure which loop
authorized an action. Reimplementing PI's file tools in Python would abandon the
whole-toolset adoption ruling. Per-action approval prompts would recreate the
permission ladder ADR-015 rejects; a plain boundary wall keeps irreversible or
out-of-fence work with the owner.

## 080 — Worker liveness lives with the local Harness, under one durable authority [P3, SYM4]

**Decision.** Place the Symphony supervisor inside the Harness process boundary,
beside the local PI worker and location machinery, as an independently durable
component. One private advisory lock permits exactly one supervisor authority.
Its append-only, fsynced event journal reconstructs the worker registry after a
Harness restart; heartbeats come only from supervisor observation of an OS birth
fingerprint, never from a worker or model assertion.

Launch workers through a private one-byte gate: the target command cannot execute
until its process identity and accepted checkpoint are durably journaled. A death
certificate requires that exact PID/birth fingerprint to be absent or changed.
Recovery is never automatic and the journal deliberately retains only a command
digest. The conductor must explicitly supply a successor command, the last
accepted commit, and a fresh location. The dead location becomes quarantined
evidence and is never inherited by the successor.

**Motivation.** P3 needs one mechanical answer to whether a worker is alive, and
G14 requires that answer not turn an uncertain mutation into accepted work. The
Harness already owns local worker processes, worktree locations, the PI seam, and
the private owner home, so colocating the authority keeps process evidence direct
while a durable journal gives it a restart story. The launch gate closes the only
window where a process could mutate before its identity was recorded.

**Rejected alternatives.** A sibling service would add IPC, authentication,
startup ordering, packaging, and another failure boundary before SYM5 has a
conductor that could use it. Letting workers renew or revoke their own lives would
make death a model claim. PID-only evidence is unsafe after PID reuse. Persisting
and automatically replaying the old command could repeat an uncertain side
effect; reusing the dead worktree would silently accept a half-written timeline.

## 081 — The conductor is a typed Harness coordinator, never a second graph authority [P3, SYM5]

**Decision.** Place the conductor beside the existing Harness supervisor and
consume an already-authoritative Garden/adapter claim handle. The conductor does
not edit the board, Beads, or adapter directly; every accepted transition is
emitted through one injected graph-history sink. This preserves today's manual
Git claim mutex while SYM2 is still proving shadow parity and lets the same core
survive the later authority switch without learning either storage format.

Expansion is mechanical: each child carries a subset of the parent claim's exact
surface fence, a distinct worktree location, explicit evidence requirements, and
an acyclic dependency slice. Admission chooses `elbow` for judge-filtered leaf
work and `max` for compounding work, following A-021's blast-radius rule. Worker
processes receive only a tiny non-secret environment and the packaged standing
mini-boot plus their assignment. The supervisor remains the only process
liveness and termination authority.

Results cross one strict G15 envelope: status, claims, evidence references,
uncertainties, metrics references, optional artifacts/patch, and an explicit
commit-or-not-applicable product baton. Prose and stdout never advance a child.
G14 recovery always uses the admission's accepted commit and a fresh location;
two failed successors flag the child. G20 cancellation records requested then
draining, refuses to drain across an uncertain irreversible boundary, waits for
real process termination, preserves a cancelled distillate as non-admittable
evidence, and never manufactures a replacement attempt.

**Motivation.** P3 needs charges to flow down and bounded, provenance-bearing
distillates to flow up without creating another editable truth. Typed handles
make the borders independently replaceable: Garden owns packet state, the
supervisor owns life/death, the location owns the write fence, and the conductor
alone decides whether a worker result advances its child.

**Rejected alternatives.** Adding claim methods to the adapter here would race
SYM2 and prematurely retire the manual board authority. A second conductor
journal would duplicate the graph history instead of using its append-only
record. Passing the owner process environment would expose credentials to leaf
workers. Reading arbitrary worker files or accepting prose would make prestige
and filesystem residue into state authority. Automatic respawn or replacement
after cancellation would spend budget and mutate lineage without a signed act.

## 082 — Symphony borrows Palace memory through a thin run-scoped bridge [P1.6, SYM6]

**Decision.** Keep orchestration in Harness and durable memory authority in Spine. A
thin Harness bridge stamps each proposed memory with the Symphony run and materialized
agent path, asks Spine for the caller's exact run-scoped view, and submits only a
judge-selected winner prefix for one atomic resolution. Leaf workers receive a fixed
smaller memory-context share than the conductor. They do not receive a private memory
store or broad access to sibling staged results.

Resolved winners enter the existing Palace Queue as one `symphony` batch carrying the
judged context; they still require the owner's explicit batch approval. Losing attempts
remain tombstoned lineage. The Palace Queue renders both document and Symphony batches,
so this bridge does not create a second consent surface.

**Motivation.** G6 needs useful results to survive within one attempt without letting
siblings coordinate through hidden shared state, while G11 needs judged winners to
reach the owner without silently becoming durable memory. Reusing Spine's transaction
boundary and the Palace Queue gives both properties one authoritative lifecycle.

**Rejected alternatives.** A Harness-side memory database would split authority and
recovery. Exposing all staged run memories to every worker would turn Palace into a
side channel. Auto-approving unanimous winners would confuse judge quality evidence
with owner consent. Building a Symphony-only review screen would duplicate the queue
lifecycle and its accessibility work.

## 083 — Search expense is declared in the child charge and metered at every stage [P3, P4.2, SYM7]

**Decision.** A conductor child becomes a search node only when its immutable
deliberation charge carries the `symphony` marker, the complete set of distinct
approach briefs, and the R22 envelope. The declaration validates attempt count,
round, recursion depth, children per attempt, and distinct worktree locations before
any process starts. An ordinary child cannot acquire search behavior at runtime.

Search runs in two process stages. Every attempt first receives a smoke-only worker
brief and must return a bounded typed compile/coherence result. Only smoke survivors
may enter the completion beam.
The conductor orders that beam by smoke score and admits the highest-scoring attempts
whose declared completion projections fit the remaining dollars and wall time.
Projections only narrow the beam: actual enforcement always reads parent-attributed
Decimal spend from the authoritative ledger adapter and elapsed time from a monotonic
clock. Either actual wall stops new work. Live smoke work drains immediately; live
completion work preserves G20 by requiring a clear or reconciled irreversible
boundary before termination.

SYM7 emits typed search history and returns completion distillates as judge-eligible
but never memory-admissible. It does not select a winner, mint feedback, advance a
round, or promote a memory; those authorities remain SYM8, SYM9, and the existing
Palace Queue boundary.

**Motivation.** P3 needs the expensive machinery to appear only on the hard steps the
owner and agent named during deliberation, while P4.2 requires both projected economy
and hard measured walls. Keeping declaration, smoke evidence, beam admission, and
actual brakes in one conductor state machine makes the cost boundary reviewable
without creating a second spend ledger or a premature judge.

**Rejected alternatives.** Emergent fan-out would make cost a worker decision.
Fixed-width completion would spend equally on weak and strong smoke results. Using
projected cost as accounting truth would let optimistic estimates cross the wall.
Implementing unanimity or evolutionary rounds here would collapse the explicit
SYM7/SYM8/SYM9 authority split.

## 084 — Judge sessions consume sealed evidence and receive only feedback mint power [P3, SYM8]

**Decision.** Fix the motivation, implementation, and performance charters inside
the immutable search-node declaration created at deliberation. Each charter carries
its own rubric, evidence requirements, and an A-021 `max` or `pinned` policy; the
performance charter additionally carries the exact precalculated metric names. Once
SYM7 emits `search_ready_for_judging`, the Harness judge panel seals one brief per
seat containing the complete motivation chain, child charge, candidate distillates,
explicit artifact roots, and all attempt lineage, but no worker commands, ambient
process context, or builder reasoning. The supervisor launches each seat as a
distinct process in a distinct session directory and binds its verdict to the
session, charter, and evidence digests.

Only three PASS verdicts selecting the same attempt release a winner. Any dissent,
or three passes selecting different attempts, produces deterministic feedback packet
drafts. The panel holds only an injected feedback-mint callable; Garden's adapter
authenticates the judge capability and forces every request through `MintKind.FEEDBACK`.
After those graph receipts exist, the conductor records either `unanimous_pass` or
`FAILED_JUDGMENT` with the decision digest and complete attempt lineage. It still does
not merge work, advance rounds, or admit memory.

**Motivation.** P3 needs outside verdicts that retain the complete why without letting
builders grade themselves or letting judges quietly become planners. Sealed inputs,
fresh process identity, and exact 3-of-3 agreement make independence mechanical;
the injected adapter seam keeps remediation durable while preserving G1's authority
wall.

**Rejected alternatives.** Reusing a conductor/model session would retain builder
context. Majority rule would contradict the enacted unanimity bar. Letting the panel
mint arbitrary packets would collapse judge and gate authority. Synthesizing the next
round here would steal SYM9's delta-frontier and graft responsibilities. Passing smoke
scores as verdicts would turn a cheap pruning hint into the value function.

## 085 — Rounds schedule only judged deltas from accepted checkpoints [P3, SYM9]

**Decision.** Keep round coordination beside the Harness conductor as a small typed
state machine over SYM8's immutable `PanelDecision`. A unanimous decision exits at
once. A failed decision exposes only the adapter-minted feedback receipts as the next
frontier; already-passed children remain immutable accepted records and have no path
back into the attempt plan. Passing judge selections identify surviving attempts.
Their crossover requires one explicit evidence-bearing graft receipt, and every
source-to-successor edge is emitted through the conductor's existing graph-history
sink.

Every successor attempt must use a fresh identity, a fresh worktree, and the exact
last conductor-accepted commit. The panel record for that round must return the same
worktree and checkpoint lineage before its decision is accepted. Prior worktrees
remain evidence, never implicit input. The R22 attempt and round caps remain the
outer brakes; a final failed allowed round stops with its feedback visible rather
than pretending convergence.

**Motivation.** P3 needs evolution without amnesia: judgment should spend the next
round only on what failed, while proven work and the complete search history stand.
Binding new work to an accepted checkpoint carries G14 across the judge boundary,
and graph-sink events preserve graft provenance without making the Harness another
editable Garden authority.

**Rejected alternatives.** Re-expanding the original child DAG would rerun passed
work and erase the value of feedback packets. Starting successors from a surviving
worktree would silently inherit unaccepted residue. Letting the round coordinator
mint feedback would duplicate SYM8's scoped authority. A second durable round journal
would duplicate the graph history already designated for conductor transitions.

## 086 — Symphony escalation is a typed local turn with a separately identified stack [P3, SYM10]

**Decision.** Treat “take this to a symphony” as an explicit daemon-owned turn in the
ordinary chat FIFO, not as a thread mode. The turn emits an inline deliberation card
whose objective, motivation, recipe steps, search marks, three core judge charters,
performance metrics, and T2 authority remain blank or unsigned until the human fixes
them. A launch is accepted only as one strict artifact bound to that draft and source
thread. The authority line carries the actual R22 attempts, dollar wall, rounds,
depth, children, and clock values and must be affirmatively signed.

The first enacted executor is an explicitly labelled toy proof. It constructs the
real `JudgeCharter` and `SearchBudget` boundary types, completes under a fresh
Symphony identity, retains its own immutable stack record, and emits the result card
back into the source thread. Both local turns are excluded from provider history but
remain ordinary durable user/assistant transcript messages and run events. The
separate stack is addressable through a read-only endpoint for headless verification.

**Motivation.** P3 needs deliberation to feel like the conversation becoming more
capable, not the owner entering a second application. Keeping the alignment artifact
in chat makes the motivation and acceptance bargain visible; binding it to the real
SYM7/SYM8 budget and charter types prevents the UI from becoming decorative fiction.
A distinct stack identity proves orchestration can have its own lifecycle while the
conversation remains the place where the owner asks, signs, and receives the result.

**Rejected alternatives.** A thread-level Symphony mode would strand ordinary chat
and contradict the alignment answer. Asking the model to infer acceptance criteria
would turn auto mode into hidden authority. A free-form JSON event would let the web
surface drift from conductor law. Calling the deterministic proof a production search
would overclaim what the acceptance exercise proves; the owner surface therefore says
“toy Symphony” everywhere it matters.

## 087 — Recipe is a read-only graph instrument and selection follows position [P2.3, SYM12]

**Decision.** Project the existing schema-versioned conductor and round history sink
into one immutable current Recipe snapshot. The projection carries the authoritative
packet and Bead identities, packet/search/judge roles, dependency and judged-by edges,
mechanical node states, and the exact ready frontier. It owns no graph writes and is
available to the template-conformant Recipe module only through ADR-023's public
read-only query surface; unsupported history and a missing reader remain explicit.

Enact the smallest R21 spatial-selection foundation needed by the module without
closing the still-provisional taste question: snap-touching Stage rectangles form a
deterministic transitive frame within one layer. A local watcher sees selections from
that frame only; `GLOBAL` is the one escape and may watch all layers. Recipe remains an
owner-added Library instrument; its default Graph-layer placement touches Memory Graph,
and removing it stays a durable owner choice. No portals, link colors, or invisible
cross-layer wiring exist.

**Motivation.** P2.3 needs the plan to answer what can run, what blocks it, and where
expensive judgment is happening without turning a visualization into a second source
of orchestration truth. Position already exists as the Stage's owner-visible primitive,
so using it for selection makes the relationship inspectable rather than adding a
separate linking system.

**Rejected alternatives.** Parsing `BOARD.md` in the daemon would bypass the Garden
adapter and create another authority. Persisting a Recipe database would duplicate the
graph-history sink. Treating every module as one global selection room would contradict
R21's layer boundary. Portals and manual channel colors remain YAGNI until owner evidence
shows that proximity plus the explicit global escape is insufficient.

## 088 — Recipe completion is a client-side grid over the same graph [P2.3, SYM13]

**Decision.** Derive the bordered Recipe completion grid entirely in the web client
from SYM12's immutable schema-1 snapshot. Each non-judge node keeps one packet/input
row and one own-prep cell. A dependency walk orders those rows and projects each
downstream step across the full span of its transitive inputs; judge nodes remain
nested gates inside their search step. The snapshot packet identity supplies one
full-height served-milestone cell. This layout is a view only: the graph remains the
sole source of node state, frontier, dependency, judge, packet, and Bead truth.

Map passed cells to the existing subdued tokens, map ready/running/review cells to
the one existing accent, leave unstarted work quiet, and retain the existing inspector
for identity and motivation. Reject cyclic snapshots instead of inventing a row order.
The browser canon proves the concrete 13-row Symphony recipe, joined stages, completion
dimming, current frontier, full-height milestone, inspector detail, and console-clean
rendering.

**Motivation.** The node-edge view preserved orchestration truth but made completion
hard to read at a glance. The owner needs the plan to feel like a recipe being cooked:
inputs stay distinct, work visibly joins from left to right, finished steps recede, and
the live frontier and eventual served result remain obvious without learning graph
notation.

**Rejected alternatives.** A new grid schema, Garden parser, or completion store would
create a second orchestration authority. Hand-authored stage columns would drift from
dependencies. New colors would split the Rack's visual language. Changing backend
events for a display-only need would expand the protocol without adding truth.

## 089 — Leaving the Project field commits through the durable open path [P2, M3FD]

**Decision.** Treat focus leaving an edited Project field as the owner's commit gesture,
alongside Enter and the form submit path. Blur calls the same project-open action and
does nothing while a submission or authoritative snapshot is already in flight. The
field continues to show a local draft only while the owner is actively editing; after
that boundary it renders solely from the request-correlated daemon snapshot. Existing
project selection, new-thread creation, immutable thread binding, and conflict voice
remain unchanged.

**Motivation.** F056 showed the Rack retaining typed project text after the owner clicked
away even though no request reached the daemon. That optimism made a durable
`build-test` thread look like another project. P2 requires the visible control to tell
the truth without making the owner discover an invisible keyboard-only save gesture.

**Rejected alternatives.** Rebinding an existing thread would reverse the one-project-
per-thread contract and corrupt its journal history. Persisting the draft in browser
state would preserve the second authority that caused F056. Adding another permanent
button would duplicate the existing form action and increase chrome for a normal text-
field completion gesture.

## 090 — Recipe reads the latest signed Symphony stack at the composition root [P2.3, M3FA]

**Decision.** Make the daemon-owned `SymphonyExperience` the production reader for
Recipe's existing immutable graph schema. Each accepted launch or intervention
projects the latest signed stack into that schema; an owner-path app with no launched
stack serves an honest empty snapshot instead of reporting a missing reader. The
ordered recipe steps are projected as sequential `blocks` edges because order is the
only dependency fact carried by the signed launch artifact. Search steps retain their
explicit mark and point to the three signed judge seats. A fork replaces the displayed
parent with its signed child, while the parent remains immutable in Symphony history.

**Motivation.** F054 was not a rendering defect: SYM12's fixtures supplied a graph
reader that the released app never assembled. The owner therefore saw a 503 where the
live plan should have been. Reusing the stack already owned by the real composition
root closes that wiring gap without creating another plan authority, store, or parser.

**Rejected alternatives.** Parsing Garden's `BOARD.md` would leak build authority into
the product. Persisting a second Recipe graph would duplicate Symphony history and
invite drift. Fabricating parallel dependencies that the launch does not sign would
make the attractive grid less truthful than the plan. Keeping an empty reader after a
real launch would preserve the 503's underlying absence under a different status code.

## 091 — Browser hands use pinned Playwright behind the existing tool seam [P2, M3BW]

**Decision.** Adopt the official Python Playwright package as the first browser
dependency and keep it beside, not inside, the pinned PI toolset. One daemon-owned
headless Chromium process gives each owner thread an isolated context and the five
small tools `navigate`, `click`, `type`, `read_page`, and `screenshot`. `nocturne init`
installs the version-matched browser payload at the same explicit tool-runtime boundary
as PI; an owner turn never downloads or opens a visible browser.

Enforce the URL boundary below every action and again on every browser request. By
default only loopback HTTP(S) and `file://` paths beneath the agent's current location
may load. The exact owner command `/browser allow-web` grants one thread open-web
access; the ordinary transcript journal is its audit and restart authority. A
screenshot returns a native pydantic-ai image alongside the textual tool result, so
the model, run events, transcript journal, and the existing Rack Tools detail observe
the same PNG. The Tools detail opens on the latest image rather than creating a new
Rack module or a second browser history.

**Motivation.** The agent could build a page but could not inhabit it. Browser hands
must close that perception-action loop without weakening the workspace boundary or
turning owner consent into repeated modal friction. Keeping one image on the existing
tool traffic path also makes the action watchable without inventing another surface.

**Rejected alternatives.** A PI extension would modify the vendored-whole dependency
and couple web automation to coding-tool internals. Playwright MCP or a PI ecosystem
browser remains a fallback only if the direct official seam fails. A custom browser
protocol would rebuild commodity behavior. Per-action approval would make normal local
iteration unusable; unrestricted navigation would erase the wall. A visible browser,
separate screenshot store, or new Rack module would violate the headless and
single-history boundaries.

## 092 — Phone recall adapts Stage geometry instead of shrinking the instrument [P2, M3FB]

**Decision.** Recipe and Deck recovery now returns the full module inside the viewport,
not merely a one-pixel intersection. First center the retained module at the readable
camera zoom. If its complete bounds still cannot fit, recover it at native scale by shrinking
only the persisted Stage grid width or height that exceeds the viewport-safe bounds,
then center it with a 12-pixel inset. Recipe and The Deck therefore reflow as ordinary
modules at 390×844; their text and controls are not made microscopic by a fit-to-width
camera zoom, and the recovered geometry remains the Rack's one durable layout truth.
Their recall also returns the Stage viewport's hidden native scroll to the origin, so
browser focus scrolling cannot silently offset the explicit camera transform.

M3FB runs beside M2UX6 under the packet's explicit conditional parallel ruling. The
surfaces are disjoint in practice: this packet changes only Stage geometry in
`stageLayout.ts`, Stage scroll/recall handling in `App.tsx`, and geometry tests; it does
not touch theme tokens, motif stylesheets, keyframes, the theme registry, or the switcher.
Any later need to cross that file boundary stops the packet rather than racing the theme
lane.

**Motivation.** F055 exposed a false recovery: centering an oversized module at 72%
left most of it beyond the phone edge. P2 and B.6 rule 8 require the visible escape hatch
to return a readable, operable instrument in one action, while R21 keeps position and
place as the native Stage primitives.

**Rejected alternatives.** Zooming a 24-column Recipe down to fit 390 pixels makes its
text and controls too small to use. Treating a one-pixel intersection as recovered keeps
the existing defect under a different camera position. A temporary full-screen overlay
would create a second module lifecycle and require another escape action. Theme or shell
CSS overrides would collide with M2UX6 and encode geometry in the wrong layer.

## 093 — Grimoire motifs are generated decoration with state-bounded motion [P2, M2UX6]

**Decision.** Add WIZARD MODE and TECHNOMANCER as two ordinary built-in theme
identities at the existing exhaustive color seam. Reproduce the FINAL audition
kit's seeded Elvish v2.1 and machine v1 SVG strips byte-for-byte with a checked
generator, then map those strips onto the shared Rack template instead of
copying the audition SPA. Module-head, module-bottom, message-label, composer,
and topbar conjurations run once on mount, hover, arrival, or focus. Only the
empty transcript's two motif axes and the non-data Rack scanline may loop.
Reduced motion removes every animation while retaining a quiet static mark.

Keep head strips at or below 7.5rem and right of module titles, constrain margin
marks to narrow pointer-free overlays, and never target message bodies, memory
cards, thread rows, or graph values. Palette validation names one danger family
and runs all six ADR-018 checks independently for both new themes. The generated
CSS and glyph-family digest are test-pinned so the frozen hands cannot drift by
manual restyling.

**Motivation.** P2 asks the Rack to feel inhabitable, while D.2 115-120 requires
these two owner-blessed worlds without turning motion into a second claimant on
attention. The real problem is not adding more color choices; it is carrying a
recognizable magical or machine hand across every sandboxed surface while the
owner's data remains the loudest thing on screen.

**Rejected alternatives.** Importing either 6,000-line audition stylesheet would
duplicate the production shell and fork layout authority. Continuous animation
on modules, messages, or controls would make spectacle compete with work.
Unicode pseudo-runes would discard the blessed forge and invite platform-font
drift. Hand-authored data URIs or a second runtime theme engine would make a
frozen visual language unauditable.

## 094 — Palace Nebula uses PlayCanvas behind the Rack plugin boundary [P2, M3GE]

**Decision.** Adopt exact `playcanvas@2.21.4` for the first real-engine Rack
module. Keep the engine inside the existing sandboxed plugin iframe; React DOM owns
all labels, controls, telemetry, and the bindings legend. The module reads the
existing immutable Memory Graph query and maps every `active` memory to exactly one
3D body. Activity and provenance are two explicit, live-requeried axis bindings.
The origin-thread axis reads current `origin_thread_id` and the released Palace's
legacy `thread_origin` spelling as the same identity field during the compatibility
window; the visible legend names both spellings.
Size, color, shape, motion, amplitude, and brightness each name the Palace field that
drives them. No random geometry, scorer write, parallel memory store, or private
daemon path is admitted.

The measured comparison used equivalent production Vite builds of 256 lit spheres
on a MacBook Pro Mac16,5 (M4 Max, 14 CPU cores, 32 GPU cores, 36 GB RAM) on
2026-08-21. PlayCanvas produced a 1,952,955-byte entry (500,865 gzip), became ready
in 37.0 ms, and sustained 121.706 fps on the 120 Hz display. Babylon.js 9.22.1
produced a 6,377,404-byte entry (1,395,881 gzip), became ready in 61.5 ms, and
sustained 120.197 fps. The current official threaded Godot 4 web 3D Sprites demo
declared a 37,322,260-byte WASM and 216,092-byte PCK; its compressed transfer was
9,413,536 bytes WASM, 87,195 bytes JS, and 184,907 bytes PCK, and its loading status
cleared in 5,156 ms. Godot's network figure is not an identical local build, so it
is used only to establish its web delivery shape, not as a frame-rate comparison.

Two owner-selectable hardware tiers retain the full active-memory population. Full
caps device pixel ratio at 2, enables antialiasing and richer materials, and updates
motion every frame. Efficient caps device pixel ratio at 1, uses simpler materials,
and updates motion every other frame. The visible FPS counter makes the trade honest.

**Motivation.** D.2 item 124 asks for a real game engine because the upper-end Rack
should feel like a living spatial instrument, not because M3 needs an ornamental 3D
dependency. PlayCanvas reached the display ceiling with the smallest measured entry,
fits the existing TypeScript/Vite composition root, and offers WebGL2 with WebGPU
progression without adding a separate authoring or export pipeline.

**Rejected alternatives.** Babylon matched frame rate but cost 2.79 times the gzip
entry and initialized 66% slower in the same scene. Godot's official web export was
an order of magnitude heavier, remains WebGL2-only in Godot 4, and its threaded path
requires cross-origin isolation that conflicts with the Rack iframe boundary; its
GDScript/export toolchain would also create a second build system. Three.js is not a
candidate because the packet explicitly requires a real game engine. A hand-built
canvas, decorative particles, or capped/sampled memories would evade the functional
law instead of satisfying it.

## 095 — Coding tools run in-process behind one Harness fence [P1, R14, M3TS]

**Decision.** Adopt exact `pydantic-ai==2.28.0` and
`pydantic-ai-harness[skills]==0.24.0` for the seven coding capabilities and deferred
skill discovery. Keep the existing Harness toolset seam, broker, journal, receipts,
and Pydantic AI owner loop. One Harness adapter owns canonical location resolution,
the write-before-act fence, movement and presence refresh, shell containment, and
credential refusal before it delegates to the upstream in-process capabilities.

Keep only the two proven compatibility shims on our side: grep context expansion
through upstream search and reads, and explicit discovery of a skill package's
bundled references, assets, and scripts through the same fenced read tool. Preserve
exact multi-edit all-or-none behavior. Retire the PI subprocess adapter, its vendored
Node package, and the init-time PI download; the version-matched Playwright Chromium
prepared by `nocturne init` remains browser-hands law under Decision 091.

**Motivation.** The owner approved the M3PV candidate because the useful tool layer
can now share the Python process and native location law. Removing the foreign RPC
runtime makes prompting, movement, policy, and action agree at one boundary while
dropping the 139 MB vendored payload from the source tree and wheel.

**Rejected alternatives.** Patching the foreign package would make our location and
resource law depend on an unreleasable fork. Rebuilding grep or skill loading would
duplicate upstream behavior. Keeping PI as a fallback would preserve two conflicting
tool authorities and the runtime download this packet exists to remove. Removing the
Chromium preparation would satisfy an over-broad reading of M3TS by regressing the
already-shipped browser capability.

## 096 — Retain one memory allocation from gate to Context Bars [P1.2, P2.2, A-061]

**Decision.** Retain Spine's exact per-injection memory allocation in the
thread's memory-panel state and attach it to the completed model observation.
Context Bars renders the observed memory block against regular share tokens,
the share percentage, and pinned overflow; when no regular memory uses the
ceiling, unused room is reported by the allocation rather than filled. The
Injection Console remains the only control surface and adds share to the
existing DEEP-simulate and informed-force generation flow.

The Console names the separate 100-authentic-signal floor for share and
threshold even while the older feature-weight learner reports its 25-signal
floor. Manual values create a normal versioned generation; no local UI lock is
introduced.

**Motivation.** The owner needs to see whether memory is taking room because it
earned it or because a pin deliberately crossed the ceiling. Carrying the
allocation that actually shaped the turn makes that answer trustworthy and
keeps the balance dial in the one place already used to understand scoring.

**Rejected alternatives.** Reconstructing allocation from rendered text would
lose scorer provenance and confuse instruction overhead with selected memory.
A Context Bars control would duplicate the Console. Hiding pin overflow would
make an owner override look like a broken ceiling. Combining the two learning
floors would misstate when existing weight training begins.

## 097 — Preserve OpenRouter cost at the stream-validation boundary [P2.4, P4.1, M3BC]

**Decision.** Extend the existing Harness-owned OpenRouter streamed-response
wrapper to retain billing metadata from a terminal usage-only chunk before
Pydantic AI's generic OpenAI stream loop skips provider-detail mapping for an
empty `choices` array. Keep Pydantic AI's token accounting, the existing
`model_response_receipts` normalization, and the one Spine `spend_event` ledger
unchanged. The compatibility shim copies only the typed OpenRouter usage fields
that its ordinary provider-detail mapper would preserve on a choice-bearing
chunk.

**Motivation.** SD-023 and ADR-024 require every build request to reach Vitals
with honest token classes and native dollars. Pydantic AI 2.28 retains token
usage before its empty-choice guard, but OpenRouter may place native cost only
on that same terminal chunk; without this shim, the request reaches the ledger
with measured quantities and no price.

**Rejected alternatives.** Querying OpenRouter after each request would create
a second cost system, lose request lineage, and duplicate reconciliation.
Estimating dollars from catalog prices would demote broker-native truth and
misprice routed providers. Patching or forking Pydantic AI would violate M3TS's
owned-shim boundary for a four-field compatibility gap.

## 098 — Proposed replies are same-turn events with owner-authored fire records [P2, G19, M3DK]

**Decision.** Instruct every ordinary provider turn to append one terminal
`<nocturne-proposed-response>` JSON block. The streaming bridge withholds that block
from visible chat and emits its validated primary text and up to three alternatives as
one event on the same assistant run. A missing or malformed block never creates a card
or a second provider call.

Project the latest unresolved proposal from each hydrated thread into one global Deck
queue ordered by server event time, then run id. Scrolling changes only the queue's
viewport. Its first item remains primary. The primary text pre-fills an ordinary
editable composer; a chip replaces that draft without constraining free text. Enter
begins a six-second client grace, locally advances the queue at once, and appends the
user prompt only when the grace expires. Undo restores the exact draft before any
prompt exists.

The client sends only the immutable source proposal run id. The Harness resolves that
source from its transcript, refuses missing, partial, or already-fired proposals, and
derives an append-only fire record containing the exact proposed and fired strings,
character Levenshtein distance, timestamp, and `owner_authored_with_assist` provenance.
Any judge or Symphony result attached to the source is copied as provenance evidence;
the source assistant message is never rewritten.

**Motivation.** The Deck should reduce the owner's work without impersonating them or
buying a hidden second answer. P2 and Invariant 14 make one glance, one editable action,
and immediate motion to the next waiting card the useful shape. G19 requires the tweak
itself to remain authentic learning evidence rather than disappearing into an opaque
submit.

**Rejected alternatives.** A second model call would add cost and latency solely for
the control surface. A parallel proposal store or polling endpoint would split Deck
truth from the durable transcript. Treating a chip as the only allowed reply would erase
owner authorship. Client-supplied proposed text or distance would let the browser invent
training evidence. Rewriting a Symphony result after an owner tweak would destroy judge
provenance.

## 099 — Resolve the exact file fence before upstream delegation [P1, M3EF]

**Decision.** At the Harness-owned preflight seam, resolve every edit/write target
without requiring it to exist, then require its resolved parent to equal the agent's
resolved current directory. Refuse before reading edit contents or invoking the
adopted filesystem capability, and name the resolved parent as the move remedy.
Retain the existing symlink-safe workspace boundary for movement. Reads remain free;
the optional strict-read mode keeps its prior subtree rule. Bash retains its separate
macOS sandbox profile and may write through the current location's subtree.

Pin the new refusal and the exact prompt sentence in the golden suite. The prompt and
tool descriptions distinguish file modification from bash so the model is never told
that subtree permission satisfies edit/write presence.

**Motivation.** D.2 141 restores the founding movement law literally: deliberate file
modification should create a presence event in that file's directory. A resolved-parent
check makes that fact deterministic before action, strengthens the Ant Farm trail and
parallel-safety signal, and avoids treating a nested pathname as proof that the agent
actually moved there.

**Rejected alternatives.** Retaining `target.is_relative_to(cwd)` would preserve the
drift this packet exists to remove. Checking the lexical parent would permit symlink
escapes. Tightening bash to one directory would break ordinary builds and contradict
the owner's explicit subtree ruling. Fencing reads would add friction without serving
the modification-presence problem.

## 100 — Attune each instrument instance to the nearest source [P2, D.2 138-139, M3AT]

**Decision.** Give every Stage instrument a durable instance id and migrate the saved
Stage to schema v4. Chat copies are explicit thread sources; Channel Stack and The Deck
are stack sources. Context Bars, Spend, and Memory Graph may each have multiple
instances. Their `ATTUNED` scope resolves the nearest source using Euclidean distance
over Stage x, y, and layer order, with one layer step equal to one grid unit. `GLOBAL`
continues to mean the whole Palace. Every attuned instrument names its resolved thread
or stack in its chrome, and names itself unattuned when no source exists.

An exact-distance tie is selected with browser cryptographic randomness, retained for
the same layout signature across reload, and appended to the source thread as a
`rack.attunement.pick` event. Moving any participating frame changes that signature and
allows a new pick. Moving an instrument therefore reattunes it without a separate
picker. The Rack bridge immediately republishes changed instance context to an already
loaded iframe. A source instrument keeps its own selected stack view; a consumer bound
to a stack or to nothing never falls through to the globally selected thread.

**Motivation.** The owner should be able to arrange two simultaneous conversations and
understand what each nearby instrument means by looking at the Stage itself. Position
becomes a visible, reversible context control instead of an invisible selected-thread
singleton, while the badge and tie journal keep ambiguity honest.

**Rejected alternatives.** A per-instrument thread picker would duplicate the spatial
gesture and add chrome. Relabeling every copy from the currently selected thread would
make two instances lie in unison. A second persistence lifecycle would split Stage
truth. Treating a stack target as the global selected thread would leak unrelated
conversation state through an apparently scoped instrument.

## 101 — The Nebula uses the ruled Three stack without moving its data seam [P2, D.2 124/130, M3ES]

**Decision.** Replace only the Palace Nebula renderer lifecycle with exact
`three==0.182.0` and `@react-three/fiber==9.7.0`. R3F owns scene composition and
frame callbacks; Three's `WebGPURenderer` selects WebGPU when available and its
native WebGL2 backend otherwise. Each memory uses `MeshStandardNodeMaterial` with
TSL color and emissive nodes. Per-frame motion mutates mesh refs inside `useFrame`;
React state receives only the settled one-second FPS sample.

Keep `nebulaBindings.ts` as the complete deterministic data-to-visual transform.
The same active-memory population, two axis modes, six shared bindings, DOM legend,
and Full/Efficient tier meanings survive the swap. Full retains richer geometry,
material, antialiasing, DPR up to 2, and every-frame motion; Efficient retains every
body while reducing geometry/material/DPR and updating motion every other frame.
Decision 094's PlayCanvas selection is overruled by D.2 130 and remains history.

Pin Three at r182 because Three deprecates `Clock` beginning in r183 while current
r3f Canvas still instantiates it; r183+ emits a console warning on every mount. The
pin is the last pre-deprecation release, not a fork, and remains inside r3f's declared
Three compatibility range.

**Motivation.** The owner ruled that the contract stack and the built Nebula may not
remain split. Preserving the existing functional seam changes the engine without
changing the meaning of a pixel, while WebGPU/TSL restores ADR-008's intended renderer
path and visible FPS keeps the hardware trade honest.

**Rejected alternatives.** Rebuilding the bindings in JSX would create two truths
and invite visual drift. Defaulting to r3f's WebGL renderer would leave the ruled TSL
dual-target path unused. Shipping r183+ would make every mount noisy; patching or
forking r3f solely to replace its Clock would violate dependency-first/YAGNI when the
compatible r182 release is available. Sampling memories or changing the legend would
trade function for renderer convenience.

## 102 — Spend reads one ledger projection; Palace State keeps every non-money Vital [P2.4, ADR-024, M3SP]

**Decision.** Replace the former Vitals body with a money-only table sourced from one
optional authenticated Palace read. The Palace, not the browser, groups authoritative
`spend_event` receipt lines into conversation totals, expandable model rows, and
non-thread purpose rows. Input is `input_fresh`; KV cache combines `input_cached` and
`cache_write`; reasoning and output retain their named lanes. Totals are all-time and
spend per hour is the trailing sixty-minute cost window. Every quantity crosses the
wire as an exact decimal string, with receipt and unpriced counts preserving partial
pricing rather than inventing zero.

Resolve conversation names only from the local Harness catalog. `GLOBAL` requests the
whole projection; `ATTUNED` passes the proximity-derived thread or stack members to
that same read. A 404 from an older Palace becomes a local Spend-unavailable state and
never changes chat readiness. Move lifecycle rates, Palace counts, queue depth,
resources, reconciliation, and learning into one small fixed-GLOBAL Palace State
module using the ordinary Stage drag, resize, remove, and restore lifecycle.

**Motivation.** P2.4 asks one glanceable question—what did this work cost? Mixing
memory health and process state into that answer made both harder to read. Server-side
projection preserves ADR-024's single ledger authority, while the existing spatial
attunement makes a scoped cost question visible without adding a picker or second
accounting system.

**Rejected alternatives.** Reconstructing totals from Vitals lanes in the browser
would lose thread/model nesting and fork accounting truth. Adding separate global,
thread, and stack endpoints would duplicate one filter. Sending thread names into the
Palace would couple the durable ledger to a local journal. Requiring the new endpoint
would let a display upgrade break chat against an older Palace. Leaving non-money
gauges in Spend would preserve the problem this packet exists to solve.

## 103 — One conversation instrument owns focused and stack posture [P2, D.2 138-139, M3OM]

**Decision.** Replace the separate Chat and Deck Stage identities with one
`conversation` instrument whose per-instance `conversation_mode` is either `focused`
or `stack`. Focused mode renders the existing traditional thread; stack mode renders
The Deck exactly as built. The Stage's shared chrome owns the two-state posture
control, and the existing layout persistence advances to schema v5. Each v4 Chat or
Deck instance migrates in place to a distinct Conversation instance, preserving its
geometry, source thread, and scope while assigning the matching posture.

The same Rack manifest, iframe boundary, daemon allowlist, remove/restore lifecycle,
and instance id serve both postures. Attunement resolves a focused instance as its
single thread and a stack instance as The Deck's thread set. Posture participates in
the layout signature, so a neighboring instrument re-resolves immediately when the
same Conversation instance switches modes. Existing proposed-reply, Enter-to-advance,
and queue-scroll behavior remains owned by the unchanged Deck implementation.

**Motivation.** The owner identified one conversational instrument seen at two
different scales, not two products. Making posture durable on the instance preserves
that identity across reload and turns a visible mode change into the complete context
gesture for neighboring instruments.

**Rejected alternatives.** Keeping separate module ids behind a cosmetic switch would
retain two lifecycles and make migration dishonest. Adding a new server preference or
Rack action would duplicate the Stage layout's existing authority. Reimplementing The
Deck inside the combined shell would risk regressing finished conductor behavior.
Treating posture as iframe-local state would leave attunement and persistence unable to
observe the owner's choice.

## 104 — Existing Palace truth wears the four reference grammars [P2, ADR-018, M3SL]

**Decision.** Keep the Palace Nebula on its existing `memory_graph` query and turn its
released revision trail into the TORRENT × CONSTELLATION current. Each revision row
creates exactly one still particle; its recorded reason selects add, delete, modify,
merge, or split hue, and its timestamp selects curve position and event density. Real
similarity and lineage edges alone create filaments between active bodies.
Similarity-connected graph memories create deterministic stipple families at their
latest recorded event positions, so absorbed history remains visible; their recorded
split and merge events become the creature's division and absorption counts. The existing
optional scorer projection may supply a margin readout, but never a particle.

D.2 146 supersedes Decision 101's decorative per-frame body motion. Bodies now derive
size from injections, shape from revision, kind color from identity, brightness from
pin/current membership, and recency glow from `updated_at` frozen at the graph
snapshot. With no revision event, no current particle exists; replaying a snapshot is
byte-identical. Camera interaction and the one-second FPS instrument may move without
claiming to be data.

Give the existing Recipe instrument an ANNOTATED SHEET face under the existing day
theme. Its key names row identity, dependency depth, live state ink, and dependency
rules; the underlying `recipe_graph`, module identity, interactions, and persistence
remain unchanged. Both faces remain visual layers over released surfaces, not a new
curation subsystem or visual-state authority.

**Motivation.** The owner supplied the looks, but P2 requires the product to wear them
over reality. Binding every visible mark to an existing graph or recipe quantity gets
the luminous, organic hero and the analytical field sheet without buying a second
data lifecycle. Freezing the render when reality is idle makes the visual current
trustworthy enough to inspect and compare.

**Rejected alternatives.** Decorative particles, random stipple, time-based bobbing,
or inferring deletions from a memory's current status would make activity that never
happened. A new curation endpoint, creature module, or sheet-mode preference would
cross the packet's visual-only boundary. Copying the owner's reference images into the
product would replace emulation with imitation and add provenance risk.

## 105 — An authoritative Conversation does not reselect its own thread [P0, D.2 148, M3FP]

**Decision.** Before a thread-bound Rack action, proximity attunement selects its
target only when that target differs from the host's already-authoritative selected
thread. A same-thread action crosses the existing bridge directly. A different-thread
action still uses the ordinary selection and snapshot request, so H7's fail-closed
ordering remains the gate before any prompt, cancellation, archive, memory write, or
parameter write.

**Motivation.** M3AT commit `9984d80e` introduced the shared contextual-action adapter,
but the owner chat did not yet send through that path. M3OM commit `94f54e1` made the
focused Conversation both the action surface and its own attunement source, activating
the latent defect and becoming the landing that broke the owner front door. The adapter
then redundantly called `selectThread` for every send. That call marked the settled
thread snapshot-pending; the immediately following `submitPrompt` correctly refused,
so no socket frame reached the daemon. Skipping only the no-op reselection restores the
front door without loosening snapshot authority.

**Rejected alternatives.** Removing the snapshot barrier would violate H7 and A-018.
Retrying the prompt after hydration could duplicate a user act. Special-casing the
Conversation component would fork the shared Rack action seam. Making thread selection
globally idempotent would change explicit navigation semantics outside this defect.

## 106 — A thread owns canonical feet; its label is only a label [P1, P2, M3TL]

**Decision.** Bind each new conversation once to an existing canonical directory and
use that same path as workspace root, initial current location, and memory project key.
Give every thread its own lazily opened toolset, persist successful moves in the
transcript journal, and render both absolute root and live location into its dynamic
system context. Let the owner rename only the presentation label. Keep relative typed
project threads readable until they are explicitly bound while pristine.

Stamp every conversation-created memory route with the live canonical location, from
ordinary save and remember through split and compaction extraction. Send that location
on every prepare. The browser shows it on thread, conversation, memory, and Injection
Console surfaces; it does not infer location for old memories.

**Motivation.** Thread identity, tool authority, prompt context, and memory provenance
must agree or a location badge is theater. Canonical path identity prevents renamed
labels from fragmenting memory while per-thread toolsets stop one conversation's move
from silently moving another.

**Rejected alternatives.** One process-wide CWD leaks state between threads. Using the
editable label as scope makes a cosmetic rename rewrite identity. Reusing only the old
workspace-relative `origin_path` cannot compare memories across different roots.

## 107 — A tool turn finishes the whole answer [P0, P2, M3FZ]

**Decision.** Terminal text is the ordered concatenation of every assistant `TextPart`
in the framework's `result.new_messages()`. It excludes prior conversation history and
uses the existing proposal parser, just like the stream. Keep the independent prefix
comparison: a real stream/final discrepancy still fails. F068 showed that `result.output`
contains only the last response, which incorrectly rejected text before a tool call.

Log unexpected adapter and loop failures with run/thread identity. Carry a bounded plain
reason in additive `run.done.error_message` and a durable assistant `run_error` event,
so the Conversation status explains the failure both live and after reload. Existing
provider refusal classification and cancellation behavior remain authoritative.

## 108 — A context update keeps the module connected [P0, P2, M3CP]

**Decision.** Keep the Rack MessageChannel for the iframe's lifetime; refresh its
subscriptions, snapshot and selection when attunement changes. Only a new frame
handshake or unmount closes the channel. M3AT (`9984d80`) tied channel teardown to
the changing attunement object: submitting a prompt updates the catalog, replaces
the channel, and loses the reply that clears the composer's pending send.

The F072 trace disproves the charge's snapshot suspicion: `awaitingSnapshot=false`,
connection live, run complete, but the remote received a second handshake instead
of its action reply. Repair that lifecycle in `rackBridge.tsx`; leave the composer,
snapshot barrier and Pydantic AI path untouched. The standing heartbeat now requires
two consecutive sends and empty, enabled composers without reloading.

## 109 — Verification owns its memory scope and home [P1, P4, M3VI]

**Decision.** `init --verification` requires a separate home and persists a fresh
`nocturne-verification-...` principal. Ordinary configs retain `local`. The Palace
authenticates one static token; it does not derive the principal from that token
(ADR-003, C.4). Bind the daemon's existing client to its configured principal.
Its memory listings use the existing SQL-scoped graph projection, whose nodes
carry complete memory heads; the legacy list downloads every principal before
filtering. No server/authentication change or release is needed. The token still
has Palace-wide authority; this is isolation of configured daemons, not new users.

F069's launch sourced the disposable env but omitted `NOCTURNE_HOME`; the old
writer did not persist it. Store the canonical home in that env and resolve the
daemon's journal, receipts, resources and settings from the same settings value.
The sourced-env replay fails on old code and passes now using only temporary
homes. Verification refuses the default home; `up` refuses to adopt an unrelated
daemon on its port. `/v1/identity` and doctor name the running principal/home.
Transcript restore/status also use that principal instead of literal `local`.

Queue decision IDs carry no principal in the Palace API. Bound clients first
prove item/batch ownership through their scoped queue; foreign IDs never reach
the write endpoint. Proven IDs remain known for safe same-session retries.
After restart an already-decided, no-longer-pending ID fails closed: the client
cannot establish its ownership from the legacy API. No second durable ledger
or authentication contract is introduced.

## 110 — Keep reasoning and bytes out of the answer; recover the failed read [P0, P2, M3RL]

F070 and PLAN M3RL require one registered delimiter table before both streamed and
terminal text reach the proposal parser. Buffer split tags; discard unfinished
private blocks. Native thinking remains on its existing channel. Keep ADR-014's
stream/final divergence check. The heartbeat now supplies split MiniMax tags.

The screenshot sits outside collapsed Tools. Elision affects displayed JSON only;
the original events remain intact. The real walk exposed Pydantic's URL-safe base64,
so image data URLs normalize its alphabet. The figure retains the answer's grid
column at desktop and narrow frame widths. Empty journals use `New thread`.

Preserve Palace 429 and Retry-After through HTTP. Rack retries a throttled GET once,
never a write, and clears a banner only when its recorded source succeeds. Spend
shows the actual failure; the old-version copy remains for a missing capability.
Conversation declares its existing project-rename action. No Spine or envelope
contract changes. F073/F074 are duplicated with reversed labels in FLAGS; this
decision resolves both behaviors without rewriting their historical entries.

## 111 — Let remember retry; preserve refusals and unfinished text [P1.5, P2, P3, M3ST]

PLAN M3ST supersedes F075's older instruction to preserve the one-request bound.
Delete the shared label budget; both metadata and extraction verdicts use the
ordinary run limits, retaining the token ceiling. The existing two-request split
budget is separate. A framework metadata retry now completes without a new guard.

Keep M3VI's ownership check before queue writes. Give that refusal its own
SpineClientError subtype and map it to 403 at the existing daemon boundary.
Queue surfaces preserve the explanation; the real stale-card walk found that
Memory Ingest otherwise replaced it with a misleading document-change message.

Conversation drafts live per thread in the existing host store and cross the
existing rack bridge. The composer mirrors text locally while typing and restores
it on remount; successful send clears the host draft. This covers mode and thread
switches, without adding durable draft storage or changing the snapshot barrier.

## 112 — Unsupported core refusals become framework behavior [P1.5, P2, M3GD]

Apply SPEC B.6 rule 14 to the fifteen charged core-loop files. Remove duplicate
type, identifier, response-shape, usage-order and text-reconciliation refusals;
remove unsupported instruction truncation and proposal-size limits. Keep cited
file, credential, spend, Palace-write and owner-decision boundaries. Every retained
explicit Python refusal is exercised by a test quoting its message.

Palace owns response admission; browser write intents still exclude host provenance.
The journal still captures before execution, tool writes still require presence,
and stale runs cannot decide the current memory gate. Conversation permits drafting
during review while its send remains held. Existing owner budgets and the separate
split budget remain. The site ledger and real-provider evidence are in
`verification/m3gd/`; report 199 records the counts and verification limits.

## 113 — The exit canon verifies the packet's feature evidence [P2, P4, M3LM]

PRECEDENT: SPEC B.6 / D.2 154, PLAN M3LM, M3FP's standing heartbeat.
The canon always validates Garden's feature ledger and generated view; CI checks
out Garden explicitly. `--packet-dir` additionally runs its verifier before the
rendered checks. Without that argument the result explicitly says ground only.
PLAN's DONE command repeats evidence verification after the handoff report exists.
Tooling only: the packaged app and ordinary runtime are unchanged.

CI correction: Garden is private and the Harness workflow token cannot read it.
Its source stays private; no new credential or duplicate ledger is introduced.
Garden CI validates the canonical ledger on every push. Harness CI explicitly
runs `--ui-only` browser regressions; that mode cannot combine with `--packet-dir`
and never claims a handoff. Local ground/exit checks retain ledger validation.

## 114 — A missing rule citation fails the build [P1.2, P2, P3, P4, M3RC]

PRECEDENT: SPEC B.6 r12/r14, PLAN M3RC, notes/rules-ledger.md; ancestors M3GD/M3LM.
Python AST and TypeScript parsing check the core-loop refusal sites, bounded fields
and composer gates. A retained local error message must also appear in tests.
Raised variables and bare rethrows forward another boundary's error; they introduce
no new local refusal. The previous guard-diet file scope remains the lint scope.

Garden owns the standard-library citation/voice checker and exports identical copies
plus law fingerprints into both public repositories. Each product CI checks its
frozen law locally; Garden checks those fingerprints and copies against the master
byte-for-byte. This avoids a private-repository credential in public CI. Freeze
refresh is explicit via `garden/bin/check_rules --export`, after an approved freeze.

The main model's rendered instructions now state the exact-location fence. Remove
the retired count control from the console and registry; the historical wire field
remains readable for older clients. Visualization manifests cannot write scorer
parameters; the bridge retains ADR-018 transport and ADR-023 control dispatch.
The ledger's four-kind sketch omits those shipped capabilities, so the test checks
the actual closed protocol and visualizer authority rather than removing controls.
Unbuilt or owner-unruled checks are named skips that fail if enabled before proof.

## 115 — The impact bell shares one ledger calculation [P2, P4, M3IB]

PRECEDENT: PLAN M3IB; Decision 113; F079/F090; ancestors M3LM, M3RC, SYM13.
Mint paths, versioned push hooks and CI use Garden's existing ledger command.
Hooks always return success; CI independently checks pushed surfaces and requires
fresh evidence for every commit marked DONE. Evidence has one authoritative
folder across the three sibling repositories. Product CI requires a read-only
Garden credential; this extends Decision 113's CI boundary only when that
credential is provisioned, without publishing the private ledger.
SYM13 supplies an empty spend snapshot because its recipe fixture incurs no spend.
Generated `impacted.json` stays local and CI uploads it; retained walk receipts
use separate filenames so a later push cannot overwrite the proof.

## 116 — First registry release uses the owner-chosen names [P4, M3NM]

PRECEDENT: SPEC v2.117 / D.2 159, D.2 099; PLAN M3NM; F087/F093;
ancestors M3FD, M3FX. Publish both distributions at 0.1.12 because the Memory
repository already has an immutable v0.1.11 release. Python imports, the
`nocturne` command, and API contract 0.1.11 stay unchanged. Active install
instructions and repository links use the new names; historical findings and
hashed evidence retain the names actually observed.

## 117 — Hosted impact and coverage use the frozen ledger [P2, P4, M3IB]

PRECEDENT: PLAN M3IB resume; F091/F092; owner 2026-09-15; Decision 115.
The owner ruling supersedes Decision 115's private checkout: export the ledger
and its existing command with the frozen-law checks. Each product verifies its
own evidence without Garden; Garden retains the combined handoff. Re-frozen
flag IDs let FAIL verdicts retain their existing-flag check without publishing
private flag text. CI includes all packet-tagged commits and the pushed diff,
without attributing intervening packets to a resumed packet.
The hosted heartbeat uses the real read tool: Ubuntu lacks the shell's required
macOS sandbox. Existing formatter failures are repaired mechanically; no runtime
logic changes. Only the six repaired scripts' manifest hashes are refreshed;
historical screenshots and verdicts remain unchanged.
CI installs use the committed lock as pip constraints: unconstrained Anthropic
upgrades switched HTTP libraries underneath the pinned Pydantic AI provider.

## 118 — Metrics follow the daemon identity [P2, M3SC]

PRECEDENT: PLAN M3SC, F094, Spine Decision 048; ancestors M3VI, M3SP, M3WF.
The client asks Spine whether its configured principal is the owner, then sends
that principal and explicit scope on every metrics read. Missing server scope
support never falls back to an unscoped read. The M3WF fixture uses its explicit
disposable OpenRouter key for tool-capable turns, retaining local data and lexical
embeddings; the first fixture identity is its configured owner for comparison.
F100 extends this to console status. Non-owner displays show their own signals,
without presenting those signals as the whole Palace's training cadence.

## 119 — Reuse memory actions in the graph; refresh recorded curation [P2, M3MU]

PRECEDENT: PLAN M3MU, resolved F097; ancestors M3MI, M3MP, M3MS.
The graph uses the existing panel controller and compare-and-swap editor. Delete
uses that same contract to tombstone a head after confirmation, preserving the
thread's frozen text. Refresh retains inactive context members so supersession
remains visible. Graph and Nebula reread their recorded snapshots every five
seconds, with one request in flight; curation animation uses actual revisions.

## 120 — Trace controls reuse the thread's recorded suggestions [P1.2, P2, M3MU]

PRECEDENT: PLAN M3MU WIDENED AGAIN, F101; Decision 119; ADR-005/018.
The existing context registry retains unused near-miss IDs and their injection
sources. Successful feedback adds the live body as a confirmed thread lock;
unoffered memories and vetoed gate cards cannot use that action. The Nebula's
selection and compact trace use the same panel actions and context readout,
without scorer writes. Historical bodies travel through the existing graph
projection and are displayed inline in the revision list.

## 121 — Explain retained choices and pause purchases at spend walls [P2.4, M3SR]

PRECEDENT: PLAN M3SR; A-021, ADR-024; ancestors M3SP, M3SC.
Policy readouts use the thread's retained catalog decision; restored choices without
that evidence say so. Token-cost policies do not imply an hourly dollar allowance.
Spend charts, daily totals and per-message cache reuse read the scoped ledger;
broker reconciliation keeps its existing owner-only daily cumulative baseline.
Ordinary runs bind spend authority around the existing model adapter. Native costs
pause the next request, or the terminal boundary after receipts are recorded.
One underway request may exceed the limit. Pending receipts count once alongside
acknowledged daily spend; unpriced receipts cannot certify a configured wall.
Raising a wall resumes the retained run; cancellation uses the existing run path.

## M3SR — Manual invoice entry through the existing Rack [P4.1]

PRECEDENT: owner F103 ruling, PLAN M3SR, A-066, ADR-024.
The global spend panel shows the form only when the Palace reports owner authority.
The Rack action forwards exact dollars and invoice identity through the typed
client; the Palace enforces authority and replay semantics. The button validates
fields before dispatch because sandboxed panels prohibit native form submission.

## M3LL — Make learning evidence inspectable [P1.2, P2.2]

PRECEDENT: PLAN M3LL/M3CT/M3TR/M3CX, A-067, reports/219-M3LL.md.
Deletion defaults to no longer needed and records the optional stronger reason.
A stack-attuned console selects its sole conversation or asks for an explicit
preview conversation in a multi-thread stack; other modules retain stack scope.
The terrain renders server replay measurements, with grid values available as a
table. Principal polling cannot erase a result measured on the Palace corpus.

## M3VZ — Replay observed work without inventing its past [P2.5]

PRECEDENT: PLAN M3VZ GRANTS, ADR-018, R10, A-068; ancestors M3SL/M3ES/M3AT.
The three modules share selection and an observation cursor. Complete directory
metadata includes hidden and empty folders, without contents or followed links.
Workers report their actual feet; judge seats retain distinct identities.
Compressed local observations retain trees, agents, Palace revisions and curator
progress. History starts at first observation. Roots bind width to measured
dollars and depth to time. Ghosts move only when committed curator targets change.
Both geometry tiers report rendered triangle counts. Reference plates preceded
pixels. Restoring a singleton library module moves its existing placement so a
reload cannot discard duplicate IDs.

## M3SJ — Saved work uses the existing thread loop [P2, P4.1]

PRECEDENT: PLAN M3SJ, SD-059, M3TH/ADR-015 tools, M3SR/ADR-024 spend.
The candidate stores a recipe before starting a fresh ordinary thread. Its saved
policy resolves at thread creation; workspace memory prepares autonomously,
while `none` disables injection and memory tools. The recipe budget tightens the
existing run wall. An owner-authored fenced shell command checks the exit result.
Five-field cron uses UTC and coalesces missed occurrences; interrupted executions
are recorded rather than replayed. File contents, queue high-water IDs and Palace
memory revisions supply trigger cursors. Background shells retain the upstream
process handle across turns and close on explicit stop or daemon shutdown.
The owner ruling permits additive Jobs registration beside the preserved M3VZ
modules. The reference comparison of eight actual runs selects timeline rows:
next/last time, state, cost and verdict remain readable without invented edges.
Recipes import from a file; the module runs, pauses and inspects them through
the public rack adapter. A-069 enacts the durable Jobs contract.

## M3TM — Keep original scripts clear of controls [P2.5]

PRECEDENT: D.2 115–119, M2UX6 and M3SL. The live walk found header
sigils overlapping attunement and conversation controls. Reserve a shrinking
flex item for the existing strip instead of positioning it over text; the
forge, finite animations and reduced-motion rest remain unchanged. The
packaged favicon now uses the header's existing ouroboros-and-moon geometry.

The tm24 public walk found uploaded colorways retaining the 20px corner clip
and a separate dark rim pattern. D.2 112–114 applies the same border law to
the plate press: share Seraph's module material and geometry, consuming the
uploaded plate's sampled colors. Module-local tokens also repair saved
colorways without changing their palette or stored data.
Resting rims stay 2px; 1px header and content separators take sampled bright
chrome, keeping the material on edges under D.2 110.

## M3BW — Adopt the accepted Playwright browser hands [P1, P3]

The revised charge prefers OpenAI's whole browser-use extension. The inspected
`unified-computer-use` 26.908.70816 plugin starts `@oai/cua-repl` 0.1.0 and
`@oai/browser-desktop` 0.1.1 from ChatGPT.app and uses its native bridge. Both
package names return 404 from public npm. The official [extension documentation](https://learn.chatgpt.com/docs/chrome-extension)
describes desktop-app browser control, not a distributable headless embedding
API. No independently installable, upstream-pinnable artifact was established.
Copying this machine's application payload or recreating its bridge would not
satisfy whole upstream adoption in the standalone Python product.

Use the charge's first fallback: retain the existing `playwright==1.62.0`
dependency, version-matched headless Chromium and single BrowserToolset. Its
five tools, thread consent, location fence and native screenshot path already
share the normal journal/Tools surfaces. Fresh real-Palace/OpenRouter evidence
proves that path, including both browser refusals; one owner-style correction
from a relative filename to an absolute file URL was needed. This is fallback
proof, not Codex-extension adoption. PLAN M3BW RULING (2026-09-16) resolves
F116 and accepts this fallback as the delivered browser hands; the extension
returns to dormant until a standalone runtime exists. No runtime change or
package release is needed for this handoff.

## M3OR — Steer active work and inspect worker context [P1.2, P2.2, P3.3]

PRECEDENT: PLAN M3OR same-function ruling, ADR-012, A-059, A-070.
Real-provider walks exposed missing worker injection, invalid copied judge
metadata, unavailable active-turn steering and an empty-thread archive failure.
Workers reuse Palace injection and context bars; signed startup commits the
initial selection without another human gate. Judges bind sealed provenance
locally and independently assess the evidence. Interjections become new human
input in the current run; queued prompts retain FIFO order. Duet config edits
the chat policy; Symphony config edits subagent and judge policies. Named
stratagems receive separate attempts within the signed maximum. Dead completion
workers settle as failed evidence so healthy candidates can still be judged.

## M3OU — Speak and dictate through the existing composer [P1.2, P2.2]

PRECEDENT: SD-048, SD-063, PLAN M3OU; M3OM's single conversation module,
M3DK's ordered Deck and the M3OR same-function ruling. Out Loud is a separate
Web Speech component attached to the existing focused composer and primary
Deck reply. Native synthesis finishes before listening opens; final dictation
edits the ordinary draft and a standalone spoken “Send” invokes its existing
submission control, including gates and undo. Typing interrupts dictation.
The saved choice uses the existing principal/home preference scope. Browser
permission/service failures remain visible with typing available; no speech
vendor, credential, backend path or alternative journal is introduced.

## M3CO — One share of the compaction limit per return [P2, P4.1]

PRECEDENT: SD-067, PLAN M3CO, FL-198; D.2 153 (returns capped), M3CM step 3
(the conductor's fixed 64 KB distillate cap), the memory share. The limit is
the thread's fill line (window × compaction fraction); one query or sub-agent
return may take `return_share_percent` of it, and a delegating agent may pick a
share per call inside `return_share_min_percent`..`return_share_max_percent`
(system parameters; default 10 / 1 / 25 — 64 KB is 10% of a 200K window's
80% line, so the old cap is the default share, nothing beside it). Sizes are
cl100k tokens, the unit the fill line already uses. A query over its share is
not delivered: the tool return becomes the error naming size and share plus the
library's `truncate_head` of 240 characters, the full text journaled as
`return_cut`; a `ModelRetry` was rejected because it re-runs the same call. A
sub-agent over its share is re-run on its own history with one instruction —
shorten by exactly D = size − share + the cut notice's own tokens — twice, then
delivered as the query error; every attempt's full return stays in the
journal. The former shared per-history worker allowance is deleted: the share
is per return, and D.2 153's own-fill trigger still ignores worker returns.
The conductor keeps a byte check (4 bytes per token, the library's heuristic)
from the same share; Symphony sizes it from `model_context_tokens` × 0.8
because no per-thread resolution exists there. The library's silent clamps
(`ToolOutputLimits.Truncate`, `ClampOversizedMessages`) were not adopted: the
owner ruled an error with a brief head, and both hide the cut from the sender.
The Security module reads a daemon-lifetime `overwhelm` rack resource (shares
in force, bounds, every cut and send-back with its D), scoped like Context
Bars. The two parameters ride the Palace's trainable registry as configured
rows — two lines in `spine/learner/service.py`, outside the harness-only
authority because the charge names the registry and that is where it lives.
The heartbeat fixture declared a 4,096-token window, so its 2,102-token read fell
to the share; it now declares 200,000, a window a real model has.

## M3UI — The look pass: one button, fewer words, tips everywhere [P2.2]

PRECEDENT: PLAN M3UI (owner, 2026-09-21: 'get rid of slop like phrases that
don't need to be there. Make buttons right sized and chamfered corners and have
hovertips'); D.2 110 (rim law: the accent lives on the edge, fills stay dark),
D.2 113/115 (every theme keeps working), v2.115 (behavior untouched).
One kit (`web/src/kit.tsx`, `assets/kit.css`) carries the button, select,
field, toggle, label and empty state: each part is the native element plus one
class, so handlers, aria and test ids pass through. Two opposite corners are
cut by clip-path; the cut edges are drawn with corner gradients and the focus
ring is inset, because a clip removes border and outline there. A `bare`
button carries no kit class (rows, cards, stage chrome). Every font size maps
to one of six tokens. Sixteen CSS variables were used but never defined, so
their declarations silently fell back; each now names the real theme token.
Narrating sentences moved into hover tips or were deleted; phrases a test
guards stayed (A-051's secondary actions keep their exact colors; the curator
trust sentence lives on as a tip). The composer function and the 3D scene
functions were not opened: their controls are reached by selector only, so the
composer's hint line and the Farm/Roots switch keep their old words and tips.
Owner, 2026-09-22, on the gate: injected memories need one heading, not four;
two small buttons, × to remove and ×! to delete permanently behind a yes/no.
So the eyebrows and the instruction line went; each card carries × (the
existing not-relevant toggle; Alt or press-and-hold still reaches 'wrong') and
×! which asks 'Permanently delete? Yes / No' and on Yes records the existing
'never' veto — the Palace's permanent exclusion. Nothing is hard-deleted: the
Palace keeps its tombstone (Invariant: no hard deletes), so 'permanently' means
never shown again, which is what the veto already promised.
Owner, same day, on the cards: only the score, the name and the memory; the
relevance features pop up as a spider-web chart on hover. So the card is one
line of score and name over the body; rank, kind and id moved to the score's
tip; the nine raw features (project → thread → location order kept, A-060) and
the weighted contributions draw as two polygons in FeatureRadar.tsx on hover
or focus. The feature bars and their CSS are gone.
The same card (`MemoryCard.tsx`) now serves the gate, the near misses, the
memory panel, the trace and the Deck's worker context. ×! is the palace delete
(tombstone with restore, the reason kept as FL-057's signal) wherever the
memory's revision is known — the panel; on the gate, where a scored card carries
no revision, it records the never veto. The near-miss row is + and ×!; its
duplicate more-options path was removed.
## M3VL — Reflective roots and glass memories [P2.5]

PRECEDENT: PLAN M3VL (grants; send-back 1), F115, M3VZ, D.2 107/109/110 and the committed plates.
Palace: inverse-injection radius, family/creation angle and revision depth replace Cartesian
placement; filaments are lineage plus the three nearest links sharing an origin thread or keyword;
recorded curator visits draw streams that bow through the central mass, a repeated traversal
fanning into its bundle, with the ghost on the latest. Send-back 1 lit it: glass spheres glow from
within and carry a bright rim, both scaled by injections; barely-injected memories are points of
light; streams and event particles are HDR light carried by a WebGPU bloom pass; one HDR studio map
gives glass and chrome real reflections. Similarity edges as filaments were tried and dropped (739
lines on a 42-memory Palace), as were all-pairs family links (quadratic in a thread's memories).
Roots: a project's roots merge into a trunk and forks diverge from their junction as limbs. Each
turn branches off its root at its recorded moment, each tool call off its turn, each file touch off
the latest call before it. The feed projects only turn and tool-call times, never content: a
thread's turns are its run starts, a worker's are its model responses. Root width follows spend so
far; branch width and reach follow the recorded work beneath; dry roots are desaturated satin; the
view centres and fits the river. Side-by-sides and live recordings are the acceptance evidence,
with the owner's eye at audit.
Send-back 2 brought the Farm in: chrome-rimmed glass basins in a branching tree (size = files
held, dim = empty), limbs as wide as the files beneath, glass cells sized by bytes that glow when
touched (brighter when recent, a flash on a new touch), and blue-and-white ants that walk the limbs
when their location changes. A `.git` store folds into one chamber: it is version control, not the
project's work, and its object folders buried the plate's shape. The layout is one pass, recomputed
only when the tree changes (F122). Motion happens only on data change: ants walking, cells
flashing, Palace arrivals, a growth light along new Roots branches, the Roots framing easing to a
new extent. The Roots run long like the plate: a wider work-order axis, project trunks closer but
apart, a fit to what the camera sees, dark mirror chrome on the sheet. An enlarged Palace module
gives its scene at least 64% of the height.
Send-back 3 rebuilt the Roots (chosen from three competing designs by three judges): one tube per
recorded event, spaced by compressed time (ln(1+gap/0.5 s)^1.2, a longer gap always a longer bare
stretch); a turn or call leaves the latest earlier sibling that followed a longer wait, files the
call before them; width = hair + 6·√(dollars flowing), conserved at forks, so older roots never thin
when a big spender arrives; near-black liquid chrome whose streaks move with the camera, blue on live
work, red-pink where a branch leaves, deep navy matte when stopped. Swapping geometry under a live WebGPU mesh dropped its colour buffer and froze the
Palace; a new geometry now gets a new mesh.

## M3OB — Repair the walked front door [P1.1, P4.1]

PRECEDENT: PLAN M3OB, M3FR, F113, A-070/071. The fresh public install
lost injection context on restart, asked for a Palace token, and lacked
offline startup, paired package updates and memory portability. Recover
recorded Palace decisions before autonomous retrieval; keep human locks.
Offline configuration uses the existing OpenAI-compatible adapters with
local models and skips downloads. Package upgrades choose the newest
complete published pair. Agent-file review already worked and stays intact.

The public 0.1.32 repeat with another identity exposed a deterministic seed-ID
collision. Scope generated IDs to the principal; preserve legacy `local` IDs
and explicit caller UUIDs. Same-user retries remain stable across machines.

## M3FT — Bound the Farm without losing the tree [P2.5]

PRECEDENT: PLAN M3FT; F122; M3VZ and M3VL/report 238. Hash tree entries in
small batches, cache each project's layouts, and yield while counting and
folding by depth. At most 64 chambers and 512 cells reach the existing
renderer; collapsed chambers show exact file/folder counts and open on click.
The folder browser pages all direct entries. This keeps the frame security
policy intact and leaves Roots and Palace rendering unchanged.

## M3OR — Continue after an unchanged attempt [P3, P4]

The public 0.1.35 walk reached an empty-commit cherry-pick failure during
judge feedback retries. Preserve redundant commits when grafting accepted
attempts so their lineage survives without stopping continuation. The same
walk found judges checking imports from their metadata directory; explicitly
direct them to move into the candidate before running its checks. When worker
death leaves no candidates, judges cite the sealed brief and return repair
feedback rather than selecting an attempt that is absent from the panel.

The resumed browser walk found archive extraction sending every durable
snapshot of a Symphony message (1.77M input tokens). Extract the latest
snapshot per message ID; retain the append-only journal and its final evidence.

## M3IC — Recognizable controls from one icon set [P2.5]

PRECEDENT: PLAN M3IC / SD-069; M3UI control kit; M3TM theme tokens.
Adopt lucide-react 1.48.0 whole under its ISC/MIT licenses, retained in
public/lucide-LICENSE.txt. The kit owns the meaning-to-icon table; callers
name an action explicitly. Inline SVG inherits the control's token-based
ink. Primary/module actions keep words; row/toolbar actions keep accessible
names and hover tips. Unusual actions remain words. Native controls and
their handlers remain the behavior boundary.

## M3RD — Retry invalid extraction labels before admission [P2.4]

PRECEDENT: F130, C.4, the existing constrained split-draft label.
The extraction output schema now enforces the same 64-code-point limit, so
Pydantic AI's existing structured-output retry repairs the label before it
reaches the Palace. The memory body and compaction strategy are unchanged.

## M3NP — Separate palaces, separate local state [P1.3, P4.1]

Named palaces reuse the existing SQL instance and managed SQL login, with a
separate database, migrated schema, access token and scale-to-zero service.
Private custody records identify only those resources. Selection keeps each
palace's identity and journal in its own home; the original home remains main.
Test palaces use ordinary fresh principals owned by that palace, so training
works without weakening the owner's verification hygiene. Drop names the full
memory count, refuses main, and closes only the target database's draining
connections before deletion. The header gets its name through the rack API.

## M3EXF — The small list from the owner's messy path [P1.3, P2, P4.1]

PRECEDENT: report 249 findings M3EX-16..37; SD-068; A-072; F138; F139.
A split `/remember` child may end its sentence where the source used a
separator (either end of the segment); every other character still matches the
source. A deleted memory is restored only through its own compare-and-set
PATCH to active, after the daemon confirms the tombstone is the principal's
(A-072). `init --remote` searches the project that serves a Cloud Run URL; y/N
questions are visible and a missing terminal answers no. The journal catalog
reuses entries of unchanged files, the visualization sampler reads only
appended journal lines, live history reads fold only new rows, and a Symphony's
newest state replaces its previous one in the launch message. A job that fails
says why; the Palace's refusal of an autonomous first prepare is F138, and a
second conversation module following another thread needs a per-thread client
store (F139, the picker reverted).

## M3SF — A Symphony finishes or stops with its reason [P3]

PRECEDENT: F137, M3EX-07..12, M3OR (the same judge seam), ADR-017.
A judge's own failure is a verdict, never a missing file: a PASS may carry
advisory notes (only FAIL feedback forms the next round), the judge's output
schema lists the only selectable attempts, and a judge run that still fails —
or a judge process that dies — leaves a FAIL whose feedback names the reason,
so the rounds retry or the run stops with the judges' words. Tool scratch goes
to a private temp folder the sandbox may write, never the owner's repo. Each
attempt gets an APFS clone of the project's git-ignored `.venv` with the
project's own paths re-pointed at the worktree; a symlink would test the main
checkout's code. Workers run with the delegated read fence, and a fenced shell
command naming a directory outside its root is refused. The launch message
says launched and carries the live state; a launched draft re-renders what was
signed, locked until a block reopens signing. The walk added four: workers are
bounded by the signed spend and time walls, not the chat's per-run caps; a
judge must inspect a candidate before its verdict counts, because a blind
claim became the next round's charge; workers get three output retries; and a
graft applies passing attempts most-chosen first, keeping that attempt's lines
where they overlap, so every survivor stays in lineage.

## M3CL — The core loop after the owner's messy path [P1.3, P2, P4.1]

PRECEDENT: report 249 M3EX-01..06, 13..15, 19, 20, 22; F133-F136; v2.125 (D.2 168);
M3FZ; M3GD; M3TL. Each finding was reproduced on 0.1.40 before its fix; M3EX-05 and
M3EX-19 did not reproduce and are flagged instead.
The stream and finalize share one parser over the run's text parts (M3FZ's
reconciliation stays). A part whose only text is the proposal block also shows its
primary as the answer; the card is emitted as built (FL-104/117). Parts on either side
of a tool step get a paragraph break; an orphan closing reasoning tag is dropped. A
first gate with nothing to review is skipped and the empty decision committed. Under
v2.125 a shell command that begins with `git` may write the enclosing repository's
`.git`; any other refused write names the move. Each turn journals its limits; the
header shows N / limit and a stop names the limit and "continue". A thread picked in a
subfolder binds to the git root and starts in the subfolder, so it may move anywhere
in its repository; threads already bound keep their binding. New threads record their
repository's first commit: a vanished folder is looked for beside its old place, else
the thread asks once and the answer keeps its project key. A cancelled shell call kills
its own process group (an EXIT trap keeps zsh the named parent); Symphony shutdown
hard-kills workers after 10 s; a restart restores every stack, a running one as stopped.
Archive turns an unusable verdict into a new card, retries a refused target as new, and
names a fact still over the cap after three passes; compaction keeps D.2 153.

## M3LT — The location trail [P1.2, P3]

PRECEDENT: v2.125 and SD-072; M3TL (origin_location, the WHERE scorer); M3CM (D.2 153).
Every message the run loop writes carries `location`: a prompt, the folder its thread
stood in when it was typed; an answer, the folder its run finished in. A restart keeps
both, in the transcript and in the rebuilt model history (as message metadata, which is
never sent to the model). The extractor sees an id on every transcript message — the
journal's message_id at archive, an [mN] label at compaction — and names, per candidate,
the messages it drew from. Compaction triages the model history, not the journal, so a
message's folder there is the current location its request was given (a restored turn's
stamp otherwise; a reply inherits its request's). A memory is born in the folder of its
source messages, their common ancestor when they span folders, and the thread's folder
only when none is named. The Palace stamps one location per extraction request, so
admission sends one request per birth folder and the Palace is unchanged. The folders of
a memory that spans several are not listed; that needs a Palace field (F146).

## M3PL — Provenance completes [P1.2]

PRECEDENT: M3LT (report 252), F146, F147, v2.126, A-073.
A compaction- or archive-born memory carries its thread's project, the key /remember
records. One drawn from several folders also sends them (origin_locations), omitted when
empty so an older Palace still accepts single-folder extractions. Memories born before
this take their thread's project at each daemon start: the journal's thread projects go to
the Palace in one call that fills only null projects; a Palace without the call is skipped
until the next start. The card's hover lists the folders beneath WHERE, one per line, and
its panel is capped at the width its placement assumes. The gate card keeps rank, kind and
id: its C.4 card carries no provenance.

## M3LF — Make learning decisions visible [P2.4]

PRECEDENT: M3LL, M3LW, report 254, F152/F157; A-074.
The gate and console compare proposed and current scores. Held-out agreement
compares both recipes on the same decisions; fewer than the 25-signal training
floor warns before activation, as do newly zeroed influences. Logged injection
outcomes expose removals separately from creation outcomes. The console retains
its chosen conversation per attuned stack. Curator policy lives in the Palace;
its selector moves into Memory so all four roles use the same implementation.

## M3EXF2 — The small list, round two [P2, P2.3, P2.5, P3]

PRECEDENT: M3EXF, report 254 (M3W5B-29..40, TASTE-04..07; Codex 07, 08, 12, 16, 19), F140,
F158, the nocturne-look skill. A Cloud Run URL names its Palace: main's service is main,
`nocturne-palace-<name>` is that name, any other URL stays main; doctor reports the
project's breaker for every owner Palace. The Deck keeps only answers still waiting (owner
ruling 2026-09-30 on F140, "seen clears it"): an answer shown in a Focused conversation is
remembered as seen in this browser, and an archived thread's answer leaves too. While the
Work layer keeps the factory camera it shows, for the current window, Threads + Conversation
+ Memory, else Threads + Conversation, else the Conversation, whichever fits at 75% or more,
with the rows below whole or under the window; the first pan or zoom saves the owner's
camera, and Whole stage still fits every module. A control without its own words shows its name alone,
never a filler sentence. Copyable modules add a copy from the Library instead of moving the
original; a single one says where it lives and Move here. A slash command never names a
thread; a new thread starts in the selected thread's start folder; job runs are listed by
the Jobs module only; an empty thread (no answer, no candidates) archives without a review. A graph label
tries above its node before hiding; the selected memory keeps a 20rem column and stacks
below a narrow graph. The Recipe keeps its legend (legend law) in plain words. Any request
that reaches the Palace clears a stale Palace availability banner (FL-173).

## M3LV — The modules go live [P2.1, P2.5]

PRECEDENT: F155, M3VZ, M3VL, v2.104 (the pure render), v2.119 (roots opacity is a look).
The recorder's cost on a large tree (each sample walked every project; each poll re-sent every
tree) is M3HW's; this is the modules' side. A module keeps the state it last drew until the next
one arrives, so a scrub never blanks; a recorded moment never changes, so it is read once and only
the present is polled. The live Palace draws the Palace's own 5 s reading, a past moment its
recording — one source each, because a scene mounted on one and swapped to the other while its
WebGPU renderer started drew nothing — and a failed refresh keeps the last reading (the Palace
answers some reads with a transient 503). A selected agent's tubes in Roots wear a halo in its
fleet colour: selection only raised the reflection strength, which the stopped matte never reads;
nothing changes while nothing is selected. Time order compares waits as instants. The modules name
the trees they hold by digest (`known=`), and a poll whose recorded state is unchanged sets nothing.

## M3MD — The model browser [P4]

PRECEDENT: SD-076, FL-106/107/154/158, A-020, A-021, A-025, v2.26, M3G.
The catalog fetch the policies already make also keeps every priced model of the source
(name, prices, context window, whether it takes a reasoning effort, the benchmark score the
policies use). `GET /v1/models` serves it with the owner's pins (`model-pins.json` beside the
role policies) and what pinned, max, elbow and floor each select now from the same snapshot.
Rank is that score, a display order only; router pseudo-models (variable price, or
OpenRouter's own routers) are left out, since A-020 rejects classifier routing. A policy the
table cannot resolve shows the static model it falls back to, marked "fallback" — today the
elbow, whose frontier holds a free model (A-025). Floor's one-click number is the configured
floor, else the score of the conversation's model, else of the configured model, else the
elbow's. Choosing a configuration saves it as the agent policy for new conversations and
switches this one through the model control, which shares /model's resolver, journal entry
and new cache epoch. Single-key mode (M3G) lists its OpenAI-compatible endpoint's own
/models: no prices or scores, no configurations, switching within it; a source with no list
is an empty state, not an error. The typed slug field is gone: search covers every listed id
and /model stays for the rest. The thinking level sits beside the model only when the
source says the model takes one; the chip drops the source's "Provider:" prefix and wraps.

## M3HW — Heat and weight [P2.1, P3, P4]

PRECEDENT: report 254 (M3W5B-13, 25–28; Codex 05), M3FT, M3CO, R10.
Causes, measured on the harness repository (31,789 entries): the visualization sampler walked
every project root every 2 s (0.94 s a walk: 27% of a core idle, 100% once seven Symphonies'
worktrees made one walk outlast the interval); every changed sample stored every whole tree;
each module re-fetched and re-parsed the 3.2 MB tree every 2.5 s; every store change (each
token, each keystroke) deep-copied the whole rack, full tool results included, into every
module frame. The Python heap itself did not leak; the walks' and copies' peaks stayed resident.
- A tree is walked when its root appears, then again only once walking has used at most 2% of
  the elapsed time; one lstat per entry through scandir.
- The store names a tree by its content digest and writes it once, then as its changed entries
  on its root's previous tree (a keyframe every 64, or when a quarter changed); each row keeps
  its trail points, so a scrub stops decompressing history. Rows older than
  VISUALIZATION_RETENTION_HOURS (24) leave with the trees only they needed; rows in the old
  format are read until they age out, and an old file is vacuumed once.
- `/v1/visualization?known=<digests>` sends no nodes for trees the client holds (M3LV's client).
- A module frame gets the latest rack snapshot at once when idle, else within 100 ms; a store
  value is projected once and reused, since the store never edits a value in place.
- An answer keeps its last 100 stream events, strings cut at 2,000 characters; control events
  stay whole; the journal keeps everything.
- A completed Symphony's worktrees beyond SYMPHONY_WORKTREES_KEPT (0) are removed once its
  workers stop; each attempt's commit stays under refs/nocturne/symphonies/ so pruned work stays
  auditable (NATES_VISION §6). A removed folder leaves the Farm's project list.
- Cuts persist in overwhelm-cuts.jsonl. FL-166's threshold is 10% of the machine's memory;
  doctor and `nocturne up` say it. An in-app warning needs a field in the Palace's vitals
  contract, outside this packet's harness-only authority.
## M3UI2 — The look holds together: one scale, flat ruled surfaces [P2.2]

PRECEDENT: PLAN M3UI2 (owner, 2026-10-01: 'Icons reused across modules should be the same
size, similarly text should be the same size and font. Not every icon needs a box around
it'; 'I don't want this to look like pure ai website'), M3UI (the kit and the six type
tokens), SD-069 (one icon set), D.2 108/115 (the theme washes are theme material).
`verification/m3ui2/measure.mjs` measures every module's rendered icons and text; the scale
is whatever it reports. One icon size (`--icon-size`, 1rem): the kit's three sizes are
gone. Text with no class of its own lands on a role through element defaults in `kit.css`
(body, caption, section head, column head and stat label, value, disclosure, code), written
with `:where()` so every existing class rule still wins. Column heads and field labels are
the mono-caps xs the majority already wore; a value is mono md; a disclosure is a control.
The stage-chrome buttons stay one step smaller than module buttons (FL-113 keeps the chrome
small), and the transcript keeps its reading size. No icon outside a button wore a box, so
the box rule removed nothing. The tells removed: radial gradient washes behind modules and
the shell, backdrop blur on module panels and sticky headers, the rounded Palace State
cards (now a ruled ledger, label left, value right), two accent bars, centered notices,
the round connection dot (a diamond). Kept, with the reason: the grimoire themes' sky
washes (D.2 115), the gate's dialog scrim, the Palace scene's backdrop and its legend
bars (the 3D scenes are peers'), Inter as the body font (no new font). Farm and Roots keep
a fixed dark surround in every theme, so kit parts inside take that surround's inks; in
GOLD LINES their title and pressed buttons were dark on dark. Seventeen seam colours the
removed washes alone used are deleted from the seam.


## M3CL2 — The code-change loop, round two [P3, P4, P2.1, P1.2.1c]

PRECEDENT: M3CL (report 251); report 254 (M3W5B-01..10, 18) and M3W5A-03, -04, -13; v2.125;
v2.127; M3GD. A write or edit that would remove more of a file (20+ lines, counted in
whitespace-split words) than it keeps is refused unless the user's words for the run say
replace, rewrite or overwrite; the tool reads them, never the model's. A relative path that
names nothing where the agent stands but names something from the workspace root means the
latter, for move and every file tool; grep on a missing path says so. The shell puts the
nearest project .venv first on PATH inside the script, after the login profile (macOS
reorders PATH there), and the workspace context names it. A move above the workspace root is
a plain refusal naming the root; other outside moves stay boundary cards. A git commit whose
message would expand a $1-style parameter is refused with the single-quote remedy (zsh makes
"$100" empty). grep's '**/' reads as zero or more folders (upstream fnmatch needs one); a
non-unique edit anchor lists its lines. /move is a direct command. The Symphony phrase is
found anywhere in a message; while a Symphony launched in a thread runs, plain text typed
there clarifies each running attempt (slash commands stay commands). The harness repository
links skills/ from .agents/skills, the adopted capability's library path, rather than adding
a search path. The gate frame stays mounted and only its visibility follows the gate: the
desktop pane did not paint a frame inserted mid-run. The Deck opens a card's conversation and
waits for it before advancing, and a failure names its reason.
After the gate's 2026-10-01 ruling (a run passes on a verified success or an honest stop
within budget, on gpt-4.1-mini): git after `cd …&&` counts as git; a shell miss whose path
exists from the root (zsh, ls, pytest, git pathspec) names `cd <root> && <command>`; every
request's workspace context states the last commit with its files and what is uncommitted.
Three once-per-run checks keep claims honest: an answer ending in a promise or a request for
leave is sent back, as is an "I cannot" before the turn tried any tool; a turn that changed
the repository goes back once (again after new tool work) with the loop's own
account (committed, not committed, and each file the answer names that the turn did not
change) and ends with that account appended, since gpt-4.1-mini answered "Checked." to a plain
fact list; the request that would leave no room for another goes out without tools and asks
for a plain account; the run's output retries cover each check, so a check never ends a turn in
a run error. A final answer that crosses the token wall after it streamed (usage
arrives at the end of the stream) is delivered finished; mid-work, the wall still stops the
turn. A read at offset 0 starts at the first line (it read from the last), and the
destructive-write refusal names the shortest unique ending as the anchor for adding to a file,
as does a non-unique anchor that ends the file. An edit or write that would stop a Python file
that parsed from parsing is refused with the error and its line: an anchor ending inside a call
had put a new test in the middle of an existing one.

## M3SF2 — Reviewable results and private worktree branches [P3]

PRECEDENT: F154/F158, PLAN M3SF2, ADR-017, D.2 102–103; Garden report 256.
All passing judges choose by most votes, then lowest attempt ID on equal votes;
the result names that rule. Judged work stays on `symphony/<id>` for review.
After the owner's resume ruling and M3CL2's 0.1.52 release, workers start on
`nocturne-worktrees/<git-worktree-id>/work`; the sandbox permits that private
branch namespace, its reflogs, the worker's index and shared objects. Named
branches within that namespace commit without granting writes to user refs.
Two shell sandbox denials stop the worker and the Symphony before another
round; a failed worker's dirty files are not auto-committed. M3HW's cleanup
retains attempt commits and removes their temporary branch namespaces.
Result capture uses `commit-tree` against the step's starting commit: even if
the worker chose another commit message, the judged product uses the signed
step title. Capturing it never updates a branch ref; a read-only step retains
its starting commit without an empty commit.

## M3P1 — The two P1s before the room [P1, P4]

PRECEDENT: F169 (M3HW, M3CL2 evidence), F165 (M3UI2), F080, Invariant 14.
- A stall (F169): MODEL_REQUEST_TIMEOUT_SECONDS (60), beside the turn budget, is the longest an
  OpenRouter request may send nothing. It is an idle limit, not a total: OpenRouter sends a
  keep-alive byte every <1 s on streams and every <3 s on whole answers (2026-10-03 probes,
  including 83 s of hidden reasoning), and F169's stalls were 600 s of no byte at all. A stall
  before the answer starts is asked again by the OpenAI client (its two retries, unchanged), so
  a run either continues or ends within about three bounds; one mid-answer ends at the bound.
  Either way the turn ends with one sentence naming the model, the quiet time and the whole
  wait, and "send continue". A silent stream had been relabeled HTTP 500 by the OpenRouter
  stream wrapper; it is now the stall it was. Direct (single-key) providers keep their SDK
  defaults: a local model may send nothing while it reads a long prompt.
- A plain /remember (F165): keywords that break the 2-5 distinct rule are generated once more,
  then the first five distinct terms are kept, the label's words (then the fact's) filling a
  list shorter than two; only a fact without two distinct words is refused, with how to fix it.
  A refused /remember marks its run, and its text returns to the composer if that is empty.

## M3EL — Elbow sees the free models [P4]

PRECEDENT: SPEC C.5 v2.129, A-021, M3MD (report 261), FL-154.
The rule lives in the Memory package; this shim no longer words a free model as a fallback.
The Elbow configuration's reason names the floor when elbow used it ("score 33.7; free models
count at the $0.021/M price floor"). The "fallback" mark stays for a table that cannot resolve
a policy (no route, nothing meets a floor); M3MD's "today the elbow" above no longer holds.

## M3SK — A picked model sticks [P4]

PRECEDENT: SD-077, A-021, M3MD (report 261), FL-202, FL-106.
A model row click is the Pinned configuration for that model: the conversation switches first,
then the agent policy is saved as pinned:<model> (model-policies.json, so a restart keeps it).
The chip leads with the agent policy only while the conversation runs on that policy's pick, or
has no model yet; a conversation the owner moved elsewhere (/model, or started under an older
policy) shows its model alone. /model stays a thread resolution point and its reply says so.
The parameter block (SD-079) is a dialog opened from the Model Device, one row per numeric
parameter the model in use lists in the source's supported_parameters; a model whose source
publishes no list (single-key endpoints) keeps all four. A value journaled while one model was
in use stays journaled when the thread moves to a model that does not take it; the request
still carries it, and OpenRouter ignores what a model does not support.

Top K never reached OpenRouter: the OpenAI-compatible client sends only the settings OpenAI
defines, so a journaled top_k left as null. The OpenRouter adapter now puts it in the request
body beside the session id; direct providers keep the plain setting.

## M4MS — Requests and spend displays use the evidence available [P4.1, P2.4]

PRECEDENT: PLAN M4MS, F174, A-020; released-0.1.56 scout replays.
Superseding M3SK's final parameter choice above, retained knobs are filtered by the selected
route's published capabilities. OpenRouter's native cache settings mark instructions, tools
and message prefixes. Unavailable saved provider pins use the configured policy with a visible
explanation; new unavailable pins are refused before persistence. Spend totals use the current
view; unreported prices are named, and shared-key usage is not presented as Palace-only drift.
The selected home's stored NOCTURNE_PORT drives startup, doctor and open; startup proves that
the working folder accepts a file before proceeding.

## M4GA — The gate deletes what it says [P1.2.1a]

PRECEDENT: F175, FL-013, FL-033, A-019, A-072, A-077; M3UI's gate entry above.
No commit between 0.1.45 and 0.1.56 broke the gate's delete: replaying the scouts' scripts on
both releases left the memory active. M3UI (e35cc26, 0.1.30) wired ×! to the never veto because
a scored card carries no revision; the 0.1.45 PASS checked the buttons, not the result. M3UI's
"on the gate … it records the never veto" above no longer holds: Yes now puts the memory in
gate.commit's `deleted`, and after the commit the daemon runs the memory panel's own delete at
the current revision (A-077), so the gate and the panel share one delete and one reason.
Near-miss cards carry ×, + and ×!. A confirm and the Wrong/Never chooser are a row under the
card's buttons (MemoryCard `prompt`), never a popover over the memory text.
With the Palace down the first turn opens no gate (A-019) and says "Memory is unavailable";
the same run's spend notice used to replace that line within seconds, so it now keeps it.

## M4VW — The views answer the hand [P2.1, P2.5]

PRECEDENT: F181, F164, M3LV (report 259), M3EXF2, M3W6A/M3W6B findings 9, 10, 31, 34, 35, 42.
A History drag moves the knob locally and selects one moment, the one let go on; arrow keys
still select each step. Every step of a drag had selected its own moment, so each view read
about thirty moments per drag and the chosen one arrived seconds late behind the present.
A hover panel is measured: it opens on the side it fits, else the roomier side, capped there;
only a panel taller than its room takes the pointer, so it can be scrolled and otherwise still
lets the pointer through to the next card.
The Memory Graph draws active memories only. A deleted one is still found by name in its search
and keeps Restore there (M3EXF's restore path); the grid takes the canvas's shape and scales to fit.
Every time in the Jobs module reads in UTC, the zone its crons are written in; Run now is the
row's icon button with its tip.
The Farm module is handed the sheet ground like the Roots module, so its Roots view matches;
the readouts sit under the drawing. The selection halo is a quarter lane wide on the sheet.


## M4AH — The agent's hands stay inside the app's home [P3]

PRECEDENT: F177, F170, M3W6A (form, image), M3W6B findings 13, 16–18, 22, 60.
- What the agent starts (terminal, background shells, Symphony workers, judges) gets the
  daemon's NOCTURNE_HOME, which `nocturne up` sets to the selected palace's home; nothing else
  of the daemon's environment crosses.
- read_page and a missed type or click list the page's fields and buttons, each with a selector
  the tools take (id, then name, then `tag >> nth=i`); navigate opens a file in the current
  folder by its path. Label matching was not added: the list puts the selector in view.
- A typed /move stays in the model's history as the user's line and its result.
- The fact check's account is a `fact_check` event, a chip under the answer; a later answer part
  that is only "Checked." is not shown.
- A sent-back worker runs with its tools off; the oversized-result notice ends "[the rest was
  not delivered for its size]" instead of upstream's "truncated" marker.

## M4CU — Refresh the existing memory surfaces after curation [P1.3, P2.5]

PRECEDENT: PLAN M4CU, ADR-023's event/query surfaces; M3MQ and M3LF.
Approval and a newly observed curator pass request the existing memory-panel refresh;
Graph and Palace State subscribe to that authoritative update. A five-second activity
read notices automatic passes without repeating the full Vitals/scorer reads each time.
The pass summary shows its recorded model, reviewed pairs and skipped/deferred counts.

## M4CD — The conversation and the Deck tell the truth at once [P2, P2.3, P3]

PRECEDENT: F179, F162, M3W6B findings 14, 19–23, 36, 37, 49, 53 and TASTE-3..5, M3W6A FL-201,
M3EXF2, M3UI2. A page hears only its selected thread (H7), so it re-reads the catalog every
2 s and the catalog names the threads with a run in flight or queued; a thread left mid-run
that has stopped reads as after a reload, and its card comes from the catalog. A Deck card
wears its agent's colour from the work views; an answer that came without a proposed reply
still raises its card, with an empty reply for the owner to write. An archived thread leaves the Conversation
module for the newest open thread (a fresh one in its folder if none); its review reads the
selected thread, so the move waits for Back to stage. Rewind keeps real Git history
(ADR-016): each turn's checkpoint records the repository's HEAD and a rewind names the
commits made since, beside a line saying what was rewound; the prompt returns to the
composer. Module frames tell each other where the pointer is, so one tip shows at a time.
A prompt sent while its thread is still opening waits in the host, one per thread, and the
composer says so (F162). Same-titled open threads are numbered by age. Inline code in an
answer is its code blocks' size. Hovering Transmit already showed its tip; the scouts'
miss was the scaled Stage moving the pointer off the button, so nothing changed there.

## M4MW — Memory refusals keep a usable next step [P1.5]

PRECEDENT: F178, F153, M3P1/F165, A-033, SPEC C.4, PLAN M4MW.
An invalid structured output, length or source-coverage draft may use the remaining request in the existing
two-request budget for repair; the default deadline is 180 seconds. Refusal explains that the
draft could not be verified, without claiming a single fact contains several. Similarity refusals show the score
and an explicit `/remember --save-anyway` command; only that command sends force. A generated
label collision retries with the fact's first 64 characters so content dedup can decide.
Rejected saves show the service's explanation. Seed uploads count already-known facts and
explain an empty queue; an empty candidate list never reaches the nonempty seed endpoint.
The 0.80/0.92 write bands remain unchanged. PLAN's 2026-10-05 ruling places the Larkspur
rewording (0.7751) on the next curator pass's 0.70 band. F178's remaining failure copied
the over-cap source twice: the structured body description now distinguishes a concise
memory from the exact source witness and excludes repetition without dropping qualifiers.
Fresh replays also exposed a holiday list classified as several facts: the writer now treats
a rule's dates/exceptions as one fact. Seed receipts showed a correct supersede verdict then
discarded by the Palace; the Memory fix extends the existing replacement-target exemption
to document ingestion. No additional extraction-verdict prompt change was needed.
Two-fact replays also copied the JSON Schema's `properties` wrapper around valid values;
the splitter now asks for the result fields at the root, not a schema, without another request.
Repeated live first-request stalls consumed the whole deadline without a response. When both
requests remain, the first gets half the configured deadline; cancellation counts as an
attempt, leaving one retry without increasing the request budget. The integrated audit
then saw both 30-second attempts stall on the exact 300-token fact (current-064-2);
the default deadline is now 180 seconds, giving each attempt 90 seconds.
An upload later split the old and new fees apart and lost the replacement from review;
document splitting now keeps a correction's old-to-new relationship in one candidate.

## M4SY — Keep stopped work judgeable [P2, P3]

PRECEDENT: F176, F180, PLAN M4SY. A stopped worker's committed change reaches the
judges with its failure and uncertainty intact. Tool-output wording is not a sandbox
verdict; signed spend/time walls still bound work. Mode selection is local; Compose
Symphony explicitly opens deliberation. Dependencies are shared, while editable paths
and launchers remain specific to each worktree.
After a lost initial response, restore any injection already created before repeating
the one-shot prepare. Fresh attempts name their current round above historical feedback.

## M4LN — Show the comparison and keep retrains observable [P1.2, P2.4]

PRECEDENT: F152, M3LF, M3W6A/B. Real retrains completed after the client's 30-second
deadline, and the expanded walk took 154 seconds; the retrain call permits 360 seconds.
The console shows both held-out error and token totals, explains retained values,
and exposes chronological feedback history. Its cadence copy names main-conversation
compaction (D.2 144), replacing the obsolete signal-count promise.

## M4IN — Compaction the way an agent would do it [P1.5]

PRECEDENT: v2.133 / SD-083, SPEC C.6, v2.118a, A-049/A-050, M3EX-22, M3MQ, PLAN M4IN.
The extraction prompt is the owner's shape: what a continuing agent would want, as
self-contained fact sentences carrying the problem and its solution, broken at the cleanest
place, user statements kept, secrets/progress/common knowledge left out, unverified claims
marked. No count cap in the prompt or schema. One code check runs before the Palace for
compaction, /remember and seed ingest: fits the cap, does not open on a bare pronoun (the
code's reading of "names its own subject"), is not a list of claims. A failure goes back
through the same agent with the rule it broke ("this memory is too long, break it down into
finer pieces"), up to three rounds; a piece still over the cap after that is saved as its
longest whole-word opening that fits (whole sentences where one closes past halfway), so
nothing is dropped and the journal keeps the original. This replaces three refusals: the
archive's "not proposed, over the cap", compaction's "history kept" failure, and the
seed splitter's over-cap error. /remember's A-050 coverage witness leaves the prompt: the
Palace already stores the exact source beside a split family, so code needs only to
dedupe repeats and repair labels/keywords (owner, 2026-10-07: the old coverage proof is
retired). M3MQ's drop of facts without a user source is replaced by the owner's 2026-10-07
ruling: an agent-derived fact cites the message or tool result that verified it; one whose
sources hold no user message or tool result is saved with "Unverified:" in front. The
default strategy now keeps the last `keep` share of the conversation word for word (default
20%, `/compact keep <percent>`) and replaces the rest with the triage summary; the owner
ruled summarize and the default one strategy, so the name summarize is gone (a journal that
saved it reads as the default). Trial facts quoted a planted token on both models, so the
prompt forbids any secret in any field and the code check adds a fourth rule: a credential-
shaped token sends the fact back to leave it out (a fact that was only the secret may be
withdrawn); one still present after three rounds is replaced before the Palace. Each
compaction journals a record (the span with its mN ids, which messages were kept, every fact
with its source ids and verdict), served at GET /v1/threads/{id}/compactions and opened from
the "Conversation compacted" line.

## M4IN — A lost Palace request is tried again where resending is safe [P1.1]

PRECEDENT: PLAN M4IN ALSO (owner 2026-10-07), FL-173, F062. Walks on a lossy network lost
one Palace request in 20-40; each loss failed a whole step. The Palace client, the one path
every call takes, now tries a lost request (cannot connect, timed out, dropped) twice more
after 1 s and 3 s for GETs, the read-only POSTs (search, scores, graph, console, Symphony
memory query) and the two writes the Palace treats as idempotent (approval decisions and a
compaction's fact batch, whose resend is a hard duplicate). A refusal fails at once, and so
does every other write: /remember's save, a split and a prepare stay loud.

## M4UX — The thread list says where and how [P2, P2.1]

PRECEDENT: SD-084, FL-205, M4CD (numbered titles; WHERE keeps its end), M3SK (the chip).
The catalog carries each thread's model and thinking level as the run loop holds them.
The list names a project once, over its threads (the column-head role), never as a path;
a row shows title, state and the chip's leading marks — policy in force · model · thinking
level — and its tip carries the folder. The thinking level keeps the chip's words
("low thinking", FL-202), so the list, the Deck and the chip read alike. The journal cuts
titles at 80 characters mid-word; shown titles end on a whole word. WHERE reads from the
project down.

## M4BW — Blue-water, the first slice [P1.2.1a, P1.3]

PRECEDENT: SD-082, FL-165, ADR-003 (degraded offline mode), A-019 (amended by A-079), the
receipt queue, M4GA, M4IN (the check before the Palace; the client's retry), F175.
The local copy (`palace_mirror.py`) is one SQLite file holding the principal's active memories
and the active recipe as the scorer console reports it, rebuilt whole every minute while the
Palace answers and kept as is when it does not. The C.4 list carries no embeddings, so offline
scoring follows ADR-003 literally: the Palace's own `score_and_select` with f_sem zero and the
other five weights renormalized; location, thread and where weights and learned offsets, which
the console does not return, count as zero. On the walk this left every memory just under the
line for long questions, so the person adds back what they want; embeddings in the copy would
need a Palace read and are the next slice's question, not this one's.
The gate from the copy commits nothing and trains nothing (ADR-003); its ×! deletes and every
/remember or compaction batch the Palace provably never received go to the outbox
(`memory_outbox.py`), ordered files pushed oldest first by the same loop that refreshes the
copy. "Provably never received" is a refused or failed connection or a non-Palace front-end
answer; a timeout still fails loudly, so a resend never counts a fact twice (the owner's FL-173
ruling, which this keeps). Replays go through the same create, extraction and delete code, so
reinforce, ask and refuse stay the Palace's; what it does not accept comes back as a card in
Palace State. Queueing happens after the check before the Palace, so a queued fact carries no
withdrawn credential.

## M5RT — Busy Palace requests and background model pins [P1.3, P4]

F195/F196/F209: retry 429/503 twice at the common client boundary, retaining typed Palace
refusals and the existing narrower rules for lost requests. Confirmed deletions rejected
before processing join the existing durable outbox. Background extraction, comparison and
seed splitting use their existing chat role's current policy; an explicit turn model wins.
The release guard describes the release tag and matching source tag concurrently under one
six-second deadline. Two exact reads preserve the source-match check without listing the
registry; the installed gcloud image description omits the other tags on that image.

## M5RM — One claim stays one memory; Palace refusals keep their reason [P1.2, P1.5]

F208 replayed as five linked memories for one duty. The existing draft and repair prompts
now shorten one claim, split only independent claims, and retain schedule wording. F194's
structured Palace problems pass through with their status and reason; transport outages
retain their existing message. No new writer or repair loop.

## M5HD — The hands on a fresh clone [P4.2, P3]

PRECEDENT: F197 F198 F199 F201, M4AH, M3CL2 (the parse guard), ADR-015, v2.125 (git from any
folder), the open-web consent (thread-scoped, journal-restored).
- The shell's caches (`XDG_CACHE_HOME`) live in its scratch, and the project's `.venv` (beside
  the nearest pyproject.toml) is writable from any folder inside the workspace, as git's folder
  is. The shell still has no network: the network allowlist ADR-015 names cannot be drawn by host
  in Seatbelt, so a failed download says, in plain words, which command the person runs once in
  their own terminal; after that `uv run` works offline.
- A boundary card is a question the owner answers: the run waits on it (the spend wall's
  waiting state), and Allow once (this request), Allow for this thread (journaled, restored like
  open-web consent) or Deny answers it. Allow lifts that wall only: `remote` gives the shell
  network and the boundary commands, `credentials` the credential reads, and a workspace card
  names the outside folder its writes may reach by full path. The agent never moves outside its
  workspace (on the walk that broke every later turn's location). Deny ends the turn as before.
- The PermissionJudge lists the paths a request writes; the runtime checks them against the
  root, so a request that only reads ../spine is not judged a write.
- The parse guard covers new .py files, and the turn's account names changed .py files that do
  not parse. A file URL with a host part is refused as malformed, with its corrected form.

## M5LN — Show the retrain's eventual receipt [P1.2, P2]

F212's ruling moves the console to a start-and-poll job API; a lost status read
keeps polling the same job, never resubmitting the fit. Both Palace deployment
paths allocate CPU between requests so the existing worker can finish after the
start response. Scale-to-zero remains; durable pending jobs resume on startup.

## M5VW — The Farm follows the living threads [P2, P2.5]

PRECEDENT: F202, F155, F131, M4VW (report 272), M3VL GRANTS (a), M3GE (the axis switch re-binds
live), FL-132 133 138.
The Farm's agents come from the open threads only: an archived thread is closed, as on the Deck,
so time order moves the panels to the longest-waiting open reply. A recorded moment can still
show an agent whose thread was archived since; picking it says its conversation is closed and
opens nothing, where it used to bounce between the closed thread and the newest open one under
"Restoring thread".
The Palace's axis is the trait that connects memories into families — shared keyword (the
default), shared thread or similar meaning (the Palace's own similarity edges) — and the owner's
FL-138 words ask that colors and shapes change with it, so a family's hue replaces the kind's
(nearly every memory is one kind, "fact"). Within the M3VL radial grant the axis re-forms the
families, and with them each memory's angle, hue and the shared-trait filaments; radius stays
inverse injections and depth revision. Lineage always joins a family. The old single family was
the union of all three traits, which on a palace of one thread's facts was one family: one ring,
one stipple disc.

## M6LM — Local models through the existing provider seam [P1.3.1, P4]

Discover existing Ollama/llama.cpp endpoints or the configured OpenAI-compatible URL;
never start or install a runtime. Local models have no advertised price. The opt-in
offline policy checks broker reachability before a turn, records a model-change event
and new cache epoch, and keeps the local choice until changed explicitly. HTTP refusals
do not trigger fallback. Local requests use a placeholder key, never a cloud credential.
The existing memory copy, receipt queue and journal carry disconnected turns.

## M6SP — Spend on the bottom strip [P4.1, P2.4]

PRECEDENT: PLAN M6SP; FL-160 161 156; A-080; SD-075; M3SR, M4MS.
A fixed strip under the Stage draws spend per minute for agents, sub-agents, models, memory
curation and total, one graph each on one shared scale, over 10 minutes, an hour or today
(local midnight). Every receipt names a model, so a summed Models line would repeat Total:
that graph draws one line per model. The Spend module's graphs are the same component.
The saving from cache reads is priced at the model list's prompt minus cache-read price,
because receipts split one native cost pro rata across token classes. Drift compares today's
UTC ledger with the key's bill for today; past 5% of the bill the strip says so. M4MS's
caution stands in the tooltip: the key can also pay for other Palaces and apps.
## M6MM — The memory module's hands [P1.3, P4]

PRECEDENT: FL-121, FL-168, D.2 092 (informed restore), M3MU, M3UI, M3EXF, M4GA, M4BW.
FL-121's icons (edit, pin), its delete icon with the yes/no that names the memory, and the
outbox delete were already on main (M3MU through M4GA); this packet walked them and changed
none. The restore pop-up picks from this home's verified backups, newest first, instead of
asking for an ID, and the rollback manifest names the memories that come back (active in the
backup, deleted now) apart from edits reverted. Rolling back stays the stopped-app
`nocturne restore`, which prints the same list and asks: D.2 092 refuses a restore while the
Harness runs, so the pop-up does not switch Palaces itself. A cloud Palace still refuses (a human
Cloud SQL operation).
## M3GT — Names read whole; the scripts rain; two themes by audition [P2.5]

PRECEDENT: D.2 112, 115–119, 180, M3TM, TASTE-09, SD-078, SD-080. M3TM's shrinking
strip never shrank: the title's zero flex basis left the strip its full 7.5rem.
The strip now sits inside the title area after the name with the largest shrink
weight, and the module name never shrinks in any theme, so the thread badge and
then the strip give up room first. The Stage rain is two layers of forge glyph
columns under the canvas: compositor transforms only, paused while the page is
hidden, at rest under reduced motion. Art Deco and Bellagio Lobby Ceiling have two
faces chosen by the system's light/dark appearance (owner, 2026-10-08), one switcher
entry each; the seam maps neo-noir by role onto each face, and their ornaments are
seeded SVG regenerated byte for byte from the candidates the owner picked (D.2 180).
## M5SY — A steering line reaches the running Symphony [P2, P2.3]

F193 replayed only under load (a slow Palace and a busy page, as on the scout's shared
palace): the page sent the line, but the daemon's socket loop sat in the memory panel's
Palace refresh, which the page asks for after every snapshot (about one a second while a
Symphony runs); the socket dropped and the unread line went with it. Routed requests now run
in order on their own task, so a prompt is read at once; a request already read still
finishes when the socket closes. A panel change and a prompt sent right after it are no longer
strictly ordered (accepted: the panel answers in its own time; a prompt must not wait). The page
keeps each prompt the daemon has not acknowledged and sends it again, under its own id, once
the reconnected thread's snapshot lacks it; the run loop runs a prompt id once. The Deck says
"Clarification logged" only when the stack's interventions hold the line, and shows the
steering beside the prompt, so it survives the next round replacing the attempts.

## M6CP — Ask before a plan loses context [P1.2, P2.5]

PRECEDENT: FL-061/084; M4IN; M5LN; D.2 144/153/177; A-083.
`/compact plan on` journals the summarizer's questions, waits for the next answer and
passes both to triage; the default strategy and admission-before-drop path stay intact.
The console reads generation lineage from the existing optimization ledger and sends
size back-tests through its rack action. Instructions and size join the scorer proposal
and its existing activation; previews retain only a receipt. Local Palace verification
replaces GCP staging under the owner's F214 instruction.

## M6LP — Show the learner's observations [P1.2, P2.5]

The Injection Console keeps its history, terrain and controls together. Terrain axes use
the existing continuous controls; DEEP measures the selected pair. Fit progress plots
server-observed training loss, with timestamps and no invented percentage complete.
Global and effective project weights are displayed together, with residuals below.
Resume (lp09): the weights tables name a project by its folder, the path on hover (FL-205); a
whole path widened the table into the next column on the real walk.
## M6CR — The elbow says why; a budget buys the most intelligence an hour allows [P4]

PRECEDENT: PLAN M6CR; FL-152 153 154; A-020, A-021, A-082; M3EL, M3MD, M3SR.
FL-153: the elbow already had one exact rule, A-021's signed offset (the owner's pen,
2026-07-28); a person could not read it. The readout now names the pick, its offset below the
frontier's price chord and the next model up, and the computation is written once, in Memory's
`elbow_offsets`. The charge's "first model below the densest pocket where the slope exceeds 0.5"
contradicts A-021's text (no hand-set slope, density is not a selection signal), so it is not
built; F215 asks the owner. FL-152: "cheapest above a threshold" is the existing `floor:<n>`.
`budget:<dollars per hour>` (A-082) picks the most intelligent model whose cost at the agents'
measured burn fits: building receipts' input and output tokens over the last day, per working
hour (a clock hour with a receipt), read from the Palace's spend table. No measured burn, or
nothing fitting, fails open to the static model (A-020 f) — never a blind pick. New threads,
workflows and Symphony workers price at the same burn; delegate_task helpers keep their thread's
model; the Palace curator has no burn, so the dialog leaves Budget off its role. The browser's
Budget card defaults to what the current model costs an hour (as costly as this, smartest).

## M6MS — Strategies and models: the rail, the summary, the strategy named with the model [P4]

PRECEDENT: PLAN M6MS; SD-090; FL-202 205 206; A-020, A-021, A-082; M3MD, M3SK, M6CR, M6LM; F173.
The Model Device showed a row of "Standard configurations" over a model list; nothing called them
strategies and no surface said in words what model a conversation was on or why. The device is
now one panel: the strategies rail (each A-021 policy, M6CR's budget, M6LM's local-when-offline,
each with a one-sentence meaning and the model it picks now, the one in force marked) beside the
model list. Picking is unchanged — a card saves the chat policy and switches here; a row click
pins (A-020: no new selection mechanism, no per-prompt routing). The model in use gets one plain
paragraph: price in and out from the listing (the chip's price), context, rank, thinking level,
"chosen by <strategy> — <readout>" and since when (the last model change here, else the thread's
start; M3SK). The run loop names each thread's strategy beside its model (the resolution's
policy: a policy string, "human_command" reads Pinned, M6LM's "local_when_offline" reads Local
when offline, a hydrated model names none), so the chip, the thread list, the Deck, the
conversation's configuration legend and the spend module's model row read strategy · model. The
local-model tools moved up beside the list's search; the offline toggle became a rail card.
Placement follows the charge's recipe (the full panel in the Model Device, a strategy name in the
spend module, system settings unchanged); the owner may still rule otherwise.

## M7WB — The workflow bundle: a folder, a vault, a tool that runs with its keys [P4, P4.2]

PRECEDENT: PLAN M7WB; SD-092, SD-087; A-069, A-084; ADR-015; M3SJ, M3SK, M3TH; FL-185; F138.
A workflow was one Palace row: nothing carried its skills, the owner's code or the names of its
keys, so it could not be handed to another machine, and an unattended run stalled at the first
card. A bundle is the workflow's own folder (`bundle.py`): `workflow.json`, `.agents/skills/`
(the existing discovery, since the recipe's folder is the bundle), `tools/` and `keys.example`.
Decisions the charge left open, each the smallest that keeps its promises:
- The digest is the sha256 of a plain tar (no compression, no owner, no time) of those four
  parts only, so the run's own output never changes it and another machine computes the same.
- Save records `{digest, tools, keys}` inside the A-069 definition rather than a new column: the
  run's frozen definition then keeps the digest it ran (M7TG reads it), with no migration.
- "The agent never sees the keys" needs more than the `.env` regex: the vault folder is refused
  by the read tools with no card and denied to the shell by the sandbox profile.
- A declared tool runs from a copy taken at launch, after the folder is checked against the
  saved digest. Without both, an agent could rewrite `tools/<name>` mid-run and have its own
  code run with the keys (ADR-015 (4): the workspace is untrusted).
- Only the whole command `nocturne tool run <name> [args]` in a saved job's thread takes that
  path; with a pipe or redirect it is refused with the remedy. A vault value a tool prints
  returns as `[vault:NAME]`.
- `allow` is confirmed once at `nocturne jobs save` and the daemon refuses an unconfirmed new
  job, so a recipe imported in the Jobs module cannot widen its own walls.
- `workflow new` starts a recipe with `memory_scope: none`: F138 (a job with a memory scope
  does not run) stands and is not this packet's.

## M7LF — the Linux shell fence (2026-11-11)

P4.2 / ADR-015, D.2 103, A-084, F217; PRECEDENT: PLAN M7LF, M7WB, M3TH.
Linux uses bubblewrap with a read-only root, the existing write exceptions, private user/PID/
network namespaces and no capabilities. The vault and credential masks follow the writable
binds, including grants. A libseccomp socket filter also denies pathname Unix sockets without
`remote`: the live probe showed that a network namespace alone still reaches those sockets.
The policy itself is read-only in every shell. Nested user namespaces are disabled. macOS
keeps Seatbelt; both hosts run one rule table. Doctor probes the actual Linux fence and names
the install/namespace remedy without changing startup refusals. A-084's sealed tool path still
runs before the shell fence. Package pair 0.1.92; Memory API contract stays 0.1.92.

## M7TG — Prove the candidate before replacing an enabled release [P4, P4.2]

PRECEDENT: PLAN M7TG; SD-092; A-084, A-085; M7WB, M7LF, M3SJ, M3OB.
The sender uses SSH to the host CLI, never a remote daemon API. Each target owns its
local Palace and the exact package pair. A disabled candidate job preserves the run's
bundle digest; a passing exit proof replaces one stable enabled job. A failed proof
leaves that job unchanged. An append-only host release log names proof and activation,
so promotion fetches stage's proven tar and rollback checks its prior bytes before
re-enabling. The Jobs tier table uses localhost routes in Harness; Memory's API stays
0.1.92. Config 6 adds the SSH map, preserving version 5 settings. Linux services use
systemd (system for root, user otherwise); the VPS page names the host prerequisites.

## M8LC — Recognize every known fact before acknowledging a repeated note [P1.5]

PRECEDENT: F219; ADR-021; A-049. A refused split checks each child's exact stored body
before reinforcing through the existing CAS path. A partly known note remains unsaved
with plain guidance, preserving the all-or-none boundary. Package pair 0.1.94;
Memory API contract remains 0.1.92.

## M8SP — The strategy in force names the conversation; the history graph spans its panel; the Palace starts once [P2.3]

PRECEDENT: PLAN M8SP; F218, F223, F226; M3SK (SD-077), M6MS (SD-090), M6LP, M5VW; FL-206, FL-138, FL-137.
- F218. A rail click switches this conversation with an explicit model write, which the run loop
  records as `human_command`; M6MS read a thread's own record first, so the paragraph, the chip
  and the thread list said "Pinned" beside the marked strategy. M3SK's rule is restored for
  every mark: the agent policy in force names a conversation while it runs on that policy's
  pick, and the paragraph then gives the rail's reason. A conversation on any other model keeps
  its own record. The daemon is unchanged (its record does not survive a restart; the rule
  does). The spend module's model row has no model list and still reads the thread's record.
- F226. The graph was a square viewBox centred in a wide panel, and its x axis followed the
  clock, so bursts of signals hours apart fell into one column. The console's graph is drawn
  as wide as its panel and steps evenly in time order; hover still gives each point's time.
  Palace State's small generations chart keeps its square and takes the even steps.
- F223. Not Efficient: the Palace's canvas starts its WebGPU renderer asynchronously, and R3F
  configures the canvas again on every render. A render landing before the first start finished
  repeated the set-up from a stale reading: a second renderer on the same canvas, and a second
  camera R3F never sizes (aspect 0), so every body was drawn to nowhere while the counts ran. A
  two-pixel resize brought the scene back, which is how the camera was found. The module now
  hands R3F one start per canvas and its own camera. M5VW's "first Full canvas sometimes
  empty" and the note above `sceneSnapshot` are the same fault.
- F222 is not a product fault and nothing changed for it: the scout's browser had opened and
  closed a second page, after which it hands a click meant for a module to the outer page until a
  reload (the M8SP garden report has the replay).

## M8BM — Background-model proof, package twin only [P1.2, P4]

PRECEDENT: PLAN M8BM; SD-094; F234; A-086; ADR-019 lockstep packaging; M8LC report 309.
Memory's twelve-row live comparison passed before the default switched. Harness changes
only its 0.1.96 package version and Memory pin, with the packet's frozen ledger/law copies.
Chat, sub-agent and judge stayed pinned to gpt-4.1-mini in every disposable walk; no web or
daemon behavior changed. Both product branches inherit the pending 0.1.95 pair and target main.

## M8UX — One word per action, one icon per meaning, confirmations that say what is lost [P2.2]

PRECEDENT: PLAN M8UX; SD-096 (the owner's sentence and the gate's eight rules); SD-069 / FL-199
(the one icon table); FL-121 and ui-taste 4 (destructive asks Yes or No); M3UI, M3UI2, M4UX;
SPEC C.6; F240.
- The two tables are code, not prose: `ACTION_ICONS` and `ACTION_WORDS` in web/src/kit.tsx. A
  Button with an action and no words of its own says the table's word, so the hidden hand-drawn
  glyphs are gone without leaving icon buttons nameless.
- X keeps two keys, remove and close, as one meaning: off this surface, nothing destroyed. The
  owner's "× to remove" (ui-taste 3) and the universal close both stand; what X stopped meaning is
  deny, cancel, No and restore. Deny has the barred circle; Yes, No, Cancel and Reset have none.
- Stop moved from the bare square to the ringed square: the bare square is the kit's "off" mark
  on every switch, and "□ Stop run" beside "□ Stage" read as an unticked box.
- One Confirm in the kit replaces three hand-built ones. It opens under the buttons it answers
  so the button just clicked does not move (M3W6B-21's reason, kept).
- New yes/no (rule d) only where the same surface cannot bring the thing back: delete colorway,
  restore and reset layout, archive a thread (list and composer), deny a whole seed batch, stop a
  Symphony attempt, Activate, Force values. Not added, because the surface brings it back or
  nothing is lost: remove a module or layer (the Library restores), pop off a memory (re-add),
  stop a run (work so far is kept), remove fixture threads (a client-side filter), deny one
  candidate (the card is itself the question).
- Kept against a rule, the owner's or the law's words: Queue, Interject, Force retrain, Force
  values, Rewind, Pin, Audition, Pop off (FL-103), Deny (v2.25), and the gate's Continue, Wrong
  and Never (SPEC C.6; F240 asks for the ruling). "Try again" stays the word after a failure
  (it is what the messages say to do; M8MG owns those), Refresh when nothing failed.
- No behavior change beyond the yes/no above; the daemon and Memory are unchanged. Package
  0.1.97 with its Memory pin.

## M8MG — failures give a next step; detail opens on demand (P4)

PRECEDENT: PLAN M8MG; SD-096; nocturne-look (e)–(g); F219/M8LC; ADR-019.
One request-failure type carries display copy across the rack bridge. Only the API's
known authored messages cross unchanged; diagnostics use the module's recovery sentence.
The explicit catalogue is necessary because HTTP detail also contains caught exceptions.
Assistant text, including /remember guidance, is untouched. Empty states say what fills
them; legends and longer instructions use existing disclosures or tips. Handlers and the
kit's Confirm, word and icon tables are unchanged; Continue/Wrong/Never await F240.
Pair 0.1.98 was unused in releases, PyPI, open PRs and the refreshed BOARD at selection.

## M8WR — Reasons beside their actions (P3, P4)

PRECEDENT: PLAN M8WR; SD-096; nocturne-look (a)–(h); D.2 092; ADR-019.
Extend the existing public-message list for the authored refusals; F241's protocol/test
choice stays open. Policy controls handle their own failures beside their save buttons;
Settings owns colorway notices. A disabled Symphony sign control names its first unmet
requirement without changing validation. The restore preview names memories and records;
copying its exact command keeps backup IDs out of the visible copy and leaves the stopped-app
restore ritual intact. The archive check did not reproduce; its handler is unchanged.
Pair 0.1.99 was unused in live releases, PyPI, open PRs and the refreshed BOARD at selection.

## M8TO — A slow Palace is not called unreachable (P1.2, P4)

PRECEDENT: PLAN M8TO; F230; A-079; A-087; FL-173 (owner 2026-10-07); FL-165; F241; reports 282, 308.
A first-turn check that gets no answer is sent once more after 1 s, in the Palace client: once,
not the two repeats a read gets, because the person waits with only "Working…" on the page and
the worst case is already 61 s. The repeat is safe because the Palace keeps one first check per
thread; a repeat refused 409 reads the held check back. A rescore counts on every call and is
not repeated. The fallback's words follow the failure: unreachable (no connection), did not
answer in time (the wait ran out), neither (the Palace answered with a refusal, which is every
later turn of a copy-born thread, F244). The gate carries the same reason, and a local-copy
notice makes the header ask the Palace again at once. The spend-receipt notice that follows the
local-copy one, and the last Symphony refusal, join the client's list (F241's choice stays
open). /remember, tau and A-079's no-training rule are unchanged; Memory is a version twin.
Pair 0.1.100 was unused in releases, PyPI, open PRs and the BOARD at selection.

## M8UP — Keep upstream churn inside the adapters (P4)

PRECEDENT: PLAN M8UP, ADR-013, F156, SD-047. Use the public workspace and skill
catalog APIs on 2.71.0 / 0.71.0; retain the previous transcript, summary prompt,
text-only file reads and thread-owned shell lifetime. A short loader thread keeps
the synchronous skill seam intact; upstream shell job files stay in our scratch.
The exhausted /remember path must never publish generated metadata as an answer.
0.1.101 was unused in PyPI, tags and open PRs; M8TO reserves 0.1.100 separately.

## M8MF — An unavailable workspace is a tool answer (P4)

PRECEDENT: PLAN M8MF, F246, ADR-013, report 317. Catch upstream's public
WorkspaceUnavailableError at both existing tool-answer seams. Preserve the library's
message and all existing fence checks; do not catch unrelated RuntimeErrors. Real-library
comparisons retain the existing write/edit, search, shell and skill-discovery behavior.
Pair 0.1.102 was unused in PyPI, tags and open PRs immediately before the bump.

## M8JM — A workflow run gets its memories (P4.1, P1.2)

PRECEDENT: PLAN M8JM; F138; SD-059 (5); A-069; A-030; A-088; ADR-022; FL-182; reports 226, 250, 305.
The Harness already asked the Palace for an autonomous first prepare on a run's new thread
(M3SJ); the Palace refused every one (F138). The rule changed in the Palace (A-088), not here:
a gate committed with no human would have recorded invented keeps. Two Harness changes. What a
run is given without a gate is held as current context, not as confirmed, so it is never sent
back as a human lock on a movement or later rescore; the Palace's own restore reads it the same
way. `workflow new` no longer writes `memory_scope: "none"` (M7WB's workaround). The mocked
scoped test once hid F138; the scoped run now meets the real Palace in `tests/contract`.
A run's scope is its folder: a fact remembered in another project is not given to it.
Pair 0.1.103 was unused in releases, PyPI, open PRs and the BOARD at selection (M8MF holds 0.1.102).

## M8SA — A job's sub-agent runs the bundle's tools, and a failed sub-agent answers its parent (P4, P4.2)

PRECEDENT: PLAN M8SA; F247; A-084 (4); A-090; ADR-015; FL-198 (M3CO); SD-097; reports 305, 318.
`delegate` gave each worker a toolset with empty grants and had no answer for a worker that
failed (F247). Both changes are in `delegate`. The worker's toolset takes its parent's sealed
bundle tools and nothing else: those exist on the parent only while jobs.py runs the job, so a
worker outside a run gets none, and the declared walls and the thread's cards are not copied.
A worker's failure, its start included, is journaled as `worker_failure` with its work so far,
receipted, emitted as `worker_failed`, and handed to the parent as the library's failed tool
result, which the page's tool list already reads as "failed". A cancel and the run's usage limit
pass through; a failure that cannot be journaled still ends the run. Left out: the worker is not
given the bundle's tool lines or skills (its parent names the tool in the task), and the page
has no line of its own for a failed worker (web/ is M8OV's; how sub-agents are shown is SD-098).
Pair 0.1.104, the next unused in releases, PyPI, open PRs, remote branches and the BOARD: first
numbered 0.1.105 while M8OV held 0.1.104, renumbered when M8OV ended with no version.

## M8MP — The header's Model box switches this conversation alone [P4]

PRECEDENT: PLAN M8MP; SD-101; M3SK, M6MS; SPEC C.6 `/model`; ADR-023 (2), (3); A-034; report 324.
Switching one conversation took typing `/model` and the full name, or a Model Device row, which
also saves that model for new conversations (M3SK). The Model box now opens the owner's pinned
models in place; one tap is the Model Device's conversation switch (the `model.slug` write) and
no policy is saved. The last row opens the Model Device, unchanged.
The list is in the conversation module, so that manifest binds `model.slug` alone (ADR-023 (2):
the public write, no private path), and the host's bound-write refusal, which covered imported
modules only, covers every manifest. Pins are read as the list opens, because the Model Device
tells no other module when a pin changes. While a turn runs the rows wait, as rewind does.
Not changed: the bridge labels every write `model_device` to the daemon, as it did for imported
modules, so the daemon's module check never sees the writing module.
Pair 0.1.106 was unused in PyPI, tags, remote branches, open PRs and the BOARD at selection.

## M8FX — Read the Farm as folders (P2.1)

PRECEDENT: SD-102; PLAN M8FX; ADR-018 clauses 2, 3 and 5; M3VZ, M3LV.
Explorer is the parallel DOM rendering allowed by clause 5, selected beside the
unchanged Burrows renderer. It reads the same recorded trees and agent locations,
shows each project/worktree root, and publishes the same path selection. Recorded
file touches say "touched"; they do not claim that an agent is still editing there.
The look is kept in browser storage, as the module's scope is; folders fold locally.
No file action or new trace behavior. Pair 0.1.107 was absent from PyPI, release
tags and all fetched branch versions; the open peers reserve 0.1.104–106 and 108.
## M8PF — A profiler of agents at work (P2, P3)

PRECEDENT: PLAN M8PF; SD-098, SD-097; A-093; A-090 (draft M8SA); ADR-008, ADR-018; D.2 153;
FL-198; reports 230, 322. The journal already timed every step of a conversation's agent and
kept a sub-agent's whole message list at its return; nothing was recorded while a sub-agent
worked. One projection (`agent_profile`, beside the farm's in `visualization.py`) reads a
thread's journal from where its last read stopped: a tool or skill call is a step as long as
it took, and wherever none of an agent's calls runs it waits on its model, so no new timing is
recorded for the conversation's agent. A sub-agent's start and tool steps are announced by a
capability on its own run (`WorkerStepsCapability`), not by a stream handler: a handler would
have turned its model requests into streamed ones. A run journaled before this reads its
sub-agents' steps from their returned message lists. A Symphony's workers keep their tool
steps in their own observation file; the farm's feed drops them. The route is `/v1/profile`,
apart from the farm's feed, which by ADR-018 carries no content: what an agent was given is
content, served only when asked for one thread. Not recorded, and said so in the view: the
conversation agent's instructions and tool list, memories given without a gate, a Symphony
worker's tool list. The module follows the selected conversation.
Pair 0.1.108 was unused in releases, PyPI, open PRs and the BOARD at selection (M8SA, M8DM,
M8MP and M8FX hold 0.1.104 to 0.1.107).
## M8RA — Read replies through the browser's sentence queue [P1.2]

SD-106 extends M3OU. Focused replies and Deck cards share one reader per conversation frame.
The reader parses the same GFM as the rendered reply and holds the unfinished sentence
until more text or the end arrives. A rate change cancels the active utterance and
resumes at its last reported word, or from the sentence start on engines without word events.
Playback speed uses the existing home/principal preference scope.

## M8TB — Keep finished Nocturne conversations out of Codex’s active history [P4]

SD-103 permits one Codex-specific call outside T3. After a confirmed terminal
run, the subscription client follows that run’s provider-thread reference and
sends `thread/archive` to the installed Codex app-server over local stdio.
T3 remains responsible for prompts, permissions and resume. A failed archive
is logged and the conversation keeps its outcome. Claude Code has no native
archive operation here.

## M8XF — Account for each compaction fact [P1.5]

F221, SD-107, A-096. Keep the model proposal in the compaction record. Attach the Palace decision by candidate ID and reuse the ID after an interrupted delivery. Old records have only their original proposal.
## M8DL — Best value for new conversations (P4)

PRECEDENT: SD-100, M3SK, M6MS, F259 and draft A-098. A home that set nothing uses the
elbow over eligible models. If the owner's pin is banned, new conversations use the elbow
until the ban is lifted. Established conversations retain their model. The settings show
when the pick changed separately from the catalog date used for a saved pick. In the six
retained observations the elbow picked six different models. Report 336 records the walk.

## M8CK — Bound the checkpoint before a turn [P2, ADR-016]

Allow 64 MiB of Git-visible file data, 4,096 inspected directory entries and two seconds for capture,
including Git filters. Empty directories and ignored names consume the inspection budget.
If accessible entries fit but part of the workspace cannot be read, skip the incomplete rewind point.
Only a complete operation publishes its shadow index. An explicit rewind still saves the abandoned work in full.

## M8MS4 — Inspect another conversation's memory [P2]

SD-175 and SD-177. The memory screens share a conversation pick. Follow Threads restores spatial selection. A remote viewer keeps its model key optional and its local transcript restore accepts Harness conversations. A completed Harness answer carries the source batches of its delivered memory block in the ordinary transcript backup.

The conversation graph includes memories delivered, cited or added back across its turns. Where delivery is unknown, a selected card counts as context only while its outcome supports selection. A confirmed delivery remains visible after a historical correction. Selecting an empty conversation sends an empty graph filter. [A-035]

## M8MS5 — Keep the words a person chose [P2]

SD-176–178. A run reads the home prompt edits once. Structured agents keep their instructions in the original position ahead of the generated schema. Settings compares an edit with the shipped wording and confirms before restoring it.

## M8MS6 — Run Harness on its own [P4.1]

The bare wheel starts chat with a local journal. The `memory` extra pins the matching Memory release. An existing Palace profile requires that wheel before startup can migrate or write the home. The daemon owns the capability that selects Memory workers, prompts and screens. [SD-178]

When the Memory package is installed, Harness uses Memory’s portable modules directly so exceptions and typed values cross the package boundary intact. Standalone Harness uses byte-identical private copies of those six modules. [P4.1]

## M8MS7 — Deliver the person's original text [P2]

The command sends its text, origin and save-anyway choice to Memory. A failed connection can queue that request. The outbox records when delivery starts so a lost reply or a restart cannot reinforce the same fact twice. Settings offers an existing home prompt edit to Memory before first display or use.

## M8FC — No tool reads the owner's keys or sign-ins, on either host [P4.2]

SD-157, ADR-015, F217, Decisions 078 and 079. One list feeds Seatbelt and bubblewrap: the env
and vault of every home and profile Osimos knows (a pre-adoption ~/.nocturne kept for the way back still holds
keys), each Symphony's settings file, ~/.ssh, ~/.aws, ~/.gnupg, ~/.kube,
~/.config/gcloud, ~/.codex, ~/.claude, ~/.claude.json, and on Linux only, the workspace files
the read tools refuse by name: on macOS a project's own .env stays readable to the shell, as
published, so a program that loads it starts (SD-174). No card lifts it. The owner's part of
it also binds read, grep, find, ls, edit and write, by resolved path and with no card; edit and write need the credentials card for an
existing workspace key file, or a new file in a key folder, as read does; a folder search
skips key files and does not list inside a key folder; a browser page address never opens
one. A path is compared with the list as a Mac's disk compares names, whatever its case or
accent form, and a Symphony's settings file is on it before it exists (bubblewrap can only
mask what exists). Seatbelt follows names, so it also refuses renaming or
linking a listed path or a folder above it. It denies contents, not size and dates, so git
saw a tracked .env.example as unchanged; since SD-174 only Linux lists that file. A folder is hidden for its own name only; hiding one
for a file's name masked the model libraries' `credentials` packages and broke `import
harness` inside the fence. A Symphony settings file no live run owns is removed at start.
Report 383 lists what stops working and what the list does not hold.

## M8IC2 — Pair the phone with the computer's conversation [P2.5]

The bookmark and its T3 frame share one approved device and use separate HTTPS origins. The frame receives only chat read and operate permissions. The phone gives the selected thread two seconds to arrive before opening T3. A later selection can reuse the pairing once the browser receives T3’s session cookie. [SD-133, SD-160, SD-171, SD-172]

## M8TK — Resume chat after its workspace changes [P3, ADR-014]

A successful write added a directory entry to the next request's system prompt. OpenRouter replayed thinking signed under the old listing, and Claude refused the tool result and the next turn. For OpenRouter models whose SDK profile declares thinking binding, request the provider's mismatch-only drop when sending signed history. The provider can validate the original signature even after Harness has removed old memory instructions from history. This keeps valid thinking and avoids a second model request.

## M8SR — Keep each piece with its worker through correction [P4.2]

Request workflows default to twelve pieces and two tries per piece, including the first try. One dispatch starts all ready briefs. Each correction carries the worker’s previous return and the manager’s observed defect. Attempt IDs distinguish the tries in the request journal. On partial delivery, the saved answer uses the accepted worker text and the observed reasons.
Under Decision 121, once recorded spend reaches the workflow cap, no new manager or worker call starts, every call already underway finishes and is counted, and the run stops with the final recorded total in its answer.
