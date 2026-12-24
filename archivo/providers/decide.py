"""
Decisiones tipadas (sí/no y score) sobre un registro.

- JevDecider: TypeSafe (Jev). Env: TYPESAFE_API_KEY, opcional TYPESAFE_BASE_URL
  (p.ej. OpenRouter) y TYPESAFE_DEFAULT_MODEL.
- LLMDecider: LLM barato vía LiteLLM en modo JSON (fallback).
- FakeDecider: tests.

Las decisiones sí/no y score devuelven un float en [0, 1]; las de opción
(`elegir`) devuelven la probabilidad de cada opción. Todas se registran en
`archivo.Decision` (con caché por pregunta + hash de entrada).

Env: DECIDER=jev|llm|fake
"""

from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger(__name__)


# Catálogo de preguntas. `tipo`: "noul" (probabilidad de sí), "score"
# (niveles 0..n-1, normalizado a 0..1) o "opcion" (una de `opciones`).
PREGUNTAS = {
    "interes_publico": {
        "tipo": "noul",
        "instrucciones": (
            "Esta nota es de un medio uruguayo. ¿Es relevante para el debate "
            "público uruguayo?"
        ),
        "criterios": {
            "true": (
                "Política, gobierno, Parlamento, partidos, economía y finanzas "
                "públicas, impuestos, trabajo y sindicatos, justicia y Fiscalía, "
                "políticas de seguridad, salud y educación públicas, ambiente, "
                "empresas públicas, relaciones internacionales de Uruguay. Asumí "
                "que 'Gobierno', 'Senado', 'ministerio' refieren a Uruguay."
            ),
            "false": (
                "Deportes, espectáculos, celebridades, cultura y ciencia de "
                "divulgación, estilo de vida, recetas, eventos y agenda, crímenes "
                "individuales (rapiñas, accidentes) sin dimensión política, "
                "noticias de otros países sin vínculo con Uruguay. Humor, "
                "sátira y parodia: notas inventadas que imitan una noticia."
            ),
        },
    },
    "vale_historia": {
        "tipo": "score",
        "instrucciones": (
            "¿Qué tan importante es este hecho para el debate público uruguayo "
            "y para un archivo de lo que pasó en el país?"
        ),
        "niveles": [
            "Irrelevante o efímero",
            "Menor, de interés local o sectorial",
            "Relevante, parte de la agenda del día",
            "Muy relevante, va a ser recordado o discutido por semanas",
        ],
    },
    "mismo_hecho": {
        "tipo": "noul",
        "instrucciones": (
            "Estas dos notas (A y B), ¿cubren el mismo hecho o acontecimiento "
            "concreto? Responder no si solo comparten tema general o si son "
            "episodios repetidos en fechas distintas (p. ej. dos alertas "
            "meteorológicas o dos paros en días diferentes)."
        ),
    },
    "misma_proposicion": {
        "tipo": "noul",
        "instrucciones": (
            "¿Las proposiciones A y B plantean la misma discusión, de modo que "
            "votar una equivale a votar la otra? Responder sí aunque cambie la "
            "redacción o un matiz menor. Responder no si opinan sobre cosas "
            "distintas, aunque compartan tema."
        ),
    },
    "fuente_respalda": {
        "tipo": "noul",
        "instrucciones": (
            "¿El texto de la fuente respalda explícitamente la afirmación? "
            "Responder no si la afirmación agrega datos que la fuente no dice."
        ),
    },
    "resumen_fiel": {
        "tipo": "noul",
        "instrucciones": (
            "¿Todo lo que afirma el resumen (datos, nombres, cifras, cantidades) "
            "está respaldado por los hechos verificados? Responder no si el "
            "resumen contiene algún dato que no aparece en los hechos o que los "
            "contradice."
        ),
    },
    "cambia_sentido": {
        "tipo": "noul",
        "instrucciones": (
            "Comparando la versión anterior y la nueva de esta nota, ¿el cambio "
            "altera el sentido o lo que el lector entendería del hecho? "
            "Responder no si son correcciones de estilo, erratas o agregados menores."
        ),
    },
    "tipo_de_cambio": {
        "tipo": "opcion",
        "instrucciones": (
            "Un medio editó esta nota después de publicarla. Para cada oración "
            "editada tenés la versión anterior, la nueva (vacía si se sacó, o "
            "si se agregó la anterior está vacía) y la oración previa como "
            "contexto. Si cambió el titular, también está. ¿Qué tipo de "
            "edición es, mirando la más importante?"
        ),
        "opciones": {
            "dato": (
                "Cambia o corrige un dato: una cifra, un nombre, una fecha, un "
                "lugar, un cargo, quién dijo qué o qué pasó."
            ),
            "agrega": "Agrega información nueva sobre el hecho: declaraciones, datos, contexto o una actualización.",
            "quita": "Saca información que antes estaba en la nota.",
            "encuadre": (
                "Mismos datos con otro enfoque: cambia el énfasis del titular, "
                "el tono o cómo se presenta a alguien."
            ),
            "menor": (
                "No cambia lo que entiende el lector: estilo, erratas, "
                "puntuación, orden, tiempos verbales («se realiza» → «se "
                "realizó»), quitar «En vivo» o detalles sin importancia."
            ),
        },
    },
    "tono_respaldado": {
        "tipo": "noul",
        "instrucciones": (
            "¿La cita, tomada de la nota, respalda que la nota deja a la persona "
            "con la valencia indicada (muy mal, mal, neutra, bien o muy bien "
            "parada)? Cuenta lo que la nota relata o lo que otros dicen de ella, "
            "aunque el tono sea neutral. Responder no si la cita no habla de la "
            "persona o apunta en la dirección contraria."
        ),
    },
    "misma_entidad": {
        "tipo": "noul",
        "instrucciones": (
            "Una entidad aparece en noticias uruguayas (nombre, tipo y hechos "
            "donde aparece). ¿El candidato de Wikidata (etiqueta, descripción, "
            "cargo, organización) es esa misma persona, organización o lugar? "
            "Tené en cuenta que Wikidata suele estar desactualizado respecto a "
            "cargos recientes (p. ej. un exsenador, diputado, economista o "
            "exfiscal que hoy es ministro o jerarca puede seguir figurando con "
            "su cargo u ocupación anterior): no rechaces por eso si coincide "
            "con la figura pública uruguaya. Responder no si podría ser un "
            "homónimo, si pertenece a un ámbito incompatible o si hay dudas "
            "razonables."
        ),
    },
    "es_aviso_del_medio": {
        "tipo": "noul",
        "instrucciones": (
            "Esta línea se repite en varias notas de un medio uruguayo. ¿Es "
            "texto de la plantilla del sitio (aviso de suscripción, muro de "
            "pago, cookies, newsletter, tiempo de lectura, pie legal, botón o "
            "enlace genérico a redes) y NO contenido periodístico de una noticia?"
        ),
        "criterios": {
            "true": (
                "Muros de pago, pedidos de suscripción o registro, avisos de "
                "cookies o privacidad, textos legales de copyright, tiempo de "
                "lectura («3 minutos de lectura»), enlaces genéricos («Ver esta "
                "publicación en Instagram», «Seguinos en...»)."
            ),
            "false": (
                "Citas textuales, declaraciones, hechos o contexto de una "
                "noticia, comunicados de organismos (p. ej. Inumet, Policía, "
                "ministerios), epígrafes de fotos, listas de localidades."
            ),
        },
    },
    "divisividad": {
        "tipo": "score",
        "instrucciones": (
            "¿Qué tan dividida estaría la opinión pública uruguaya frente a "
            "esta proposición?"
        ),
        "niveles": [
            "Casi todos de acuerdo (o casi todos en contra)",
            "Mayoría clara con minoría significativa",
            "Bastante dividida",
            "Dividida en mitades, típico tema de grieta",
        ],
    },
    "calidad_proposicion": {
        "tipo": "score",
        "instrucciones": (
            "Evaluar la proposición para una votación de acuerdo/desacuerdo: "
            "¿es clara, breve, opinable (no un hecho verificable), sin lenguaje "
            "cargado, y no refiere a personas privadas?"
        ),
        "niveles": [
            "Inutilizable",
            "Confusa o sesgada",
            "Aceptable",
            "Clara, neutral y opinable",
        ],
    },
}


