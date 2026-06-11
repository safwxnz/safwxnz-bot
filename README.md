# SAFWXNZ ACO Bot

A Discord bot for managing Pokémon TCG drops, profiles, invoices, and tickets.

## Setup

1. **Install dependencies**
   ```
   pip install discord.py python-dotenv
   ```

2. **Configure your token**
   ```
   cp .env.example .env
   ```
   Then open `.env` and paste your bot token.

3. **Run the bot**
   ```
   python bot_extended.py
   ```

## Commands

| Command | Description |
|---|---|
| `!drop` | Announce a drop (admin) |
| `!createprofile` | Create a profile via DM |
| `!listprofiles` | List your profiles |
| `!getcsv` | Download your profile CSV |
| `!invoice` | Generate an invoice (admin) |
| `!ticket` | Open a support ticket |
| `!pas` | Calculate PAS fee |

## ⚠️ Important
- Never share or commit your `.env` file
- If your token is leaked, regenerate it immediately at the [Discord Developer Portal](https://discord.com/developers/applications)
