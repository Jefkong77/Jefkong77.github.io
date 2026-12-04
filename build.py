"""Build index.html from LinkedIn CSV exports, overrides.json and the Jinja2 template.

Pipeline: LinkedIn CSVs + overrides.json -> clean and normalise -> template.html -> dist/index.html
Only dist/ is deployed, so the CSVs and build files never reach the live site.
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
# Abbreviations whose full stop does not end a sentence ("H.E. Piyush Goyal", "e.g.", "Dr.").
ABBREVIATIONS = ["H.E.", "e.g.", "i.e.", "Dr.", "Col.", "Mr.", "Mrs.", "Ms.", "Prof.", "St.", "No.", "vs.", "Pte.", "Ltd.", "Inc.", "Co.", "U.S."]
DOT = "\u2024"  # one-dot leader: a stand-in for protected full stops, restored after splitting
DAY_MONTH = r"\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*"


def protect(text):
    """Hide full stops that are not sentence ends, and join date ranges with an en dash."""
    for abbr in ABBREVIATIONS:
        text = re.sub(r"(?<![A-Za-z])" + re.escape(abbr), abbr.replace(".", DOT), text)
    text = re.sub(r"(" + DAY_MONTH + r"(?:\s+\d{4})?)\s*[-–]\s*(" + DAY_MONTH + r")", r"\1–\2", text)
    # "India. 9 Sep–13 Sep 2024, helping ..." continues the sentence: the date is not a new item.
    text = re.sub(r"\.\s+(?=" + DAY_MONTH + r"–)", ", ", text)
    return text


def restore(text):
    return text.replace(DOT, ".")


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
    text = protect(COMPLETED_PREFIX.sub("", text))

    text = re.sub(r"(?<=[)\]])\s+(?=My role\b)", "\n", text)    # "...expansion) My role" missing break
    text = re.sub(r"(?:^|\s)\d{1,2}\.(?=\s)", "\n", text)       # "1. Apply" numbered items
    text = re.sub(r"\s*" + BULLET_MARKERS + r"\s*", "\n", text)   # inline bullet markers
    text = re.sub(r"\s{2,}", "\n", text)                          # paragraph breaks
    text = re.sub(r"\s+-\s+(?=[0-9A-Z“\"(])", "\n", text)        # dash lists

    items = []
    for raw in text.split("\n"):
        seg = restore(collapse(raw).strip("-–— "))
        if len(seg) < 3:
            continue
        m = LABEL_RE.match(seg)
        words = seg.split()
        if (len(words) <= 4 and seg[-1] not in ".!?:;,)" and seg[0].isupper() and not re.search(r"\d", seg)) \
                or (seg.endswith(":") and len(seg) < 90):
            # A short bare phrase ("Impact achieved") or a line ending in a colon introduces a group.
            items.append({"label": seg.rstrip(":"), "text": "", "heading": True})
        elif m and not m.group(2):
            items.append({"label": m.group(1), "text": "", "heading": True})
        elif m and len(m.group(1).split()) <= 6:
            items.append({"label": m.group(1), "text": m.group(2), "heading": False})
        else:
            items.append({"label": "", "text": seg, "heading": False})
    return items


def first_sentence(value, limit=420):
    """A lead for cards: the complete first sentence (abbreviations and date ranges kept intact).

    Only an unusually long sentence is trimmed; the caller then keeps the full text in the bullets.
    """
    text = protect(collapse(COMPLETED_PREFIX.sub("", clean_text(value))))
    text = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    text = re.split(r"\s+(?=" + BULLET_MARKERS + r")", text, maxsplit=1)[0]
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return restore(text)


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
    if bullets and not bullets[0]["label"] and not summary.endswith("…"):
        lead = summary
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
        "contribution": collapse(clean_text(raw.get("contribution", ""))),
        "card_links": [l for l in links if l.get("card")] or links[:1],
        "video": normalise_video(raw.get("video")),
        "featured": source == "override",
        "sort_key": parse_month(raw.get("Finished On", "") or raw.get("Started On", "")),
    }


def normalise_position(raw, overrides=None):
    """Apply reviewed display corrections (matched on company + LinkedIn title) on top of the CSV."""
    key = collapse(clean_text(raw.get("Company Name", ""))) + " | " + collapse(clean_text(raw.get("Title", "")))
    raw = {**raw, **(overrides or {}).get(key, {})}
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


def clean_certifications(rows, display_names):
    """Readable names, and one entry per course even when several bodies recognise it.

    Licence and course numbers are never published.
    """
    merged = {}
    for r in rows:
        r = {k: collapse(clean_text(v)) for k, v in r.items()}
        name = display_names.get(r.get("Name", ""), r.get("Name", ""))
        key = (name.lower(), r.get("Started On", ""))
        if key in merged:
            item = merged[key]
            if r.get("Authority") and r["Authority"] not in item["authorities"]:
                item["authorities"].append(r["Authority"])
            item["Url"] = item["Url"] or r.get("Url", "")
        else:
            merged[key] = {"Name": name, "Url": r.get("Url", ""), "Started On": r.get("Started On", ""),
                           "authorities": [r["Authority"]] if r.get("Authority") else []}
    out = list(merged.values())
    for item in out:
        item["Authority"] = " · ".join(item["authorities"])
    return out


def clean_location(raw_loc):
    return ", ".join(dict.fromkeys(p.strip() for p in (raw_loc or "").split(",") if p.strip()))


# ---------------------------------------------------------------------------
# Publish: only approved site files go into dist/
# ---------------------------------------------------------------------------

OUTPUT_DIR = "dist"
NEVER_PUBLISH = re.compile(r"\.(csv|py|json|md|txt|yml|yaml|lock)$|template\.html$", re.I)

# Extra pages, each rendered from its own template with the same data as the main page.
EXTRA_PAGES = {"resume.html": "resume-template.html", "404.html": "404-template.html"}


def make_vcard(profile, overrides):
    """A contact card (vCard 3.0) people can add to their phone in one tap."""
    card = overrides.get("vcard") or {}

    def esc(value):
        return str(value).replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")

    first, last = profile.get("First Name", ""), profile.get("Last Name", "")
    lines = ["BEGIN:VCARD", "VERSION:3.0", f"N:{esc(last)};{esc(first)};;;", f"FN:{esc((first + ' ' + last).strip())}"]
    if card.get("title"):
        lines.append(f"TITLE:{esc(card['title'])}")
    if card.get("phone"):
        lines.append(f"TEL;TYPE=CELL,VOICE:{card['phone']}")
    email = (overrides.get("contact") or {}).get("email")
    if email:
        lines.append(f"EMAIL;TYPE=INTERNET:{email}")
    if overrides.get("site_url"):
        lines.append(f"URL:{overrides['site_url']}")
    for link in overrides.get("links", []):
        if link.get("kind") in ("linkedin", "github"):
            lines.append(f"URL;TYPE={link['label']}:{link['url']}")
    if card.get("note"):
        lines.append(f"NOTE:{esc(card['note'])}")
    lines.append("END:VCARD")
    return "\r\n".join(lines) + "\r\n"


def make_qr_svg(url):
    """A QR code for the site address, so it always matches site_url. Plain SVG, no images needed."""
    import qrcode
    import qrcode.image.svg

    qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M,
                       image_factory=qrcode.image.svg.SvgPathFillImage)
    qr.add_data(url)
    qr.make(fit=True)
    return qr.make_image().to_string(encoding="unicode")


def publish(pages, overrides, generated=None):
    """Write the pages and their assets to dist/. GitHub Pages deploys this folder and nothing else."""
    import glob
    import shutil

    shutil.rmtree(OUTPUT_DIR, ignore_errors=True)
    os.makedirs(OUTPUT_DIR)
    for name, content in {**pages, **(generated or {})}.items():
        with open(os.path.join(OUTPUT_DIR, name), "w", encoding="utf-8", newline="") as f:
            f.write(content)

    assets = ["style.css"] + [overrides.get(k) for k in ("photo", "photo_small", "og_image")]
    assets += glob.glob("google*.html") + overrides.get("extra_assets", [])
    for asset in dict.fromkeys(a for a in assets if a):
        if not os.path.exists(asset):
            raise SystemExit(f"Missing site asset: {asset}")
        shutil.copy2(asset, os.path.join(OUTPUT_DIR, os.path.basename(asset)))

    leaked = [n for n in os.listdir(OUTPUT_DIR) if NEVER_PUBLISH.search(n)]
    if leaked:
        raise SystemExit(f"Refusing to publish source files: {leaked}")
    print("Published:", ", ".join(sorted(os.listdir(OUTPUT_DIR))))


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------


def main():
    overrides = load_overrides()

    profile_df = load_csv("Profile.csv")
    profile = {k: clean_text(v) for k, v in profile_df.iloc[0].to_dict().items()} if not profile_df.empty else {}

    position_overrides = overrides.get("position_overrides", {})
    positions = [normalise_position(r, position_overrides)
                 for r in overrides.get("extra_positions", []) + records(load_csv("Positions.csv"))]

    education = [normalise_education(r) for r in records(load_csv("Education.csv"))]
    if overrides.get("ntu_education"):
        education.insert(0, normalise_education(overrides["ntu_education"]))

    skills_df = load_csv("Skills.csv")
    skills = [collapse(clean_text(s)) for s in skills_df["Name"].tolist()] if "Name" in skills_df.columns else []
    names = overrides.get("skill_display_names", {})
    skills = [names.get(s, s) for s in dict.fromkeys(skills) if s]
    featured_skills = [s for s in overrides.get("featured_skills", []) if s in skills]

    certifications = clean_certifications(records(load_csv("Certifications.csv")), overrides.get("certification_display_names", {}))
    course_names = overrides.get("certification_display_names", {})
    courses = [{"Name": course_names.get(collapse(clean_text(r.get("Name", ""))), collapse(clean_text(r.get("Name", ""))))}
               for r in records(load_csv("Courses.csv"))]  # course numbers stay private
    honors = [{k: collapse(clean_text(v)) for k, v in r.items()} for r in records(load_csv("Honors.csv"))]
    languages = [{k: collapse(clean_text(v)) for k, v in r.items()} for r in records(load_csv("Languages.csv"))]

    # Projects: curated featured projects first, then every LinkedIn project (newest first).
    featured = [normalise_project(p) for p in overrides.get("featured_projects", [])]
    linkedin_projects = []
    if overrides.get("include_linkedin_projects", True) or not featured:
        category = overrides.get("linkedin_projects_category", "market")
        # Reviewed wording corrections (for example a confirmed outcome) applied on top of the LinkedIn text.
        replacements = overrides.get("text_replacements", {})
        rows = records(load_csv("Projects.csv"))
        skip = [m.lower() for m in overrides.get("exclude_linkedin_markers", [])]
        rows = [r for r in rows if not any(m in r.get("Title", "").lower() for m in skip)]
        for row in rows:
            for old, new in replacements.items():
                row["Description"] = clean_text(row.get("Description", "")).replace(old, new)
        linkedin_projects = [
            normalise_project(r, default_categories=[category], source="linkedin")
            for r in rows
        ]
        linkedin_projects.sort(key=lambda p: p["sort_key"], reverse=True)

    # Work done in a personal capacity is listed apart from the SBF engagements and not counted with them.
    markers = [m.lower() for m in overrides.get("independent_project_markers", [])]
    for p in linkedin_projects:
        p["independent"] = any(m in p["title"].lower() for m in markers)
        if p["independent"]:
            p["categories"] = [overrides.get("independent_category", "mentoring")]
    sbf_projects = [p for p in linkedin_projects if not p["independent"]]
    projects = featured + linkedin_projects

    # Only show filter tabs for categories that have at least one project.
    used = {c for p in projects for c in p["categories"]}
    categories = [c for c in overrides.get("project_categories", []) if c["id"] in used]

    # Hero stats may reference computed counts, for example "{market_count}".
    counts = {"market_count": str(len(sbf_projects)), "project_count": str(len(projects))}
    hero_stats = []
    for stat in overrides.get("hero_stats", []):
        value = str(stat.get("value", ""))
        for key, count in counts.items():
            value = value.replace("{" + key + "}", count)
        hero_stats.append({**stat, "value": value})

    env = Environment(loader=FileSystemLoader("."), autoescape=select_autoescape(["html"]))
    env.tests["contains"] = lambda seq, item: item in (seq or [])
    template = env.get_template("template.html")

    context = dict(
        profile=profile,
        clean_location=clean_location(profile.get("Geo Location", "")),
        overrides=overrides,
        hero_stats=hero_stats,
        positions=positions,
        education=education,
        skills=skills,
        featured_skills=featured_skills,
        contact=overrides.get("contact", {}),
        projects=projects,
        project_categories=categories,
        certifications=certifications,
        courses=courses,
        honors=honors,
        languages=languages,
        build_date=date.today().strftime("%d %b %Y"),
        vcard_file=overrides.get("vcard", {}).get("file", ""),
        qr_file="qr-code.svg" if overrides.get("site_url") else "",
    )
    pages = {"index.html": template.render(**context)}
    for page, template_name in EXTRA_PAGES.items():
        if os.path.exists(template_name):
            pages[page] = env.get_template(template_name).render(**context)

    generated = {}
    if context["vcard_file"]:
        generated[context["vcard_file"]] = make_vcard(profile, overrides)
    if context["qr_file"]:
        generated[context["qr_file"]] = make_qr_svg(overrides["site_url"])

    publish(pages, overrides, generated)

    print(
        f"Built dist/index.html: {len(projects)} projects ({len(featured)} featured), "
        f"{len(positions)} positions, {len(certifications)} certifications, {len(skills)} skills."
    )


if __name__ == "__main__":
    main()
