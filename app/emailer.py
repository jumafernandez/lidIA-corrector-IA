"""Correo saliente de LidIA.

Cada situación tiene su propio mensaje: el asunto, el cuerpo y lo que se explica cambian
según lo que el correo comunica. Nada de plantillas genéricas que sirvan para todo y no
digan nada — quien recibe tiene que entender de qué materia, de qué cursada y de qué
entrega le están hablando sin abrir la aplicación.

Todos salen de una dirección automática que nadie lee: el canal con el estudiantado es el
equipo docente, no este buzón. El pie lo dice sin dar vueltas.

Los mensajes van en dos partes, texto y HTML. La devolución se escribe en Markdown, así
que en texto plano llegaría con los asteriscos y los numerales a la vista; la parte HTML
la muestra como corresponde y los clientes que no la soportan siguen viendo el texto.
"""
import os
import re
import smtplib
from html import escape
from email.message import EmailMessage

from .texto import md


def smtp_configured() -> bool:
    return bool(os.environ.get("SMTP_HOST"))


def desvio() -> str:
    """Dirección a la que se desvía TODO el correo mientras se prueba, o cadena vacía.

    Con esto se puede probar el circuito completo sin escribirle a nadie real. El
    mensaje desviado dice a quién le hubiera llegado, y la aplicación avisa en pantalla
    que el desvío está puesto: si queda prendido en producción, se ve.
    """
    return os.environ.get("SMTP_DESVIAR_A", "").strip()


def url_absoluta(ruta: str = "") -> str:
    """Dirección pública de una ruta, para los enlaces de los correos."""
    return _app_url(ruta)


def _app_url(ruta: str = "") -> str:
    """URL pública de LidIA, si está declarada. Sin ella los correos no llevan enlace."""
    base = os.environ.get("APP_URL", "").strip().rstrip("/")
    return f"{base}{ruta}" if base else ""


def _cursada(course) -> str:
    """«Introducción a la Inteligencia Artificial 2026», tomado de los datos reales."""
    try:
        return (course['nombre'] or '').strip()
    except (KeyError, TypeError, IndexError):
        return ""


# Paleta del sitio del laboratorio (css/licdia-visual.css), para que el correo se vea
# de la misma familia que licdia.unlu.edu.ar.
_ACENTO = "#0b7f99"
_CIAN = "#3fd2f2"
_AMARILLO = "#f5b942"
_TINTA = "#0e1626"
_TEXTO = "#3a475c"
_TENUE = "#66758a"
_BORDE = "#e3e8ef"
_FONDO = "#f4f7fb"
# El muñeco va como PNG y no como el SVG del sitio: casi ningún cliente de correo
# dibuja SVG. Es decorativo, con alt vacío, y el encabezado se sostiene sin él
# para quien tenga las imágenes bloqueadas, que es lo habitual en Outlook.
_MARCA = "https://licdia.unlu.edu.ar/lidia/lidia-marca.png"
_FUENTE = "-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"

AVISO = ("Este es un correo automático de LidIA y nadie lee las respuestas. "
         "Las dudas se hablan con el equipo docente de la cursada.")

# El correo se maqueta con tablas y estilos en línea porque es lo único que respetan
# todos los clientes: Outlook ignora buena parte de una hoja de estilos y varios clientes
# móviles descartan el <style> entero. La hoja de abajo queda nada más que para lo que no
# se puede escribir en línea: el cuerpo de la devolución llega como HTML ya generado
# desde Markdown y no hay dónde meterle los atributos uno por uno.
_ESTILO = """
body{margin:0;padding:0;background:#f4f7fb;
font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;
font-size:15px;line-height:1.65;color:#3a475c}
p{margin:0 0 14px}
strong{color:#0e1626}
a{color:#0b7f99}
.chico{font-size:13px;color:#66758a}
.nota{display:inline-block;background:#e6f6fa;color:#0b7f99;border:1px solid #bfe8f2;
border-radius:10px;padding:9px 18px;font-weight:700;font-size:16px;margin:2px 0 16px}
.dev{border-top:1px solid #e3e8ef;padding-top:18px;margin:18px 0 6px}
.dev h1,.dev h2,.dev h3{font-size:15px;color:#0b7f99;margin:20px 0 6px}
.dev p,.dev li{margin:6px 0}
.dev ul,.dev ol{margin:6px 0;padding-left:22px}
@media (max-width:620px){.marco{width:100%!important}.pad{padding:26px 22px!important}}
"""


