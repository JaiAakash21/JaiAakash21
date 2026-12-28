"""Refresh public profile statistics; keep last verified data on a source error.

No personal access tokens, private-repository queries, or third-party stats services.
Use --render-only to rebuild the cards from the checked-in verified snapshot.
"""
import argparse
import json
import os
import re
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
SNAPSHOT = ASSETS / "profile-stats.json"
README = ROOT / "README.md"
GH = "JaiAakash21"
LC = "jaiaakash21"
START = "<!-- profile-stats:start -->"
END = "<!-- profile-stats:end -->"
NAVY = "#12283E"
DARK = "#0E1E31"
BORDER = "#5A7B97"
WHITE = "#F1F6FF"
SUB = "#C5D5E5"
MINT = "#77E3CF"
BLUE = "#9BBDFD"
AMBER = "#F5C878"
ROSE = "#F3A4B2"
FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
W, H = 760, 418


def request(url, *, data=None, github_api=False):
    headers = {"User-Agent": "JaiAakash21-profile-stats", "Accept": "application/json" if data or github_api else "text/html"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if github_api:
        headers["Accept"] = "application/vnd.github+json"
        if os.environ.get("GITHUB_TOKEN"):
            headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    req = Request(url, headers=headers, data=json.dumps(data).encode() if data is not None else None)
    with urlopen(req, timeout=25) as response:
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("Source response exceeds size limit")
    return json.loads(raw) if data is not None or github_api else raw.decode("utf-8", errors="replace")


class ContributionHeading(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tag = None
        self.parts = []
        self.headings = []

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3"):
            self.tag = tag
            self.parts = []

    def handle_endtag(self, tag):
        if tag == self.tag:
            self.headings.append(" ".join(self.parts))
            self.tag = None

    def handle_data(self, data):
        if self.tag is not None:
            self.parts.append(data)


def contribution_count(html):
    parser = ContributionHeading()
    parser.feed(html)
    for heading in parser.headings:
        match = re.search(r"([0-9][0-9,]*)\s+contributions?\s+in the last year", heading)
        if match:
            return int(match.group(1).replace(",", ""))
    return None


def integer(value):
    if type(value) is not int or value < 0:
        raise ValueError("Expected non-negative integer")
    return value


def validate(data):
    g, l = data["github"], data["leetcode"]
    if g["username"] != GH or l["username"] != LC:
        raise ValueError("Profile username mismatch")
    for key in ("contributions_last_year", "public_repositories", "public_repo_stars", "public_prs_authored"):
        integer(g[key])
    for key in ("solved", "easy", "medium", "hard"):
        integer(l[key])
    if l["solved"] != l["easy"] + l["medium"] + l["hard"]:
        raise ValueError("LeetCode solved count does not match difficulty breakdown")
    for profile in (g, l):
        date.fromisoformat(profile["verified_on"])


def github_data(today):
    api = "https://api.github.com"
    profile = request(f"{api}/users/{GH}", github_api=True)
    if profile.get("login") != GH:
        raise ValueError("GitHub profile mismatch")
    expected = integer(profile["public_repos"])
    repositories = []
    for page in range(1, 101):
        rows = request(f"{api}/users/{GH}/repos?per_page=100&type=owner&page={page}", github_api=True)
        if not isinstance(rows, list):
            raise ValueError("Invalid repository list")
        repositories += rows
        if len(rows) < 100:
            break
    public = [r for r in repositories if r.get("private") is False and r.get("owner", {}).get("login") == GH]
    if len(public) != expected or len({r["id"] for r in public}) != expected:
        raise ValueError("Public repository counts do not agree")
    stars = sum(integer(r["stargazers_count"]) for r in public)
    q = urlencode({"q": f"author:{GH} type:pr is:public", "per_page": 1})
    prs = request(f"{api}/search/issues?{q}", github_api=True)
    if prs.get("incomplete_results") is not False:
        raise ValueError("GitHub public PR results incomplete")
    contributions = contribution_count(request(f"https://github.com/{GH}"))
    if contributions is None:
        # GitHub may render the public calendar in a separate fragment.
        contributions = contribution_count(request(f"https://github.com/users/{GH}/contributions"))
    if contributions is None:
        raise ValueError("Public contribution calendar count unavailable")
    return {"username": GH, "contributions_last_year": contributions,
            "public_repositories": expected, "public_repo_stars": stars,
            "public_prs_authored": integer(prs["total_count"]), "verified_on": today}


def leetcode_data(today):
    query = """
    query PublicSolvedCounts($username: String!) {
      matchedUser(username: $username) {
        username
        submitStatsGlobal { acSubmissionNum { difficulty count } }
      }
    }
    """
    payload = request("https://leetcode.com/graphql", data={"query": query, "variables": {"username": LC}})
    # Never use an error, missing user, or partial data as a count.
    if payload.get("errors"):
        raise ValueError("LeetCode returned a GraphQL error")
    user = payload["data"]["matchedUser"]
    if user.get("username") != LC:
        raise ValueError("LeetCode username mismatch")
    counts = {entry["difficulty"]: integer(entry["count"]) for entry in user["submitStatsGlobal"]["acSubmissionNum"]}
    return {"username": LC, "solved": counts["All"], "easy": counts["Easy"],
            "medium": counts["Medium"], "hard": counts["Hard"], "verified_on": today}


def font(size, bold=False):
    return ImageFont.truetype(str(FONT_DIR / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size)


def text(draw, pos, label, size=25, color=WHITE, bold=False, anchor=None):
    draw.text(pos, str(label), font=font(size, bold), fill=color, anchor=anchor)


def card(title, handle):
    im = Image.new("RGB", (W, H), DARK)
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((1, 1, W-2, H-2), radius=23, fill=NAVY, outline=BORDER, width=3)
    draw.rounded_rectangle((25, 18, 95, 24), radius=3, fill=MINT)
    text(draw, (29, 43), title, 32, bold=True)
    text(draw, (W-30, 61), "@" + handle, 24, SUB, anchor="rm")
    draw.line((29, 93, W-30, 93), fill="#395872", width=2)
    return im, draw


def verified(draw, value):
    draw.line((29, 366, W-30, 366), fill="#395872", width=2)
    text(draw, (30, 382), "Verified " + value, 22, SUB)


def leetcode_card(data):
    im, draw = card("LeetCode", data["username"])
    text(draw, (32, 120), f'{data["solved"]:,}', 78, MINT, True)
    text(draw, (32, 210), "Problems solved", 26, SUB)
    # A stacked bar represents proportions of solved problems, not completion of the catalog.
    x, y, width, height = 31, 259, 698, 13
    total = data["solved"]
    draw.rounded_rectangle((x, y, x+width, y+height), radius=6, fill="#354966")
    if total:
        offset = x
        for key, color in (("easy", MINT), ("medium", AMBER), ("hard", ROSE)):
            next_x = offset + (round(data[key] * width / total) if key != "hard" else x + width - offset)
            if next_x > offset:
                draw.rectangle((offset, y, next_x - 1, y + height), fill=color)
            offset = next_x
    for x, key, title, color in ((33, "easy", "Easy", MINT), (268, "medium", "Medium", AMBER), (500, "hard", "Hard", ROSE)):
        text(draw, (x, 287), f'{data[key]:,}', 36, color, True)
        text(draw, (x, 329), title, 23, SUB)
    verified(draw, data["verified_on"])
    return im


def github_card(data):
    im, draw = card("GitHub activity", data["username"])
    text(draw, (32, 120), f'{data["contributions_last_year"]:,}', 78, MINT, True)
    text(draw, (32, 210), "Contributions in the last year", 26, SUB)
    draw.line((31, 259, W-31, 259), fill="#395872", width=2)
    for i, (x, key, label) in enumerate(((33, "public_repositories", "Public repos"), (267, "public_repo_stars", "Stars received"), (500, "public_prs_authored", "Public PRs"))):
        if i:
            draw.line((x-13, 282, x-13, 348), fill="#395872", width=2)
        text(draw, (x, 279), f'{data[key]:,}', 36, BLUE, True)
        text(draw, (x, 325), label, 23, SUB)
    verified(draw, data["verified_on"])
    return im


def render(data):
    validate(data)
    lg, gg = data["leetcode"], data["github"]
    leetcode_card(lg).save(ASSETS / "leetcode-stats.png", optimize=True)
    github_card(gg).save(ASSETS / "github-stats.png", optimize=True)
    lalt = (f'LeetCode {LC}: {lg["solved"]:,} problems solved — {lg["easy"]} Easy, {lg["medium"]} Medium, '
            f'{lg["hard"]} Hard. Verified {lg["verified_on"]}.')
    galt = (f'GitHub {GH}: {gg["contributions_last_year"]:,} contributions in the last year, '
            f'{gg["public_repositories"]} public repositories, {gg["public_repo_stars"]} stars on public repositories, '
            f'{gg["public_prs_authored"]} public pull requests authored. Verified {gg["verified_on"]}.')
    block = f"""{START}
<p align="center">
  <a href="https://leetcode.com/u/{LC}/"><img src="assets/leetcode-stats.png" width="380" alt="{lalt}"></a>
  <a href="https://github.com/{GH}"><img src="assets/github-stats.png" width="380" alt="{galt}"></a>
</p>

**LeetCode:** {lg["solved"]:,} solved · {lg["easy"]} Easy · {lg["medium"]} Medium · {lg["hard"]} Hard.

**GitHub:** {gg["contributions_last_year"]:,} contributions in the last year · {gg["public_repositories"]} public repositories · {gg["public_repo_stars"]} stars received on public repositories · {gg["public_prs_authored"]} public pull requests authored.

<sub>Public profile figures · refreshed daily by GitHub Actions. Last verified: LeetCode {lg["verified_on"]} · GitHub {gg["verified_on"]}. Click either card to open the source profile.</sub>
{END}"""
    readme = README.read_text(encoding="utf-8")
    if readme.count(START) != 1 or readme.count(END) != 1:
        raise ValueError("README stats markers must be unique")
    begin = readme.index(START)
    finish = readme.index(END, begin) + len(END)
    README.write_text(readme[:begin] + block + readme[finish:], encoding="utf-8")


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--render-only", action="store_true")
    opts = args.parse_args()
    data = json.loads(SNAPSHOT.read_text())
    validate(data)
    if not opts.render_only:
        today = datetime.now(timezone.utc).date().isoformat()
        succeeded = 0
        for source, loader in (("github", github_data), ("leetcode", leetcode_data)):
            try:
                result = loader(today)
                candidate = {**data, source: result}
                validate(candidate)
                data = candidate
                succeeded += 1
                print(f"{source}: public stats refreshed")
            except Exception as exc:
                # Authentication, rate limits, and partial data leave the last known snapshot intact.
                # Only emit fixed diagnostic messages; never expose raw response bodies or credentials.
                safe_reasons = {
                    "GitHub profile mismatch", "Invalid repository list",
                    "Public repository counts do not agree", "GitHub public PR results incomplete",
                    "Public contribution calendar count unavailable", "LeetCode returned a GraphQL error",
                    "LeetCode username mismatch", "LeetCode solved count does not match difficulty breakdown",
                    "Expected non-negative integer", "Source response exceeds size limit",
                }
                reason = str(exc) if str(exc) in safe_reasons else type(exc).__name__
                print(f"::warning::{source}: refresh unavailable ({reason}); keeping verified snapshot")
        if succeeded == 0:
            raise RuntimeError("Neither source could be refreshed; existing cards unchanged")
        SNAPSHOT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    render(data)


if __name__ == "__main__":
    main()
