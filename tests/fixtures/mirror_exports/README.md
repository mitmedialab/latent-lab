# Algorithmic Mirror export fixtures

Synthetic platform exports in the exact shapes the Mirror door parses
(`app_server/main.py` `parse_youtube_html` / `parse_youtube_json` /
`parse_tiktok_txt` / `parse_tiktok_json` / `parse_netflix_csv`). They follow
the layout of Google Takeout, TikTok and Netflix exports, but every value in
them — every title, channel, profile name, video id and timestamp — is
invented. Nothing here is copied, sampled, anonymised or otherwise derived
from a real account's export, and nothing may be: real exports carry viewing
history, phone numbers, birth dates, IPs and device ids, none of which may
ever be committed. When a new awkward case needs a fixture, write it from
scratch in the platform's shape rather than trimming a real file.

Each file deliberately includes the awkward cases a real export has:

| File | What it exercises |
| --- | --- |
| `youtube_watch-history.html` | Takeout HTML: `Watched <a>` cells, a removed video (URL as the link text), a non-English cell (verb after the link, `YYYY/MM/DD` date), an ad impression (caption cell `Details: From Google Ads`), the empty right-hand cells and the `Products:` caption cells that are NOT entries. |
| `youtube_watch-history.json` | Takeout JSON: English `"Watched X"` title, Japanese `"X を視聴しました"` title, a Google Ads entry (`details[].name == "From Google Ads"`), a removed video with no `titleUrl`. |
| `tiktok_user_data.json` | TikTok JSON: `Your Activity → Watch History → VideoList` under the sibling sections a real export has (all empty here). |
| `tiktok_watch-history.txt` | TikTok legacy text: `Date:` / `Link:` pairs separated by blank lines, trailing blank line. |
| `netflix_ViewingHistory.csv` | Netflix CSV **with a UTF-8 BOM** (as Netflix ships it), a title containing a comma, `M/D/YY` dates. |

Consumed by `tests/test_mirror_upload.py`.
