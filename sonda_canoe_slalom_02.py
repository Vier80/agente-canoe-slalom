# -*- coding: utf-8 -*-
"""
sonda_canoe_slalom_02.py · versione 0.2 (09/12/2026)
Progetto LA28 · Canoa slalom · sessione 1d (verifica dei PDF Siwidata da GitHub)

COSA FA (in breve)
------------------
La sonda 0.1 ha verificato K1 e C1 sul sito infoicf. Il kayak cross però lì
non ha risultati: si trova nei PDF ufficiali del cronometraggio Siwidata,
a indirizzi fissi del tipo

  https://123result.blob.core.windows.net/canoe/CS_<anno>/siwidata/<id>/
        CSLMX1----------------------------@Final%20Results.pdf

Questa sonda, per ogni gara senior 2025-2026 (Coppa, Mondiali, Europei):
  1. prende l'elenco delle gare da infoicf (funzioni della sonda 0.1);
  2. legge da infoicf tutte le righe K1/C1 (servono per il confronto e
     per abbinare gli atleti del kayak cross al numero ICF);
  3. scarica i PDF del KAYAK CROSS: "Final Results" (classifica completa)
     e "Bracket32" (le singole gare a eliminazione) e li legge;
  4. prova anche altri nomi di PDF (Bracket16, Bracket64, Race Analysis
     e, solo per 2 gare, i PDF per turno "…HEAT000100--@Results.pdf" ecc.)
     per capire dove stanno Round 1 e Repechage;
  5. scarica i PDF "Final Results" di K1 e C1 e li confronta con infoicf;
  6. scrive il rapporto e alcuni CSV.

NON usa segreti e NON scrive in Notion.
Lanci:  GitHub → Actions → "Sonda Canoe Slalom 0.2" → Run workflow
        oppure sul computer: python sonda_canoe_slalom_02.py --anni 2025,2026
Serve il file sonda_canoe_slalom.py (0.1) nella stessa cartella.
"""

import argparse
import csv
import io
import os
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime

import requests
import pdfplumber

import sonda_canoe_slalom as s01     # funzioni di infoicf della sonda 0.1

# ---------------------------------------------------------------------------
# 1. COSTANTI
# ---------------------------------------------------------------------------

BASE_PDF = "https://123result.blob.core.windows.net/canoe/CS_{anno}/siwidata/{id}/"
TRATTINI = "-" * 28                      # 28 trattini dopo il codice specialità

# Codici Siwidata delle specialità: M/W = uomini/donne; K1, C1, X1 = kayak cross
CODICI = {
    "CSLMK1": ("Men", "K1"), "CSLWK1": ("Women", "K1"),
    "CSLMC1": ("Men", "C1"), "CSLWC1": ("Women", "C1"),
    "CSLMX1": ("Men", "Kayak Cross"), "CSLWX1": ("Women", "Kayak Cross"),
}

# Nomi di PDF da provare per il kayak cross (solo per sapere quali esistono)
REPORT_KX = ["Final Results", "Bracket32", "Bracket16", "Bracket64", "Race Analysis"]

# PDF "per turno" (modello visto nei link di Wikipedia per il K1:
# CSLWK1 + 16 trattini + HEAT000100 + "--@Results.pdf"); si provano solo
# per le prime 2 gare con kayak cross, per non fare troppe richieste
TURNI_DA_PROVARE = ["HEAT000100", "QUAL000100", "TT--000100", "RND1000100",
                    "REP-000100", "QFNL000100", "SFNL000100", "FNL-000100"]

PAUSA = 1.0
CARTELLA = "pagine"

sessione_pdf = requests.Session()
sessione_pdf.headers.update({"User-Agent": s01.INTESTAZIONI["User-Agent"]})
contatori = Counter()


# ---------------------------------------------------------------------------
# 2. SCARICAMENTO E LETTURA DEI PDF
# ---------------------------------------------------------------------------

