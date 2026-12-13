---
name: poe2-mechanic-research
description: >-
  Run a structured first-principles Path of Exile 2 mechanic discovery and red-mod
  verification workflow using poe2-mechanics-mcp (hybrid search, mechanics graph,
  ModParser audit, passive tree routing, and research_ledger memory). Use whenever
  researching a new PoE2 interaction, synergy, skill, unique, or defensive layer.
---

# PoE2 First-Principles Mechanic Research

Follow this exact sequence to discover synergies while minimizing token usage and avoiding PoB2 blind spots.

## Steps

1. **Check existing memory first:**
   - Call `research_ledger(action="search", query="<topic>")` so you never re-investigate already solved mechanics.
   - Check `research_ledger(action="get_comfort_profile")` to keep the user's Defense × DPS × Comfort priorities in mind.

2. **Hybrid Discovery (RU or EN):**
   - Call `search_entities(query="<mechanic>", mode="hybrid", limit=12)` to surface uniques, skills, supports, keystones, notables, ascendancies, and runes.
   - Use strict `entity_types` or `slot` filters when narrowing down. Never read raw `vendor/PathOfBuilding-PoE2/src/Data/` files.

3. **Graph Synergy Mapping:**
   - Call `query_mechanics_graph(action="synergies", concepts=["ConceptA", "ConceptB"], include_unsupported=true)` to find `GENERATES -> CONSUMES / TRIGGERS / CONVERTS_TO` chains and multi-concept bridge entities (including defensive layers like `Evasion`, `Deflection`, `Block`, `EnergyShield`, `Armour`, `DamageTakenAs`).

4. **Mandatory Red-Mod Honesty Audit:**
   - Call `audit_unsupported_mods(entity_ids=[...])` (or `get_entity_detail` on top candidates) to identify every `UNSUPPORTED_UNPARSED`, `UNSUPPORTED_EXPLICIT`, or `PARTIAL` mod.
   - Never dismiss a red mod because PoB2 outputs `0`; record its exact text and whether an `ESTIMATED` Custom Mod approximation is needed.

5. **Tree Feasibility (Optional Early Check):**
   - Call `tree_plan(action="steiner", start="<Class>", targets=[...])` or `tree_plan(action="weapon_set_split", ...)` to verify passive-point budget before investing in a build concept.

6. **Persist Verified Findings:**
   - Call `research_ledger(action="save", topic=..., entity_ids=[...], verdict="VERIFIED"|"ESTIMATED"|"REJECTED", summary=...)` with a compact (< 150 words) summary so future sessions reuse this work.
