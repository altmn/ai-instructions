# Run the blinded comparison

Use the audit's evaluation plan as a starting point. Choose one or two real maintenance tasks that exercise the instructions at issue. Record which decisions those tasks cover. Keep human-facing and ambiguous text, protected prose, and applicable approval and release constraints outside the ablation.

## Register before scoring

1. Choose a common clean commit after any independent enforcement changes. Create three clean commits containing the full eligible instructions and skills, the domain-only guidance, and minimal root guidance with zero eligible skills or supplemental instruction files. Compare the trees and confirm that only the selected text differs. Keep shared and protected content identical. Use task prompts that work in every condition and check native skill discovery separately if it affects the result.
2. Write an objective rubric with explicit points and required checks. Exercise normal behavior, edge cases, and plausible regressions. Qualify the probes on known good and deliberately broken implementations. Use excluded pilots to verify that the scale leaves room for the minimum gain. Put the rubric and probes out of the workers' reach.
3. Save the registration in durable private storage outside the target before starting the scored runs. Pin the task inputs, exact trees, model and settings, host, tool access, budgets, judge, rubric, probes, threshold, invalidation criteria, and retry and stopping rules. A default rule starts with the smallest variant that passes the required checks. Keep a larger variant only if it clears the checks, gains at least two median points on the task that exercises the added text, and causes no median regression on another affected task. Record the comparison order and report each task separately.

## Run and grade

1. Use the project's harness or an isolated runner in the evidence workspace. Run three independent replicates per task and condition, each in a new session and clean checkout. Use opaque trial IDs and identical settings, prompts, and build commands. Keep other variants, previous runs, judge materials and unrelated startup instructions out of trial context. For runtime comparisons, also capture sanitized requests and tool results with the same synthetic inputs.
2. Audit startup context, transcripts, and file access evidence. For each relevant source record whether it was available, injected, opened, or surfaced to the model in tool output. Track those observations independently. Report a source as never opened only when read coverage establishes it. Record unknown exposure, truncated traces, and leaks. Exclude contaminated trials under the registered rules and record any replacements. If a probe defect requires an amendment, apply the correction uniformly and replace every affected comparison.
3. Run the same hidden probes on each submission. Give a separate judge model only the rubric and anonymized diffs and built artifacts. Remove branch names, SHAs, condition labels, run notes, and identifying paths or metadata. Keep the blind mapping private until grades are recorded. Record automated and judge scores separately.

## Decide and preserve evidence

Report each valid score, per-task medians, required check results, exposure, invalid runs, and the decision under the registered rule. Identify where extra text helped or hurt. Record score ceilings and exposure gaps that made a comparison inconclusive. A bundle score supports a bundle decision. Vary a passage on its own before attributing an effect to that passage. Confirm the exact final text in a fresh comparison if it differs materially from the tested text.

If the necessary harness, judge, exposure evidence, or qualified probes are unavailable, report the blocker. Apply independently verified fixes and defer pruning that depends on an incomplete or invalid comparison.

Keep the registration, variant history, sanitized transcripts, probe and judge inputs, raw scores, and recovery prerequisites outside the target from the first scored run. Archive and hash them, then extract and check the hashes and confirm that the scorecard accounts for every scored trial. Save any Git objects needed to recreate the variants after branches disappear. Leave credentials and account state out of the archive. Share a compact scorecard and recovery reference. Keep lasting regression checks in the target and archive study-only runners and outputs.
