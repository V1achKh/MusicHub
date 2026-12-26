import os
from unittest import TestCase, mock
from urllib.parse import parse_qs, urlsplit
import providers as p

MID = "33ada738-e362-457f-9408-3f211db4377f"
class MetadataTests(TestCase):
    def setUp(self):
        p._cache.clear()
        p._next_request = 0
        p._blocked_until = 0

    @mock.patch.dict(os.environ, {"MUSICHUB_MUSICBRAINZ_CONTACT":""})
    @mock.patch("providers._fetch")
    def test_denies_without_explicit_config(self, remote):
        with self.assertRaises(p.ProviderError) as ctx: p.discover("hello")
        self.assertEqual(ctx.exception.code, "source_disabled")
        remote.assert_not_called()

    @mock.patch.dict(os.environ, {"MUSICHUB_MUSICBRAINZ_CONTACT":"owner@example.org"})
    @mock.patch("providers._fetch")
    def test_fixed_origin_core_only_cache_and_rate_limit(self, remote):
        remote.return_value = {"count": 2, "recordings":[{"id":MID, "title":"Test", "artist-credit":[{"name":"Q"}], "tags":[{"name":"Foo"}], "url":"https://other.invalid/example", "ratings":{"x":1}}]}
        a = p.discover("Example?artist")
        self.assertEqual(a["items"][0]["official_url"], "https://musicbrainz.org/recording/"+MID)
        self.assertNotIn("tags",a["items"][0]); self.assertNotIn("ratings",a["items"][0])
        self.assertEqual(a["next_cursor"],"1")
        url = urlsplit(remote.call_args.args[0])
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "musicbrainz.org", "/ws/2/recording/"))
        self.assertEqual(parse_qs(url.query), {"fmt":["json"], "query":["Example?artist"], "limit":["10"], "offset":["0"]})
        self.assertEqual(p.discover("example?artist"), a)
        remote.assert_called_once()
        with self.assertRaises(p.ProviderError) as ctx: p.discover("Another")
        self.assertEqual(ctx.exception.status,429)

    @mock.patch("providers._fetch")
    def test_invalid_source_not_looked_up(self, remote):
        for bad in ["https://example.org", "youtube", ""]:
            with self.assertRaises(p.ProviderError): p.discover("x", bad)
        remote.assert_not_called()

    def test_malformed_external_id_dropped(self):
        out = p._normalize({"count":1,"artists":[{"id":"//bad.host/e","name":"No"}]}, "artist", 3, 0)
        self.assertEqual(out["items"],[])
