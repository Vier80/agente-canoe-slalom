# -*- coding: utf-8 -*-
"""
sonda_canoe_slalom.py · versione 0.1 (09/12/2026)
Progetto LA28 · Canoa slalom · sessione 1b (verifica da GitHub)

COSA FA (in breve)
------------------
Controlla che dai server di GitHub si possano leggere i risultati della
canoa slalom sul sito ICF "infoicf" (sistema Atos/MSL):
  1. per ogni anno e per ogni tipo di gara (Coppa del Mondo, Mondiali,
     Campionati continentali) chiede l'elenco delle gare;
  2. per ogni gara SENIOR legge le specialità (K1, C1, ...) e i turni
     (Heats = batterie, Semifinal, Final);
  3. per ogni turno legge la tabella dei risultati, riga per riga;
  4. scrive un rapporto (rapporto_sonda.txt), un CSV con tutte le righe
     (prova_sonda.csv) e salva qualche pagina di esempio in pagine/.

NON usa segreti e NON scrive in Notion: serve solo a capire se il sito
risponde a GitHub e quanti dati ci sono.

Come si lancia su GitHub: workflow "Sonda Canoe Slalom" (sonda.yml).
Come si lancia sul tuo computer:  python sonda_canoe_slalom.py --anni 2025,2026
"""

import argparse
import csv
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from html import unescape

import requests

# ---------------------------------------------------------------------------
# 1. COSTANTI
# ---------------------------------------------------------------------------

# Indirizzo base del sito ICF (le pagine sono tutte "searcherOneSport?page=...")
BASE = "https://infoicf.mev.atos.net/webICF/"

# Codici dei tipi di gara usati dal modulo di ricerca del sito
TIPI_GARA = {
    "WC": "Coppa del Mondo",
    "WCH": "Campionati del Mondo",
    "CCH": "Campionati continentali",
    "OQ": "Qualificazione olimpica",      # solo per curiosità: di solito vuoto
    "OTE": "Test event olimpico",         # idem
}

# Specialità olimpiche dello slalom (individuali). Il kayak cross è olimpico,
# ma su questo sito risulta solo "iscritto" (CSLX) senza risultati: la sonda
# lo segnala a parte.
SPECIALITA_OLIMPICHE = {"K1", "C1"}

# Pausa tra una richiesta e l'altra (cortesia verso il sito)
PAUSA = 1.0

# Intestazioni "da browser": il sito è vecchio stile e non chiede altro
INTESTAZIONI = {
    "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120 Safari/537.36 "
                   "(LA28 sonda canoa slalom; uso personale)"),
    "Accept": "text/html,*/*",
    "Accept-Language": "en",
    "X-Requested-With": "XMLHttpRequest",   # come fa la pagina (Ajax.Updater)
    "Referer": BASE + "searcherOneSport?page=ZZS100R_@@@@@@@@@@@@@@@@@@@@@ENG",
}

CARTELLA_PAGINE = "pagine"

# ---------------------------------------------------------------------------
# 2. SCARICAMENTO DELLE PAGINE
# ---------------------------------------------------------------------------

sessione = requests.Session()
sessione.headers.update(INTESTAZIONI)
contatori = Counter()          # richieste fatte, errori, ecc.


def scarica(pagina, salva_come=None):
    """Chiede al sito la pagina 'searcherOneSport?page=<pagina>' con POST
    (come fa il sito) e restituisce il testo HTML.
    Ritenta 3 volte; se non ci riesce restituisce stringa vuota."""
    url = BASE + "searcherOneSport?page=" + pagina
    for tentativo in range(1, 4):
        try:
            time.sleep(PAUSA)
            contatori["richieste"] += 1
            r = sessione.post(url, timeout=60)
            if r.status_code == 200:
                testo = r.text
                if salva_come:
                    os.makedirs(CARTELLA_PAGINE, exist_ok=True)
                    with open(os.path.join(CARTELLA_PAGINE, salva_come),
                              "w", encoding="utf-8") as f:
                        f.write(testo)
                return testo
            contatori["http_" + str(r.status_code)] += 1
            print(f"   ! risposta {r.status_code} (tentativo {tentativo}) {url}")
        except requests.RequestException as e:
            contatori["errori_rete"] += 1
            print(f"   ! errore di rete (tentativo {tentativo}): {e}")
        time.sleep(3 * tentativo)
    contatori["pagine_fallite"] += 1
    return ""


