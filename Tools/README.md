# Tools

This folder contains CardVector project utilities only.

Third-party applications and portable software should not be stored here.

Current utilities:

- cleanup_cardvector_docs.ps1
- validate_production_startup.py

### PokéWallet image retry cooldown

The hourly English image importer checks existing R2 matches and all linked or
staged images before spending PokéWallet quota, regardless of their source.
When the PokéWallet image endpoint returns HTTP 404 or 410, the importer
records the exact provider ID and a seven-day retry time in a service-only
table. Other sizes are not tried automatically. A 429 still uses the shared
quota backoff; transient failures never enter the missing-image cooldown.

A card on cooldown is still missing an image, not complete or rejected, and
can still get an exact R2 match. Once the cooldown expires it can be retried;
untried work is favored. Rollback: revert the importer change; the
service-only retry table can remain in place without affecting the catalog.

Redemption code cards are not collectible printings. Metadata normalization
skips them (even if numbered), the catalog rejects them as a second guard,
and image import/review does not count them. The set registry retains only
an aggregate exclusion count so code inserts neither block a complete
physical set nor mask a gap in its physical printings.
