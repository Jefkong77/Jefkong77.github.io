import os
import json
import pandas as pd
from jinja2 import Environment, FileSystemLoader

def load_csv(filename):
    if os.path.exists(filename) and os.path.getsize(filename) > 0:
        try:
            return pd.read_csv(filename).fillna("")
        except pd.errors.EmptyDataError:
            return pd.DataFrame()
    return pd.DataFrame()

profile_df = load_csv("Profile.csv")
positions_df = load_csv("Positions.csv")
education_df = load_csv("Education.csv")
skills_df = load_csv("Skills.csv")
projects_df = load_csv("Projects.csv")
certs_df = load_csv("Certifications.csv")
courses_df = load_csv("Courses.csv")
honors_df = load_csv("Honors.csv")
languages_df = load_csv("Languages.csv")

profile = profile_df.iloc[0].to_dict() if not profile_df.empty else {}

overrides = {}
if os.path.exists("overrides.json"):
    with open("overrides.json", "r", encoding="utf-8") as f:
        overrides = json.load(f)

if not positions_df.empty and "Finished On" in positions_df.columns:
    positions_df["Finished On"] = positions_df["Finished On"].replace("", "Present")

if not projects_df.empty and "Finished On" in projects_df.columns:
    projects_df["Finished On"] = projects_df["Finished On"].replace("", "Present")

raw_loc = profile.get("Geo Location", "")
clean_loc = ", ".join(dict.fromkeys([part.strip() for part in raw_loc.split(",") if part.strip()]))

education_list = education_df.to_dict(orient="records")
if overrides.get("ntu_education"):
    education_list.insert(0, overrides["ntu_education"])

projects_list = overrides.get("featured_projects") or projects_df.to_dict(orient="records")

env = Environment(loader=FileSystemLoader("."))
template = env.get_template("template.html")

html_output = template.render(
    profile=profile,
    clean_location=clean_loc,
    overrides=overrides,
    positions=positions_df.to_dict(orient="records"),
    education=education_list,
    skills=skills_df["Name"].tolist() if "Name" in skills_df.columns else [],
    projects=projects_list,
    certifications=certs_df.to_dict(orient="records"),
    courses=courses_df.to_dict(orient="records"),
    honors=honors_df.to_dict(orient="records"),
    languages=languages_df.to_dict(orient="records"),
)

with open("index.html", "w", encoding="utf-8") as f:
    f.write(html_output)

print("Successfully generated triangulated index.html!")