def url_pdf(anno, id_gara, codice, report, turno=None):
    """Costruisce l'indirizzo del PDF. id_gara senza gli zeri iniziali."""
    if turno:
        nome = f"{codice}{'-' * 16}{turno}--@{report}.pdf"
    else:
        nome = f"{codice}{TRATTINI}@{report}.pdf"
    return BASE_PDF.format(anno=anno, id=int(id_gara)) + requests.utils.quote(nome, safe="@-")


def scarica_pdf(url):
    """Scarica un PDF. Restituisce i byte, oppure None se non esiste (404)
    o se la risposta non è un PDF."""
    for tentativo in range(1, 4):
        try:
            time.sleep(PAUSA)
            contatori["richieste_pdf"] += 1
            r = sessione_pdf.get(url, timeout=60)
            if r.status_code == 404:
                contatori["pdf_assenti"] += 1
                return None
            if r.status_code == 200 and r.content[:4] == b"%PDF":
                contatori["pdf_scaricati"] += 1
                return r.content
            print(f"   ! risposta {r.status_code} (tentativo {tentativo}) {url}")
            contatori[f"pdf_http_{r.status_code}"] += 1
        except requests.RequestException as e:
            contatori["errori_rete_pdf"] += 1
            print(f"   ! errore di rete (tentativo {tentativo}): {e}")
        time.sleep(3 * tentativo)
    contatori["pdf_falliti"] += 1
    return None


def testo_pdf(dati):
    """Testo di tutte le pagine (riga per riga)."""
    righe = []
    with pdfplumber.open(io.BytesIO(dati)) as pdf:
        for pagina in pdf.pages:
            righe.extend((pagina.extract_text() or "").splitlines())
    return righe


def testo_pdf_a_colonne(dati):
    """Il tabellone (Bracket) ha più colonne affiancate: Heats, Quarti,
    Semifinali, Finale. Per non mescolarle, si cerca la posizione
    orizzontale dei titoli delle gare e si legge ogni colonna da sola."""
    righe = []
    with pdfplumber.open(io.BytesIO(dati)) as pdf:
        for pagina in pdf.pages:
            parole = pagina.extract_words()
            xs = sorted(w["x0"] for w in parole
                        if re.fullmatch(r"Heat|Quarterfinal|Semifinal|Repechage|Race|Round", w["text"]))
            # raggruppa le x vicine (stessa colonna)
            colonne = []
            for x in xs:
                if not colonne or x - colonne[-1] > 60:
                    colonne.append(x)
            if len(colonne) <= 1:
                righe.extend((pagina.extract_text() or "").splitlines())
                continue
            limiti = [max(0, c - 8) for c in colonne] + [pagina.width]
            # la colonna della Finale sta di solito a destra dei semifinali:
            # l'ultima striscia arriva fino al bordo della pagina
            for i in range(len(colonne)):
                riquadro = (limiti[i], 0, limiti[i + 1], pagina.height)
                pezzo = pagina.crop(riquadro).extract_text() or ""
                righe.extend(pezzo.splitlines())
    return righe


def salva_testo(nome, righe):
    os.makedirs(CARTELLA, exist_ok=True)
    with open(os.path.join(CARTELLA, nome), "w", encoding="utf-8") as f:
        f.write("\n".join(righe))


# ---------------------------------------------------------------------------
# 3. LETTURA DELLE RIGHE DEI PDF
# ---------------------------------------------------------------------------

SEZIONI = {"FINAL", "SMALL FINAL", "SEMIFINAL", "QUARTERFINAL", "HEATS",
           "QUALIFICATION PHASE", "REPECHAGE", "ROUND 1", "TIME TRIAL"}

# Nome: termina con una parola che contiene minuscole (il nome di battesimo),
# poi il NOC di 3 lettere maiuscole
RX_KX = re.compile(r"^(\d+)\s+(.*?[a-z]\S*)\s+([A-Z]{3})(?:\s+(.*))?$")
RX_K1 = re.compile(r"^(\d+)\s+(\d+)\s+(.*?[a-z]\S*)\s+([A-Z]{3})\s+(.*)$")
RX_K1_NC = re.compile(r"^(\d+)\s+(.*?[a-z]\S*)\s+([A-Z]{3})\s+(DNS|DNF|DSQ|DQB|RAL)\b(.*)$")
RX_RESTO_KX = re.compile(
    r"^(?P<cod>[A-Z]{1,3}\d*)\s*(?:\((?P<pos>[^)]+)\))?\s*"
    r"(?:(?P<ttrank>\d+)\s+(?=\d+\.\d))?(?P<tempo>\d+\.\d+)?\s*(?P<dist>\+\d+\.\d+)?")


