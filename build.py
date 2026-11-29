"""Build index.html from LinkedIn CSV exports, overrides.json and the Jinja2 template.

Pipeline: LinkedIn CSVs + overrides.json -> clean and normalise -> template.html -> index.html
Run locally with `python build.py`; GitHub Actions runs the same command on every push to main.
"""

import json
import os
import re
import unicodedata
from datetime import date, datetime

import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape

# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def load_csv(filename):
    """Read a LinkedIn CSV as text. dtype=str keeps IDs such as licence numbers exact."""
    if os.path.exists(filename) and os.path.getsize(filename) > 0:
        try:
            return pd.read_csv(filename, dtype=str, keep_default_na=False).fillna("")
        except pd.errors.EmptyDataError:
            return pd.DataFrame()
    return pd.DataFrame()


def load_overrides(path="overrides.json"):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def records(df):
    return df.to_dict(orient="records") if not df.empty else []


# ---------------------------------------------------------------------------
# String-cleaning helpers
# ---------------------------------------------------------------------------

# LinkedIn exports use these as inline bullet markers.
BULLET_MARKERS = r"[✅✔☑•◆◇▪▫●○■□►▶➤➢✓✦★]"
COMPLETED_PREFIX = re.compile(r"^I have completed a project\s*[“\"][^”\"]*[”\"]\s*(\([^)]*\))?\.?\s*", re.I)
LABEL_RE = re.compile(r"^([A-Z][^.:!?]{1,48}):\s*(.*)$")


def clean_text(value):
    """Normalise LinkedIn text.

    NFKC folds the "mathematical bold" letters LinkedIn users paste for emphasis
    (for example 𝗦𝗰𝗮𝗹𝗲) back into plain letters, so the page stays readable,
    searchable and accessible to screen readers.
    """
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = text.replace(" ", " ").replace("\t", " ")
    text = re.sub(r"[ ]{3,}", "  ", text)  # keep double spaces: they mark paragraph breaks
    return text.strip()


def collapse(text):
    return re.sub(r"\s+", " ", text or "").strip()


def to_bullets(value):
    """Split a LinkedIn description into scannable items.

    Returns a list of dicts: {"label": str, "text": str, "heading": bool}.
    - Inline markers (✅, •, ◆ ...) and numbered tabs ("1.<tab>") start new items.
    - Double spaces and line breaks (LinkedIn paragraph breaks) start new items.
    - " - " followed by a capital or digit starts a new list item ("- 22 participants").
    - A short "Label: rest" becomes a bold label; a bare "Label:" becomes a sub-heading.
    """
    text = clean_text(value)
    if not text:
        return []
    text = COMPLETED_PREFIX.sub("", text)

    text = re.sub(r"(?:^|\s)\d{1,2}\.(?=\s)", "\n", text)       # "1. Apply" numbered items
    text = re.sub(r"\s*" + BULLET_MARKERS + r"\s*", "\n", text)   # inline bullet markers
    text = re.sub(r"\s{2,}", "\n", text)                          # paragraph breaks
    text = re.sub(r"\s+-\s+(?=[0-9A-Z“\"(])", "\n", text)        # dash lists

    items = []
    for raw in text.split("\n"):
        seg = collapse(raw).strip("-–— ")
        if len(seg) < 3:
            continue
        m = LABEL_RE.match(seg)
        if m and not m.group(2):
            items.append({"label": m.group(1), "text": "", "heading": True})
        elif m and len(m.group(1).split()) <= 6:
            items.append({"label": m.group(1), "text": m.group(2), "heading": False})
        else:
            items.append({"label": "", "text": seg, "heading": False})
    return items


def first_sentence(value, limit=240):
    """A short lead for cards: the first sentence, trimmed at a word boundary."""
    text = collapse(COMPLETED_PREFIX.sub("", clean_text(value)))
    text = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return text


def clean_title(value):
    """Strip trailing date ranges LinkedIn users append to titles (for example '| 28 Jan 2026')."""
    title = collapse(clean_text(value))
    title = re.sub(r"\s*[|·]\s*\d{1,2}\s+\w+\s+\d{4}\s*$", "", title)
    title = re.sub(r"\.?\s*\d{1,2}\s+\w{3}\s*-\s*\d{1,2}\s+\w{3}\s+\d{4}\s*$", "", title)
    return title.strip(" .")


