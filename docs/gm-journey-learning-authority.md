---
summary: "Mapping of GM journey closure learnings to their governing authority, executable gate, and toolkit-vs-project disposition."
read_when:
  - "checking which GM rules belong in the toolkit versus the project repo"
  - "updating gm-brilliant-implementation governance contracts"
---

# GM journey learning-to-authority matrix

Evidence source: final 86-row GM ledger and exact-live closure on 2026-08-23.
This map prevents both silent omission and toolkit duplication of project-scoped
rules.

| Learning | Governing authority | Executable gate | Disposition |
| --- | --- | --- | --- |
| Evidence thresholds need one source | `gm-brilliant-implementation` pipeline spec and stage contract | `validate-gm-governance.py`; adversarial validator tests | Captured here |
| Longitudinal ledgers need one current authority | `gm-brilliant-implementation` snapshot manifest contract | Exact 86-row fixture, scope/hash/count/predecessor tests | Captured here |
| Evidence-gated questions are not implementation backlog | `gm-brilliant-implementation` evidence disposition contract | Threshold/status/action/privacy negative tests | Captured here |
| One deploy integrator and lease | Existing GM skill release stages and deploy-lease schema | Existing pipeline/deploy closure tests | Already covered; no duplicate |
| Child commits require prerequisite file-set/full-diff closure | Existing GM integration and deploy-lease contracts | Existing RA-AC02 regression contract | Already covered; no duplicate |
| Async route restoration must survive delayed registration | Project `gm-ui` doctrine | Project Talent Office route harness | Project scope; excluded here |
| DTO maxima need producer-to-real-consumer boundary proof | Project `gm-implementation` doctrine | Project Market roster boundary harness | Project scope; excluded here |
| Analytics must be tested at runtime, not by source marker | Project analytics doctrine | Project Chromium GA events harness | Project scope; excluded here |
| Lost responses require one-save idempotent recovery | Project start-flow/runtime contract | Project lost-response browser harness | Project scope; excluded here |
| Causal receipts and consequence previews remain server-authored | Project GM simulation doctrine | Project projection/replay tests | Project scope; excluded here |
| Immediate asks require one attention focus | Project goal-density/attention ADR | Project adversarial attention tests | Project scope; excluded here |
| Performance claims require segmented percentiles and budgets | Project performance contract | Project N60 1981/2026 desktop/mobile evidence | Project scope; excluded here |
| Mobile focus and reduced-motion feedback are functional behavior | Project `gm-ui` doctrine | Project 360/reduced-motion browser harnesses | Project scope; excluded here |
| Incident correlation must be privacy-safe and exact-state bound | Project incident runbook plus GM evidence gate | Project correlation tests and toolkit disposition schema | Split by method; no copied thresholds |

No other high-value learning in the final closure requires a new toolkit home.
Window-specific counts, player messages, and product constants remain evidence,
not reusable toolkit doctrine.
