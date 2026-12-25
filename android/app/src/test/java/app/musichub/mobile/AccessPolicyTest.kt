package app.musichub.mobile
import org.junit.Assert.*
import org.junit.Test
class AccessPolicyTest {
    @Test fun releaseTransport() {
        assertEquals("https://home.example/hub",baseURL("https://home.example/hub/",false).toString())
        assertFails { baseURL("http://10.0.2.2:8765",false) };assertFails{baseURL("https://alice:secret@example.com",false)}
        assertFails{baseURL("https://example.com?a=x",false)}
    }
    @Test fun explicitDebugLoopbackOnly() {
        assertEquals("10.0.2.2",baseURL("http://10.0.2.2",true).host)
        assertFails{baseURL("http://192.168.1.12",true)}
    }
    @Test fun officialTargetsNotLookalikes() {
        assertTrue(officialLink("https://musicbrainz.org/release/123"))
        assertFalse(officialLink("https://musicbrainz.org.evil.example/a"));assertFalse(officialLink("http://musicbrainz.org/a"))
        assertFalse(officialLink("file:///data/local/tmp/test"));assertFalse(officialLink("https://foo@open.spotify.com/track"))
        assertFalse(officialLink("https://open.spotify.com:444/track"))
    }
    @Test fun navidromeNeverGetsHubToken() {
        val api=Api(Profile("http://127.0.0.1:8080","only-hub","http://127.0.0.1:4533","only-nav"))
        val req=api.audio("hub-id","server-id",false)
        assertEquals(4533,req.url.port); assertEquals("server-id",req.url.queryParameter("id"))
        assertEquals("only-nav",req.url.queryParameter("apiKey")); assertNull(req.header("Authorization"))
        assertFalse(req.url.toString().contains("only-hub"))
    }
    @Test fun refusesRedirectsAndUntrustedPaths() {
        val api=Api(Profile("http://127.0.0.1:8080/Hub","test","",""))
        assertFalse(http.followRedirects); assertFalse(http.followSslRedirects)
        assertFails{api.hub("https://elsewhere.example/test")}
        assertFails{api.hub("/v1/../admin")}; assertFails{api.hub("/v1/f?q=1")}
        assertEquals("/Hub/v1/health",api.hub("/v1/health").encodedPath)
    }
    private fun assertFails(block:()->Unit){assertTrue(runCatching(block).isFailure)}
}