class Decider:
    nombre = "base"

    def decidir(self, pregunta: str, estado: dict) -> float:
        raise NotImplementedError

    def elegir(self, pregunta: str, estado: dict) -> dict[str, float]:
        raise NotImplementedError


class JevDecider(Decider):
    nombre = "jev"

    def __init__(self):
        from typesafe_sdk import TypeSafeClient

        self.client = TypeSafeClient()
        self.modelo = os.environ.get("TYPESAFE_DEFAULT_MODEL", "jev-latest")
        self.nombre = f"jev:{self.modelo}"

    def decidir(self, pregunta, estado):
        from typesafe_sdk import Noul, Score

        p = PREGUNTAS[pregunta]
        if p["tipo"] == "noul":
            q = Noul(instructions=p["instrucciones"], criteria=p.get("criterios"))
        else:
            q = Score(instructions=p["instrucciones"], criteria=p["niveles"])
        resp = self.client.system_one(state=estado, questions={"q": q})
        ans = resp.answers["q"]
        if p["tipo"] == "noul":
            return float(ans.noul)
        return float(ans.score) / (len(p["niveles"]) - 1)

    def elegir(self, pregunta, estado):
        from typesafe_sdk import Choice

        p = PREGUNTAS[pregunta]
        q = Choice(instructions=p["instrucciones"], criteria=p["opciones"])
        resp = self.client.system_one(state=estado, questions={"q": q})
        return {k: float(v) for k, v in resp.answers["q"].probabilities.items()}


