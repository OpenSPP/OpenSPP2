### 19.0.2.1.1

- fix(security): archive the six default-credential DRIMS-SL demo users (`kumari`, `rajitha`, `silva`, `perera`, `fernando`, `secretary`) on a production install via a `post_init_hook` reusing `spp_drims_sl`'s helper, keeping them active only when demo data is enabled. Upgrade note: the `19.0.2.1.1` post-migration archives those same accounts on `-u spp_drims_sl_demo` from `19.0.2.1.0` or earlier (since `post_init_hook` does not run on upgrade), is idempotent on repeated runs, leaves unrelated users untouched, and is a no-op when demo data is enabled. Intentional demo generation via the wizard continues to work while those accounts stay archived. To log in interactively with these demo accounts on a non-production instance installed without demo data, reactivate them explicitly under Settings > Users.

### 19.0.2.1.0

- chore(drims_sl_demo): generate donations through the reworked lifecycle — demo donations carry the pledged quantities and states the new donation flow expects (#1076)

### 19.0.2.0.0

- Initial migration to OpenSPP2