def pulisci(testo_html):
    """Toglie i tag HTML e gli spazi in più: resta il testo."""
    testo = re.sub(r"<script.*?</script>", " ", testo_html, flags=re.S)
    testo = re.sub(r"<[^>]+>", " ", testo)
    return re.sub(r"\s+", " ", unescape(testo)).strip()


# ---------------------------------------------------------------------------
# 3. LETTURA DEI PEZZI DEL SITO
# ---------------------------------------------------------------------------

def elenco_gare(anno, tipo):
    """Passo 1: elenco delle gare di slalom (disciplina SL) di un anno e tipo.
    Restituisce una lista di dizionari: id, nome, dal, al."""
    gare = []
    pagina_num = 1
    while True:
        pagina = ("ZZS00AR_@@@@@@@@@@@@@@@@@@@@@ENG"
                  f"&pagenum={pagina_num}&championship=&champSeason={anno}"
                  "&champCountry=&champName=&champLocation="
                  f"&champDiscipline=SL&champType={tipo}&champEvent=")
        html = scarica(pagina, salva_come=f"elenco_{anno}_{tipo}_{pagina_num}.html"
                       if pagina_num == 1 else None)
        # Ogni gara è una riga <tr ... onclick="...ZZS00BR_<10 cifre>SL...">
        for riga in re.findall(r"<tr[^>]*ZZS00BR_(\d{10})SL[^>]*>(.*?)</tr>", html, flags=re.S):
            id_gara, contenuto = riga
            celle = [pulisci(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", contenuto, flags=re.S)]
            # celle: [vuota, nome, disciplina, "dd/mm/aaaa - dd/mm/aaaa"]
            nome = celle[1] if len(celle) > 1 else "?"
            date = re.findall(r"\d{2}/\d{2}/\d{4}", celle[3] if len(celle) > 3 else "")
            gare.append({"id": id_gara, "nome": nome,
                         "dal": date[0] if date else "", "al": date[-1] if date else "",
                         "tipo": tipo, "anno": anno})
        # Quante pagine di elenco ci sono?
        m = re.search(r"Total Pages:\s*(\d+)", html)
        totale = int(m.group(1)) if m else 1
        if pagina_num >= totale:
            break
        pagina_num += 1
    return gare


def specialita_della_gara(id_gara):
    """Passo 2: elenco delle specialità della gara, con il loro codice.
    I codici (001, 002, ...) NON sono fissi tra una gara e l'altra
    (agli Europei 2026 il K1 uomini è 002, altrove 001): per questo
    il nome si legge sempre dalla pagina della specialità."""
    html = scarica(f"ZZS00CR_{id_gara}SL@@@1@@@@@ENG_unitArray=1,A")
    return re.findall(r"ZZS00DR_\d{10}SL(\d{3})000000ENG_sex=(\w)", html)


def turni_della_specialita(id_gara, codice, sesso):
    """Passo 3: per una specialità, l'elenco dei turni pubblicati.
    Restituisce (nome specialità, [(nome turno, codice tabella), ...])."""
    html = scarica(f"ZZS00DR_{id_gara}SL{codice}000000ENG_sex={sesso}")
    nome_spec = ""
    turni = []
    # Ogni turno: <div class="ScheduleEventLeft">Men's C1 SENIOR</div>
    #             <div class="ScheduleEventRight">Final - 1</div> ... ZZR073S_...
    for sinistra, destra, cod_tab in re.findall(
            r'ScheduleEventLeft"\s*>(.*?)</div>\s*<div class="ScheduleEventRight">(.*?)</div>'
            r'.*?ZZR073S_\d{10}SL(\d{9})ENG', html, flags=re.S):
        nome_spec = pulisci(sinistra)
        turno = re.sub(r"\s*-\s*\d+$", "", pulisci(destra))   # "Final - 1" -> "Final"
        turni.append((turno, cod_tab))
    return nome_spec, turni


def righe_della_tabella(id_gara, cod_tab, sesso, salva_come=None):
    """Passo 4: la tabella dei risultati di un turno.
    Colonne: Rank | Name (con bandiera e numero ICF) | Penalties | Result | Difference."""
    html = scarica(f"ZZR073S_{id_gara}SL{cod_tab}ENG_top=0_sex={sesso}", salva_come)
    righe = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S):
        if "<th" in tr:
            continue                                   # riga d'intestazione
        celle = re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)
        if len(celle) < 4:
            continue
        nazione = re.search(r"img/flags/([A-Z]{3})\.gif", celle[1])
        numero = re.search(r"number=(\d+)", celle[1])
        rank = pulisci(celle[0])
        risultato = pulisci(celle[3])
        righe.append({
            "rank": rank,
            "nome": pulisci(celle[1]),
            "noc": nazione.group(1) if nazione else "",
            "id_icf": numero.group(1) if numero else "",
            "penalita": pulisci(celle[2]).strip("()+ "),
            "risultato": risultato,
            "distacco": pulisci(celle[4]) if len(celle) > 4 else "",
            # Stato: DNS / DNF / DSQ ecc. quando al posto del tempo c'è una sigla
            "stato": risultato if re.fullmatch(r"[A-Z]{2,4}", risultato) else "",
        })
    return righe


