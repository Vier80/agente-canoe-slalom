#!/usr/bin/env python3
"""Agente Canoe Slalom – risultati della canoa slalom -> Notion (scheda 75)

Versione 0.1 (09/12/2026)
-------------------------
Scrive nel database Notion «🛶 Agente Canoe Slalom» UNA RIGA PER ATLETA E PER TURNO
(decisione di Gualtiero del 09/12/2026, scheda 75 §7) delle gare senior dal 1/1/2025:
Coppa del Mondo, Campionati del Mondo, Campionati continentali (oggi solo gli Europei:
gli altri continentali non pubblicano risultati, scheda 75 C4).

Fonti:
  - K1 e C1: sito ICF «infoicf» (tabelle Heats, Semifinal, Final, con il numero ICF);
    il «Piazzamento finale» si prende dal PDF ufficiale «Final Results» (Siwidata);
  - Kayak cross: PDF ufficiali Siwidata
      «Final Results» -> classifica completa, Time Trial e Repechage (solo eliminati, D8);
      «QUAL000100 Results» -> posizione e pettorale del Time Trial (se il PDF c'è);
      «Bracket32» -> ogni gara a eliminazione (Heat, Quarterfinal, Semifinal,
                     Small Final, Final), letta con lettore_bracket.py.
    Il numero ICF degli atleti del kayak cross si cerca su TUTTE le righe K1/C1 lette
    (cognome + NOC + iniziale + genere); se non c'è si usa nome + NOC (decisione D7).

Regole:
- scrive SOLO righe nuove: non modifica e non cancella mai (regola 10 del README);
- «ID univoco» = ICF|<n. gara>|<specialità>|<genere>|<turno [n]>|<numero ICF oppure NOME|NOC>;
- legge le righe già in Notion a blocchi (Livello × Gender × Specialità) per il limite
  delle 10.000 righe (regola 11 del README).

Variabili (Secrets del repository): NOTION_TOKEN, NOTION_DATABASE_ID.
Variabili del workflow: DRY_RUN ("true" = prova, non scrive), DATA_INIZIO (AAAA-MM-GG),
SOLO_GARA (facoltativo: testo contenuto nel nome della gara oppure il suo numero, es. 2334).
Risultati del lancio: rapporto_canoe.txt e prova_canoe.csv (punto e virgola, per Excel).
Serve lettore_bracket.py nella stessa cartella.
"""

import csv
import io
import os
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from html import unescape
from pathlib import Path

import pdfplumber
import requests

import lettore_bracket

# ====================================================================== IMPOSTAZIONI
VERSIONE = "0.1"
CARTELLA = Path(".")
BASE_ICF = "https://infoicf.mev.atos.net/webICF/"
BASE_PDF = "https://123result.blob.core.windows.net/canoe/CS_{anno}/siwidata/{id}/"
PAUSA = 1.0                 # secondi tra una richiesta e l'altra ai siti (cortesia)
PAUSA_NOTION = 0.35         # secondi tra una scrittura e l'altra su Notion
TEMPO_MAX_MINUTI = float(os.getenv("TEMPO_MAX_MINUTI", "").strip() or 330)

NOTION_TOKEN = os.getenv("NOTION_TOKEN", "").strip()
_grezzo = os.getenv("NOTION_DATABASE_ID", "").strip().replace("-", "")
_trovato = re.search(r"[0-9a-fA-F]{32}", _grezzo)
DATABASE_ID = _trovato.group(0) if _trovato else _grezzo
DRY_RUN = os.getenv("DRY_RUN", "true").strip().lower() != "false"
DATA_INIZIO = (os.getenv("DATA_INIZIO", "") or "2025-01-01").strip()
# Nel campo va scritto solo il valore; tolgo comunque «solo_gara =» e le virgolette (README §5)
SOLO_GARA = re.sub(r"^\s*solo_gara\s*[:=]\s*", "", os.getenv("SOLO_GARA", ""), flags=re.I).strip().strip("'\"").strip()

# Tipi di gara di infoicf e «Livello» scritto in Notion
LIVELLI = {"WCH": "Campionati del Mondo", "WC": "Coppa del Mondo", "CCH": "Campionati continentali"}
GENERI = ("Men", "Women")
SPECIALITA = ("K1", "C1", "Kayak Cross")
STATI_NOTI = {"DNS", "DNF", "DSQ", "RAL"}

# Nomi ESATTI delle colonne del database (scheda 75 §7.1 e 01_schema_notion.md)
COLONNE = {
    "titolo": "Riga", "atleta": "Atleta", "noc": "NOC", "id_icf": "ID ICF", "gender": "Gender",
    "specialita": "Specialità", "turno": "Turno", "batteria": "Batteria", "posizione": "Posizione",
    "stato": "Stato", "tempo": "Tempo", "penalita": "Penalità", "note": "Note", "pettorale": "Pettorale",
    "corsia": "Corsia", "piazzamento": "Piazzamento finale", "partenti": "Partenti", "torneo": "Torneo",
    "livello": "Livello", "data": "Data", "fonte": "Fonte", "uid": "ID univoco",
}

