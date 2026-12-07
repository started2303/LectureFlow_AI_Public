# V17 known limitations — 2026-11-24

- The 8:31 cold Quick Draft measured 483.744 seconds. No validated 180–240
  second configuration exists on the current hardware.
- Of 54 Qwen requests, 26 were lexical ClaimRepairs. Removing them without
  a source-quality comparison could admit unsupported Kazakh or Russian terms.
- The available Karakhan frames are candidate visual evidence. Names and
  terms such as Сатұқ Боғра хан, Үзгент and вакф require explicit source review
  before replacing ASR wording. No manually verified reference transcript is
  available for a defensible Kazakh WER/CER measurement.
- The recovered Karakhan DRAFT omits eight claims and reports seven missing
  learning units. Its 12 slides preserve DRAFT / NOT VERIFIED marking.
- Full Verification can stop on unsupported or incomplete claims and sparse
  groups. No unrestricted automatic VERIFIED acceptance has been proven.
- A server interruption can require explicit resume. Cached checkpoints are
  reused only when their exact keys and validation match.

- Compacting JSON evidence arrays changes exact prompt bytes and may prevent
  historical generated-response cache hits. Only a new isolated run can
  measure its runtime effect. No model-call reduction is demonstrated.
