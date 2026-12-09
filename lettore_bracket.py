# -*- coding: utf-8 -*-
"""Lettore del tabellone del kayak cross (PDF Siwidata «Bracket32», report C75X).
Versione di prova 0.3 (09/12/2026): legge il testo «in ordine di flusso» e cerca
titoli delle gare e righe degli atleti in tutto il testo, senza fidarsi degli a capo."""
import re
import pdfplumber

# Titolo di una gara: "Heat 3 13:27", "Quarterfinal 1 14:24", "Semifinal 2 14:55",
# "Final 15:09", "Small Final 15:15" (sempre seguito dall'ora hh:mm)
RX_TITOLO = re.compile(r"\b(Small Final|Final|Semifinal|Quarterfinal|Heat)\s+(?:(\d{1,2})\s+)?(\d{1,2}:\d{2})\b")
# Riga di un atleta: posizione 1-4, pettorale, corsia (R/G/B/Y), "COGNOME N.", NOC, note
RX_RIGA = re.compile(
    r"\b([1-4])\s+(\d{1,3})\s+([RGBY])\s+"
    r"([A-Z][A-Z'\-]*(?:\s[A-Z][A-Z'\-]*)*\s[A-Z]\.)\s+([A-Z]{3})\b"
    r"((?:\s+(?:FLT\s\([^)]*\)|RAL|DNS|DNF|DSQ))*)")
# Riga senza posizione (es. DNS): pettorale, corsia, nome, NOC, DNS
RX_RIGA_SENZA_POS = re.compile(
    r"(?<![\d])\s(\d{1,3})\s+([RGBY])\s+"
    r"([A-Z][A-Z'\-]*(?:\s[A-Z][A-Z'\-]*)*\s[A-Z]\.)\s+([A-Z]{3})\s+(DNS|DNF|DSQ)\b")


def leggi_bracket(percorso_o_byte):
    """Restituisce una lista di gare: {"gara": "Heat 3", "ora": "13:27", "righe": [...]}."""
    import io
    sorgente = io.BytesIO(percorso_o_byte) if isinstance(percorso_o_byte, bytes) else percorso_o_byte
    with pdfplumber.open(sorgente) as pdf:
        testo = " ".join((p.extract_text(use_text_flow=True) or "") for p in pdf.pages)
    testo = re.sub(r"\s+", " ", testo)
    testo = testo.split("Ranking Summary")[0] + " " + " ".join(testo.split("Ranking Summary")[1:])
    eventi = []
    for m in RX_TITOLO.finditer(testo):
        nome = m.group(1) + (f" {m.group(2)}" if m.group(2) else "")
        eventi.append((m.start(), "titolo", {"gara": nome, "ora": m.group(3), "righe": []}))
    occupati = []                      # tratti di testo già letti come righe complete
    for m in RX_RIGA.finditer(testo):
        occupati.append((m.start(), m.end()))
        eventi.append((m.start(), "riga", {"pos": m.group(1), "pettorale": m.group(2), "corsia": m.group(3),
                                          "nome": m.group(4), "noc": m.group(5), "note": m.group(6).strip()}))
    for m in RX_RIGA_SENZA_POS.finditer(testo):
        # se questo pezzo fa già parte di una riga con posizione, non va contato due volte
        if any(a <= m.start() < b for a, b in occupati):
            continue
        eventi.append((m.start(), "riga", {"pos": "", "pettorale": m.group(1), "corsia": m.group(2),
                                          "nome": m.group(3), "noc": m.group(4), "note": m.group(5)}))
    eventi.sort(key=lambda e: e[0])
    gare, attuale = [], None
    for _, tipo, dato in eventi:
        if tipo == "titolo":
            attuale = dato
            gare.append(attuale)
        elif attuale is not None:
            attuale["righe"].append(dato)
    return gare
