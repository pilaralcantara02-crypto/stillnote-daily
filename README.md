# @stillnote.daily — Automated Instagram Content Pipeline

Zero-cost automated publishing pipeline for **@stillnote.daily** (`America/Moncton` timezone).

## Daily Cadence (5 posts/day)
| Slot | Moncton Time (AST/ADT) | Format | Pillar |
| :-: | :--- | :--- | :--- |
| 1 | `08:00` | Reel 9:16 (`.mp4`, b-roll) | Morning Grounding |
| 2 | `11:30` | Reel 9:16 (`.mp4`, minimalist card) | Mid-Morning Micro-Pause |
| 3 | `14:30` | Carousel 4:5 (5 `.jpg` slides) | Afternoon Reset (Saves) |
| 4 | `17:30` | Reel 9:16 (`.mp4`, b-roll) | Golden Hour Decompression |
| 5 | `21:00` | Reel 9:16 (`.mp4`, minimalist card) | Evening Wind-Down |

## Setup
Add your long-lived Meta Graph API token (60-day or System User token) as a repository secret named **`STILLNOTE_API_TOKEN`** under:
`Settings → Secrets and variables → Actions → New repository secret`.

The workflow [`.github/workflows/publish_stillnote.yml`](.github/workflows/publish_stillnote.yml) runs every 15 minutes and publishes only **approved** slots (`approved: true`) whose scheduled Moncton time has arrived.
