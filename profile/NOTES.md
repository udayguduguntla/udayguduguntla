# How the profile cards work

`profile/render.py` is the only script. It writes every SVG card into `profile/cards/`.
A GitHub Action (`.github/workflows/profile-cards.yml`) runs it every day, on manual start and when `profile/**` changes, and commits the cards only if they changed.

## Run it yourself
    pip install fonttools pillow
    python profile/render.py              # real data (set GITHUB_TOKEN for the GraphQL API)
    STATIC=1 python profile/render.py     # final frame, no animation
    SAMPLE=1 OUT_DIR=profile/sample python profile/render.py   # clearly labelled sample data

## What to edit
- `PROFILE` (top of render.py): name, roles, location, link URLs and the short lines in the header.
- `PROJECT_CARDS` in render.py: the four project cards (name, description, tech logos). The repo names must match your public repos, and README.md links each card to its repo.
- `profile/platforms.json`: fallback LeetCode and CodeChef numbers when the sites cannot be reached from the workflow.
- `profile/avatar.jpg` (optional): used if the avatar cannot be downloaded.
- `RINGS` (tech stack) and `CHAT` (about chat) in render.py.

## Data sources
GitHub GraphQL API with `GITHUB_TOKEN` (calendar, commits, PRs, issues, stars, followers, repos, languages by bytes). Without a token the script reads the public profile pages. Achievements come from `github.com/<user>?tab=achievements`. LeetCode and CodeChef are fetched live when reachable.
If nothing can be reached the cards show clearly labelled SAMPLE DATA.

## Good to know
- Private contributions only appear if "Include private contributions on my profile" is switched on in your GitHub profile settings.
- Fonts (Bricolage Grotesque, Fragment Mono) live in `profile/fonts/` and are subset into each card. Logos come from simple-icons, stored in `profile/icons.json`.
