"""Behaviour contracts for files attached to school items: their text in Zizi's context, a
download link only for those allowed to see the item, and reading Office files."""

import io
import os
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from zizi_core import add_member, connect, link_identity, resolve
from zizi_core.devices import create_pairing_code
from zizi_core.school import add_attachment, attachment_file, link_child, lines, store
from zizi_app.server import make_app
from zizi_edupage.attachments import listed, text_of
from tests.test_app import FakeVoice

TODAY = date(2026, 10, 26)
H = {"X-Zizi": "1"}


def family(db_path, files_dir):
    db = connect(db_path)
    link_identity(db, add_member(db, "Otec", "parent"), "cli", "otec")
    for name in ("Livia", "Kamila"):
        link_identity(db, add_member(db, name, "child"), "cli", name.lower())
    link_child(db, "zs", "1", "Lívia", "3.B")
    link_child(db, "zs", "2", "Kamila", "4.A")
    store(db, "zs", [{"event_id": 1, "kind": "message", "recipient": "4.A", "author": "Učiteľka",
                      "ts": "2026-10-26T15:18", "text": "Zasielam prezentáciu z dnešnej hodiny."},
                     {"event_id": 2, "kind": "message", "recipient": "Rodičia 4.A", "author": "Učiteľka",
                      "ts": "2026-10-26T16:00", "text": "Pozvánka na združenie."}])
    for event, name, text in (("1", "oktober.pptx", "Snímka 1: Vyučovanie v maskách?"),
                              ("2", "pozvanka.pdf", "Združenie v utorok")):
        path = Path(files_dir) / name
        path.write_bytes(b"PK slides")
        add_attachment(db, "zs", event, name, str(path), text)
    return db


class AttachmentContextTest(unittest.TestCase):
    def setUp(self):
        self.files = tempfile.mkdtemp()
        self.db = family(":memory:", self.files)
        self.who = {n: resolve(self.db, "cli", n) for n in ("otec", "livia", "kamila")}

    def test_question_about_the_presentation_gets_its_text_and_link(self):
        found = "\n".join(lines(self.db, self.who["kamila"], "co bolo v tej prezentacii", TODAY))
        self.assertIn("Vyučovanie v maskách?", found)
        self.assertIn("/priloha/1", found)

    def test_parents_item_names_the_child_of_that_class_and_the_weekday(self):
        found = "\n".join(lines(self.db, self.who["otec"], "posli mi to pdf zo skoly", TODAY))
        self.assertIn("pondelok 26.10. Učiteľka → Rodičia 4.A (týka sa: Kamila)", found)

    def test_another_child_does_not_get_it(self):
        found = "\n".join(lines(self.db, self.who["livia"], "posli mi prezentaciu", TODAY))
        self.assertNotIn("oktober.pptx", found)
        self.assertIsNone(attachment_file(self.db, self.who["livia"], 1))

    def test_parent_and_the_child_may_download(self):
        for who in ("otec", "kamila"):
            self.assertEqual(attachment_file(self.db, self.who[who], 1)[0], "oktober.pptx")

    def test_attachment_for_the_parents_stays_with_the_parents(self):
        self.assertIsNone(attachment_file(self.db, self.who["kamila"], 2))
        self.assertEqual(attachment_file(self.db, self.who["otec"], 2)[0], "pozvanka.pdf")
        self.assertIn("/priloha/2", "\n".join(lines(self.db, self.who["otec"], "posli mi to pdf zo skoly", TODAY)))


class AttachmentDownloadTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.mkdtemp()
        self.db = family(os.path.join(tmp, "zizi.db"), tmp)
        self.otec = resolve(self.db, "cli", "otec")
        app = make_app("kluc", FakeVoice(), db_path=os.path.join(tmp, "zizi.db"), uploads=Path(tmp) / "uploads",
                       credentials_path=Path(tmp) / "credentials.json")
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def as_member(self, member):
        self.client.session.cookie_jar.clear()
        code = create_pairing_code(self.db, self.otec, member)
        await self.client.post("/api/pair", json={"code": code, "name": "telefón"}, headers=H)

    async def test_allowed_device_downloads_the_file(self):
        await self.as_member("Kamila")
        resp = await self.client.get("/priloha/1")
        self.assertEqual(resp.status, 200)
        self.assertEqual(await resp.read(), b"PK slides")
        self.assertIn("oktober.pptx", resp.headers["Content-Disposition"])

    async def test_other_child_and_unpaired_browser_get_nothing(self):
        self.assertEqual((await self.client.get("/priloha/1")).status, 401)
        await self.as_member("Livia")
        self.assertEqual((await self.client.get("/priloha/1")).status, 404)


def office(entries: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, xml in entries.items():
            archive.writestr(name, xml)
    return buffer.getvalue()


class ReadingFilesTest(unittest.TestCase):
    def test_slides_are_read_in_order(self):
        data = office({"ppt/slides/slide10.xml": "<p:sld><a:p><a:r><a:t>Koniec</a:t></a:r></a:p></p:sld>",
                       "ppt/slides/slide2.xml": "<p:sld><a:p><a:r><a:t>Konštantín &amp; Metod</a:t></a:r></a:p></p:sld>"})
        self.assertEqual(text_of("x.pptx", data), "Snímka 2: Konštantín & Metod\nSnímka 10: Koniec")

    def test_word_paragraphs_become_lines(self):
        data = office({"word/document.xml": "<w:body><w:p><w:r><w:t>Cudzie</w:t></w:r><w:r><w:t xml:space=\"preserve\">"
                                            " slová</w:t></w:r></w:p><w:p><w:r><w:t>Druhý</w:t></w:r></w:p></w:body>"})
        self.assertEqual(text_of("poznamky.docx", data), "Cudzie  slová\nDruhý")

    def test_both_ways_edupage_lists_attachments(self):
        self.assertEqual(listed({"attachements": '{"/e/1": "a.pptx"}'}), [("/e/1", "a.pptx")])
        self.assertEqual(listed({"attachments": [{"src": "/e/2", "name": "b.jpg"}], "attachements": []}),
                         [("/e/2", "b.jpg")])
