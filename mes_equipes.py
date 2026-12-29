"""Fusionne les matchs de mes équipes dans mes_equipes.ics (aucune dépendance)."""
import json
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

SORTIE = Path(__file__).with_name("mes_equipes.ics")
HOCKEYTECH = "https://lscluster.hockeytech.com/feed/index.php"
CF_ICS = ("https://raw.githubusercontent.com/jbaranski/majorleaguesoccer-ical/"
          "refs/heads/main/calendars/cfmontreal.ics")

# (identifiant, nom, ligue, clés publiques à essayer, mot à chercher dans le nom d'équipe)
EQUIPES_HT = [
    ("rocket", "Rocket de Laval", "ahl", ["ccb91f29d6744675", "50c2cd9b5e18e390"], "laval"),
    ("victoire", "Victoire de Montréal", "pwhl", ["446521baf8c38984"], "montreal"),
    ("tigres", "Tigres de Victoriaville", "lhjmq", ["f1aa699db3d81487"], "victoriaville"),
    ("lions", "Lions de Trois-Rivières", "echl", ["2c2b89ea7345cae8"], "trois-rivi"),
]

# Alouettes : aucune source gratuite automatique. Heures de l'Est (été).
# À compléter/remplacer chaque saison. Heure None = journée entière.
ALOUETTES = [
    ("2027-05-07", "19:30", "Alouettes @ Ottawa (préparatoire)"),
    ("2027-05-14", "19:30", "Ottawa @ Alouettes (préparatoire)"),
    ("2027-05-22", "19:00", "Alouettes @ Colombie-Britannique"),
    ("2027-05-30", "19:00", "Saskatchewan @ Alouettes"),
    ("2027-06-05", "19:00", "Alouettes @ Ottawa"),
    ("2027-06-12", "16:00", "Ottawa @ Alouettes"),
    ("2027-06-25", "21:00", "Alouettes @ Saskatchewan"),
    ("2027-07-04", "19:00", "Alouettes @ Calgary"),
    ("2027-07-09", "21:00", "Alouettes @ Edmonton"),
    ("2027-07-15", "19:30", "Hamilton @ Alouettes"),
    ("2027-07-31", "16:00", "Calgary @ Alouettes"),
    ("2027-08-06", "20:30", "Alouettes @ Winnipeg"),
    ("2027-08-12", "19:30", "Winnipeg @ Alouettes"),
    ("2027-08-27", "19:30", "Hamilton @ Alouettes"),
    ("2027-09-04", "19:00", "Colombie-Britannique @ Alouettes"),
    ("2027-09-17", None, "Edmonton @ Alouettes"),
]