def _boton(enlace: str, texto: str) -> str:
    """Un botón de verdad: tabla con fondo, que es como se hacen en correo."""
    if not enlace or not texto:
        return ""
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin:8px 0 6px"><tr><td align="center" bgcolor="{_ACENTO}" '
        f'style="border-radius:999px"><a href="{enlace}" '
        f'style="display:inline-block;padding:13px 30px;border-radius:999px;'
        f'background:{_ACENTO};color:#ffffff;font-weight:700;font-size:15px;'
        f'text-decoration:none;font-family:{_FUENTE}">{texto}</a></td></tr></table>'
    )


def _armar(asunto: str, encabezado: str, subtitulo: str, cuerpo_txt: str,
           cuerpo_html: str, enlace: str = "", enlace_txt: str = "") -> tuple:
    """Devuelve (asunto, texto, html) con el marco común de todos los correos."""
    pie_txt = (f"\n{'-' * 44}\n{subtitulo}\nLICDIA - Universidad Nacional de Luján"
               f"\n\n{AVISO}\n")
    txt = f"{cuerpo_txt}\n"
    if enlace:
        txt += f"\n{enlace_txt}: {enlace}\n"
    txt += pie_txt

    sub = (f'<div style="margin:5px 0 0;font-family:{_FUENTE};font-size:13px;'
           f'color:{_TENUE}">{subtitulo}</div>' if subtitulo else "")
    # El pie no repite la dirección: el botón alcanza, y quien reciba el correo en texto
    # plano la tiene igual en el cuerpo.
    enlace_pie = ""

    html = f"""<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>{_ESTILO}</style></head>
<body style="margin:0;padding:0;background:{_FONDO};font-family:{_FUENTE};
font-size:15px;line-height:1.65;color:{_TEXTO}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
 style="background:{_FONDO};padding:30px 12px">
<tr><td align="center">
<table role="presentation" class="marco" width="600" cellpadding="0" cellspacing="0"
 border="0" style="width:600px;max-width:600px;background:#ffffff;
 border:1px solid {_BORDE};border-radius:16px;overflow:hidden">

<tr><td style="background:{_ACENTO};
 background-image:linear-gradient(100deg,{_TINTA} 0%,{_ACENTO} 70%,{_CIAN} 160%);
 padding:22px 30px 20px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
<td align="left" valign="middle">
<div style="font-family:{_FUENTE};font-size:25px;font-weight:700;color:#ffffff;
letter-spacing:.3px;line-height:1">Lid<span style="color:{_AMARILLO}">IA</span></div>
<div style="margin:7px 0 0;font-family:{_FUENTE};font-size:12px;color:#bfe8f2;
letter-spacing:1.1px;text-transform:uppercase">Entregas y devoluciones</div>
</td>
<td align="right" valign="middle" width="64">
<img src="{_MARCA}" width="58" height="58" alt=""
 style="display:block;width:58px;height:58px;border:0;outline:none">
</td></tr></table>
</td></tr>
<tr><td style="height:3px;background:{_CIAN};line-height:3px;font-size:0">&nbsp;</td></tr>

<tr><td class="pad" style="padding:30px 34px 4px;font-family:{_FUENTE}">
<div style="font-family:{_FUENTE};font-size:19px;font-weight:700;color:{_TINTA};
line-height:1.3">{encabezado}</div>{sub}
</td></tr>

<tr><td class="pad" style="padding:20px 34px 12px;font-family:{_FUENTE};font-size:15px;
line-height:1.65;color:{_TEXTO}">
{cuerpo_html}
{_boton(enlace, enlace_txt)}
</td></tr>

<tr><td class="pad" style="padding:8px 34px 30px">
<div style="border-top:1px solid {_BORDE};padding-top:16px;font-family:{_FUENTE};
font-size:12px;line-height:1.6;color:{_TENUE}">
<strong style="color:{_TEXTO}">LICDIA</strong> - Universidad Nacional de Luján<br>
{AVISO}{enlace_pie}
</div></td></tr>

</table>
<div style="font-family:{_FUENTE};font-size:11px;color:#9aa6ad;margin-top:14px">
Laboratorio de Investigación en Ciencia de Datos e Inteligencia Artificial
</div>
</td></tr></table>
</body></html>"""
    return asunto, txt, html


def _sin_md(texto: str) -> str:
    """Markdown a texto legible: saca los asteriscos y numerales que en un mail estorban."""
    t = re.sub(r"^#{1,6}\s*", "", texto or "", flags=re.M)
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*", r"\1", t)
    return t


