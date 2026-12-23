### 19.0.2.0.1

- fix(security): lock `case_id` on graduation assessments outside `draft` state in both the ORM (`_get_locked_content_fields`) and the inherited assessment form view (`readonly="state != 'draft'"`) to match `spp_graduation` workflow immutability.

### 19.0.2.0.0

- Initial migration to OpenSPP2