# ---------------------------------------------------------------------------
# 4. PROGRAMMA PRINCIPALE
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--anni", default="2025,2026",
                        help="anni da leggere, separati da virgola")
    parser.add_argument("--tipi", default="WC,WCH,CCH,OQ,OTE",
                        help="tipi di gara ICF, separati da virgola")
    args = parser.parse_args()
    anni = [a.strip() for a in args.anni.split(",") if a.strip()]
    tipi = [t.strip() for t in args.tipi.split(",") if t.strip()]

    inizio = time.time()
    rapporto = []                     # righe del rapporto
    def scrivi(r=""):
        print(r)
        rapporto.append(r)

    scrivi(f"SONDA CANOE SLALOM 0.1 · {datetime.utcnow():%d/%m/%Y %H:%M} UTC")
    scrivi(f"Anni: {', '.join(anni)} · tipi: {', '.join(tipi)}")
    scrivi("")

    # Pagina iniziale: serve per i cookie di sessione (JSESSIONID)
    home = scarica("ZZS100R_@@@@@@@@@@@@@@@@@@@@@ENG", salva_come="home.html")
    if "CANOE SLALOM" not in home:
        scrivi("!! La pagina iniziale non contiene 'CANOE SLALOM': il sito non risponde come previsto.")

    tutte = []                        # tutte le righe lette (per il CSV)
    specialita_viste = Counter()      # nomi delle specialità trovate
    numero_nomi = defaultdict(set)    # id ICF -> nomi (stesso atleta, grafie diverse?)
    nome_numeri = defaultdict(set)    # nome -> id ICF (omonimi?)
    stati = Counter()
    riepilogo_gare = []
    esempio_salvato = False

    for anno in anni:
        for tipo in tipi:
            gare = elenco_gare(anno, tipo)
            scrivi(f"== {anno} · {TIPI_GARA.get(tipo, tipo)} ({tipo}): {len(gare)} gare")
            for g in gare:
                senior = not re.search(r"JUNIOR|JUN\b|U23|MASTERS", g["nome"], flags=re.I)
                scrivi(f"   [{g['id']}] {g['nome']} · {g['dal']} - {g['al']}"
                       + ("" if senior else "  (giovanili: saltata)"))
                if not senior:
                    continue
                for codice, sesso in specialita_della_gara(g["id"]):
                    nome_spec, turni = turni_della_specialita(g["id"], codice, sesso)
                    specialita_viste[nome_spec] += 1
                    barca = re.search(r"\b(K1|C1|K1x3|C1x3|CSLX)\b", nome_spec)
                    barca = barca.group(1) if barca else "?"
                    if barca not in SPECIALITA_OLIMPICHE or "SENIOR" not in nome_spec:
                        scrivi(f"      - {nome_spec}: non olimpica, saltata")
                        continue
                    pezzi = []
                    for turno, cod_tab in turni:
                        salva = None
                        if not esempio_salvato:
                            salva = f"esempio_tabella_{g['id']}_{cod_tab}.html"
                            esempio_salvato = True
                        righe = righe_della_tabella(g["id"], cod_tab, sesso, salva)
                        pezzi.append(f"{turno} {len(righe)}")
                        for r in righe:
                            r.update({"gara_id": g["id"], "gara": g["nome"], "tipo": tipo,
                                      "dal": g["dal"], "al": g["al"],
                                      "specialita": nome_spec, "turno": turno,
                                      "cod_tabella": cod_tab})
                            tutte.append(r)
                            if r["id_icf"]:
                                numero_nomi[r["id_icf"]].add(r["nome"])
                                nome_numeri[r["nome"]].add(r["id_icf"])
                            if r["stato"]:
                                stati[r["stato"]] += 1
                        # podio della finale nel rapporto
                        if turno == "Final" and righe:
                            podio = ", ".join(f"{x['nome']} ({x['noc']})" for x in righe[:3])
                            pezzi[-1] += f" [podio: {podio}]"
                    manca_semi = all(t != "Semifinal" for t, _ in turni)
                    scrivi(f"      - {nome_spec}: " + " · ".join(pezzi)
                           + ("  ⚠ nessuna semifinale pubblicata" if manca_semi else ""))
                    riepilogo_gare.append((g["nome"], nome_spec, [t for t, _ in turni]))

    # ------------------------------------------------------------------
    # Riepilogo
    # ------------------------------------------------------------------
    scrivi("")
    scrivi("== RIEPILOGO")
    scrivi(f"Righe lette (K1/C1 senior, tutti i turni): {len(tutte)}")
    per_turno = Counter(r["turno"] for r in tutte)
    scrivi("Per turno: " + ", ".join(f"{k} {v}" for k, v in per_turno.most_common()))
    per_spec = Counter(r["specialita"] for r in tutte)
    scrivi("Per specialità: " + ", ".join(f"{k} {v}" for k, v in per_spec.most_common()))
    scrivi("Specialità viste nelle gare senior: " +
           ", ".join(f"{k} ({v})" for k, v in specialita_viste.most_common()))
    scrivi("Stati (al posto del tempo): " + (", ".join(f"{k} {v}" for k, v in stati.items()) or "nessuno"))
    senza_numero = sum(1 for r in tutte if not r["id_icf"])
    senza_noc = sum(1 for r in tutte if not r["noc"])
    scrivi(f"Righe senza numero ICF: {senza_numero} · senza NOC: {senza_noc}")
    scrivi(f"Atleti diversi (numero ICF): {len(numero_nomi)}")
    grafie = {k: v for k, v in numero_nomi.items() if len(v) > 1}
    scrivi(f"Numeri ICF con più grafie del nome: {len(grafie)}")
    for k, v in list(grafie.items())[:10]:
        scrivi(f"   {k}: {' / '.join(sorted(v))}")
    omonimi = {k: v for k, v in nome_numeri.items() if len(v) > 1}
    scrivi(f"Nomi con più numeri ICF (omonimi o doppioni): {len(omonimi)}")
    for k, v in list(omonimi.items())[:10]:
        scrivi(f"   {k}: {', '.join(sorted(v))}")

    # Prova dell'ID univoco proposto: gara | specialità | turno | numero ICF
    chiavi = Counter(f"{r['gara_id']}|{r['specialita']}|{r['turno']}|{r['id_icf'] or r['nome']}"
                     for r in tutte)
    ripetuti = sum(1 for v in chiavi.values() if v > 1)
    scrivi(f"ID univoci proposti ripetuti: {ripetuti} (deve essere 0)")

    italiani = [r for r in tutte if r["noc"] == "ITA" and r["turno"] == "Final"]
    scrivi(f"Finali con italiani: {len(italiani)}")
    for r in italiani:
        scrivi(f"   {r['rank']}° {r['nome']} · {r['specialita']} · {r['gara']}")

    scrivi("")
    scrivi(f"Richieste: {contatori['richieste']} · pagine fallite: {contatori['pagine_fallite']}"
           f" · errori di rete: {contatori['errori_rete']}"
           f" · durata: {(time.time() - inizio) / 60:.1f} minuti")
    esito = "ok" if tutte and contatori["pagine_fallite"] == 0 else (
        "PARZIALE" if tutte else "NON FUNZIONA")
    scrivi(f"RIEPILOGO: sito ICF = {esito}")

    # File di uscita
    with open("rapporto_sonda.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(rapporto) + "\n")
    colonne = ["gara_id", "gara", "tipo", "dal", "al", "specialita", "turno", "cod_tabella",
               "rank", "nome", "noc", "id_icf", "penalita", "risultato", "distacco", "stato"]
    with open("prova_sonda.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=colonne, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(tutte)

    # Il lancio diventa rosso solo se non si è letto niente
    sys.exit(0 if tutte else 1)


if __name__ == "__main__":
    main()
