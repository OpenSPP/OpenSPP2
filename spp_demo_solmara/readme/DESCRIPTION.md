Run a fictional household update in OpenSPP 19. The optional module includes
only the Solmara Atlas data needed for this case. Installation does not seed
records, create users, download data or start jobs.

## Set up

1. Use a disposable, single-company Odoo 19 database called `solmara_demo`.
   Create it without demonstration data, with the OpenSPP add-ons and their
   usual dependencies available. Keep the instance private. Use a date on or
   after 24 March 2026 so that the registry accepts the story dates.
2. As a Settings administrator with unrestricted area access, update the Apps
   list, clear the Apps filter, search for `spp_demo_solmara` and install it.
   The module uses `spp_programs`. No separate data import is needed.
3. Open **Settings > Registry > Configuration > Solmara Demo**. The parent
   menus require OpenSPP Administrator or Registry Configuration Administrator
   access. Settings administrators normally inherit OpenSPP Administrator.

## Show the household

- Choose **January Household** to open HH-0000001 in Marindi. Check the
  **Participation** tab for four members. There are eight households and
  22 residents as of 1 January 2026. Language preferences include Esperanto
  without a UI translation. OpenSPP displays ages using its current clock.
- Return to **Solmara Demo** and choose **March Intake**. The Atlas timeline
  records a birth on 12 March, civil registration on 17 March and intake on
  24 March. Only the intake updates the registry. Nela Corgan becomes the
  fifth member and the 23rd resident, with no invented Atlas identifier.
  The action opens her **Draft** membership in the existing individual Child
  Support Grant (XSL). The terms describe 600 stelo a month per eligible child.
  No civil service is contacted, application submitted, eligibility assessed,
  enrolment approved, cycle started or payment made.

Repeating either step opens the current record. January never reverses March.
Use a fresh database to start again. Parallel training databases may use the
prefix `solmara_demo_` followed by a unique name. The wizard refuses existing
registry or programme data, conflicting setup records and inconsistent replays.
Do not install this demo in a live registry. Uninstalling the module does not
undo registry data.

## Source

[Solmara Atlas, DPG Collaborative, version 2026.4, synthetic baseline of 1 January 2026](https://github.com/DPGCollaborative/solmara-atlas/tree/2a0f1f33e1c5264d03fc8e632bdc468dc82b2665).
See `data/README.md` for the extract recipe, Apache 2.0 licence and Azgaar notice.
