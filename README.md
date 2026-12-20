# 🏆 Esports Tournament Match Operations Bot

An automated **Discord LeagueOps & Tournament Management Bot** built with `discord.py` (v2.0+) to streamline large-scale competitive brackets. It provisions private match lobbies directly from CSV exports, configures granular role/user permissions, dispatches structured match cards with live rosters and schedules, and archives complete chat transcripts upon match completion.

---

## ✨ Key Features

- **Bulk CSV Bracket Provisioning (`/upload_matches`):** Parses tournament match sheets exported from Google Sheets or Excel to spin up private match channels automatically.
- **Zero-Config Multi-Server Architecture:** Requires no hardcoded Guild, Category, or Role IDs—all target channels and roles are selected dynamically via Discord slash command dropdowns.
- **Granular Permission Overwrites:** Automatically hides channels from `@everyone` and grants `View Channel`, `Send Messages`, `Attach Files`, and `Read Message History` exclusively to Team Captains, Referees, Scorers, and optional extra tags.
- **Smart Fallback Substitution:** Detects invalid, missing, or `BYE` Discord user IDs and substitutes a configurable fallback user/bot while logging every substitution.
- **Discord Capacity & Rate-Limit Safeguards:** Monitors Discord's **50-channel-per-category** and **500-channel-per-server** limits in real time, halting gracefully with exact row-level resume instructions and elapsed runtime metrics if a limit is reached.
- **Persistent Match Closing & Transcript Archiving:** Uses stateless `discord.ui.DynamicItem` buttons (`CLOSE MATCH`) restricted to Scorers and Admins that survive bot restarts, export chronological chat + attachment transcripts (`.txt`), post them to a designated archive channel, and clean up the lobby.

---

## 🛠️ Tech Stack

- **Language:** Python 3.10+
- **Framework:** `discord.py` (`app_commands`, `discord.ui.DynamicItem`)
- **Data Ingestion:** Python `csv` & `io` (`utf-8-sig` stream parsing)

---

## 🚀 Setup & Installation

### 1. Prerequisites
- Python **3.10** or higher
- A Discord Bot Token from the [Discord Developer Portal](https://discord.com/developers/applications) with **Server Members Intent** and **Message Content Intent** enabled.

### 2. Clone & Install
```bash
git clone [https://github.com/DewanHabib10/Esports-Tournament-Match-Operations-Bot.git](https://github.com/DewanHabib10/Esports-Tournament-Match-Operations-Bot.git)
cd Esports-Tournament-Match-Operations-Bot
pip install -r requirements.txt
