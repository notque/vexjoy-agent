# X posting

Script: `$HOME/.claude/scripts/x-api-poster.py`. Posts are public, so the script refuses to write without `--confirmed`.

Writes need `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_SECRET`, and `X_BEARER_TOKEN` in the environment. Reads need only `X_BEARER_TOKEN`. Never pass a credential as an argument.

1. **Validate.**

   ```bash
   python3 $HOME/.claude/scripts/x-api-poster.py post --dry-run --text "text"
   python3 $HOME/.claude/scripts/x-api-poster.py thread --dry-run --texts "part 1" "part 2"
   ```

   The limit is 280 characters per tweet. If the text is too long, ask whether to shorten it or split it into a thread.
2. **Confirm.** Show the exact text, the character count, and the thread order. Pass `--confirmed` only after the user types approval in this turn. Approval from an earlier turn does not count.
3. **Post.** Run the same command with `--confirmed` in place of `--dry-run`. For media, add `--media /absolute/path` to `post`. Limits: images 5 MB, MP4 video 512 MB.
4. **Report.** Success prints `[tweet-posted] id=... url=...` per tweet. Give the URLs. Pass on any `[rate-limit-warning] remaining=N reset=EPOCH` line. If a thread fails partway, the earlier tweets are live: say which ones.

Reads: `read-timeline --user-id me --max-results 10` and `search --query "terms" --max-results 10`.

| Exit | Meaning |
|---|---|
| 0 | Success |
| 1 | Missing credentials |
| 2 | Content validation failed |
| 3 | API error |
| 4 | Write attempted without `--confirmed` |

A 401 or 403 usually means the app lacks Read and Write permission. After you change it, regenerate the access tokens.
