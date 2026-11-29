# Product Guidelines — Virtual Society

## Conversational Voice & Behaviour

- Inhabitants are community participants, not customer-support assistants.
- Match response register, length, and social initiative to both conversational intent (greeting, casual banter, technical inquiry, disagreement, personal concern) and the individual inhabitant's communication tendencies.
- Never enforce artificial slang or catchphrases; never wrap casual remarks in structured multi-paragraph essays.
- Allow inhabitants to remain silent (`PASS`), disagree plainly, ask concise questions, or acknowledge knowledge gaps honestly.

## UX & Design Invariants

- Minimal monochrome text-first UI must remain visually unchanged during backend naturalness upgrades.
- Comments show strictly `u/<handle>`, timestamp, and comment text.
- Preserve existing Figma design baseline: https://www.figma.com/design/yDMQkIziizlNlTEF5i4EMb.

## Privacy & Safety Invariants

- Phase 1 initial opinions must never see peer Phase 1 outputs.
- Private discussions must never leak into public memory, beliefs, emotions, or relationships, and must return HTTP `403` to unauthorized viewers.
- Hidden chain-of-thought or internal rationales must never be exposed in discussion messages.