# ------------------------------------------------------------------ situaciones

def devolucion_aprobada(alumno: str, course, assignment, feedback_md: str, nota=None,
                        grupal: bool = False) -> tuple:
    """El equipo docente firmó la corrección de una entrega final."""
    cursada = _cursada(course)
    inst = assignment["name"]
    asunto = f"Tu devolución de «{inst}» — {cursada}" if cursada else f"Tu devolución de «{inst}»"

    cual = f"la entrega de tu grupo en «{inst}»" if grupal else f"tu entrega de «{inst}»"
    intro = f"Hola {alumno}: el equipo docente revisó y validó la devolución de {cual}."
    nota_txt = "" if nota is None else f"\n\nNota: {nota:g} (de 10)."
    nota_html = "" if nota is None else f'<p class="nota">Nota: {nota:g} de 10</p>'

    return _armar(
        asunto, f"Devolución de «{inst}»", cursada,
        f"{intro}{nota_txt}\n\n{'-' * 44}\n\n{_sin_md(feedback_md)}",
        f"<p>{intro}</p>{nota_html}<div class=\"dev\">{md(feedback_md)}</div>",
        _app_url("/panel"), "Ver la devolución en LidIA",
    )


def entrega_reabierta(alumno: str, course, assignment, motivo: str = "",
                      grupal: bool = False) -> tuple:
    """El equipo docente reabrió la entrega: el estudiante, o su grupo, puede volver a presentar."""
    cursada = _cursada(course)
    inst = assignment["name"]
    cual = f"la entrega de tu grupo en «{inst}»" if grupal else f"tu entrega de «{inst}»"
    intro = (f"Hola {alumno}: el equipo docente reabrió {cual}. "
             f"{'Pueden' if grupal else 'Podés'} corregirla y volver a presentarla.")
    extra_txt = f"\n\nComentario del equipo docente:\n{motivo}" if motivo else ""
    extra_html = (f'<div class="dev">{md(motivo)}</div>' if motivo else "")

    return _armar(
        f"Reabrimos {cual} — {cursada}" if cursada else f"Reabrimos {cual}",
        f"Entrega reabierta: «{inst}»", cursada,
        f"{intro}{extra_txt}",
        f"<p>{intro}</p>{extra_html}",
        _app_url("/panel"), "Volver a presentar en LidIA",
    )


# ------------------------------------------------------------------ envío

def invitacion(nombre: str, login: str, enlace: str) -> tuple:
    """Primer ingreso: la cuenta existe y falta que su dueño le ponga contraseña."""
    saludo = f"Hola{', ' + nombre if nombre else ''}:"
    txt = (f"{saludo}\n\n"
           f"Te damos de alta en LidIA, el sistema de entregas y devoluciones del LICDIA.\n\n"
           f"Tu usuario es {login}. La contraseña la elegís vos con este enlace, que sirve una "
           f"sola vez y vence en una semana.\n\n"
           f"Si se te vence, pedí otro con el mismo usuario desde la pantalla de ingreso, "
           f"en «¿Olvidaste tu contraseña?»: ese camino sirve también para entrar "
           f"la primera vez.")
    html = (f"<p>{saludo}</p>"
            f"<p>Te damos de alta en <strong>LidIA</strong>, el sistema de entregas y devoluciones "
            f"del LICDIA.</p>"
            f"<p>Tu usuario es <strong>{login}</strong>. La contraseña la elegís vos con este "
            f"enlace, que sirve una sola vez y vence en una semana.</p>"
            f"<p class=\"chico\">Si se te vence, pedí otro con el mismo usuario desde la "
            f"pantalla de ingreso, en «¿Olvidaste tu contraseña?»: ese camino sirve "
            f"también para entrar la primera vez.</p>")
    return _armar("Tu acceso a LidIA", "Bienvenido a LidIA",
                  "", txt, html,
                  enlace, "Elegir mi contraseña")