INTESTAZIONI_ICF = {
    "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/120 Safari/537.36 (LA28 agente canoa slalom)"),
    "Accept": "text/html,*/*", "Accept-Language": "en",
    "X-Requested-With": "XMLHttpRequest",      # come fa la pagina del sito (Ajax.Updater)
    "Referer": BASE_ICF + "searcherOneSport?page=ZZS100R_@@@@@@@@@@@@@@@@@@@@@ENG",
}
NOTION_HEADERS = {
    "Authorization": f"Bearer {NOTION_TOKEN}",
    "Notion-Version": "2022-06-28",            # stessa versione degli altri agenti dei risultati
    "Content-Type": "application/json",
}

INIZIO_LANCIO = time.time()
righe_rapporto = []
sessione = requests.Session()
sessione.headers.update(INTESTAZIONI_ICF)
richieste = Counter()
errori_sito = []


# ====================================================================== PICCOLI AIUTI
def log(testo=""):
    """Stampa nel log di GitHub e conserva la riga per il rapporto."""
    print(testo, flush=True)
    righe_rapporto.append(str(testo))


def minuti():
    return (time.time() - INIZIO_LANCIO) / 60


def senza_accenti(testo):
    t = unicodedata.normalize("NFKD", testo or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip()


def pulisci(testo_html):
    """Toglie i tag HTML e gli spazi in più."""
    t = re.sub(r"<script.*?</script>", " ", testo_html, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", unescape(t)).strip()


def parti_nome(nome):
    """Divide un nome in cognome (parole TUTTE MAIUSCOLE) e nome di battesimo.
    'Giovanni DE GENNARO' -> ('DE GENNARO', 'Giovanni'); 'DE GENNARO G.' -> ('DE GENNARO', 'G.')"""
    parole = senza_accenti(nome).split()
    cognome = [p for p in parole if p.replace("'", "").replace("-", "").isupper() and len(p.strip(".")) > 1]
    resto = [p for p in parole if p not in cognome]
    return " ".join(cognome), " ".join(resto)


def nome_standard(nome):
    """Scrive tutti i nomi come «COGNOME Nome» (come nei PDF Siwidata)."""
    cognome, battesimo = parti_nome(nome)
    if not cognome:
        return nome.strip()
    pezzi = [w for w in nome.split() if senza_accenti(w) not in cognome.split()]
    cognome_orig = " ".join(w for w in nome.split() if senza_accenti(w) in cognome.split())
    return f"{cognome_orig} {' '.join(pezzi)}".strip()


def chiave(nome, noc, genere):
    """Chiave per riconoscere lo stesso atleta in fonti diverse: COGNOME|NOC|iniziale|genere."""
    cognome, battesimo = parti_nome(nome)
    iniziale = battesimo[:1].upper() if battesimo else ""
    return f"{cognome}|{noc}|{iniziale}|{genere}"


def numero_o_none(testo):
    try:
        return float(testo) if testo not in (None, "") else None
    except ValueError:
        return None


def intero_o_none(testo):
    return int(testo) if testo and str(testo).isdigit() else None


def data_iso(gg_mm_aaaa):
    """'07/09/2025' -> '2025-09-07'."""
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", gg_mm_aaaa or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else ""


# ====================================================================== INFOICF (K1 e C1)
def chiama_icf(pagina):
    """POST a infoicf (come il sito), 3 tentativi. Restituisce l'HTML o ''."""
    url = BASE_ICF + "searcherOneSport?page=" + pagina
    for tentativo in range(1, 4):
        try:
            time.sleep(PAUSA)
            richieste["infoicf"] += 1
            r = sessione.post(url, timeout=60)
            if r.status_code == 200:
                return r.text
            errore = f"infoicf {r.status_code}"
        except requests.RequestException as e:
            errore = f"infoicf errore di rete: {e}"
        time.sleep(3 * tentativo)
    errori_sito.append(f"{errore} · {pagina[:80]}")
    return ""


def elenco_gare():
    """Gare senior di slalom (WC, WCH, CCH) dal DATA_INIZIO a oggi, già finite."""
    oggi = date.today().isoformat()
    gare = []
    for anno in range(int(DATA_INIZIO[:4]), date.today().year + 1):
        for tipo, livello in LIVELLI.items():
            pagina_num = 1
            while True:
                html = chiama_icf("ZZS00AR_@@@@@@@@@@@@@@@@@@@@@ENG"
                                  f"&pagenum={pagina_num}&championship=&champSeason={anno}"
                                  "&champCountry=&champName=&champLocation="
                                  f"&champDiscipline=SL&champType={tipo}&champEvent=")
                for id_gara, contenuto in re.findall(r"<tr[^>]*ZZS00BR_(\d{10})SL[^>]*>(.*?)</tr>", html, flags=re.S):
                    celle = [pulisci(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", contenuto, flags=re.S)]
                    nome = celle[1] if len(celle) > 1 else "?"
                    dd = re.findall(r"\d{2}/\d{2}/\d{4}", celle[3] if len(celle) > 3 else "")
                    g = {"id": id_gara, "num": int(id_gara), "nome": nome, "tipo": tipo, "livello": livello,
                         "dal": data_iso(dd[0]) if dd else "", "al": data_iso(dd[-1]) if dd else ""}
                    if re.search(r"JUNIOR|\bJUN\b|U23|U18|MASTERS", nome, flags=re.I):
                        continue                                   # gare giovanili (scheda 75 C8)
                    if not g["al"] or g["al"] < DATA_INIZIO or g["al"] >= oggi:
                        continue                                   # prima della data o non finita
                    if SOLO_GARA and SOLO_GARA.lower() not in nome.lower() and SOLO_GARA.lstrip("0") != str(g["num"]):
                        continue
                    gare.append(g)
                m = re.search(r"Total Pages:\s*(\d+)", html)
                if pagina_num >= (int(m.group(1)) if m else 1):
                    break
                pagina_num += 1
    gare.sort(key=lambda g: g["al"])
    return gare


def tabelle_k1c1(g):
    """Per una gara: {(genere, 'K1'|'C1'): {'Heats': [...], 'Semifinal': [...], 'Final': [...]}}.
    I codici delle specialità di infoicf cambiano da gara a gara (C3): si usa il nome."""
    html = chiama_icf(f"ZZS00CR_{g['id']}SL@@@1@@@@@ENG_unitArray=1,A")
    risultato = {}
    for codice, sesso in re.findall(r"ZZS00DR_\d{10}SL(\d{3})000000ENG_sex=(\w)", html):
        dh = chiama_icf(f"ZZS00DR_{g['id']}SL{codice}000000ENG_sex={sesso}")
        turni = re.findall(r'ScheduleEventLeft"\s*>(.*?)</div>\s*<div class="ScheduleEventRight">(.*?)</div>'
                           r'.*?ZZR073S_\d{10}SL(\d{9})ENG', dh, flags=re.S)
        if not turni:
            continue
        nome_spec = pulisci(turni[0][0])
        barca = re.search(r"\b(K1|C1)\b", nome_spec)
        if not barca or "SENIOR" not in nome_spec.upper() or "X3" in nome_spec.upper():
            continue                                               # squadre e kayak cross esclusi qui
        genere = "Men" if nome_spec.startswith("Men") else "Women"
        tabelle = {}
        for _, destra, cod_tab in turni:
            turno = re.sub(r"\s*-\s*\d+$", "", pulisci(destra))    # "Final - 1" -> "Final"
            tabelle[turno] = leggi_tabella(g["id"], cod_tab, sesso)
        risultato[(genere, barca.group(1))] = tabelle
    return risultato


def leggi_tabella(id_gara, cod_tab, sesso):
    """Tabella di un turno: Rank | Name (bandiera + numero ICF) | Penalties | Result | Difference."""
    html = chiama_icf(f"ZZR073S_{id_gara}SL{cod_tab}ENG_top=0_sex={sesso}")
    righe = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S):
        if "<th" in tr:
            continue
        celle = re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)
        if len(celle) < 4:
            continue
        noc = re.search(r"img/flags/([A-Z]{3})\.gif", celle[1])
        num = re.search(r"number=(\d+)", celle[1])
        risultato = pulisci(celle[3])
        righe.append({"rank": pulisci(celle[0]), "nome": pulisci(celle[1]), "noc": noc.group(1) if noc else "",
                      "id_icf": num.group(1) if num else "", "penalita": pulisci(celle[2]).strip("()+ "),
                      "risultato": risultato,
                      "stato": risultato if re.fullmatch(r"[A-Z]{2,4}", risultato) else ""})
    return righe


# ====================================================================== PDF SIWIDATA
def url_pdf(g, codice, report, turno=None):
    nome = f"{codice}{'-' * 16}{turno}--@{report}.pdf" if turno else f"{codice}{'-' * 28}@{report}.pdf"
    return BASE_PDF.format(anno=g["al"][:4], id=g["num"]) + requests.utils.quote(nome, safe="@-")


def scarica_pdf(url):
    """Byte del PDF, oppure None se non esiste (404)."""
    for tentativo in range(1, 4):
        try:
            time.sleep(PAUSA)
            richieste["pdf"] += 1
            r = requests.get(url, timeout=60, headers={"User-Agent": INTESTAZIONI_ICF["User-Agent"]})
            if r.status_code == 404:
                return None
            if r.status_code == 200 and r.content[:4] == b"%PDF":
                return r.content
            errore = f"PDF {r.status_code}"
        except requests.RequestException as e:
            errore = f"PDF errore di rete: {e}"
        time.sleep(3 * tentativo)
    errori_sito.append(f"{errore} · {url[-70:]}")
    return None


def righe_pdf(dati):
    righe = []
    with pdfplumber.open(io.BytesIO(dati)) as pdf:
        for p in pdf.pages:
            righe.extend((p.extract_text() or "").splitlines())
    return righe


SEZIONI = {"FINAL", "SMALL FINAL", "SEMIFINAL", "QUARTERFINAL", "HEATS", "QUALIFICATION PHASE", "TIME TRIAL"}
NOME = r"(.*?[a-z]\S*)"                    # il nome finisce con una parola con minuscole (il nome di battesimo)
RX_FR = re.compile(r"^(\d+)\s+" + NOME + r"\s+([A-Z]{3})(?:\s+(.*))?$")
RX_FR_DNS = re.compile(r"^" + NOME + r"\s+([A-Z]{3})\s+([A-Z]{1,3}\d*)\s*\((DNS|DNF|DSQ)\)\s*(.*)$")
RX_RESTO = re.compile(r"^(?P<cod>[A-Z]{1,3}\d*)\s*(?:\((?P<pos>[^)]+)\))?\s*"
                      r"(?:(?P<ttrank>\d+)\s+(?=\d+\.\d))?(?P<tempo>\d+\.\d+)?\s*(?P<dist>\+\d+\.\d+)?\s*(?P<note>.*)$")
RX_K1 = re.compile(r"^(\d+)\s+(\d+)\s+" + NOME + r"\s+([A-Z]{3})\s+(.*)$")
RX_QUAL = re.compile(r"^(\d+)\s+(\d+)\s+" + NOME + r"\s+([A-Z]{3})\s+(\d+\.\d+)\s*(\+\d+\.\d+)?\s*(.*)$")


def leggi_final_results_kx(righe):
    """Classifica completa del kayak cross (report C74X), comprese le righe DNS senza posizione (C13)."""
    out, sezione = [], ""
    for r in righe:
        r = r.strip()
        if r.upper() in SEZIONI:
            sezione = r.upper()
            continue
        m = RX_FR.match(r)
        if m:
            rank, nome, noc, resto = m.group(1), m.group(2), m.group(3), (m.group(4) or "").strip()
        else:
            m = RX_FR_DNS.match(r)                    # «DE GENNARO Giovanni ITA TT (DNS) DNS»
            if not m:
                continue
            rank, nome, noc = "", m.group(1), m.group(2)
            resto = f"{m.group(3)} ({m.group(4)}) {m.group(5)}".strip()
        x = {"sezione": sezione, "rank": rank, "nome": nome, "noc": noc, "resto": resto,
             "cod": "", "pos": "", "tt_rank": "", "tt_tempo": "", "note": ""}
        if re.fullmatch(r"\d+(\s*\(\w+\))?", resto):             # finale/finalina: «1» o «4 (RAL)»
            x["cod"], x["pos"] = sezione, resto
        else:
            mr = RX_RESTO.match(resto)
            if mr:
                x.update(cod=mr.group("cod") or "", pos=mr.group("pos") or "", tt_rank=mr.group("ttrank") or "",
                         tt_tempo=mr.group("tempo") or "", note=(mr.group("note") or "").strip())
        out.append(x)
    return out


def leggi_final_results_k1(righe):
    """Classifica completa K1/C1 (report C74C): serve solo per il «Piazzamento finale»."""
    out = []
    for r in righe:
        m = RX_K1.match(r.strip())
        if m:
            out.append({"rank": m.group(1), "nome": m.group(3), "noc": m.group(4)})
    return out


def leggi_qual(righe):
    """Time trial (report C73X1): posizione, pettorale, tempo, note."""
    out = {}
    for r in righe:
        m = RX_QUAL.match(r.strip())
        if m:
            out[(m.group(3), m.group(4))] = {"rank": m.group(1), "pettorale": m.group(2),
                                             "tempo": m.group(5),
                                             # «H» = passa alle batterie: non è una nota
                                             "note": re.sub(r"^H\b\s*", "", m.group(7).strip())}
    return out


def stato_da(testo):
    m = re.search(r"\b(DNS|DNF|DSQ|RAL)\b", testo or "")
    return m.group(1) if m else ""


# ====================================================================== COSTRUZIONE DELLE RIGHE
def riga_base(g, genere, spec, turno, batteria, atleta, noc, id_icf):
    torneo = re.sub(r"\s+", " ", g["nome"].replace(",", " ")).strip()
    turno_txt = f"{turno} {batteria}" if batteria else turno
    soggetto = id_icf or f"{senza_accenti(atleta).upper()}|{noc}"
    return {
        "Riga": f"{atleta} · {spec} · {turno_txt} · {torneo}", "Atleta": atleta, "NOC": noc, "ID ICF": id_icf,
        "Gender": genere, "Specialità": spec, "Turno": turno, "Batteria": batteria, "Posizione": None,
        "Stato": "", "Tempo": None, "Penalità": None, "Note": "", "Pettorale": None, "Corsia": "",
        "Piazzamento finale": None, "Partenti": None, "Torneo": torneo, "Livello": g["livello"],
        "Data": g["al"], "Fonte": "",
        "ID univoco": f"ICF|{g['num']}|{spec}|{genere}|{turno_txt}|{soggetto}",
    }


def righe_k1c1(g, tabelle, pdf_classifiche):
    """Una riga per atleta e per turno (Heats, Semifinal, Final) di K1 e C1."""
    out = []
    for (genere, spec), turni in tabelle.items():
        partenti = len(turni.get("Heats", []))
        fonte = url_pdf(g, f"CSL{genere[0]}{'K1' if spec == 'K1' else 'C1'}", "Final Results")
        piazz_pdf = pdf_classifiche.get((genere, spec), {})
        # piazzamento di riserva se il PDF manca: finale, poi semifinale, poi batterie
        riserva = {}
        for turno in ("Heats", "Semifinal", "Final"):
            for r in turni.get(turno, []):
                if r["rank"].isdigit():
                    riserva[chiave(r["nome"], r["noc"], genere)] = int(r["rank"])
        for turno in ("Heats", "Semifinal", "Final"):
            for r in turni.get(turno, []):
                atleta = nome_standard(r["nome"])
                x = riga_base(g, genere, spec, turno, None, atleta, r["noc"], r["id_icf"])
                k = chiave(r["nome"], r["noc"], genere)
                x.update({
                    "Posizione": intero_o_none(r["rank"]), "Stato": r["stato"],
                    "Tempo": None if r["stato"] else numero_o_none(r["risultato"]),
                    # infoicf lascia vuota la casella quando le penalità sono zero
                    "Penalità": numero_o_none(r["penalita"]) if r["penalita"] else (0 if not r["stato"] else None),
                    "Partenti": partenti, "Fonte": fonte,
                    "Piazzamento finale": piazz_pdf.get(k, riserva.get(k)),
                    "_piazz_da_pdf": k in piazz_pdf,
                })
                out.append(x)
    return out


def righe_kayak_cross(g, genere, indice_icf, controlli):
    """Righe del kayak cross di una gara e un genere: Time Trial, Repechage, gare del tabellone."""
    codice = f"CSL{genere[0]}X1"
    fonte = url_pdf(g, codice, "Final Results")
    dati = scarica_pdf(fonte)
    if dati is None:
        controlli["kx_senza_pdf"].append(f"{g['nome']} {genere}")
        return []
    classifica = leggi_final_results_kx(righe_pdf(dati))
    partenti = len(classifica)
    dati_q = scarica_pdf(url_pdf(g, codice, "Results", "QUAL000100"))
    qual = leggi_qual(righe_pdf(dati_q)) if dati_q else {}
    if not dati_q:
        controlli["senza_qual"].append(f"{g['nome']} {genere}")

    # chi è chi: nome completo, NOC, numero ICF, piazzamento
    persone = {}
    for c in classifica:
        k = chiave(c["nome"], c["noc"], genere)
        id_icf = indice_icf.get(k, "")
        controlli["kx_abbinati" if id_icf else "kx_non_abbinati"] += 1
        persone[k] = {"nome": c["nome"], "noc": c["noc"], "id_icf": id_icf,
                      "piazz": intero_o_none(c["rank"])}

    out = []
    for c in classifica:
        k = chiave(c["nome"], c["noc"], genere)
        p = persone[k]
        q = qual.get((c["nome"], c["noc"]), {})
        # --- Time Trial (tutti)
        x = riga_base(g, genere, "Kayak Cross", "Time Trial", None, c["nome"], c["noc"], p["id_icf"])
        tt_pos = q.get("rank") or c["tt_rank"] or (c["pos"] if c["cod"] == "TT" and c["pos"].isdigit() else "")
        note = q.get("note") or c["note"]
        x.update({"Posizione": intero_o_none(tt_pos), "Tempo": numero_o_none(q.get("tempo") or c["tt_tempo"]),
                  "Note": note, "Stato": stato_da(c["resto"]) if c["cod"] == "TT" else "",
                  "Pettorale": intero_o_none(q.get("pettorale")), "Piazzamento finale": p["piazz"],
                  "Partenti": partenti, "Fonte": fonte})
        out.append(x)
        # --- Repechage: solo gli eliminati, posizione «RE (3)/(4)» (decisione D8)
        if c["cod"] == "RE":
            x = riga_base(g, genere, "Kayak Cross", "Repechage", None, c["nome"], c["noc"], p["id_icf"])
            x.update({"Posizione": intero_o_none(c["pos"]), "Stato": stato_da(c["pos"] + " " + c["note"]),
                      "Note": c["note"], "Piazzamento finale": p["piazz"], "Partenti": partenti, "Fonte": fonte})
            out.append(x)

    # --- gare a eliminazione dal tabellone
    url_br = url_pdf(g, codice, "Bracket32")
    dati_b = scarica_pdf(url_br)
    if dati_b is None:
        controlli["senza_bracket"].append(f"{g['nome']} {genere}")
        return out
    gare_br = lettore_bracket.leggi_bracket(dati_b)
    controlli["gare_tabellone"] += len(gare_br)
    for corsa in gare_br:
        if len(corsa["righe"]) not in (2, 3, 4):
            controlli["gare_strane"].append(f"{g['nome']} {genere} {corsa['gara']} ({len(corsa['righe'])} atleti)")
        tipo, _, n = corsa["gara"].rpartition(" ")
        turno, batteria = (tipo, int(n)) if n.isdigit() else (corsa["gara"], None)
        for r in corsa["righe"]:
            k = chiave(r["nome"], r["noc"], genere)
            p = persone.get(k)
            if p is None:
                controlli["tabellone_senza_classifica"].append(f"{r['nome']} {r['noc']} ({g['nome'][:35]})")
                p = {"nome": r["nome"], "noc": r["noc"], "id_icf": indice_icf.get(k, ""), "piazz": None}
            x = riga_base(g, genere, "Kayak Cross", turno, batteria, p["nome"], p["noc"], p["id_icf"])
            x.update({"Posizione": intero_o_none(r["pos"]), "Stato": stato_da(r["note"]), "Note": r["note"],
                      "Pettorale": intero_o_none(r["pettorale"]), "Corsia": r["corsia"],
                      "Piazzamento finale": p["piazz"], "Partenti": partenti, "Fonte": url_br})
            out.append(x)
        # controllo: il vincitore della finale del tabellone è il 1° della classifica
        if corsa["gara"] == "Final" and corsa["righe"]:
            primo = persone.get(chiave(corsa["righe"][0]["nome"], corsa["righe"][0]["noc"], genere), {})
            if primo.get("piazz") != 1:
                controlli["finali_diverse"].append(f"{g['nome']} {genere}")
    return out


# ====================================================================== NOTION
def notion(metodo, percorso, **kwargs):
    """Chiamata all'API di Notion; riprova se Notion è occupato (429) o in errore (5xx)."""
    r = None
    for tentativo in range(5):
        r = requests.request(metodo, "https://api.notion.com/v1" + percorso,
                             headers=NOTION_HEADERS, timeout=60, **kwargs)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(float(r.headers.get("Retry-After", 2)) + tentativo)
            continue
        break
    if r.status_code == 404:
        raise RuntimeError("Notion non trova il database: aprilo, ••• → Connessioni, "
                           "aggiungi la connessione «Agente Squash».")
    if not r.ok:
        raise RuntimeError(f"Notion ha risposto {r.status_code}: {r.text[:400]}")
    return r.json()


def controlla_colonne():
    props = notion("GET", f"/databases/{DATABASE_ID}")["properties"]
    mancanti = [c for c in COLONNE.values() if c not in props]
    if mancanti:
        sys.exit("ERRORE: nel database non trovo le colonne: " + ", ".join(mancanti)
                 + ". Colonne presenti: " + ", ".join(props))


LIMITE_NOTION = 10000   # una ricerca dell'API restituisce al massimo 10.000 righe (regola 11 del README)


def id_gia_in_notion():
    """Tutti gli «ID univoco» già scritti: lettura divisa per Livello × Gender × Specialità
    (18 ricerche) più una per le righe senza Livello."""
    gia, filtri = set(), []
    for livello in LIVELLI.values():
        for genere in GENERI:
            for spec in SPECIALITA:
                filtri.append({"and": [{"property": COLONNE["livello"], "select": {"equals": livello}},
                                       {"property": COLONNE["gender"], "select": {"equals": genere}},
                                       {"property": COLONNE["specialita"], "select": {"equals": spec}}]})
    filtri.append({"property": COLONNE["livello"], "select": {"is_empty": True}})
    for filtro in filtri:
        n, cursore = 0, None
        while True:
            corpo = {"page_size": 100, "filter": filtro}
            if cursore:
                corpo["start_cursor"] = cursore
            dati = notion("POST", f"/databases/{DATABASE_ID}/query", json=corpo)
            for pagina in dati["results"]:
                parti = (pagina["properties"].get(COLONNE["uid"]) or {}).get("rich_text") or []
                uid = "".join(x.get("plain_text", "") for x in parti)
                if uid:
                    gia.add(uid)
                n += 1
            if not dati.get("has_more"):
                break
            cursore = dati["next_cursor"]
        if n >= LIMITE_NOTION:
            sys.exit(f"ERRORE: una lettura ha {n} righe, il limite di Notion. Va divisa ancora.")
    return gia


def testo(v):
    return {"rich_text": [{"text": {"content": str(v)[:2000]}}] if v else []}


def scelta(v):
    return {"select": {"name": str(v).replace(",", " ")[:100]} if v else None}


def numero(v):
    return {"number": v if v is not None else None}


def crea_riga(r):
    """Scrive una riga nuova (non modifica e non cancella mai righe esistenti)."""
    C = COLONNE
    props = {
        C["titolo"]: {"title": [{"text": {"content": r["Riga"][:2000]}}]},
        C["atleta"]: testo(r["Atleta"]), C["noc"]: testo(r["NOC"]), C["id_icf"]: testo(r["ID ICF"]),
        C["gender"]: scelta(r["Gender"]), C["specialita"]: scelta(r["Specialità"]),
        C["turno"]: scelta(r["Turno"]), C["batteria"]: numero(r["Batteria"]),
        C["posizione"]: numero(r["Posizione"]), C["stato"]: scelta(r["Stato"]),
        C["tempo"]: numero(r["Tempo"]), C["penalita"]: numero(r["Penalità"]), C["note"]: testo(r["Note"]),
        C["pettorale"]: numero(r["Pettorale"]), C["corsia"]: scelta(r["Corsia"]),
        C["piazzamento"]: numero(r["Piazzamento finale"]), C["partenti"]: numero(r["Partenti"]),
        C["torneo"]: scelta(r["Torneo"]), C["livello"]: scelta(r["Livello"]),
        C["data"]: {"date": {"start": r["Data"]} if r["Data"] else None},
        C["fonte"]: {"url": r["Fonte"] or None}, C["uid"]: testo(r["ID univoco"]),
    }
    notion("POST", "/pages", json={"parent": {"database_id": DATABASE_ID}, "properties": props})


# ====================================================================== GIRO COMPLETO
COLONNE_CSV = ["ID univoco", "Torneo", "Livello", "Data", "Gender", "Specialità", "Turno", "Batteria",
               "Posizione", "Stato", "Atleta", "NOC", "ID ICF", "Tempo", "Penalità", "Note", "Pettorale",
               "Corsia", "Piazzamento finale", "Partenti", "Fonte", "Esito"]


def main():
    log(f"Agente Canoe Slalom {VERSIONE} · {datetime.now(timezone.utc):%d/%m/%Y %H:%M} UTC · "
        f"{'PROVA (non scrive su Notion)' if DRY_RUN else 'LANCIO VERO'} · dal {DATA_INIZIO}"
        + (f" · solo gara «{SOLO_GARA}»" if SOLO_GARA else ""))
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", DATA_INIZIO):
        sys.exit(f"ERRORE: DATA_INIZIO deve essere AAAA-MM-GG (ho ricevuto «{DATA_INIZIO}»).")

    # 1. Notion: controllo colonne e ID già scritti
    gia = set()
    if not DRY_RUN and (not NOTION_TOKEN or not DATABASE_ID):
        sys.exit("ERRORE: mancano NOTION_TOKEN o NOTION_DATABASE_ID (Secrets del repository).")
    if NOTION_TOKEN and DATABASE_ID:
        controlla_colonne()
        gia = id_gia_in_notion()
        log(f"Righe già in Notion: {len(gia):,}")
    else:
        log("Notion non letto (prova senza Secrets): tutte le righe risultano nuove.")

    # 2. Elenco delle gare
    chiama_icf("ZZS100R_@@@@@@@@@@@@@@@@@@@@@ENG")       # pagina iniziale: cookie di sessione
    gare = elenco_gare()
    log(f"Gare da leggere: {len(gare)}")
    if not gare:
        log("Nessuna gara scelta: controlla DATA_INIZIO e SOLO_GARA.")

    # 3. Primo giro: K1/C1 di tutte le gare (servono anche per l'indice dei numeri ICF, decisione D7)
    tabelle_per_gara, indice_tmp = {}, defaultdict(set)
    for g in gare:
        tabelle_per_gara[g["id"]] = tabelle_k1c1(g)
        for (genere, _), turni in tabelle_per_gara[g["id"]].items():
            for righe in turni.values():
                for r in righe:
                    if r["id_icf"]:
                        indice_tmp[chiave(r["nome"], r["noc"], genere)].add(r["id_icf"])
    indice_icf = {k: next(iter(v)) for k, v in indice_tmp.items() if len(v) == 1}
    log(f"Indice dei numeri ICF: {len(indice_icf):,} atleti (chiavi ambigue scartate: "
        f"{sum(1 for v in indice_tmp.values() if len(v) > 1)})\n")

    # 4. Secondo giro: righe complete gara per gara e scrittura
    controlli = defaultdict(list)
    controlli["kx_abbinati"] = 0
    controlli["kx_non_abbinati"] = 0
    controlli["gare_tabellone"] = 0
    tutte, visti = [], Counter()
    scritte, errori_notion, fermato = 0, 0, False
    for g in gare:
        if minuti() > TEMPO_MAX_MINUTI:
            log(f"\n⏱ Limite di {TEMPO_MAX_MINUTI:.0f} minuti: mi fermo, il prossimo lancio riprende da qui.")
            fermato = True
            break
        # piazzamento finale K1/C1 dal PDF ufficiale
        pdf_classifiche = {}
        for (genere, spec) in tabelle_per_gara[g["id"]]:
            dati = scarica_pdf(url_pdf(g, f"CSL{genere[0]}{spec}", "Final Results"))
            if dati:
                pdf_classifiche[(genere, spec)] = {chiave(x["nome"], x["noc"], genere): int(x["rank"])
                                                   for x in leggi_final_results_k1(righe_pdf(dati))}
            else:
                controlli["k1c1_senza_pdf"].append(f"{g['nome']} {genere} {spec}")
        righe = righe_k1c1(g, tabelle_per_gara[g["id"]], pdf_classifiche)
        for genere in GENERI:
            righe += righe_kayak_cross(g, genere, indice_icf, controlli)

        nuove = 0
        for r in righe:
            visti[r["ID univoco"]] += 1
            if visti[r["ID univoco"]] > 1:
                r["Esito"] = "ripetuta nel lancio (non scritta)"
            elif r["ID univoco"] in gia:
                r["Esito"] = "già in Notion"
            else:
                r["Esito"] = "nuova"
                nuove += 1
                if not DRY_RUN:
                    try:
                        crea_riga(r)
                        scritte += 1
                        r["Esito"] = "scritta"
                        time.sleep(PAUSA_NOTION)
                    except RuntimeError as e:
                        errori_notion += 1
                        r["Esito"] = f"ERRORE: {e}"[:200]
                        log(f"      Errore Notion: {e}")
        tutte.extend(righe)
        conta = Counter(r["Specialità"] for r in righe)
        vinc = []
        for genere in GENERI:
            for spec in SPECIALITA:
                w = next((r["Atleta"] for r in righe if r["Gender"] == genere and r["Specialità"] == spec
                          and r["Piazzamento finale"] == 1), None)
                if w:
                    vinc.append(f"{spec} {genere[0]} {w}")
        log(f"· {g['al']} {g['nome']} [{g['tipo']}] · K1 {conta['K1']} · C1 {conta['C1']} · "
            f"kayak cross {conta['Kayak Cross']} · nuove {nuove}")
        log(f"    vincitori: {' · '.join(vinc) or '—'}")

    # 5. Rapporto
    with open(CARTELLA / "prova_canoe.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLONNE_CSV, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(tutte)
    ripetuti = sum(1 for v in visti.values() if v > 1)
    stati = Counter(r["Stato"] for r in tutte if r["Stato"])
    log("\n" + "=" * 70)
    log(f"Gare lette: {len(gare)} · righe: {len(tutte):,} · nuove: "
        f"{sum(1 for r in tutte if r['Esito'] in ('nuova', 'scritta')):,} · scritte: {scritte:,} · "
        f"errori Notion: {errori_notion}")
    log("Per specialità e turno:")
    for spec in SPECIALITA:
        c = Counter(r["Turno"] for r in tutte if r["Specialità"] == spec)
        log(f"  {spec}: " + " · ".join(f"{k} {v:,}" for k, v in c.most_common()))
    log(f"Uomini {sum(1 for r in tutte if r['Gender'] == 'Men'):,} · donne {sum(1 for r in tutte if r['Gender'] == 'Women'):,}")
    log("Stati: " + (" · ".join(f"{k} {v}" for k, v in stati.most_common()) or "nessuno"))
    nuovi_stati = sorted(s for s in stati if s not in STATI_NOTI)
    if nuovi_stati:
        log(f"  ⚠ stati mai visti prima: {', '.join(nuovi_stati)} (Notion crea l'opzione da solo)")
    k1c1 = [r for r in tutte if r["Specialità"] != "Kayak Cross"]
    log(f"K1/C1: piazzamento finale dal PDF {sum(1 for r in k1c1 if r.get('_piazz_da_pdf')):,} su {len(k1c1):,}"
        f" · senza PDF: {len(controlli['k1c1_senza_pdf'])}")
    tot_kx = controlli["kx_abbinati"] + controlli["kx_non_abbinati"]
    log(f"Kayak cross: atleti con numero ICF {controlli['kx_abbinati']:,} su {tot_kx:,} · "
        f"gare del tabellone {controlli['gare_tabellone']}")
    for nome_c, titolo in (("kx_senza_pdf", "senza Final Results"), ("senza_bracket", "senza Bracket32"),
                           ("senza_qual", "senza PDF del time trial (posizioni TT dalla classifica)"),
                           ("gare_strane", "gare del tabellone con un numero strano di atleti"),
                           ("finali_diverse", "vincitore del tabellone diverso dal 1° della classifica"),
                           ("tabellone_senza_classifica", "atleti del tabellone non trovati nella classifica")):
        elenco = controlli[nome_c]
        log(f"  {titolo}: {len(elenco)}")
        for e in elenco[:15]:
            log(f"     - {e}")
    log(f"ID univoci ripetuti nel lancio: {ripetuti} (deve essere 0)")
    italiani = [r for r in tutte if r["NOC"] == "ITA" and r["Turno"] in ("Final", "Small Final")]
    log(f"Italiani in finale (K1/C1) o in finale/finalina (kayak cross): {len(italiani)}")
    for r in sorted(italiani, key=lambda x: (x["Piazzamento finale"] or 99, x["Data"]))[:15]:
        log(f"  {r['Piazzamento finale'] or r['Stato']}° · {r['Atleta']} · {r['Specialità']} {r['Gender']} · {r['Torneo']}")
    log(f"Richieste: infoicf {richieste['infoicf']} · PDF {richieste['pdf']} · errori dei siti: {len(errori_sito)}")
    for e in errori_sito[:20]:
        log(f"  ✗ {e}")
    log(f"Durata: {minuti():.1f} minuti" + (" (fermato per il limite di tempo)" if fermato else ""))
    with open(CARTELLA / "rapporto_canoe.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(righe_rapporto) + "\n")
    if errori_notion or (errori_sito and not tutte):
        sys.exit(1)       # lancio «rosso» su GitHub: c'è qualcosa da guardare nel rapporto


if __name__ == "__main__":
    main()
