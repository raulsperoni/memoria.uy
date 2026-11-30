"""Casos tomados de los cambios registrados en producción (24-30 nov 2026)."""

import pytest

from archivo.ediciones import comparar, es_parcial, solo_estilo, titulo_equivalente

BASE = (
    "El Banco de Previsión Social informó el resultado del escrutinio definitivo.\n"
    "La lista ganadora obtuvo 143.852 votos y quedó con la representación de los jubilados.\n"
    "El directorio asumirá en marzo, según el cronograma de la Corte Electoral."
)


@pytest.mark.parametrize("a,b", [
    ("afirmó el líder de “Hay otro camino”.", "afirmó el líder de Hay Otro Camino."),
    ("la Dirección Nacional (INADIS), “de” la", "la Dirección Nacional (Inadis), de la"),
    ("El Antel Arena generó 2 millones de dólares", "El Antel Arena generó dos millones de dólares"),
    ("votó con el Frente Amplio.", "votó con el FA."),
    ("Se realiza marcha por el Día de la Mujer", "Se realizó marcha por el Día de la Mujer"),
    ("Emiliano Mandasen: “Si la próxima Rendición”", "Emiliano Mandacen: “Si la próxima Rendición”"),
    ("el cuidado del medio ambiente y el postconsumo.", "el cuidado del medioambiente y el posconsumo."),
    ("—dos de ellos en el Sur—", "–dos de ellos en el Sur–"),
])
def test_estilo_no_es_edicion(a, b):
    assert solo_estilo(a, b)


@pytest.mark.parametrize("a,b", [
    ("con la representación de los trabajadores, según", "con la representación de las empresas, según"),
    ("Operación Carabo con tres condenados y 16 imputados", "Operación Carabo con 12 condenados y 3 imputados"),
    ("se reunirá la semana que viene para votar", "se reunirá en diciembre para votar"),
    ("Hallaron bolso con armas y cargadores", "Hallaron bolso con 6 armas y cargadores"),
    ("El ministro aceptó la propuesta.", "El ministro no aceptó la propuesta."),
    ("del Club Independiente", "del Club Estudiantes"),
    # Casos de la revisión del PR: una letra o un prefijo que cambian el sentido.
    ("la medida es legal", "la medida es ilegal"),
    ("la ley es constitucional", "la ley es inconstitucional"),
    ("El exministro Juan Pérez", "El ministro Juan Pérez"),
    ("murieron once personas", "murieron doce personas"),
    ("el diputado Pérez", "el diputado Páez"),
    ("el combustible subió un 5%", "el combustible subirá un 5%"),
    ("la deuda llegó a mil millones", "la deuda llegó a mil billones"),
    ("transfirió los fondos a la Intendencia", "transfirió los fondos de la Intendencia"),
    ("Serán imputados Pérez y García", "Serán imputados Pérez o García"),
])
def test_cambio_de_contenido_es_edicion(a, b):
    assert not solo_estilo(a, b)


def test_suspensivos_de_una_cita_no_hacen_parcial_la_captura():
    cita = "El senador dijo: \"(…) no vamos a votar\" y agregó \"(…) es una vergüenza\".\n"
    quitada = "El ministro admitió que recibió el dinero de la empresa."
    assert not es_parcial(cita + BASE)
    pares = comparar(cita + BASE + "\n" + quitada, cita + BASE)
    assert len(pares) == 1 and pares[0]["antes"] == quitada


def test_aviso_de_audio_no_hace_parcial_la_captura():
    aviso = "Para escuchar este artículo necesitás tener una cuenta de pago en la diaria. Ingresá o suscribite. Exclusivo para suscriptores\n"
    assert not es_parcial(aviso + BASE)
    quitada = "El ministro admitió que recibió el dinero de la empresa."
    assert len(comparar(aviso + BASE + "\n" + quitada, aviso + BASE)) == 1


def test_linea_corta_de_datos_no_es_titular():
    assert len(comparar(BASE + "\nFallecidos: 12\nHeridos: 40", BASE + "\nFallecidos: 12")) == 1