def recuperacion(nombre: str, login: str, enlace: str) -> tuple:
    """Olvido: alguien pidió volver a entrar y hay que dejarlo elegir una nueva."""
    saludo = f"Hola{', ' + nombre if nombre else ''}:"
    # El mismo correo sirve para quien olvidó la contraseña y para quien nunca llegó a
    # ponerse una porque se le venció la invitación: no da por sentado que ya tenía una.
    txt = (f"{saludo}\n\n"
           f"Pediste un enlace para entrar a LidIA con el usuario {login}. Con él elegís tu "
           f"contraseña; sirve una sola vez y vence en dos horas.\n\n"
           f"Si no fuiste vos quien lo pidió, ignorá este mensaje: en tu cuenta no cambió "
           f"nada y nadie más puede usar el enlace.")
    html = (f"<p>{saludo}</p>"
            f"<p>Pediste un enlace para entrar a LidIA con el usuario <strong>{login}</strong>. "
            f"Con él elegís tu contraseña; sirve una sola vez y vence en dos horas.</p>"
            f"<p class=\"chico\">Si no fuiste vos quien lo pidió, ignorá este mensaje: en tu "
            f"cuenta no cambió nada y nadie más puede usar el enlace.</p>")
    return _armar("Tu enlace para entrar a LidIA", "Elegí tu contraseña",
                  "", txt, html,
                  enlace, "Elegir mi contraseña")


def _tarjeta(numero: int | str, titulo: str, pie: str) -> str:
    """Un número grande con su rótulo. Es lo primero que se ve y a veces lo único que se lee."""
    pie_html = (f'<div style="font-family:{_FUENTE};font-size:12px;color:{_TENUE};'
                f'margin-top:3px">{pie}</div>' if pie else "")
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'
        f' style="background:#f0f7fa;border:1px solid #d8e9ef;border-radius:12px">'
        f'<tr><td style="padding:14px 16px">'
        f'<div style="font-family:{_FUENTE};font-size:34px;font-weight:700;color:{_ACENTO};'
        f'line-height:1">{numero}</div>'
        f'<div style="font-family:{_FUENTE};font-size:13px;font-weight:700;color:{_TINTA};'
        f'margin-top:4px">{titulo}</div>{pie_html}'
        f'</td></tr></table>'
    )


def _alerta(a: dict) -> str:
    """Una línea de lo que apremia: el título, los datos al lado, el color diciendo cuánto."""
    urgente = a["nivel"] == "urgente"
    fondo, barra, color = (("#fff4cc", _AMARILLO, "#7a5200") if urgente
                           else ("#eef7fa", _CIAN, "#0a5f73"))
    datos = "".join(
        f'<span style="color:{color};opacity:.45;padding:0 7px">-</span>{escape(d)}'
        for d in a["datos"])
    cursada = (f'<div style="font-size:12px;color:{color};opacity:.75;margin-top:2px">'
               f'{escape(a["cursada"])}</div>' if a["cursada"] else "")
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'
        f' style="margin:0 0 8px"><tr>'
        f'<td width="4" style="background:{barra};font-size:0;line-height:0">&nbsp;</td>'
        f'<td style="background:{fondo};padding:10px 14px;font-family:{_FUENTE};'
        f'font-size:14px;line-height:1.45;color:{color}">'
        f'<strong style="color:{color}">{escape(a["titulo"])}</strong>{datos}{cursada}'
        f'</td></tr></table>'
    )


