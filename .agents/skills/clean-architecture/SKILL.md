---
name: clean-architecture
description: Use when adding or restructuring agent workflows, persistence, model providers, APIs or delivery interfaces. Keep business policy independent of frameworks.
---

Describe the use case, inputs, outputs and invariants first. Organize by feature. Make dependencies point toward policy.
Keep dates, eligibility and contact rules in plain Python. Let the application own the workflow and the contracts it needs. Pass plain records across boundaries.
Adapt 2GIS, LangGraph, LangChain, SQLite and Telegram at the edges. Translate provider responses and errors there. Construct concrete dependencies in the entry point.
Introduce a port only for a real boundary. Keep deployment simple. Avoid forwarding layers and shared utility collections.
Test policy offline, verify adapters separately, then exercise the public entry point. Check that replacing storage or a provider leaves policy intact.

Source: https://github.com/ciembor/agent-rules-books/blob/main/clean-architecture/clean-architecture.md
