### 19.0.2.0.1

- fix(security): archive the default-credential GRM demo users (`demo_grm_manager`, `demo_grm_officer`) on a production install via a self-contained `post_init_hook`, keeping them active only when demo data is enabled, and drop `Production/Stable` (`development_status` changed to `Alpha`) because this is a demo-only bundle. Upgrade note: the `19.0.2.0.1` post-migration archives those same accounts on `-u spp_grm_demo` from earlier versions (since `post_init_hook` does not run on upgrade), is idempotent on repeated runs, leaves unrelated users and `spp_demo` accounts untouched, and is a no-op when demo data is enabled. To log in interactively with these demo accounts on a non-production instance installed without demo data, reactivate them explicitly under Settings > Users.

### 19.0.2.0.0

- Initial migration to OpenSPP2