def aviso_estado(nombre: str, r: dict, enlace: str) -> tuple:
    """El estado de las cursadas de un docente: dos números y lo que apremia.

    No trae la lista de entregas ni de estudiantes a propósito. El correo sirve para
    decidir si hay que entrar, y para eso alcanzan un número y una alerta; el detalle está
    en la aplicación, que es además donde se puede hacer algo con él.
    """
    nombre = (nombre or "").strip()
    saludo = f"Hola{', ' + nombre if nombre else ''}:"
    n_f, n_a = r["para_firmar"], r["abiertas"]
    cierra = r["cierra_en"]

    partes = []
    if n_f:
        partes.append(f"{n_f} para firmar")
    if cierra is not None and cierra <= 7:
        partes.append("un plazo cierra hoy" if cierra == 0
                      else f"un plazo cierra en {cierra} día{'s' if cierra != 1 else ''}")
    elif n_a:
        partes.append(f"{n_a} instancia{'s' if n_a != 1 else ''} abierta{'s' if n_a != 1 else ''}")
    n_c = r.get("cerradas", 0)
    if n_c and not partes:
        # Único caso en que el cierre automático titula el correo: cuando es lo único que
        # pasó. Si además hay cosas para hacer, el asunto las nombra a ellas y el cierre
        # queda contado entre las alertas, que es donde corresponde.
        partes.append(f"{n_c} cursada{'s' if n_c != 1 else ''} cerrada{'s' if n_c != 1 else ''}")
    asunto = "LidIA: " + " - ".join(partes)
    encabezado = "Tus cursadas, de un vistazo"

    # --- los dos números ---
    espera = (f"la más vieja, hace {r['espera_max']} día{'s' if r['espera_max'] != 1 else ''}"
              if r["espera_max"] else "todas de hoy")
    faltan = (f"falta{'n' if r['faltan'] != 1 else ''} {r['faltan']} entrega"
              f"{'s' if r['faltan'] != 1 else ''}" if r["faltan"] else "")
    if faltan and r.get("en_curso"):
        faltan += f", {r['en_curso']} en curso"
    cajas = []
    if n_f:
        cajas.append((_tarjeta(n_f, "esperan tu firma", espera),
                      f"{n_f} esperan tu firma ({espera})"))
    if n_a:
        cajas.append((_tarjeta(n_a, "siguen recibiendo entregas", faltan),
                      f"{n_a} siguen recibiendo entregas"
                      + (f" ({faltan})" if faltan else "")))

    if not cajas and not r["alertas"]:
        # Quien llama decide si hay algo que decir; acá solo se redacta. Un correo con dos
        # ceros no se manda nunca, y es mejor que falle acá y con nombre que armar un
        # mensaje vacío y mandarlo. Las alertas cuentan: un aviso cuyo único contenido es
        # que se cerró una cursada sola no tiene números, pero tiene algo que decir.
        raise ValueError("no hay nada que informar: no se arma un aviso sin números ni"
                         " alertas")

    txt = [saludo, ""]
    for _, linea in cajas:
        txt.append(f"  {linea}")
    if cajas:
        txt.append("")

    html = [f"<p>{escape(saludo)}</p>"]
    if len(cajas) == 2:
        html.append(
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"'
            f' border="0" style="margin:2px 0 18px"><tr>'
            f'<td width="50%" valign="top" style="padding-right:5px">{cajas[0][0]}</td>'
            f'<td width="50%" valign="top" style="padding-left:5px">{cajas[1][0]}</td>'
            f'</tr></table>')
    elif cajas:
        html.append(f'<div style="margin:2px 0 18px">{cajas[0][0]}</div>')

    # --- lo que apremia ---
    if r["alertas"]:
        # Sin números arriba, lo único que trae el aviso es un cierre automático, y eso no
        # apremia: informa. El rótulo tiene que decir lo que hay abajo.
        rotulo = "Lo que apremia" if cajas else "Novedades"
        txt.append(f"{rotulo}:")
        html.append(f'<div style="font-family:{_FUENTE};font-size:13px;font-weight:700;'
                    f'color:{_TINTA};margin:0 0 9px">{rotulo}</div>')
        for a in r["alertas"]:
            marca = "!" if a["nivel"] == "urgente" else "-"
            txt.append(f"  {marca} {a['titulo']} - " + " - ".join(a["datos"]))
            if a["cursada"]:
                txt.append(f"      {a['cursada']}")
            html.append(_alerta(a))
        txt.append("")

    cierre_txt = ("El detalle está en LidIA. Este aviso lo pediste vos y lo podés cambiar o"
                  " apagar cuando quieras, en «Tu cuenta».")
    txt.append(cierre_txt)
    html.append(f'<p class="chico" style="margin-top:16px">{cierre_txt}</p>')

    return _armar(asunto, encabezado, "", "\n".join(txt), "".join(html),
                  enlace, "Ver el detalle")


