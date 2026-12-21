"""Roble / Raíces (Comunidad de Madrid): a parent's login per child, a code asked once and the
session then kept; graded activities, official marks and observations become the same school
items as EduPage's, read only. A made-up Raíces stands in for the real one (pages as the
community describes them: nothing here comes from a real account)."""

import io
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import date
from email.message import Message
from pathlib import Path

from zizi_core import add_member, connect, credentials, school_accounts
import zizi_roble as rb

TODAY = date(2027, 3, 10)
ACTIVITIES = """<html><body><table><tr><td>
<table class="tablaDatos">
 <tr><th>Materia</th><th>Categoría</th><th>Diaria</th><th>Actividad evaluable</th><th>Inicio</th><th>Fin</th><th>Nota</th></tr>
 <tr><td>Matemáticas - Ana Inventada</td><td>Prueba escrita</td><td>N</td><td>Fracciones</td><td>08/03/2027</td><td>08/03/2027</td><td>7,5</td></tr>
 <tr><td>Lengua - Luis Ficticio</td><td>Examen</td><td>N</td><td>Comentario de texto</td><td>16/03/2027</td><td>16/03/2027</td><td></td></tr>
 <tr><td>Lengua - Luis Ficticio</td><td>Cuaderno</td><td>S</td><td>Revisión</td><td>01/04/2027</td><td>01/04/2027</td><td></td></tr>
</table></td></tr></table></body></html>"""
OFFICIAL = """<p>Año académico: 2026-2027</p><table><tr><th>Materia</th><th>Calificación 1ª evaluación</th></tr>
<tr><td>Matemáticas</td><td>Notable (7)</td></tr><tr><td>Música</td><td></td></tr></table>"""
OBSERVATIONS = """<table><tr><th>Fecha</th><th>Profesor</th><th>Observación</th></tr>
<tr><td>05/03/2027</td><td>Ana Inventada</td><td>Muy buena participación en clase.</td></tr></table>"""
STUDENTS = """<div id="lista">
<div class="filaCambioAlumno" onclick="cambia('X_ALUMNO=111&amp;X_MATRICULA=901')"><div class="filaCambioAlumno-texto">
 <span>Sofía Ejemplo Prueba</span><span>3º ESO A</span><span>IES Inventado</span></div></div>
<div class="filaCambioAlumno" onclick="cambia('X_ALUMNO=112&amp;X_MATRICULA=902')"><div class="filaCambioAlumno-texto">
 <span>Mateo Ejemplo Prueba</span><span>1º ESO B</span><span>IES Inventado</span></div></div></div>"""


def answer(body="", status=200, headers=(), charset="iso-8859-1"):
    raw = body.encode(charset) if isinstance(body, str) else body
    found = Message()
    found["Content-Type"] = f"text/html; charset={charset}"
    for name, value in headers:
        found[name] = value
    if status >= 300:
        return urllib.error.HTTPError("https://raices.madrid.org", status, "moved", found, io.BytesIO(raw))
    response = io.BytesIO(raw)
    response.status, response.headers = status, found
    return response


class FakeRaices:
    """Asks for a code (246810) when *double*; a signed-in session is its cookie in self.live."""

    def __init__(self, double=True):
        self.double, self.calls, self.live, self.number, self.chosen = double, [], set(), 0, None

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        assert url.hostname == "raices.madrid.org", url.hostname
        name = url.path.rsplit("/", 1)[-1]
        self.calls.append((request.get_method(), name))
        cookie = dict(p.split("=", 1) for p in (request.get_header("Cookie") or "").split("; ") if "=" in p)
        session = cookie.get("JSESSIONID")
        form = dict(urllib.parse.parse_qsl(request.data.decode(), keep_blank_values=True)) if request.data else {}
        query = dict(urllib.parse.parse_qsl(url.query))
        if name == "ComprobarMantenimiento.jsp":
            self.number += 1
            return answer(f"<script>var doubleFactor = {'true' if self.double else 'false'};</script>",
                          headers=[("Set-Cookie", f"JSESSIONID=S{self.number}; Path=/raiz_app")])
        if name == "ComprobarSeguridad.jsp":
            return answer("")
        if name == "ComprobarUsuarioExt.jsp":
            ok = (form["USUARIO"], form["CLAVECIFRADA"], form["C_INTERFAZ"]) == ("tutor.ejemplo", rb.encrypt("clave-1"), "SENECA")
            if not ok:
                return answer("<respuesta><correcto>NO</correcto><mensaje>Usuario o clave incorrectos</mensaje></respuesta>")
            if not self.double:
                self.live.add(session)
            return answer("<respuesta><correcto>SI</correcto><cadena>CAD-1</cadena></respuesta>")
        if name == "obtenerCodigo":
            assert form["datos"] == "CAD-1"
            return answer("<r><correcto>SI</correcto><mensaje>M-7</mensaje><texto>6** ** **34</texto></r>")
        if name == "confirmarCodigo":
            assert form["idMensaje"] == "M-7"
            if form["codigo"] != "246810":
                return answer("<r><correcto>NO</correcto></r>")
            self.live.add(session)
            return answer("<r><correcto>SI</correcto></r>")
        if session not in self.live:   # a signed-out session sees an empty page
            return answer("<html><body>Sesión caducada</body></html>")
        if name == "Acceso.jsp":
            return answer("", 302, [("Location", "/raiz_app/jsp/AccesoPerfil.jsp")])
        if name == "AccesoPerfil.jsp":
            return answer('<form><input type="hidden" name="X_USUARIO" value="77"><select name="CPERFILES">'
                          '<option value="TL">Tutor legal</option></select></form>')
        if name == "PuestosOrigenPerfil.jsp":
            assert (form["CPERFILES"], form["X_USUARIO"]) == ("TL", "77")
            return answer("")
        if name == "PaginaCodigos.jsp":
            return answer("var c_RegActEva = 'ACT';\nvar c_RegNotCurAct = 'OFI';\nvar c_RegObsComAlu = 'OBS';")
        if name == "PagMenu.jsp":
            return answer("<html>menu</html>")
        if name == "menuSeleccionAlumno.jsp":
            return answer(STUDENTS, charset="utf-8")
        if name == "cambiaAlumnoYMatricula.jsp":
            self.chosen = (query["X_ALUMNO"], query["X_MATRICULA"])
            return answer("")
        if name == "CEC.jsp":
            return answer("")
        if name == "Principal.jsp":
            assert self.chosen == ("111", "901")
            return answer({"ACT": ACTIVITIES, "OFI": OFFICIAL, "OBS": OBSERVATIONS}[query["COD_PAGINA"]], charset="utf-8")
        raise AssertionError(name)


class RobleTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        self.sofia = add_member(self.conn, "Sofía", "child")
        self.mateo = add_member(self.conn, "Mateo", "child")
        self.tmp = tempfile.TemporaryDirectory()
        self.secrets = Path(self.tmp.name) / "credentials.json"

    def tearDown(self):
        self.tmp.cleanup()

    def add_with_code(self, server, member, code="246810"):
        with self.assertRaises(school_accounts.CodeNeeded) as asked:
            rb.add(self.conn, "tutor.ejemplo", "clave-1", member, self.secrets, opener=server)
        self.assertEqual(str(asked.exception), "6** ** **34")
        return rb.add(self.conn, "tutor.ejemplo", "clave-1", member, self.secrets, code=code,
                      pending=asked.exception.pending, opener=server)

    def test_the_password_is_scrambled_like_the_web_page_does(self):
        self.assertEqual(rb.encrypt("ab"), str(pow(9798, rb.RAICES_RSA_E, rb.RAICES_RSA_N)))
        self.assertNotIn("clave", rb.encrypt("clave-1"))

    def test_a_wrong_password_is_not_kept(self):
        with self.assertRaisesRegex(rb.RobleError, "incorrectos"):
            rb.add(self.conn, "tutor.ejemplo", "mala", self.sofia, self.secrets, opener=FakeRaices())
        self.assertEqual(rb.accounts(self.conn), [])

    def test_a_wrong_code_is_refused(self):
        with self.assertRaises(rb.RobleError):
            self.add_with_code(FakeRaices(), self.sofia, code="000000")
        self.assertEqual(rb.accounts(self.conn), [])

    def test_the_code_is_asked_once_and_the_session_kept(self):
        server = FakeRaices()
        sofia = self.add_with_code(server, self.sofia)
        self.assertEqual((sofia["student"], sofia["school"], sofia["class"]), ("111:901", "IES Inventado", "3º ESO A"))
        mateo = rb.add(self.conn, "tutor.ejemplo", "clave-1", self.mateo, self.secrets, opener=server)
        self.assertEqual(mateo["student"], "112:902")   # the same login, the other child, no new code
        self.assertEqual([c for c in server.calls if c[1] == "obtenerCodigo"], [("POST", "obtenerCodigo")])

    def test_without_a_second_code_nothing_is_kept_but_the_password(self):
        account = rb.add(self.conn, "tutor.ejemplo", "clave-1", self.sofia, self.secrets, opener=FakeRaices(double=False))
        self.assertIsNone(credentials.get(f"roble.{account['id']}.device", self.secrets))

    def test_activities_marks_and_observations_land_with_the_child(self):
        server = FakeRaices()
        account = self.add_with_code(server, self.sofia)
        signed_in = len(server.calls)
        self.assertEqual(rb.sync_account(self.conn, account, "clave-1", TODAY, server, self.secrets), 4)
        self.assertNotIn("ComprobarUsuarioExt.jsp", {n for _, n in server.calls[signed_in:]})   # the kept session
        self.assertEqual({m for m, _ in server.calls[signed_in:]}, {"GET"})   # only reads
        rows = {}
        for r in self.conn.execute("SELECT * FROM school_events ORDER BY event_id"):
            rows.setdefault(r["kind"], []).append(r)
        self.assertTrue(all(r["member_id"] == self.sofia for k in rows.values() for r in k))
        self.assertEqual(sorted(r["text"] for r in rows["grade"]),
                         ["Známka - Matemáticas: 7,5 (Prueba escrita – Fracciones)",
                          "Známka - Matemáticas: Notable (7) (Calificación 1ª evaluación)"])
        self.assertEqual((rows["test"][0]["due"], rows["test"][0]["text"], rows["test"][0]["author"]),
                         ("2027-03-16", "Lengua: Examen – Comentario de texto", "Luis Ficticio"))
        self.assertEqual((rows["message"][0]["text"], rows["message"][0]["ts"], rows["message"][0]["author"]),
                         ("Observación: Muy buena participación en clase.", "2027-03-05T00:00", "Ana Inventada"))

    def test_an_ended_session_asks_the_parent_for_a_new_code(self):
        server = FakeRaices()
        account = self.add_with_code(server, self.sofia)
        server.live.clear()
        with self.assertRaisesRegex(rb.RobleError, "nový kód"):
            rb.sync_account(self.conn, account, "clave-1", TODAY, server, self.secrets)
        self.assertIsNone(credentials.get(f"roble.{account['id']}.device", self.secrets))


if __name__ == "__main__":
    unittest.main()