class LLMDecider(Decider):
    nombre = "llm"

    def __init__(self, modelo=None):
        self.modelo = modelo or os.environ.get(
            "DECIDER_LLM_MODEL", "openrouter/openai/gpt-5-nano"
        )
        self.nombre = f"llm:{self.modelo}"

    def decidir(self, pregunta, estado):
        from litellm import completion

        p = PREGUNTAS[pregunta]
        if p["tipo"] == "noul":
            formato = 'Respondé solo JSON: {"p": <probabilidad de sí entre 0 y 1>}'
            if p.get("criterios"):
                formato = (
                    f"Sí: {p['criterios']['true']}\nNo: {p['criterios']['false']}\n"
                    + formato
                )
        else:
            niveles = "\n".join(f"{i}: {n}" for i, n in enumerate(p["niveles"]))
            formato = f'Niveles:\n{niveles}\nRespondé solo JSON: {{"nivel": <entero>}}'
        resp = completion(
            model=self.modelo,
            messages=[
                {"role": "system", "content": p["instrucciones"] + "\n" + formato},
                {"role": "user", "content": json.dumps(estado, ensure_ascii=False)},
            ],
            response_format={"type": "json_object"},
            extra_body={"reasoning": {"effort": "low"}},
        )
        data = json.loads(resp.choices[0].message.content)
        if p["tipo"] == "noul":
            return max(0.0, min(1.0, float(data["p"])))
        return max(0, min(len(p["niveles"]) - 1, int(data["nivel"]))) / (
            len(p["niveles"]) - 1
        )

    def elegir(self, pregunta, estado):
        from litellm import completion

        p = PREGUNTAS[pregunta]
        opciones = "\n".join(f"{k}: {v}" for k, v in p["opciones"].items())
        formato = (
            f"Opciones:\n{opciones}\nRespondé solo JSON con la probabilidad de "
            'cada opción, que sumen 1: {"p": {"<opción>": <probabilidad>, ...}}'
        )
        resp = completion(
            model=self.modelo,
            messages=[
                {"role": "system", "content": p["instrucciones"] + "\n" + formato},
                {"role": "user", "content": json.dumps(estado, ensure_ascii=False)},
            ],
            response_format={"type": "json_object"},
            extra_body={"reasoning": {"effort": "low"}},
        )
        crudo = json.loads(resp.choices[0].message.content)["p"]
        probs = {k: max(0.0, float(crudo.get(k, 0))) for k in p["opciones"]}
        total = sum(probs.values()) or 1.0
        return {k: v / total for k, v in probs.items()}


class FakeDecider(Decider):
    """Devuelve `respuestas[pregunta]` (valor o callable(estado)), default 0.9."""

    nombre = "fake"

    def __init__(self, respuestas=None, default=0.9):
        self.respuestas = respuestas or {}
        self.default = default
        self.llamadas = []

    def decidir(self, pregunta, estado):
        self.llamadas.append((pregunta, estado))
        r = self.respuestas.get(pregunta, self.default)
        return float(r(estado) if callable(r) else r)

    def elegir(self, pregunta, estado):
        """`respuestas[pregunta]`: una opción, un dict de probabilidades o un
        callable(estado) que devuelve cualquiera de los dos. Default: la primera."""
        self.llamadas.append((pregunta, estado))
        r = self.respuestas.get(pregunta, next(iter(PREGUNTAS[pregunta]["opciones"])))
        r = r(estado) if callable(r) else r
        return dict(r) if isinstance(r, dict) else {r: 1.0}


_override = None


def set_decider(decider):
    global _override
    _override = decider


def get_decider(nombre: str | None = None) -> Decider:
    if _override is not None and nombre is None:
        return _override
    nombre = nombre or os.environ.get("DECIDER", "jev")
    return {"jev": JevDecider, "llm": LLMDecider, "fake": FakeDecider}[nombre]()


def decidir(pregunta: str, estado: dict, usar_cache: bool = True) -> float:
    """Decide y registra. Cachea por (pregunta, hash del estado)."""
    from archivo.models import Decision, sha256

    entrada_hash = sha256(json.dumps(estado, sort_keys=True, ensure_ascii=False))
    if usar_cache:
        previa = Decision.objects.filter(
            pregunta=pregunta, entrada_hash=entrada_hash
        ).first()
        if previa:
            return previa.valor
    decider = get_decider()
    valor = decider.decidir(pregunta, estado)
    Decision.objects.create(
        pregunta=pregunta, entrada_hash=entrada_hash, valor=valor, modelo=decider.nombre
    )
    return valor


def elegir(pregunta: str, estado: dict, usar_cache: bool = True) -> dict[str, float]:
    """Elige una opción y registra. Devuelve la probabilidad de cada opción."""
    from archivo.models import Decision, sha256

    entrada_hash = sha256(json.dumps(estado, sort_keys=True, ensure_ascii=False))
    if usar_cache:
        previa = (
            Decision.objects.filter(pregunta=pregunta, entrada_hash=entrada_hash)
            .exclude(probabilidades={})
            .first()
        )
        if previa:
            return previa.probabilidades
    decider = get_decider()
    probs = decider.elegir(pregunta, estado)
    Decision.objects.create(
        pregunta=pregunta,
        entrada_hash=entrada_hash,
        valor=max(probs.values(), default=0),
        probabilidades=probs,
        modelo=decider.nombre,
    )
    return probs
