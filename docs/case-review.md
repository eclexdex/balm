# From intake to a human decision

[Home](../README.md) / [Guides](README.md) / Case review

The case workflow has ten stages, R0 through R9. It is separate from the five-screen introduction in the portal. The stage names below match the [operator runbook](RUNBOOK.md).

## 1. Set the reference before reading the files

**R0 · Vault** inventories the input files and their hashes. **R1 · Seal** fixes the expected fields and literature questions before extraction. Writing the answer key after seeing a model’s output would make the comparison circular.

## 2. Bring the records into the case

**R2 · Mode** separates synthetic and real subjects and checks which services may receive data. **R3 · Adapt** selects a reader for each file type. **R4 · Extract** turns the results into observations and compares them with the sealed reference. **R5 · Literature** checks whether the search returns the expected sources. A missing source is a gap to investigate, not a negative finding.

## 3. Rehearse and inspect

**R6 · Twin** exercises the workflow with invented values and the same document structure. **R7 · Stage** prepares the steps and checks prerequisites. **R8 · Proof** exercises the interface, including failure states. For a lab comparison, try an unconfirmed value: a missing result should never appear as zero change.

## 4. Leave the decision with the person

**R9 · Human run** is where the person answers the interview, signs consent and makes the decision. Each is a separate act. A completed extraction, model consensus or passed rehearsal cannot supply any of them.

[Human decision handling](../spine/runtime/runtime/humangate.py) · [Consent service](../spine/consent/) · [Run the synthetic example](start.md)
