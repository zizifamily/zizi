"""Behaviour contracts for the family's zizifamily.com address."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from zizi_app import family_address, tls
from zizi_app.relay_client import RelayClient
from zizi_core import credentials


class FamilyAddressTest(unittest.TestCase):
    def setUp(self):
        folder = Path(tempfile.mkdtemp())
        store = folder / "credentials.json"
        get, put = credentials.get, credentials.put   # never the real credentials file
        for name, value in [("TLS_DIR", folder / "tls"), ("DOMAIN_PATH", folder / "tls" / "domain"),
                            ("PROVIDER_PATH", folder / "tls" / "provider"), ("MOVED_PATH", folder / "tls" / "moved"),
                            ("HOME_PATH", folder / "tls" / "home")]:
            self.enterContext(mock.patch.object(tls, name, value))
        self.enterContext(mock.patch.object(credentials, "get", lambda key: get(key, store)))
        self.enterContext(mock.patch.object(credentials, "put", lambda values: put(values, store)))

    def test_joining_sets_the_address_and_the_service_as_dns_provider(self):
        self.assertIsNone(family_address.family())
        self.assertEqual(family_address.join("k7f3qx", "tajny"), "k7f3qx.zizifamily.com")
        self.assertEqual(tls.domain(), "k7f3qx.zizifamily.com")
        self.assertEqual(tls.provider(), "httpreq")
        self.assertEqual(tls.dns_env("httpreq")["HTTPREQ_ENDPOINT"], "https://api.zizifamily.com/acme")
        self.assertEqual(family_address.family(), ("k7f3qx", "tajny"))
        self.assertEqual(tls.home_name(), "doma.k7f3qx.zizifamily.com")

    def test_the_old_address_leads_to_the_new_one(self):
        tls.move_to("zizi.example.sk")
        self.assertIsNone(tls.redirect_for("zizi.example.sk"))
        family_address.join("k7f3qx", "tajny")
        self.assertEqual(tls.redirect_for("zizi.example.sk:443"), "k7f3qx.zizifamily.com")
        self.assertEqual(tls.redirect_for("ZIZI.example.sk"), "k7f3qx.zizifamily.com")
        self.assertIsNone(tls.redirect_for("k7f3qx.zizifamily.com"))
        self.assertIsNone(tls.redirect_for("192.168.1.78:8770"))
        family_address.join("k7f3qx", "tajny")   # joining again keeps a single entry
        self.assertEqual(tls.moved_from(), ["zizi.example.sk"])

    def test_own_domain_is_not_a_zizifamily_address(self):
        tls.TLS_DIR.mkdir(parents=True)
        tls.PROVIDER_PATH.write_text("websupport\n")
        credentials.put({tls.DNS_ENV: json.dumps({"WEBSUPPORT_API_KEY": "k"})})
        self.assertIsNone(family_address.family())

    def test_report_sends_the_address_with_the_family_key(self):
        seen = {}

        def opener(request, timeout):
            seen["auth"], seen["body"] = request.headers["Authorization"], json.loads(request.data)
            seen["agent"] = request.get_header("User-agent")
            return io.BytesIO(json.dumps({"host": "k7f3qx.zizifamily.com", "ip": "192.168.1.5"}).encode())
        self.assertTrue(family_address.report("k7f3qx", "tajny", "192.168.1.5", opener=opener))
        self.assertEqual(seen["body"], {"ip": "192.168.1.5", "via": "home"})
        self.assertTrue(seen["auth"].startswith("Basic "))
        self.assertEqual(seen["agent"], "zizi")

    def test_report_survives_the_service_being_down(self):
        def opener(request, timeout):
            raise OSError("offline")
        self.assertFalse(family_address.report("k7f3qx", "tajny", "192.168.1.5", opener=opener))
        self.assertIsNone(family_address.status("k7f3qx", "tajny", opener=opener))

    def test_relay_client_offers_only_the_family_name_and_pins_the_relay(self):
        client = RelayClient(Path(tempfile.mkdtemp()), Path("/nonexistent/frpc"))
        config = client._write("k7f3qx", "tajny", {"host": "relay.zizifamily.com", "port": 7000, "token": "t",
                                                   "ca": "-----BEGIN CERTIFICATE-----"})
        self.assertIn('customDomains = ["k7f3qx.zizifamily.com"]', config)
        self.assertIn('transport.tls.serverName = "relay.zizifamily.com"', config)
        self.assertIn(f'trustedCaFile = "{client.folder / "relay.crt"}"', config)
        self.assertIn('webServer.addr = "127.0.0.1"', config)
        self.assertFalse(client.connected())

    def test_home_address_is_private(self):
        ip = family_address.home_address()
        if ip:
            self.assertFalse(ip.startswith("100."))


if __name__ == "__main__":
    unittest.main()
