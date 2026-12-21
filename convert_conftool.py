# Converts the ConfTool HTML export into the app JSON 
# Usage: python convert_conftool.py [INPUT.html] [OUTPUT.json]

import json
import re
import sys
from datetime import date
from pathlib import Path

from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).parent / "static"
DEFAULT_HTML = BASE_DIR / "DHd_2027_Programm.html"
DEFAULT_JSON = BASE_DIR / "data" / "dhd2027_programm.json"

CONFERENCE = {
    "name": "DHd 2027",
    "motto": "Mind the Gap! Wissen, Unsicherheit und Verantwortung",
    "dates": "1.–5. März 2027",
    "location": "Marburg",
    "organizer_contact": "dhd2027@staff.uni-marburg.de",
    "url": "https://www.conftool.net/dhd2027/",
}

SKIP_LABELS = ("Kaffeepause", "Mittagspause", "Öffnungszeiten")

WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
          "August", "September", "Oktober", "November", "Dezember"]

TYPES_WITH_PRESENTATIONS = ("Vortragssession", "Doctoral Consortium", "Poster Session")
TYPES_SINGLE_CONTRIBUTION = ("Workshop", "Panel")



def clean(text):
    text = text.replace("\xad", "")  # soft hyphens
    return re.sub(r"[ \t\r\n\xa0]+", " ", text).strip()


def day_label(iso_date):
    d = date.fromisoformat(iso_date)
    return f"{WEEKDAYS[d.weekday()]}, {d.day}. {MONTHS[d.month - 1]} {d.year}"


def format_time(raw):
    times = re.findall(r"\d{1,2}:\d{2}", raw)
    times = [t.zfill(5) for t in times]
    return "–".join(times[:2])


def session_type(label):
    # order matters, e.g. "Mittwoch 1.3: Doctoral Consortium" also looks like a Vortragssession
    # values must match the type names used in app.js
    low = label.lower()
    if label.startswith("Workshop"):
        return "Workshop"
    if "doctoral consortium" in low:
        return "Doctoral Consortium"
    if "poster slam" in low:
        return "Poster Slam"
    if "poster" in low:
        return "Poster Session"
    # 2027: "Mittwoch 1.P: Panel 1" / 2026: "Mittwoch, 1:1: Panel – ..."
    if re.match(r"^\w+ \d+\.P:", label) or "panel" in low:
        return "Panel"
    if re.match(r"^(Montag|Dienstag|Mittwoch|Donnerstag|Freitag),? \d+[.:]\d+:", label):
        return "Vortragssession"
    if "keynote" in low:
        return "Keynote"
    if "versammlung" in low:
        return "Versammlung"
    if "treffen" in low:
        return "Treffen"
    if "party" in low or "empfang" in low or "feier" in low:
        return "Social Event"
    if "abschluss" in low:
        return "Abschluss"
    return "Sonstiges"


def session_id(label, stype):
    # same rule as derive_session_id() in the extract scripts
    if stype not in TYPES_WITH_PRESENTATIONS + TYPES_SINGLE_CONTRIBUTION + ("Poster Slam",):
        return None
    if label.startswith(("Workshop", "Poster")):
        return label
    # 2026: "Mittwoch, 1:3: ..." -> "Mittwoch 1:3" / 2027: "Mittwoch 1.1: ..." -> "Mittwoch 1.1"
    m = re.match(r"^(Montag|Dienstag|Mittwoch|Donnerstag|Freitag),?\s*(\d+(?:[.:][0-9A-Za-z]+)?)\s*:", label)
    if m:
        return f"{m.group(1)} {m.group(2)}"
    return label.split(":")[0].strip()


def session_theme(label):
    m = re.match(r"^(Montag|Dienstag|Mittwoch|Donnerstag|Freitag),?\s*\d+(?:[.:][0-9A-Za-z]+)?\s*:\s*", label)
    if not m:
        return label
    rest = label[m.end():]
    # 2026 repeats the ID before an en dash: "Mittwoch, 1:3 – Theme"
    if re.match(r"^(Montag|Dienstag|Mittwoch|Donnerstag|Freitag)", rest) and "–" in rest:
        rest = rest.split("–", 1)[1]
    return rest.strip()


COUNTRIES = ("Deutschland", "Germany", "Österreich", "Austria", "Schweiz", "Switzerland")


def short_affiliation(aff):
    return re.sub(r",\s*(" + "|".join(COUNTRIES) + r")$", "", aff).strip()



def parse_affiliations(paper):
    org = paper.select_one("p.paper_organisation")
    if not org:
        return {}
    # 2026: "<sup>1</sup>Uni A; <sup>2</sup>Uni B" / 2027: "1: Uni A; 2: Uni B"
    for sup in org.find_all("sup"):
        sup.replace_with(f"|{sup.get_text()}: ")
    text = clean(org.get_text())
    parts = re.split(r"(?:^|;|\|)\s*(\d+):\s*", text)
    if len(parts) == 1:
        return {None: text.rstrip(";").strip()}
    result = {}
    for num, name in zip(parts[1::2], parts[2::2]):
        result[num] = name.strip().rstrip(";").strip()
    return result