YOUTUBE_RE = re.compile(r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/))([A-Za-z0-9_-]{11})")


def normalise_video(raw):
    """Accept a YouTube link (any format) or a path/URL to an .mp4/.webm file.

    Returns None when no video is set, so the card shows nothing.
    """
    if not isinstance(raw, dict):
        raw = {"url": raw or ""}
    url = collapse(raw.get("url", ""))
    if not url:
        return None
    video = {
        "title": collapse(clean_text(raw.get("title", ""))) or "Project demo",
        "duration": collapse(raw.get("duration", "")),
        "poster": collapse(raw.get("poster", "")),
        "url": url,
        "youtube_id": "",
        "file": "",
    }
    match = YOUTUBE_RE.search(url)
    if match:
        video["youtube_id"] = match.group(1)
        video["url"] = f"https://www.youtube.com/watch?v={match.group(1)}"
    elif re.search(r"\.(mp4|webm)(\?|$)", url, re.I):
        video["file"] = url
    return video


def slugify(value):
    slug = re.sub(r"[^a-z0-9]+", "-", collapse(clean_text(value)).lower()).strip("-")
    return slug[:60] or "item"


def parse_month(value):
    """Parse 'Jul 2024', 'Jul-24', '2024' or '' into a date for sorting (missing = today)."""
    value = collapse(value)
    for fmt in ("%b %Y", "%B %Y", "%Y", "%b-%y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return date.today()


def as_list(value):
    if isinstance(value, list):
        return [collapse(clean_text(v)) for v in value if collapse(clean_text(v))]
    return [collapse(p) for p in re.split(r"\s*[·|,]\s*", clean_text(value)) if collapse(p)]


# ---------------------------------------------------------------------------
# Normalisers
# ---------------------------------------------------------------------------


def normalise_project(raw, default_categories=None, source="override"):
    """Bring featured projects and LinkedIn projects into one card schema."""
    title = clean_title(raw.get("Title", ""))
    description = raw.get("Description", "")
    highlights = raw.get("highlights")
    if highlights:
        bullets = [{"label": "", "text": collapse(clean_text(h)), "heading": False} for h in highlights]
    else:
        bullets = to_bullets(description)

    links = list(raw.get("links") or [])
    for key, label in (("Url", "Live app"), ("Repo", "Repository")):
        url = collapse(raw.get(key, ""))
        if url.startswith("http") and url.rstrip("/") not in ("https://github.com", "https://netlify.app"):
            links.append({"label": label, "url": url})

    summary = collapse(clean_text(raw.get("summary", ""))) or first_sentence(description)

    # Don't repeat the card summary as the first bullet.
    if bullets and not bullets[0]["label"]:
        lead = summary.rstrip("…")
        if bullets[0]["text"].startswith(lead):
            rest = bullets[0]["text"][len(lead):].strip()
            bullets = ([{"label": "", "text": rest, "heading": False}] if len(rest) > 3 else []) + bullets[1:]

    categories = raw.get("categories") or default_categories or ["market"]
    return {
        "id": raw.get("id") or slugify(title),
        "title": title,
        "subtitle": collapse(clean_text(raw.get("Subtitle", ""))),
        "start": collapse(raw.get("Started On", "")),
        "end": collapse(raw.get("Finished On", "")) or "Present",
        "categories": categories,
        "role": collapse(clean_text(raw.get("role", ""))),
        "stack": as_list(raw.get("Stack", [])),
        "summary": summary,
        "metrics": raw.get("metrics", []),
        "highlights": bullets,
        "architecture": raw.get("architecture", []),
        "lesson": collapse(clean_text(raw.get("lesson", ""))),
        "links": links,
        "note": collapse(clean_text(raw.get("note", ""))),
        "video": normalise_video(raw.get("video")),
        "featured": source == "override",
        "sort_key": parse_month(raw.get("Finished On", "") or raw.get("Started On", "")),
    }


def normalise_position(raw):
    return {
        "title": collapse(clean_text(raw.get("Title", ""))),
        "company": collapse(clean_text(raw.get("Company Name", ""))),
        "location": collapse(clean_text(raw.get("Location", ""))),
        "start": collapse(raw.get("Started On", "")),
        "end": collapse(raw.get("Finished On", "")) or "Present",
        "bullets": to_bullets(raw.get("Description", "")),
    }


def normalise_education(raw):
    item = {k: collapse(clean_text(v)) for k, v in raw.items() if isinstance(v, str)}
    item["bullets"] = to_bullets(raw.get("Notes", "")) + to_bullets(raw.get("Activities", ""))
    return item


def clean_location(raw_loc):
    return ", ".join(dict.fromkeys(p.strip() for p in (raw_loc or "").split(",") if p.strip()))


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------


def main():
    overrides = load_overrides()

    profile_df = load_csv("Profile.csv")
    profile = {k: clean_text(v) for k, v in profile_df.iloc[0].to_dict().items()} if not profile_df.empty else {}

    positions = [normalise_position(r) for r in records(load_csv("Positions.csv"))]

    education = [normalise_education(r) for r in records(load_csv("Education.csv"))]
    if overrides.get("ntu_education"):
        education.insert(0, normalise_education(overrides["ntu_education"]))

    skills_df = load_csv("Skills.csv")
    skills = [collapse(clean_text(s)) for s in skills_df["Name"].tolist()] if "Name" in skills_df.columns else []
    skills = [s for s in dict.fromkeys(skills) if s]

    certifications = [{k: collapse(clean_text(v)) for k, v in r.items()} for r in records(load_csv("Certifications.csv"))]
    courses = [{k: collapse(clean_text(v)) for k, v in r.items()} for r in records(load_csv("Courses.csv"))]
    honors = [{k: collapse(clean_text(v)) for k, v in r.items()} for r in records(load_csv("Honors.csv"))]
    languages = [{k: collapse(clean_text(v)) for k, v in r.items()} for r in records(load_csv("Languages.csv"))]

    # Projects: curated featured projects first, then every LinkedIn project (newest first).
    featured = [normalise_project(p) for p in overrides.get("featured_projects", [])]
    linkedin_projects = []
    if overrides.get("include_linkedin_projects", True) or not featured:
        category = overrides.get("linkedin_projects_category", "market")
        linkedin_projects = [
            normalise_project(r, default_categories=[category], source="linkedin")
            for r in records(load_csv("Projects.csv"))
        ]
        linkedin_projects.sort(key=lambda p: p["sort_key"], reverse=True)
    projects = featured + linkedin_projects

    # Only show filter tabs for categories that have at least one project.
    used = {c for p in projects for c in p["categories"]}
    categories = [c for c in overrides.get("project_categories", []) if c["id"] in used]

    # Hero stats may reference computed counts, for example "{market_count}".
    counts = {"market_count": str(len(linkedin_projects)), "project_count": str(len(projects))}
    hero_stats = []
    for stat in overrides.get("hero_stats", []):
        value = str(stat.get("value", ""))
        for key, count in counts.items():
            value = value.replace("{" + key + "}", count)
        hero_stats.append({**stat, "value": value})

    env = Environment(loader=FileSystemLoader("."), autoescape=select_autoescape(["html"]))
    env.tests["contains"] = lambda seq, item: item in (seq or [])
    template = env.get_template("template.html")

    html_output = template.render(
        profile=profile,
        clean_location=clean_location(profile.get("Geo Location", "")),
        overrides=overrides,
        hero_stats=hero_stats,
        positions=positions,
        education=education,
        skills=skills,
        projects=projects,
        project_categories=categories,
        certifications=certifications,
        courses=courses,
        honors=honors,
        languages=languages,
        build_date=date.today().strftime("%d %b %Y"),
    )

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html_output)

    print(
        f"Built index.html: {len(projects)} projects ({len(featured)} featured), "
        f"{len(positions)} positions, {len(certifications)} certifications, {len(skills)} skills."
    )


if __name__ == "__main__":
    main()
