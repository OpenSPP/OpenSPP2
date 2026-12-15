# Solmara demo inputs

[Solmara Atlas, DPG Collaborative, version 2026.4, synthetic baseline of 1 January 2026](https://github.com/DPGCollaborative/solmara-atlas/tree/2a0f1f33e1c5264d03fc8e632bdc468dc82b2665).

These four CSVs are modified extracts of that snapshot. All people, places and events
are fictional. See the
[source provenance](https://github.com/DPGCollaborative/solmara-atlas/blob/2a0f1f33e1c5264d03fc8e632bdc468dc82b2665/PROVENANCE.md),
[Apache 2.0 licence](LICENSE-Atlas.txt) and
[Azgaar geography notice](LICENSE-Azgaar.txt).

To reproduce the extracts, retain the columns in each CSV header in that order. Keep the
source row order and write UTF-8 CSV with LF endings and a final newline. The add-on
checks the SHA-256 digest of each extract before use.

- Keep all rows of `data/country/households.csv` and `data/country/people.csv`.
- From `data/administrative/solmara-gazetteer.csv` keep only the five rows whose
  `place_id` appears in the households' `settlementId` column.
- From `data/country/timeline.csv` keep only E-008, E-012, E-013 and E-014. The dates of
  the birth and intake come from E-012 and E-014.

The name Nela Corgan in the intake step comes from the narrative of Atlas event E-012.
The January list has no identifier for the newborn.