def leggi_final_results_kx(righe):
    """Classifica completa del kayak cross (report C74X)."""
    out, sezione = [], ""
    for r in righe:
        r = r.strip()
        if r.upper() in SEZIONI:
            sezione = r.upper()
            continue
        m = RX_KX.match(r)
        if not m:
            continue
        rank, nome, noc, resto = m.group(1), m.group(2), m.group(3), (m.group(4) or "").strip()
        riga = {"sezione": sezione, "rank": rank, "nome": nome, "noc": noc, "resto": resto,
                "turno_eliminazione": "", "pos_gara": "", "tt_rank": "", "tt_tempo": "", "distacco": ""}
        if re.fullmatch(r"\d+(\s*\(\w+\))?", resto):          # finale / finalina: "1" o "4 (RAL)"
            riga["pos_gara"] = resto
            riga["turno_eliminazione"] = sezione
        else:
            mr = RX_RESTO_KX.match(resto)
            if mr:
                riga["turno_eliminazione"] = mr.group("cod") or ""
                riga["pos_gara"] = mr.group("pos") or ""
                riga["tt_rank"] = mr.group("ttrank") or ""
                riga["tt_tempo"] = mr.group("tempo") or ""
                riga["distacco"] = mr.group("dist") or ""
        out.append(riga)
    return out


def leggi_final_results_k1(righe):
    """Classifica completa di K1/C1 (report C74C): Rank Bib Name Ctry
    Time Penalty Total Behind."""
    out, sezione = [], ""
    for r in righe:
        r = r.strip()
        if r.upper() in SEZIONI:
            sezione = r.upper()
            continue
        m = RX_K1.match(r)
        if m:
            out.append({"sezione": sezione, "rank": m.group(1), "pettorale": m.group(2),
                        "nome": m.group(3), "noc": m.group(4), "resto": m.group(5)})
            continue
        m = RX_K1_NC.match(r)
        if m:
            out.append({"sezione": sezione, "rank": "", "pettorale": m.group(1),
                        "nome": m.group(2), "noc": m.group(3), "resto": m.group(4) + m.group(5)})
    return out


RX_TITOLO = re.compile(r"^(Small Final|Final|Semifinal|Quarterfinal|Heat|Repechage|Round 1 Race|Race)"
                       r"(?:\s+(\d+)(?![\d:]))?")
RX_RIGA_BR = re.compile(r"^(?:([1-4])\s+)?(\d+)\s+([RGBYW])\s+(.+?[A-Z]\.)\s+([A-Z]{3})(?:\s+(.*))?$")


def leggi_bracket(righe):
    """Singole gare a eliminazione: titolo ("Heat 3 13:08") e righe
    "1 12 G GRIGAR J. SVK [note]"."""
    gare, attuale = [], None
    for r in righe:
        r = r.strip()
        t = RX_TITOLO.match(r)
        if t and not RX_RIGA_BR.match(r):
            attuale = {"gara": (t.group(1) + (" " + t.group(2) if t.group(2) else "")).strip(),
                       "righe": []}
            gare.append(attuale)
            # una riga può contenere anche un pezzo dopo il titolo: si ignora
            continue
        m = RX_RIGA_BR.match(r)
        if m and attuale is not None:
            attuale["righe"].append({"pos": m.group(1) or "", "pettorale": m.group(2),
                                     "corsia": m.group(3), "nome": m.group(4),
                                     "noc": m.group(5), "note": (m.group(6) or "").strip()})
    return [g for g in gare if g["righe"]]


# ---------------------------------------------------------------------------
# 4. ABBINAMENTO NOMI → NUMERO ICF
# ---------------------------------------------------------------------------

