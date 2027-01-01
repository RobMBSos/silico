# Roadmap

The first milestone is a small, repeatable set of experiments. Priorities below are proposals. There are no scheduled dates.

## Establish portability

- Rebuild from the source ZIP on a fresh Linux host and on a second Mac. Record the platform, Docker configuration, tool image, disk use, time to first measurement and every failed step.
- Test a cold download and an interrupted setup. Measure the actual transfer separately from image size on disk.
- Test Windows through WSL 2 before recommending it. Keep the [installation matrix](INSTALLATION_MATRIX.md) explicit about the machines tried.

## Make the evidence easier to challenge

- Extend the [two-simulator comparison](OTA_SEARCH.md#check-two-simulators) to other corners using matched device models. Record disagreements and compare against a second timing implementation.
- Extend the [one-step logic checks](RTL.md#check-the-mapped-logic) to routed gates. Report unmatched state, unsupported clocking and timeouts separately. Check reset sequences and crossings between clock domains with appropriate methods.
- Define process, voltage, temperature, mismatch sample sizes and uncertainty targets for each analog claim. Establish topology-specific criteria before promoting another generator.
- Provide a stable citation when a permanent public source location and version exist. Preserve past measurements and evaluator revisions when metrics change.

## Test value on new circuits

- Freeze a set of held-out tasks and evaluation budgets before comparing random, deterministic, adaptive and model-assisted searches.
- Record every attempted trial and every failure. Compare feasible designs on latency, area, timing and power together. Track human and tool time separately.
- Measure time to first result, error recovery and confidence with students, experienced designers and researchers who have consented to a study.
- Extend [the contribution guide](../../CONTRIBUTING.md) with accepted example circuits and invalid controls as they become available. Require a reproducible test and review of redistribution rights for each addition.