def telecharger(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8-sig")


def simple(texte):
    n = unicodedata.normalize("NFKD", str(texte or ""))
    return "".join(c for c in n if not unicodedata.combining(c)).lower()


def echapper(t):
    return str(t).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def lire_date(texte):
    return datetime.fromisoformat(texte.replace("Z", "+00:00"))


def evenement(uid, titre, debut, lieu="", heures=2.5):
    lignes = ["BEGIN:VEVENT", f"UID:{uid}",
              f"DTSTAMP:{utc(datetime.now(timezone.utc))}"]
    if isinstance(debut, str):  # journée entière : AAAAMMJJ
        lignes.append(f"DTSTART;VALUE=DATE:{debut}")
    else:
        lignes.append(f"DTSTART:{utc(debut)}")
        lignes.append(f"DTEND:{utc(debut + timedelta(hours=heures))}")
    lignes.append(f"SUMMARY:{echapper(titre)}")
    if lieu:
        lignes.append(f"LOCATION:{echapper(lieu)}")
    lignes.append("END:VEVENT")
    return lignes


def canadiens():
    data = json.loads(telecharger(
        "https://api-web.nhle.com/v1/club-schedule-season/MTL/now"))
    out = []
    for g in data["games"]:
        if g.get("gameScheduleState", "OK") != "OK":
            continue

        def nom(e):
            return (e.get("commonName") or {}).get("default") or e.get("abbrev", "?")

        out.append(evenement(
            f"canadiens-{g['id']}",
            f"🏒 {nom(g['awayTeam'])} @ {nom(g['homeTeam'])}",
            lire_date(g["startTimeUTC"]),
            (g.get("venue") or {}).get("default", "")))
    return out


def ht_appel(ligue, cle, **params):
    params.update(feed="modulekit", key=cle, client_code=ligue, fmt="json", lang="fr")
    brut = telecharger(f"{HOCKEYTECH}?{urllib.parse.urlencode(params)}").strip()
    if brut.startswith("("):
        brut = brut[1:brut.rfind(")")]
    return json.loads(brut)["SiteKit"]


def hockeytech(ident, ligue, cles, mot):
    erreur = None
    for cle in cles:
        try:
            limite = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
            saisons = [s for s in ht_appel(ligue, cle, view="seasons")["Seasons"]
                       if s.get("end_date", "") >= limite]
            matchs = {}
            for s in saisons:
                reponse = ht_appel(ligue, cle, view="schedule", season_id=s["season_id"])
                for g in reponse.get("Schedule", []):
                    dom = g.get("home_team_name", "")
                    vis = g.get("visiting_team_name", "")
                    if mot not in simple(dom) and mot not in simple(vis):
                        continue
                    gid = g.get("game_id") or g.get("id")
                    iso = g.get("GameDateISO8601")
                    if iso:
                        debut = lire_date(iso)
                    else:
                        debut = g["date_played"].replace("-", "")
                    matchs[gid] = evenement(f"{ident}-{gid}", f"🏒 {vis} @ {dom}",
                                            debut, g.get("venue_name", ""))
            if not matchs:
                matchs = scorebar(ident, ligue, cle, mot)
            return list(matchs.values())
        except Exception as e:
            erreur = e
    raise erreur


def scorebar(ident, ligue, cle, mot):
    """Deuxième méthode, utilisée si le calendrier par saison ne donne rien."""
    recus = ht_appel(ligue, cle, view="scorebar", numberofdaysahead=365,
                     numberofdaysback=120).get("Scorebar", [])
    matchs, noms = {}, set()
    for g in recus:
        dom = g.get("HomeLongName", "")
        vis = g.get("VisitorLongName", "")
        noms.update((dom, vis))
        if mot not in simple(dom) and mot not in simple(vis):
            continue
        iso = g.get("GameDateISO8601")
        debut = lire_date(iso) if iso else g["Date"].replace("-", "")
        matchs[g["ID"]] = evenement(f"{ident}-{g['ID']}", f"🏒 {vis} @ {dom}",
                                    debut, g.get("venue_name", ""))
    if not matchs:
        print(f"  Diagnostic {ligue} : {len(recus)} matchs reçus, équipes : "
              f"{', '.join(sorted(noms)) or 'aucune'}")
    return matchs


def cf_montreal():
    texte = re.sub(r"\r?\n[ \t]", "", telecharger(CF_ICS))
    out = []
    for bloc in re.findall(r"BEGIN:VEVENT\r?\n(.*?)END:VEVENT", texte, re.S):
        lignes = [l for l in bloc.splitlines() if l]
        lignes = [("UID:cfmtl-" + l[4:]) if l.startswith("UID:") else
                  ("SUMMARY:⚽ " + l[8:]) if l.startswith("SUMMARY:") else l
                  for l in lignes]
        out.append(["BEGIN:VEVENT", *lignes, "END:VEVENT"])
    return out


def alouettes():
    out = []
    for jour, heure, titre in ALOUETTES:
        if heure:
            debut = datetime.fromisoformat(f"{jour}T{heure}:00-04:00")
        else:
            debut = jour.replace("-", "")
        out.append(evenement(f"alouettes-{jour}", f"🏈 {titre}", debut, heures=3))
    return out


def anciens(ident):
    """Matchs de la dernière génération, si une source tombe en panne."""
    if not SORTIE.exists():
        return []
    texte = re.sub(r"\r?\n[ \t]", "", SORTIE.read_text(encoding="utf-8"))
    blocs = re.findall(r"BEGIN:VEVENT\r?\n.*?END:VEVENT", texte, re.S)
    return [b.splitlines() for b in blocs if f"UID:{ident}-" in b]


def plier(ligne):
    """Coupe les lignes à 75 octets (norme iCalendar)."""
    morceaux, courant = [], ""
    for c in ligne:
        if len((courant + c).encode("utf-8")) > 74:
            morceaux.append(courant)
            courant = ""
        courant += c
    morceaux.append(courant)
    return "\r\n ".join(morceaux)


def main():
    sources = [("canadiens", "Canadiens", canadiens)]
    for ident, nom, ligue, cles, mot in EQUIPES_HT:
        sources.append((ident, nom, lambda i=ident, l=ligue, c=cles, m=mot:
                        hockeytech(i, l, c, m)))
    sources += [("cfmtl", "CF Montréal", cf_montreal),
                ("alouettes", "Alouettes (liste manuelle)", alouettes)]

    tous, echecs = [], 0
    for ident, nom, fonction in sources:
        try:
            matchs = fonction()
            if not matchs:
                raise ValueError("aucun match reçu")
            print(f"OK     {nom} : {len(matchs)} matchs")
        except Exception as e:
            matchs = anciens(ident)
            echecs += 1
            print(f"ERREUR {nom} : {e} ({len(matchs)} anciens matchs conservés)")
        tous += matchs

    lignes = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//eb14//Mes equipes//FR",
              "CALSCALE:GREGORIAN", "X-WR-CALNAME:Mes équipes",
              "X-PUBLISHED-TTL:PT6H"]
    for m in tous:
        lignes += m
    lignes.append("END:VCALENDAR")
    SORTIE.write_bytes(("\r\n".join(plier(l) for l in lignes) + "\r\n").encode("utf-8"))
    print(f"{len(tous)} matchs écrits dans {SORTIE.name}")
    return 1 if echecs == len(sources) else 0


if __name__ == "__main__":
    sys.exit(main())