def test_oracion_con_punto_parecida_a_un_titular_del_medio_cuenta():
    titulares = [{"fiscal", "imputó", "a", "pérez", "por", "lavado", "de", "activos"}]
    quitada = "El fiscal imputó a Pérez por lavado de activos."
    assert len(comparar(BASE + "\n" + quitada, BASE, titulares)) == 1


def test_fecha_de_actualizacion_no_es_edicion():
    assert comparar(BASE + "\nActualizado el 29/11/2026 a las 10:45", BASE + "\nActualizado el 30/11/2026 a las 18:02") == []


def test_titulo_sin_en_vivo_no_es_cambio():
    assert titulo_equivalente(
        "🔴 En vivo: la ministra Cristina Lustemberg es interpelada en Diputados",
        "La ministra Cristina Lustemberg es interpelada en Diputados",
    )
    assert not titulo_equivalente(
        "En vivo: Casaretto en interpelación a Lustemberg: “Se le mintió al Parlamento”",
        "Interpelación a Lustemberg: la ministra reconoció que faltó argumentar la reducción",
    )


def test_estilo_en_todo_el_texto_no_deja_ediciones():
    despues = BASE.replace("143.852", "143.852,").replace("Corte Electoral", "corte electoral")
    assert comparar(BASE, despues) == []


def test_dato_cambiado_queda_con_su_oracion():
    despues = BASE.replace("los jubilados", "las empresas")
    pares = comparar(BASE, despues)
    assert len(pares) == 1
    assert "los jubilados" in pares[0]["antes"] and "las empresas" in pares[0]["despues"]
    assert pares[0]["contexto"].startswith("El Banco de Previsión")


def test_parrafo_agregado():
    agregado = "Su hermano fue procesado con prisión por el mismo caso por el que se procesó a Roqueta."
    pares = comparar(BASE, BASE + "\n" + agregado)
    assert pares == [{"antes": "", "despues": agregado, "contexto": BASE.split("\n")[-1]}]


def test_titular_de_otra_nota_no_es_edicion():
    """Subrayado mete titulares de otras notas como líneas sueltas, sin punto."""
    a = BASE.replace("\nEl directorio", "\nLema cuestionó la gestión de la basura en Montevideo y dijo que se \"necesita un cambio tajante\"\nEl directorio")
    b = BASE.replace("\nEl directorio", "\nCumbre del Mercosur se realiza esta semana en Montevideo: Lubetkin repasó la agenda\nEl directorio")
    assert comparar(a, b) == []


def test_captura_parcial_con_trozos_distintos():
    """la diaria muestra trozos sueltos con «…» y cada captura corta en otro lado."""
    a = (
        "La directora del hospital renunció ante las autoridades del centro hospitalario.\n"
        "…según informó en su momento El Observador. En este… …guardias en el centro en agosto.\n"
        "Ingresá o suscribite. - 9 minutos de lectura"
    )
    b = (
        "La directora del hospital renunció ante las autoridades del centro.\n"
        "…según informó en su momento El Observador. En este caso,… …el centro en agosto.\n"
    )
    assert es_parcial(a)
    assert comparar(a, b) == []


def test_aviso_de_muro_de_pago_no_es_edicion():
    assert comparar(BASE, BASE + "\nPara escuchar este artículo necesitás tener una cuenta de pago en la diaria. Ingresá o suscribite. Exclusivo para suscriptores") == []
    assert comparar(BASE + "\n- DOLARUS$40.61 - EURO€44.40", BASE) == []


def test_oracion_reescrita_en_captura_parcial_si_cuenta():
    a = "…con la representación de los trabajadores, según el escrutinio de la Corte… …otra cosa."
    b = "…con la representación de las empresas, según el escrutinio de la Corte… …otra cosa."
    pares = comparar(a, b)
    assert len(pares) == 1 and "las empresas" in pares[0]["despues"]


def test_correccion_al_pie():
    nota = "\n--- *En una primera versión de esta nota Búsqueda informó por error que la ministra analizó el expediente el 14 de enero de 2025."
    pares = comparar(BASE, BASE + nota)
    assert len(pares) == 1 and "por error" in pares[0]["despues"]
