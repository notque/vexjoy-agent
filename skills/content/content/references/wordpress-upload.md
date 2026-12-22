# WordPress

Use the scripts below for every WordPress operation, never `curl`. They need `WORDPRESS_SITE` (HTTPS only), `WORDPRESS_USER`, and `WORDPRESS_APP_PASSWORD` in `~/.env`, and they name any that is missing. Exit codes: 0 success, 1 error. Output is JSON; add `--human` for readable text.

Set `P=${CLAUDE_SKILL_DIR}/scripts/publish` first.

## New post

```bash
python3 $P/wordpress-upload.py --file post.md --validate          # convert and check blocks, no upload
python3 $P/wordpress-upload.py --file post.md --human             # creates a draft
```

- The default status is `draft`. Use `--status publish` only after the user approves publishing.
- The title comes from `--title`, then the frontmatter, then the H1. The script drops every `# ` line from the body. Do not put the author in the body either; WordPress stores both as metadata.
- Frontmatter sets title, categories, tags, slug, and excerpt.
- Missing tags are created. Missing categories are skipped with a warning, unless you pass `--create-missing-categories`. If WordPress refuses to create one, the script warns and skips it, so read the output.
- `--update POST_ID` replaces an existing post. `--classic` sends plain HTML instead of Gutenberg blocks.

## Media

```bash
python3 $P/wordpress-media-upload.py --file image.jpg --alt "What the image shows" --human
```

Always pass `--alt`. Before you upload, ask whether the site already hosts a suitable image. No script searches the media library.

## Edit, list, delete

```bash
python3 $P/wordpress-edit-post.py --id 123 --get --human          # read before you edit; --raw for the source
python3 $P/wordpress-edit-post.py --id 123 --content-file updated.md --featured-image 456 --human
python3 $P/wordpress-edit-post.py --list-drafts --human
python3 $P/wordpress-edit-post.py --id 123 --delete --human
```

- `--category` and `--tag` take numeric IDs here, not names, and replace the existing set.
- `--delete` is permanent: it skips the trash. Ask first, and confirm the ID with `--get`.
- After you upload a replacement, offer to delete the old draft. Duplicate drafts pile up.

## Scrape a WordPress.com blog

```bash
python3 $P/wordpress-scraper.py --source https://example.wordpress.com --output DIR --limit 5 --human
```

Add `--download-images` to save images and rewrite their URLs, and `--skip-existing` to resume.

## Report

Give the post ID, the post URL, and the edit URL (`https://<site>/wp-admin/post.php?post=<id>&action=edit`). For a published post, open the public URL to confirm it. If a multi-step job fails partway, say which steps succeeded.
