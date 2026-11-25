# Sticker and emoji pictures

This folder holds one PNG with alpha per id (file name without `.png` is the id a template names in `Overlay.asset`).
No picture is bundled yet.

Why: the user chose Noto Emoji and OpenMoji as the sources on 2026-11-25, but the licence of Noto Emoji's *images* is not
clear from the repository (read 2026-11-25): its README says "Tools and most image resources are under the Apache license,
version 2.0", while the `LICENSE` file at the repository root is the SIL Open Font License 1.1 text. OpenMoji's pictures are
CC BY-SA 4.0 (share-alike), which needs a decision on how this project redistributes them. Neither was copied into the repo.

To add pictures: put the PNG here, add a row below (id, source URL, licence, author or attribution text), and keep to the
curated limit in `docs/Implementation-Plan.md` (C8 H5). Nothing here is read by `convert.stickers()` except `*.png`.

| id | source | licence | attribution |
|---|---|---|---|
