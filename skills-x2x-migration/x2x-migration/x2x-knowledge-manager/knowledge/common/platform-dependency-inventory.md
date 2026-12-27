# 源端平台依赖清单

清单覆盖浏览器、操作系统和宿主提供的行为。

Use this reference to preserve source behavior that depends on a browser,
operating system, framework runtime, or host SDK. Analyze source semantics only;
do not choose a target replacement here.

## Discovery

- Inventory production-reachable platform boundaries for navigation and routing,
  network requests and sockets, persistence, browser or DOM access, global event
  handling, timers and workers, files and media, canvas, external navigation,
  authentication, payments, permissions, and other host capabilities.
- Treat exact searches for names such as `window`, `document`, `fetch`,
  `localStorage`, or `location` as discovery leads, not proof. Exclude comments,
  documentation, test fixtures, and unreachable code unless an entry-point or
  call-path trace shows that they affect the scoped product.
- For each reachable dependency, retain source evidence for the caller, the
  platform operation, inputs and outputs, failure behavior, persistence or side
  effects, and the user-observable outcome it supports.

## Existing Artifact Owners

Do not create a separate compatibility artifact.

- Put network, platform, file, IPC, SDK, and callback boundaries in
  `contracts/interfaces.json`.
- Put browser or host persistence and restore semantics in
  `contracts/data.json` and the owning state entry in `design.json`.
- Put routes and externally visible navigation in `contracts/ui.json` and the
  related requirement.
- Put compatibility, privacy, security, reliability, or performance constraints
  in `design.json` when source evidence establishes them.
- Use an open question only when required source semantics remain unresolved;
  target feasibility is not an Analyze question.

Count each production-reachable platform capability in the manifest's
`PLATFORM_CAPABILITIES` coverage dimension. A text match without a reachable
production path does not count as a discovered product capability.
