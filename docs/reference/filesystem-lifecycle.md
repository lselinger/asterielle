# Filesystem lifecycle for contributors

Asterielle distributes immutable portable releases and keeps observer state in configured profile directories. Before adding a writer, document its owner, resolved root, artifact identity, lifetime, peak disk and memory requirements, publication point and recovery behaviour. Include the following checks with the change.

| Artifact class | Retention rule |
| --- | --- |
| Original FITS, camera rasters, calibration, scientific integrations, support and rejection maps, registration, published derivatives, project records, settings and provenance | Preserve across restart, upgrade and rollback. Keep verified acquisition receipts and unfinished or uncertain observations. Observer-requested deletion requires explicit scope and reference checks. |
| Regenerable previews, survey tiles and prepared finishing models | Bound retention by working set and inactivity. Release them under their owning lock, after all readers finish. Use source or recipe identity to invalidate stale work. |
| Unfinished output and transactional staging | Record ownership before writing. Reconcile only reserved temporary names using the recorded identity and integrity checks. Preserve ambiguous files, unrecognized products and evidence of uncertain dispatch. |
| Engineering profiles, build caches, logs and qualification evidence | Keep separate from release payloads and observer roots. Preserve evidence and rollback independently. Review ownership and dependencies before retiring anything. |

## Publication and recovery

- Use private, anchored directories and resolve configured mounts without following unexpected symlinks. Reserve space on each destination volume. Include simultaneous staging, FITS blocks and planes, contribution maps, rejection masks, previews, receipts and available file slots. A free-space sample can become stale during a write. Report failure, retain the original data and provide a recovery action.
- Flush and verify staged content before publishing it. Use exclusive publication or atomic replacement in the destination directory, then sync the directory where durability matters. For a multi-file operation, record the identity before writing and keep the previous receipt authoritative until the new product is recoverable. Retry by identity and avoid generating duplicate files for unchanged content.
- Keep progressive offline display data ephemeral. Commit the final scientific FITS and its processing receipt. Retain previous scientific products and their history when a new result replaces them. Older unclassified FITS and PNG files remain protected.
- Separate virtual acquisition intent from final acquisition evidence. A synthetic interruption can expose saved originals and still leave assignment or integration uncertain. Keep visit lineage, credit checks and all physical motion and ownership safeguards intact.
- Keep cache work bounded across windows. Stop workers and close descriptors on completion, cancellation and failure. Photon holds a single prepared source, releases it after one minute idle or at the start of observing work, and rebuilds it from unchanged source data on demand.
- Back up resolved configuration and data roots separately from browser-local plans and trust. Test upgrades in independently extracted releases on disposable profiles. Preserve legacy acquisition-centre receipts and new data when rolling back executables.

## Regression and release checks

Exercise repeated success, stop, failed write, abrupt exit and restart. Compare bytes and the number of files in each affected root, plus worker, descriptor and peak memory use where relevant. Verify preservation of legitimate prior results and originals independently of UI state. Use bounded fixtures for quota and disk-pressure tests.

Audit the actual extracted archive for escaping or dangling links, private state, build remnants, unexpected test payloads and dependencies. Keep required licences and reference data. Confirm offline preflight and representative native execution on each supported architecture. Qualify ARM64 performance under stable power.

Report cache/storage limits through existing controls where they help the observer. Keep housekeeping attached to the artifact's owner. Age, filename and absence from the latest receipt are insufficient proof that a scientific artifact is disposable.

An upgraded profile may still have a legacy `settings.lock`. Its format has no durable owner identity. Stop the observatory and any other settings writer for the profile, verify the current configuration and back up the profile, then have the profile owner inspect and preserve the old marker separately before retrying. An incomplete legacy backup that is a byte prefix of the valid configuration is retained and receives a verified companion backup on the next save. Divergent backups require operator review.


Settings and obstruction survey publication use an ownership hard link created before data is written. Recovery requires a matching link to the staged inode or its known published file. For an ownership conflict, stop the profile and other writers. Back up the profile, including the reserved staging and ownership paths. Verify the last published file, then preserve the ambiguous paths separately before retrying the save. Preserve an earlier unmarked staging file the same way. A link pair lets recovery distinguish a still-owned inode from reuse of an old filename or inode number.
