### 19.0.1.0.1

- fix(dci_compliance): replace the removed Odoo 19 `useService("rpc")` call in `DCISecurityWarning` with `@web/core/network/rpc`, update `/dci/security/warnings` to `type="jsonrpc"`, and restrict the warning widget and its JSON-RPC controller to system administrators (`base.group_system`) (#450).
