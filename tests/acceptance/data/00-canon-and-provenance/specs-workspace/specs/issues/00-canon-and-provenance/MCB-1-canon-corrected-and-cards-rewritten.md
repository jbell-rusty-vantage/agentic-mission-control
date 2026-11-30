# MCB-1 The canon corrected and the feature cards rewritten

Linear: OVE-244

Step: 0 · Size: large · Built by: a frontier model team

## Goal

The canon of the research workspace says what the eight specifications of the spine say: section 8's list of 481
corrections is applied as rulings, the seventeen cards of `features/mc/` and the card template carry the front
matter of 00's 5.5, and the form check passes on the eight specifications. This is work in the specifications'
workspace (`schema-units`) and touches no code of Mission Control. When it is done, the first `./dev canon pull`
of MCB-4 brings a canon in which every name the spine adds is a row.

## Works first

The shortest proof is the canon's generator taking part 1 of the list without a miss.

1. Change `build_canon.py` in its first part: the rule for an addition compares the object and the name for a
   contract field, so that a field that shares its name with another object's field is added
   ([2.2](../../mc/00-canon-and-provenance.md#s2-step0), step 1.1).
2. Change it in its second part: in every family, names are compared with what stands in brackets kept, so that
   an addition `validate` is not taken for the entry `validate (operator)`.
3. Write the 337 rows of part 1 as rulings and additions of `rulings.yaml`, by the grammar of a row in
   [section 8](../../mc/00-canon-and-provenance.md#s8), with "kinds of review" as the first row (R-00-14).
   Part 1 is tables, functions and reads, the columns of tables and the fields of the registry's types, closed
   sets with their members and the states of machines, event types, operations and refusal codes.
4. Run `build_canon.py`, then `page_heads.py`, then `build_canon.py --check`.
5. The proof: `build_canon.py --check` exits 0 and prints no line `ruling <id>: matched <n> entries`. Every
   ruling of part 1 matches exactly one entry.

The workspace takes this correction as one commit ([9.3](../../mc/00-canon-and-provenance.md#s9-correction),
step 5), so the team checks the proof here and commits once the rest of step 1 of 2.2 is in.
