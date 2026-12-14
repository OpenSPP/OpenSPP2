Demo data generator for SP-MIS programs. Creates 7 social protection programs with CEL eligibility expressions, enrolls 8 demo personas with payment histories, and optionally generates ~730 deterministic households from seeded blueprints (`seed=42`) for reproducible volume data. Activates registry variables from `spp_studio` and installs Logic Packs for eligibility rules.

### Key Capabilities

- Generate 7 programs (Universal Child Grant, Conditional Child Grant, Elderly Pension, Emergency Relief, Cash Transfer, Disability Support, Food Assistance) with CEL expressions
- Enroll 8 demo personas with predefined stories and payment histories covering all demo scenarios
- Generate ~730 deterministic households with ~2555 members from 28 blueprints via `SeededVolumeGenerator` with `random.Random(seed=42)` — same seed always produces identical output
- Install Logic Packs from `spp_studio` for eligibility rules (child_benefit, social_pension, vulnerability_assessment, cash_transfer_basic, disability_assistance)
- Activate registry variables (age, child_count, hh_total_income, dependency_ratio, etc.) via post_init_hook
- 4 demo modes (Sales, Training, Testing, Complete) with automatic field defaults
- Multi-locale support for name generation (fil_PH, si_LK, fr_TG)
- Geographic data loading for Philippines, Sri Lanka, and Togo
- Create change requests at various workflow stages (draft, pending, approved, rejected)
- Cross-module integration: automatically creates GRM tickets, case records, and Claim 169 QR credentials when those modules are installed
- Fairness analysis demo data and PRISM API client creation

### Key Models

| Model                    | Description                                     |
| ------------------------ | ----------------------------------------------- |
| `spp.mis.demo.generator` | Core demo generator with all generation logic   |
| `spp.mis.demo.wizard`    | Wizard interface (inherits from generator)      |

### Configuration

After installing:

1. Navigate to **Settings > Demo Data > Load MIS Demo**
2. The wizard opens with options for demo mode (Sales, Training, Testing, Complete)
3. Click "Load Demo Data" to generate

For programmatic generation:

```python
wizard = env['spp.mis.demo.wizard'].create({})
wizard.action_generate_demo_data()
```

### Demo Programs

All programs use CEL expressions with activated registry variables:

- **Universal Child Grant**: `r.is_group == true and child_count > 0` (member aggregation)
- **Conditional Child Grant**: First 1,000 days targeting for young children
- **Elderly Social Pension**: `r.is_group == false and age >= retirement_age` (age computation)
- **Emergency Relief Fund**: `dependency_ratio >= 1.5 or (is_female_headed and elderly_count > 0)` (compound conditions)
- **Cash Transfer Program**: `hh_total_income < poverty_line and hh_size >= 2` (income-based targeting)
- **Disability Support Grant**: `r.is_group == true and has_disabled_member` (member existence check)
- **Food Assistance**: `r.is_registrant == true and r.active == true` (simple field comparison)

### Seeded Volume Generation

The `SeededVolumeGenerator` uses `random.Random(seed=42)` for all structural choices:

- Ages, incomes, genders, and names from locale-specific pools
- Birthdates, registration dates, GPS coordinates
- Household structure from 28 deterministic blueprints across 5 categories (young families, middle-age, elderly, working-age, extended/vulnerable)
- Membership realism applied post-generation (83% enrolled, 10% exited, 5% paused, 2% not eligible)

Running the generator twice with the same seed produces identical output.

### UI Location

- **Menu**: Settings > Demo Data > Load MIS Demo
- **Form**: Wizard with generation options (demo mode, Logic Pack installation, volume data configuration)

### Security

| Group                          | Access    |
| ------------------------------ | --------- |
| `spp_security.group_spp_admin` | Full CRUD |

On databases installed without demo data, `post_init_hook` (and the `19.0.2.1.6` post-migration on `-u spp_mis_demo_v2` upgrades from `19.0.2.1.5` or earlier) archives the seven default-credential MIS demo users while leaving `base.user_admin` and `spp_demo` accounts untouched. Move any real staff off those built-in demo accounts before upgrading. On demo/evaluation databases (`module.demo` enabled) they stay active. When **Create Change Requests** (`create_change_requests`) is enabled, `action_generate()` checks before writing any data that both `demo_cr_local_validator` (`spp_mis_demo_v2.demo_user_cr_local_validator`) and `demo_cr_hq_validator` (`spp_mis_demo_v2.demo_user_cr_hq_validator`) exist and are active, raising a `UserError` otherwise with no admin fallback or implicit reactivation. On a non-production instance installed without demo data, activate those validator accounts under **Settings > Users** on isolated demo systems only, or disable **Create Change Requests** (`create_change_requests=False`) to generate the remaining MIS demo data.

### Extension Points

- Override `_create_demo_programs()` to customize program definitions
- Override `_enroll_demo_stories()` to modify enrollment logic
- Add custom demo modes by extending `demo_mode` selection field
- Inherit `spp.mis.demo.generator` to add fields or generation methods

### Dependencies

`spp_starter_sp_mis`, `spp_cr_types_advanced`, `spp_demo`, `spp_gis_report`, `spp_claim_169`
