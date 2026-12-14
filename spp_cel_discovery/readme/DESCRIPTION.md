CEL managers can browse Registry Discovery when configuring an external data provider.
They can review the publisher, endpoint and operations before opening a provider form.
Existing expressions and provider records stay unchanged.

### Key Capabilities

- Filter a public directory by publication ID and review the source of each service.
- Compare the endpoint with an independently approved URL. Review reads the publication
  again and stops if the selected service or its operation descriptions have changed.
- Prepare an unsaved, inactive provider in the current company without copying credentials.

### Key Models

| Model | Description |
| --- | --- |
| `spp.cel.discovery.wizard` | Temporary search for data services |
| `spp.cel.discovery.service` | One publication and its operation review |
| `spp.data.provider` | Existing provider model in `spp_cel_domain` |

### Configuration

1. Install this optional module. A system administrator sets the database-wide system
   parameter `spp_cel_discovery.directory_url` to the approved HTTPS base URL, without
   credentials, query or fragment. The directory must serve `/v1/catalog` and `/v1/operations`.
2. Choose **Find Services**, then **Review**. For more than 200 services or a response
   larger than 4 MiB, supply a publication ID. The directory receives no provider credentials.
3. Check the publisher, contract and endpoint with the provider. Enter the exact approved URL,
   choose **Open Provider Form**, and supply a unique lowercase code before saving.
   Find saved inactive providers under **Providers** using the **Archived** filter.
4. Arrange access, field mapping and a local data refresh separately. For example, map a
   verified status to an external variable with manual caching. CEL reads the local value.
   After local approval, activate the provider and link the variable. Supply the provider
   code and CEL accessor with each value. Refresh existing values from the approved
   source if they lack a provider code. This module supplies no connector or refresh job.
5. Check the result of each evaluation. For a linked external metric,
   `incomplete_external_data` means the approved source lacks usable coverage for
   the group. Stop the decision, refresh the data and retry. A valid evaluation
   with zero matches is a separate outcome.

### UI Location

Open **Data Providers > Find a Data Provider** as a CEL Domain manager.

### Security

| Group | Access |
| --- | --- |
| `spp_cel_domain.group_cel_domain_manager` | Search and review own transient selections in the current company |

Published descriptions provide no access grant. The wizard never follows catalog links or
contacts providers. Saving uses ordinary provider access rules, including viewer access.
The existing **Test Connection** action contacts the base URL and cannot verify a specific operation.
