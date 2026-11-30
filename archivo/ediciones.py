"""Qué cambió entre dos capturas de una nota, oración por oración.

Compara oraciones, no palabras: una edición es una oración que se reescribió,
se agregó o se sacó. Antes de comparar se descarta lo que no cambia lo que
entiende el lector (mayúsculas, puntuación, comillas, erratas, «seis» → «6»,
«Frente Amplio» → «FA») y lo que no es la nota: avisos del muro de pago,
titulares de otras notas, los cortes distintos de una captura parcial.
Ver docs/decisiones/0019-notas-editadas-por-oracion.md.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

# Avisos que no son parte de la nota. Se quitan de la línea, no la línea entera.
_RELLENO = re.compile(
    r"Para escuchar este artículo necesitás tener una cuenta de pago en la diaria\.?"
    r"|Ingresá o suscribite\.?"
    r"|Exclusivo para suscriptores\.?"
    r"|-?\s*\d+\s+minutos? de lectura"
    r"|Ver esta publicación en (?:Instagram|Facebook|X|Twitter|TikTok)"
    r"|(?:Actualizad[oa]|Publicad[oa])(?: el)?:? \d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}(?:,? (?:a las )?\d{1,2}:\d{2})?\.?"
    r"|\b\d+ comentarios?\.?"
    r"|-?\s*DOLAR\s*US\$.*$",
    re.IGNORECASE,
)
_MURO = re.compile(r"Ingresá o suscribite|Exclusivo para suscriptores", re.IGNORECASE)
# El aviso del audio de la diaria aparece también en notas completas: no
# indica que la captura sea parcial.
_AVISO_AUDIO = re.compile(
    r"Para escuchar este artículo necesitás tener una cuenta de pago en la diaria\.?"
    r"(?:\s*Ingresá o suscribite\.?)?(?:\s*Exclusivo para suscriptores\.?)?",
    re.IGNORECASE,
)
# Puntos suspensivos de un corte: pegados a una palabra en el borde de un
# trozo («riesgos que…», «…El»). No cuentan los de una cita, «(…)» o «[…]».
_CORTE_SUSPENSIVOS = re.compile(r"\w…(?=\s|$)|(?:^|\s)…\w", re.M)

# Corte de oración: después de . ! ? … (con o sin comilla de cierre) y un espacio.
_CORTE = re.compile(r"(?<=[.!?…])\s+|(?<=[.!?…][\"”»’'])\s+")

_PREFIJO_TITULO = re.compile(r"^\W*(?:en vivo|último momento|urgente|ahora)\s*[:|\-–—]\s*", re.IGNORECASE)

_EQUIVALENCIAS = [
    ("frente amplio", "fa"),
    ("partido nacional", "pn"),
    ("partido colorado", "pc"),
    ("cabildo abierto", "ca"),
    ("partido independiente", "pi"),
    ("intendencia de montevideo", "imm"),
]
_NUMEROS = {
    palabra: str(n)
    for n, palabra in enumerate(
        "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece "
        "catorce quince dieciséis diecisiete dieciocho diecinueve veinte".split()
    )
}
_NUMEROS.update({
    "treinta": "30", "cuarenta": "40", "cincuenta": "50", "sesenta": "60",
    "setenta": "70", "ochenta": "80", "noventa": "90", "cien": "100",
    "segundo": "2º", "2o": "2º",
})
# Palabras que pueden entrar o salir sin cambiar el sentido. Cambiar una por
# otra sí puede cambiarlo («fondos a la Intendencia» → «de la Intendencia»,
# «Pérez y García» → «Pérez o García»), salvo entre artículos.
# «no», «sin», «ni» quedan fuera a propósito.
_VACIAS = {
    "el", "la", "los", "las", "lo", "un", "una", "unos", "unas", "de", "del", "a", "al",
    "en", "y", "e", "o", "u", "que", "por", "para", "con", "se", "su", "sus", "este",
    "esta", "ese", "esa", "como", "ya", "es",
}
_ARTICULOS = {"el", "la", "los", "las", "lo", "un", "una", "unos", "unas", "este", "esta", "ese", "esa"}
# Un prefijo que invierte o cambia el sentido: legal/ilegal, ministro/exministro.
_PREFIJOS = ("in", "im", "i", "des", "ex", "anti", "pre", "pos", "post", "re", "sub", "no")

# Una oración agregada o quitada que sea una línea sin punto final, de entre
# tantas palabras, se toma como titular de otra nota. Las más cortas
# («Heridos: 40») pueden ser datos.
MIN_PALABRAS_TITULAR = 6
MAX_PALABRAS_TITULAR = 30


@dataclass
class Oracion:
    texto: str
    linea_entera: bool  # la oración es toda su línea (párrafo)
    pos: int

    @property
    def fragmento(self) -> bool:
        return self.texto.startswith("…") or self.texto.endswith("…")

    @property
    def sin_punto_final(self) -> bool:
        return not self.texto.rstrip("\"”»’' ").endswith((".", "!", "?", "…"))

    @property
    def parece_titular(self) -> bool:
        return (
            self.linea_entera
            and self.sin_punto_final
            and MIN_PALABRAS_TITULAR <= len(self.texto.split()) <= MAX_PALABRAS_TITULAR
        )


def tokens(texto: str) -> list[str]:
    s = unicodedata.normalize("NFKC", texto).lower()
    for largo, corto in _EQUIVALENCIAS:
        s = re.sub(rf"\b{largo}\b", corto, s)
    s = re.sub(r"[^\w\sº]", " ", s)
    return [_NUMEROS.get(t, t) for t in s.split()]


def compacto(texto: str) -> str:
    return "".join(tokens(texto))


def oraciones(texto: str) -> list[Oracion]:
    out = []
    for linea in (texto or "").replace("...", "…").split("\n"):
        linea = _RELLENO.sub(" ", linea).strip(" -")
        if not re.search(r"\w", linea):
            continue
        partes = [p.strip() for p in _CORTE.split(linea) if re.search(r"\w", p)]
        for p in partes:
            out.append(Oracion(p, linea_entera=len(partes) == 1, pos=len(out)))
    return out


def es_parcial(texto: str) -> bool:
    """La captura muestra solo partes de la nota (muro de pago, adelanto)."""
    texto = _AVISO_AUDIO.sub(" ", (texto or "").replace("...", "…"))
    return bool(_MURO.search(texto)) or len(_CORTE_SUSPENSIVOS.findall(texto)) >= 2


def _distancia(a: str, b: str) -> int:
    if abs(len(a) - len(b)) > 2:
        return 3
    previa = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        actual = [i]
        for j, cb in enumerate(b, 1):
            actual.append(min(previa[j] + 1, actual[j - 1] + 1, previa[j - 1] + (ca != cb)))
        previa = actual
    return previa[-1]


def _sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _palabra_menor(a: str, b: str) -> bool:
    """Errata o flexión: «realizará» → «realizarán», «Yamadú» → «Yamandú».
    Solo una letra de diferencia, en palabras de 6 o más, con la misma
    inicial y sin que una sea la otra con un prefijo (legal/ilegal)."""
    if re.search(r"\d", a + b):
        return False
    a, b = _sin_tildes(a), _sin_tildes(b)
    if a == b:
        return True
    corta, larga = sorted((a, b), key=len)
    if larga.endswith(corta) and larga[: len(larga) - len(corta)] in _PREFIJOS:
        return False
    return min(len(a), len(b)) >= 6 and a[0] == b[0] and _distancia(a, b) <= 1


def solo_estilo(a: str, b: str, recortes=False) -> bool:
    """¿Las dos versiones dicen lo mismo? Con `recortes`, lo que sobra al
    principio o al final de una de las dos (un fragmento cortado en otro
    lugar) no cuenta."""
    ta, tb = tokens(a), tokens(b)
    if "".join(ta) == "".join(tb):
        return True
    ops = [op for op in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes() if op[0] != "equal"]
    if recortes:
        n = len(ops)
        ops = [
            op for k, op in enumerate(ops)
            if not ((k == 0 or k == n - 1) and op[0] in ("insert", "delete") and _en_borde(op, len(ta), len(tb)))
        ]
    for tag, i1, i2, j1, j2 in ops:
        da, db = ta[i1:i2], tb[j1:j2]
        if tag in ("insert", "delete") and all(w in _VACIAS for w in da + db):
            continue
        if tag == "replace" and all(w in _ARTICULOS for w in da + db):
            continue
        if "".join(da) == "".join(db):
            continue
        if tag == "replace" and len(da) == len(db) and all(_palabra_menor(x, y) for x, y in zip(da, db)):
            continue
        return False
    return True


def _en_borde(op, na, nb) -> bool:
    _, i1, i2, j1, j2 = op
    return (i1 == 0 and j1 == 0) or (i2 == na and j2 == nb)


def titulo_equivalente(a: str, b: str) -> bool:
    """Mismo titular salvo estilo, o salvo sacarle o ponerle «En vivo:»."""
    return solo_estilo(_PREFIJO_TITULO.sub("", a or ""), _PREFIJO_TITULO.sub("", b or ""))


def _parecido(a: Oracion, b: Oracion) -> float:
    return difflib.SequenceMatcher(None, tokens(a.texto), tokens(b.texto), autojunk=False).ratio()


def _sin_pareja(lista: list[Oracion], otras: list[Oracion]) -> list[Oracion]:
    """Las oraciones de `lista` que no están igual en `otras` (como multiconjunto)."""
    hay = Counter(compacto(o.texto) for o in otras)
    out = []
    for o in lista:
        k = compacto(o.texto)
        if hay[k]:
            hay[k] -= 1
        else:
            out.append(o)
    return out


def _contenida(o: Oracion, texto_otro: str) -> bool:
    """La oración aparece entera en la otra versión, partida de otra forma."""
    k = compacto(o.texto)
    return len(k) >= 12 and k in texto_otro


def comparar(antes: str, despues: str, titulares: list[set] | None = None) -> list[dict]:
    """Las ediciones entre dos textos, como pares {antes, despues, contexto}.
    Una oración agregada tiene `antes` vacío; una quitada, `despues` vacío.
    Lista vacía: no hay ediciones que importen."""
    A, B = oraciones(antes), oraciones(despues)
    parcial = es_parcial(antes) or es_parcial(despues)
    todo_a = "".join(compacto(o.texto) for o in A)
    todo_b = "".join(compacto(o.texto) for o in B)
    solo_a = [o for o in _sin_pareja(A, B) if not _contenida(o, todo_b)]
    solo_b = [o for o in _sin_pareja(B, A) if not _contenida(o, todo_a)]

    pares, usadas = [], set()
    for a in solo_a:
        candidatas = [(b, _parecido(a, b)) for b in solo_b if id(b) not in usadas]
        b, r = max(candidatas, key=lambda x: x[1], default=(None, 0))
        if b is not None and r >= 0.5:
            usadas.add(id(b))
            if not solo_estilo(a.texto, b.texto, recortes=a.fragmento or b.fragmento or parcial):
                pares.append((a.pos, a, b))
        elif _cuenta_sola(a, parcial, titulares):
            pares.append((a.pos, a, None))
    for b in solo_b:
        if id(b) not in usadas and _cuenta_sola(b, parcial, titulares):
            pares.append((b.pos, None, b))

    pares.sort(key=lambda p: p[0])
    out = []
    for _, a, b in pares:
        lado, lista = (a, A) if a else (b, B)
        previa = lista[lado.pos - 1].texto if lado.pos else ""
        out.append({
            "antes": a.texto if a else "",
            "despues": b.texto if b else "",
            "contexto": previa,
        })
    return out


def _cuenta_sola(o: Oracion, parcial: bool, titulares) -> bool:
    """¿Una oración agregada o quitada (sin pareja en la otra versión) es una
    edición? No si la captura es parcial (puede estar fuera del adelanto), si
    es un titular de otra nota o si no dice nada."""
    if parcial or o.fragmento or o.parece_titular:
        return False
    toks = tokens(o.texto)
    if not toks or all(t in _VACIAS for t in toks):
        return False
    if titulares and o.sin_punto_final and len(toks) >= 4 and any(sum(t in tit for t in toks) / len(toks) >= 0.85 for tit in titulares):
        return False
    return True


def diff_palabras(a: str, b: str) -> list[list[str]]:
    """Diff por palabras para resaltar dentro de una oración."""
    wa, wb = a.split(), b.split()
    ops = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, wa, wb, autojunk=False).get_opcodes():
        if tag == "equal":
            ops.append(["=", " ".join(wa[i1:i2])])
            continue
        if i2 > i1:
            ops.append(["-", " ".join(wa[i1:i2])])
        if j2 > j1:
            ops.append(["+", " ".join(wb[j1:j2])])
    return ops