def recordatorio_cierre(nombre: str, r: dict, enlace: str, cuenta: str) -> tuple:
    """Una entrega cierra en unos días y falta la de esta persona.

    Igual que el aviso al equipo docente: un número, lo que falta y a dónde ir. Lo que
    falta no es lo mismo para todos, y ahí está lo útil del correo: quien presentó una
    versión preliminar suele creer que ya entregó.
    """
    nombre = (nombre or "").strip()
    saludo = f"Hola{', ' + nombre if nombre else ''}:"
    inst, dias, n = r["instancia"], r["dias"], r["preliminares"]
    cierra = "cierra hoy" if dias <= 0 else "cierra mañana" if dias == 1 else f"cierra en {dias} días"

    ayuda = ""
    if r["reabierta"]:
        titulo, dato = "Falta volver a presentarla", "el equipo docente reabrió tu entrega"
    elif n:
        titulo = "Falta la definitiva de tu grupo" if r["grupo"] else "Falta tu entrega definitiva"
        dato = (f"{'ya presentaron' if r['grupo'] else 'ya presentaste'} {n}"
                f" versi{'ones' if n != 1 else 'ón'} preliminar{'es' if n != 1 else ''}")
        ayuda = ("Las versiones preliminares no cuentan como entrega: elegí la que quieras dar"
                 " por buena y marcala como definitiva.")
    else:
        titulo = "Falta la entrega de tu grupo" if r["grupo"] else "Falta tu entrega"
        if r["unica"]:
            dato = "se entrega una sola vez"
        else:
            dato = "todavía no hay ninguna versión presentada"
            ayuda = ("Estás a tiempo de presentar una versión preliminar, leer la devolución y"
                     " mejorarla antes de la definitiva.")

    tarjeta = _tarjeta(dias, f"día{'s' if dias != 1 else ''} para entregar", f"cierra {r['cuando']}") \
        if dias > 0 else _tarjeta("Hoy", "es el último día para entregar", f"cierra {r['cuando']}")
    ingreso = (f"Si todavía no entraste nunca, tu usuario es {r['usuario']} y la contraseña la"
               " elegís con «¿Olvidaste tu contraseña?», en la pantalla de ingreso."
               if r["usuario"] else "")
    cierre = (f"Si todavía falta, te lo recordamos de nuevo {r['sigue']}." if r["sigue"]
              else "No hay otro recordatorio antes del cierre.")
    cierre += " Podés apagar estos correos en"

    txt = [saludo, "", f"  «{inst}» {cierra}: {r['cuando']}", f"  ! {titulo} - {dato}", ""]
    txt += [t + "\n" for t in (ayuda, ingreso) if t]
    txt.append(f"{cierre} «Tu cuenta»{': ' + cuenta if cuenta else '.'}")

    tu_cuenta = f'<a href="{cuenta}" style="color:{_ACENTO}">Tu cuenta</a>' if cuenta else "«Tu cuenta»"
    html = [f"<p>{escape(saludo)}</p>", f'<div style="margin:2px 0 18px">{tarjeta}</div>',
            _alerta({"nivel": "urgente", "titulo": titulo, "datos": [dato], "cursada": ""})]
    html += [f'<p style="margin:14px 0 0">{escape(t)}</p>' for t in (ayuda, ingreso) if t]
    html.append(f'<p class="chico" style="margin-top:16px">{cierre} {tu_cuenta}.</p>')

    return _armar(f"«{inst}» {cierra} - {r['cursada']}", escape(f"«{inst}» {cierra}"),
                  r["cursada"], "\n".join(txt), "".join(html), enlace, "Ir a la entrega")


def enviar(to_addr: str, mensaje: tuple) -> tuple[bool, str]:
    """Manda un mensaje ya armado. Devuelve (enviado, detalle); nunca lanza."""
    asunto, txt, html = mensaje
    if not to_addr:
        return False, "No se envió ningún correo: no hay dirección cargada."
    if not smtp_configured():
        return False, "No se envió ningún correo: el servidor de correo no está configurado."

    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ.get("SMTP_USER", "")
    password = os.environ.get("SMTP_PASS", "")
    sender = os.environ.get("SMTP_FROM", user or "lidia@licdia.unlu.edu.ar")
    use_tls = os.environ.get("SMTP_TLS", "1") == "1"

    destino, real = to_addr, ""
    if d := desvio():
        destino, real = d, to_addr
        asunto = f"[desviado - era para {real}] {asunto}"
        nota = (f"Este correo estaba dirigido a {real} y se desvió acá porque LidIA está "
                f"en modo de prueba (SMTP_DESVIAR_A).")
        txt = f"*** {nota} ***\n\n{txt}"
        html = html.replace(
            '<div class="caja">',
            f'<div class="caja"><p style="background:#fff4cc;color:#8a5a00;padding:10px 12px;'
            f'border-radius:6px;font-size:13px;margin:0 0 18px">{nota}</p>', 1)

    msg = EmailMessage()
    msg["Subject"] = asunto
    msg["From"] = f"LidIA - LICDIA <{sender}>"
    msg["To"] = destino
    msg["Auto-Submitted"] = "auto-generated"   # que los autorespondedores no contesten
    msg.set_content(txt)
    msg.add_alternative(html, subtype="html")
    try:
        with smtplib.SMTP(host, port, timeout=30) as server:
            if use_tls:
                server.starttls()
            if user:
                server.login(user, password)
            server.send_message(msg)
        return True, f"Se envió un correo a {to_addr}."
    except Exception as exc:  # noqa: BLE001
        return False, f"No se pudo enviar el correo: {exc}"