def parse_authors(paper, affiliations):
    tag = paper.select_one("p.paper_author")
    if not tag:
        return []
    authors = []
    # <sup>1,2</sup> also contains a comma -> turn it into {1/2} before splitting the authors
    html = tag.decode_contents()
    html = re.sub(r"<sup>([^<]*)</sup>", lambda m: "{" + m.group(1).replace(",", "/") + "}", html)
    text = clean(BeautifulSoup(html, "html.parser").get_text())
    for chunk in text.split(","):
        m = re.match(r"(.*?)\s*(?:\{([\d/ ]+)\})?$", chunk.strip())
        name = m.group(1).strip()
        if not name:
            continue
        nums = [n.strip() for n in (m.group(2) or "").split("/") if n.strip()]
        if nums:
            aff = "; ".join(affiliations[n] for n in nums if n in affiliations)
        else:
            aff = affiliations.get(None, "")
        authors.append({"name": name, "affiliation": aff})
    return authors


def parse_presentation(paper):
    title = clean(paper.select_one("p.paper_title").get_text())
    affiliations = parse_affiliations(paper)
    authors = parse_authors(paper, affiliations)
    abstract = "\n".join(
        clean(p.get_text()) for p in paper.select("p.paper_abstract") if clean(p.get_text())
    )
    return {
        "title": title,
        "authors": authors,
        "affiliation": "; ".join(dict.fromkeys(affiliations.values())),
        "abstract": abstract,
    }



def parse_session(tbody):
    label_tag = tbody.find("b")
    if not label_tag:
        return None
    label = clean(label_tag.get_text())
    if label.startswith(SKIP_LABELS):
        return None

    # remove the hidden "bis" for screen readers
    time_tag = tbody.select_one("span.fontbold")
    for sr in time_tag.select(".screenreaderOnly"):
        sr.decompose()
    time = format_time(time_tag.get_text())

    stype = session_type(label)
    sid = session_id(label, stype)
    papers = [parse_presentation(p) for p in tbody.select("div[id^=paperID]")]

    session = {"time": time}
    if sid:
        session["session_id"] = sid

    if stype in ("Vortragssession", "Doctoral Consortium", "Poster Session", "Poster Slam"):
        session["title"] = session_theme(label)
    elif stype == "Workshop" and papers:
        paper_title = papers[0]["title"]
        # 2026 paper titles already start with "Workshop N:", 2027 ones do not
        session["title"] = paper_title if re.match(r"Workshop \d", paper_title) else f"{label}: {paper_title}"
    elif stype == "Panel" and papers:
        session["title"] = f"Panel: {papers[0]['title']}"
    else:
        session["title"] = label
    session["type"] = stype

    # only search the header row, otherwise words in abstracts can match
    header = tbody.find("tr")

    room = header.find(string=re.compile(r"^\s*(Ort|Location)\s*:\s*$"))
    if room and room.find_next("a") in header.find_all("a"):
        session["location"] = clean(room.find_next("a").get_text())
    else:
        session["location"] = ""

    chair = header.find(string=re.compile(r"^\s*(Chair|Leitung|Moderation)[^:]*:\s*$", re.I))
    if chair and chair.find_next("b") in header.find_all("b"):
        session["chair"] = clean(chair.find_next("b").get_text())

    if stype in TYPES_SINGLE_CONTRIBUTION and papers:
        session["authors"] = [
            {"name": a["name"], "affiliation": short_affiliation(a["affiliation"])}
            for a in papers[0]["authors"]
        ]
        if papers[0]["abstract"]:
            session["abstract"] = papers[0]["abstract"]
    elif papers:
        session["presentations"] = [
            {
                "title": p["title"],
                "authors": [a["name"] for a in p["authors"]],
                "affiliation": p["affiliation"],
                "abstract": p["abstract"],
            }
            for p in papers
        ]
    return session



def convert(html):
    soup = BeautifulSoup(html, "html.parser")
    days = []
    for table in soup.select("table[id^=session_list_]"):
        iso_date = table["id"].replace("session_list_", "")
        sessions = [s for s in map(parse_session, table.select("tbody[id^=session_]")) if s]
        days.append({"date": iso_date, "day_label": day_label(iso_date), "sessions": sessions})
    return {"conference": CONFERENCE, "days": days}


def main():
    html_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_HTML
    json_path = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_JSON

    data = convert(html_path.read_text(encoding="utf-8"))
    json_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    sessions = [s for d in data["days"] for s in d["sessions"]]
    pres = [p for s in sessions for p in s.get("presentations", [])]
    print(f"Written {json_path}")
    print(f"  Days: {len(data['days'])}, sessions: {len(sessions)}, presentations: {len(pres)}")
    types = {}
    for s in sessions:
        types[s["type"]] = types.get(s["type"], 0) + 1
    print("  Types:", ", ".join(f"{k} ({v})" for k, v in sorted(types.items())))
    for s in sessions:
        if s["type"] == "Sonstiges":
            print(f"  CHECK type of: {s['title']!r}")
    print(f"  Sessions without location: {sum(not s.get('location') for s in sessions)}")
    print(f"  Sessions with chair: {sum('chair' in s for s in sessions)}")


if __name__ == "__main__":
    main()
    