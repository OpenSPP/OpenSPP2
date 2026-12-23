### 19.0.2.0.2

- fix(security): harden graduation assessment workflow boundaries across ORM and views. `action_approve`, `action_reject`, and `action_reset_draft` require `group_spp_graduation_manager`, and approval requires a manager independent of `assessor_id` unless the manager is also explicitly assigned the opt-in `group_spp_graduation_self_approve` group (unassigned by default for single-officer deployments). Interactive creation starts in `draft`, duplication resets workflow and approval outcome fields to a fresh draft, non-draft assessments freeze content, assignment (`assessor_id`), and criteria responses (`spp.graduation.criteria.response`) until a manager resets to draft, and form views align readonly states, Approve button visibility, and status messages with the ORM.

### 19.0.2.0.1

- fix(views): add a "Graduation Criteria" menu item directly under the Graduation root, plus a list/form/search view and action for `spp.graduation.criteria`. The model and ACL were already shipped, but no UI surface existed — criteria could only be edited indirectly through the pathway form. Visible to `group_spp_graduation_user` and above.
- fix(security): rename the module's `res.groups` and `res.groups.privilege` records from generic "User" / "Manager" to "Graduation User" / "Graduation Manager" so they are unambiguous in the Settings → Users access-rights UI.

### 19.0.2.0.0

- Initial migration to OpenSPP2
