# ADR-0004: The model sees patient IDs, not names
Status: Accepted · Date: 2026-11-27
## Context
The investigation needs relationships, not identities. The data is synthetic, but the design should hold for real data.
## Decision
Tools return patient IDs only. Only names.py reads names, for display and viewer export. An architecture test keeps agent modules away from it.
## Consequences
Packets read in IDs; the viewer joins names for the human reviewer.