def senza_accenti(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def chiave_da_pdf(nome, noc):
    """PDF: "DE GENNARO Giovanni" o "DE GENNARO G." → "DE GENNARO|ITA|G"."""
    parti = senza_accenti(nome).replace(".", "").split()
    cognome = [p for p in parti if p.isupper() and len(p) > 1]
    nome_b = [p for p in parti if not (p.isupper() and len(p) > 1)]
    iniziale = nome_b[0][0].upper() if nome_b else ""
    return f"{' '.join(cognome)}|{noc}|{iniziale}"


def chiave_da_infoicf(nome, noc):
    """infoicf: "Giovanni DE GENNARO" → "DE GENNARO|ITA|G"."""
    parti = senza_accenti(nome).split()
    cognome = [p for p in parti if p.isupper() and len(p) > 1]
    nome_b = [p for p in parti if not (p.isupper() and len(p) > 1)]
    iniziale = nome_b[0][0].upper() if nome_b else ""
    return f"{' '.join(cognome)}|{noc}|{iniziale}"


# ---------------------------------------------------------------------------
# 5. PROGRAMMA PRINCIPALE
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--anni", default="2025,2026")
    parser.add_argument("--tipi", default="WC,WCH,CCH")
    args = parser.parse_args()
    anni = [a.strip() for a in args.anni.split(",") if a.strip()]
    tipi = [t.strip() for t in args.tipi.split(",") if t.strip()]

    inizio = time.time()
    rapporto = []
    def scrivi(r=""):
        print(r)
        rapporto.append(r)

    scrivi(f"SONDA CANOE SLALOM 0.2 · {datetime.utcnow():%d/%m/%Y %H:%M} UTC")
    scrivi(f"Anni: {', '.join(anni)} · tipi: {', '.join(tipi)}")
    scrivi("")

    s01.scarica("ZZS100R_@@@@@@@@@@@@@@@@@@@@@ENG")       # cookie di infoicf

    righe_kx_csv, righe_br_csv, confronto_csv = [], [], []
    esistenza = Counter()            # report -> quante volte esiste
    totale_kx = Counter()
    abbinati, non_abbinati = 0, []
    gare_con_kx = 0
    sonda_turni_fatta = 0
    stati_kx = Counter()

    for anno in anni:
        for tipo in tipi:
            for g in s01.elenco_gare(anno, tipo):
                if re.search(r"JUNIOR|JUN\b|U23|U18|MASTERS", g["nome"], flags=re.I):
                    continue
                scrivi(f"== [{g['id']}] {g['nome']} · {g['dal']} - {g['al']}")

                # --- infoicf: tutte le righe K1/C1 della gara (per confronto e abbinamento)
                icf = defaultdict(list)                # "Men K1" -> righe Heats
                indice_icf = {}                        # chiave nome -> numero ICF
                for codice, sesso in s01.specialita_della_gara(g["id"]):
                    nome_spec, turni = s01.turni_della_specialita(g["id"], codice, sesso)
                    b = re.search(r"\b(K1|C1)\b", nome_spec)
                    if not b or "SENIOR" not in nome_spec or "x3" in nome_spec:
                        continue
                    gen = "Men" if nome_spec.startswith("Men") else "Women"
                    for turno, cod_tab in turni:
                        righe = s01.righe_della_tabella(g["id"], cod_tab, sesso)
                        if turno == "Heats":
                            icf[f"{gen} {b.group(1)}"] = righe
                        for r in righe:
                            if r["id_icf"]:
                                indice_icf[chiave_da_infoicf(r["nome"], r["noc"]) + "|" + gen] = r["id_icf"]
                        if turno == "Final":
                            icf[f"{gen} {b.group(1)} vincitore"] = righe[:1]

                anno_cartella = g["al"][-4:] or anno

                # --- KAYAK CROSS
                for codice in ("CSLMX1", "CSLWX1"):
                    gen, _ = CODICI[codice]
                    trovati = []
                    for report in REPORT_KX:
                        dati = scarica_pdf(url_pdf(anno_cartella, g["id"], codice, report))
                        if dati is None:
                            continue
                        trovati.append(report)
                        esistenza[report] += 1
                        if report == "Final Results":
                            righe_t = testo_pdf(dati)
                            if gare_con_kx < 2:
                                salva_testo(f"{g['id']}_{codice}_final_results.txt", righe_t)
                            classifica = leggi_final_results_kx(righe_t)
                            totale_kx[gen] += len(classifica)
                            podio = ", ".join(f"{x['nome']} ({x['noc']})" for x in classifica[:3])
                            fasi = Counter(x["sezione"] for x in classifica)
                            ita = [f"{x['rank']}° {x['nome']}" for x in classifica if x["noc"] == "ITA"]
                            scrivi(f"   KX {gen}: Final Results {len(classifica)} righe "
                                   f"[{', '.join(f'{k} {v}' for k, v in fasi.items())}] · podio: {podio}"
                                   + (f" · ITA: {', '.join(ita)}" if ita else ""))
                            for x in classifica:
                                chiave = chiave_da_pdf(x["nome"], x["noc"]) + "|" + gen
                                num = indice_icf.get(chiave, "")
                                if num:
                                    abbinati += 1
                                else:
                                    non_abbinati.append(f"{x['nome']} {x['noc']} ({g['nome'][:30]})")
                                for parola in re.findall(r"\b(DNS|DNF|DSQ|RAL|FLT)\b", x["resto"]):
                                    stati_kx[parola] += 1
                                righe_kx_csv.append({**x, "gara_id": g["id"], "gara": g["nome"],
                                                     "gender": gen, "id_icf": num})
                        elif report.startswith("Bracket"):
                            righe_t = testo_pdf_a_colonne(dati)
                            if gare_con_kx < 2:
                                salva_testo(f"{g['id']}_{codice}_{report}.txt", righe_t)
                            gare_br = leggi_bracket(righe_t)
                            anomale = [x["gara"] for x in gare_br if len(x["righe"]) not in (2, 3, 4)]
                            tipi_gara = Counter(re.sub(r"\s\d+$", "", x["gara"]) for x in gare_br)
                            scrivi(f"   KX {gen}: {report} {len(gare_br)} gare "
                                   f"[{', '.join(f'{k} {v}' for k, v in tipi_gara.items())}], "
                                   f"{sum(len(x['righe']) for x in gare_br)} righe"
                                   + (f" · ⚠ gare con un numero strano di atleti: {', '.join(anomale)}" if anomale else ""))
                            for x in gare_br:
                                for rr in x["righe"]:
                                    righe_br_csv.append({**rr, "gara_id": g["id"], "gara": g["nome"],
                                                         "gender": gen, "report": report, "corsa": x["gara"]})
                    if "Final Results" in trovati:
                        gare_con_kx += 0.5
                    scrivi(f"   KX {gen}: PDF trovati: {', '.join(trovati) or 'nessuno'}")

                    # PDF per turno: solo per le prime 2 gare con kayak cross
                    if sonda_turni_fatta < 4 and trovati:
                        sonda_turni_fatta += 1
                        esiste = []
                        for t in TURNI_DA_PROVARE:
                            if scarica_pdf(url_pdf(anno_cartella, g["id"], codice, "Results", t)):
                                esiste.append(t)
                        scrivi(f"   KX {gen}: PDF per turno trovati: {', '.join(esiste) or 'nessuno'}")

                # --- K1 / C1: confronto Final Results PDF ↔ infoicf
                for codice in ("CSLMK1", "CSLWK1", "CSLMC1", "CSLWC1"):
                    gen, barca = CODICI[codice]
                    dati = scarica_pdf(url_pdf(anno_cartella, g["id"], codice, "Final Results"))
                    if dati is None:
                        scrivi(f"   {barca} {gen}: Final Results PDF assente")
                        confronto_csv.append({"gara": g["nome"], "spec": f"{gen} {barca}", "esito": "PDF assente"})
                        continue
                    pdf_righe = leggi_final_results_k1(testo_pdf(dati))
                    n_icf = len(icf.get(f"{gen} {barca}", []))
                    v_pdf = pdf_righe[0]["nome"] if pdf_righe else "?"
                    v_icf = (icf.get(f"{gen} {barca} vincitore") or [{"nome": "?"}])[0]["nome"]
                    stesso = chiave_da_pdf(v_pdf, "X").split("|")[0] == chiave_da_infoicf(v_icf, "X").split("|")[0]
                    esito = "ok" if (len(pdf_righe) == n_icf and stesso) else "DIVERSO"
                    scrivi(f"   {barca} {gen}: PDF {len(pdf_righe)} righe · infoicf {n_icf} · "
                           f"vincitore PDF {v_pdf} / infoicf {v_icf} → {esito}")
                    confronto_csv.append({"gara": g["nome"], "spec": f"{gen} {barca}", "pdf": len(pdf_righe),
                                          "infoicf": n_icf, "vinc_pdf": v_pdf, "vinc_icf": v_icf, "esito": esito})

    # ------------------------------------------------------------------
    # Riepilogo
    # ------------------------------------------------------------------
    scrivi("")
    scrivi("== RIEPILOGO")
    scrivi("PDF del kayak cross trovati (gara × genere): " +
           ", ".join(f"{k} {v}" for k, v in esistenza.items()))
    scrivi(f"Kayak cross, righe 'Final Results': uomini {totale_kx['Men']}, donne {totale_kx['Women']}")
    scrivi(f"Kayak cross, righe delle singole gare (Bracket): {len(righe_br_csv)}")
    scrivi("Note nel kayak cross: " + (", ".join(f"{k} {v}" for k, v in stati_kx.items()) or "nessuna"))
    tot = abbinati + len(non_abbinati)
    scrivi(f"Atleti del kayak cross abbinati al numero ICF (nome + NOC + iniziale, su K1/C1 della stessa gara): "
           f"{abbinati} su {tot}")
    for x in non_abbinati[:25]:
        scrivi(f"   non abbinato: {x}")
    if len(non_abbinati) > 25:
        scrivi(f"   … e altri {len(non_abbinati) - 25}")
    diversi = [c for c in confronto_csv if c.get("esito") != "ok"]
    scrivi(f"Confronto K1/C1 PDF ↔ infoicf: {len(confronto_csv) - len(diversi)} ok, {len(diversi)} diversi o assenti")
    for c in diversi[:20]:
        scrivi(f"   {c}")
    scrivi("")
    scrivi(f"Richieste PDF: {contatori['richieste_pdf']} (scaricati {contatori['pdf_scaricati']}, "
           f"assenti {contatori['pdf_assenti']}, falliti {contatori['pdf_falliti']}) · "
           f"richieste infoicf: {s01.contatori['richieste']} · durata {(time.time() - inizio) / 60:.1f} minuti")
    esito = "ok" if esistenza["Final Results"] and contatori["pdf_falliti"] == 0 else (
        "PARZIALE" if esistenza["Final Results"] else "NON FUNZIONA")
    scrivi(f"RIEPILOGO: PDF Siwidata = {esito}")

    # File di uscita
    with open("rapporto_sonda_02.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(rapporto) + "\n")

    def scrivi_csv(nome, righe, colonne):
        with open(nome, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=colonne, delimiter=";", extrasaction="ignore")
            w.writeheader()
            w.writerows(righe)

    scrivi_csv("prova_kx_classifiche.csv", righe_kx_csv,
               ["gara_id", "gara", "gender", "sezione", "rank", "nome", "noc", "id_icf",
                "turno_eliminazione", "pos_gara", "tt_rank", "tt_tempo", "distacco", "resto"])
    scrivi_csv("prova_kx_gare.csv", righe_br_csv,
               ["gara_id", "gara", "gender", "report", "corsa", "pos", "pettorale", "corsia",
                "nome", "noc", "note"])
    scrivi_csv("confronto_k1c1.csv", confronto_csv,
               ["gara", "spec", "pdf", "infoicf", "vinc_pdf", "vinc_icf", "esito"])

    sys.exit(0 if esistenza["Final Results"] else 1)


if __name__ == "__main__":
    main()
