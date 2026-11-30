# ADR-0005: A plain tool-use loop, recorded and replayed; a static viewer
Status: Accepted · Date: 2026-11-27
## Context
Options: an agent framework (Claude Agent SDK, Strands) or a plain loop. The demo must be inspectable, reproducible in CI, and viewable without a server.
## Decision
A ~150-line loop over the Anthropic API with strict tool schemas, tool_choice auto, no sampling parameters, a 12-step cap, and one recording per model turn. The public view is a static GitHub Pages viewer fed by traces exported from REPLAY runs (the pattern of demo 1's [ADR-0004: static replay viewer](https://github.com/sabbir-hosssain/compound-intake-demo/blob/bf811a6/docs/adr/0004-static-replay-viewer.md), not this repo's ADR-0004), with a CI drift test.
## Consequences
No framework features (memory, hosting). Every step is visible and replayable; the viewer can't run new investigations.
