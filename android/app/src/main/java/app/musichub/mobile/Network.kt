package app.musichub.mobile

import android.content.Context
import android.net.Uri
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import okhttp3.*
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import okio.BufferedSink
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.security.KeyStore
import java.util.concurrent.TimeUnit
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

fun obj(vararg v: Pair<String,Any?>) = JSONObject().apply { v.forEach { put(it.first,it.second ?: JSONObject.NULL) } }
fun JSONObject.str(key:String) = if (isNull(key)) "" else optString(key)
fun JSONObject.rows(key:String="items"):List<JSONObject> = (optJSONArray(key) ?: JSONArray()).let { a -> (0 until a.length()).mapNotNull { a.optJSONObject(it) } }
fun seg(raw:String):String { require(raw.isNotEmpty() && raw != "." && raw != ".."); return Uri.encode(raw) }

data class Profile(val hub:String, val token:String, val nav:String, val key:String)
class Vault(ctx:Context) {
    private val pref=ctx.getSharedPreferences("private-connection", Context.MODE_PRIVATE)
    private fun secret(): SecretKey {
        val ks=KeyStore.getInstance("AndroidKeyStore").apply {load(null)}
        (ks.getKey("mh-v1",null) as? SecretKey)?.let {return it}
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder("mh-v1", KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build()); generateKey()
        }
    }
    fun get(): Profile? {
        val enc=pref.getString("cipher",null) ?: return null
        val iv=pref.getString("iv",null) ?: return null
        val plain=Cipher.getInstance("AES/GCM/NoPadding").run {
            init(Cipher.DECRYPT_MODE,secret(),GCMParameterSpec(128,Base64.decode(iv,Base64.NO_WRAP)))
            doFinal(Base64.decode(enc,Base64.NO_WRAP))
        }
        return JSONObject(String(plain, Charsets.UTF_8)).let {Profile(it.str("hub"),it.str("token"),it.str("nav"),it.str("key"))}
    }
    fun save(p:Profile) {
        val c=Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE,secret())
        val plain=obj("hub" to p.hub,"token" to p.token,"nav" to p.nav,"key" to p.key).toString().toByteArray()
        val enc=Base64.encodeToString(c.doFinal(plain),Base64.NO_WRAP)
        check(pref.edit().putString("cipher",enc).putString("iv",Base64.encodeToString(c.iv,Base64.NO_WRAP)).commit())
    }
    fun clear() { pref.edit().clear().commit() }
}

/** User-configured base and a tightly scoped debug exception for the emulator. No credentials in base URLs. */
fun baseURL(text:String, debug:Boolean=BuildConfig.DEBUG):HttpUrl {
    val u=text.trim().trimEnd('/').toHttpUrlOrNull() ?: error("Неверный адрес")
    require(u.encodedUsername.isEmpty() && u.encodedPassword.isEmpty() && u.encodedQuery==null && u.fragment==null)
    require(u.isHttps || (debug && u.host in setOf("10.0.2.2","localhost","127.0.0.1"))) { "Нужен HTTPS" }
    return u
}
fun officialLink(raw:String):Boolean {
    val u=raw.toHttpUrlOrNull() ?: return false
    return u.isHttps && u.encodedUsername.isEmpty() && u.encodedPassword.isEmpty() &&
        u.port==443 && u.host in setOf("musicbrainz.org","listenbrainz.org","www.last.fm","open.spotify.com","music.yandex.ru","music.yandex.com","www.youtube.com","music.youtube.com","soundcloud.com","www.deezer.com")
}
val http:OkHttpClient=OkHttpClient.Builder().connectTimeout(10,TimeUnit.SECONDS).readTimeout(35,TimeUnit.SECONDS)
    .writeTimeout(180,TimeUnit.SECONDS).followRedirects(false).followSslRedirects(false).build()
class HTTPError(val status:Int,val code:String=""):IOException("HTTP "+status)
class Api(val profile:Profile) {
    fun hub(path:String):HttpUrl {
        require(path.startsWith("/v1/") && !path.contains("..") && !path.contains("?") && !path.contains("#"))
        return baseURL(profile.hub).newBuilder().addEncodedPathSegments(path.removePrefix("/")).build()
    }
    fun req(method:String,path:String,data:JSONObject?=null,query:Map<String,String> = emptyMap(),payload:RequestBody?=null): JSONObject {
        val url=hub(path).newBuilder().apply{query.forEach{(k,v)->addQueryParameter(k,v)}}.build()
        val body=payload ?: data?.toString()?.toRequestBody("application/json; charset=utf-8".toMediaType())
        val req=Request.Builder().url(url).header("Authorization","Bearer "+profile.token).method(method,body).build()
        return http.newCall(req).execute().use { r ->
            if(!r.isSuccessful) {
                val code=runCatching{JSONObject(r.peekBody(2048).string()).str("code")}.getOrDefault("")
                throw HTTPError(r.code,code)
            }
            val s=r.body?.string().orEmpty()
            try { if(s.isBlank()) JSONObject() else JSONObject(s) }
            catch(e:org.json.JSONException){throw IOException("Invalid Hub response",e)}
        }
    }
    fun verifyNavidrome() {
        if(profile.nav.isBlank() && profile.key.isBlank()) return
        require(profile.nav.isNotBlank() && profile.key.isNotBlank())
        val url=baseURL(profile.nav).newBuilder().addPathSegments("rest/ping.view").addQueryParameter("v","1.16.1")
            .addQueryParameter("c","MusicHub").addQueryParameter("f","json").addQueryParameter("apiKey",profile.key).build()
        http.newCall(Request.Builder().url(url).build()).execute().use { r ->
            if(!r.isSuccessful)throw HTTPError(r.code)
            if(r.body?.let{JSONObject(it.string()).optJSONObject("subsonic-response")?.str("status")}!="ok")throw HTTPError(401)
        }
    }
    fun audio(track:String,navId:String,demo:Boolean):Request {
        if(demo) return Request.Builder().url(hub("/v1/demo/audio/"+seg(track))).header("Authorization","Bearer "+profile.token).build()
        require(navId.isNotBlank() && profile.key.isNotBlank()) { "Трек не проиндексирован или ключ Navidrome не настроен" }
        val url=baseURL(profile.nav).newBuilder().addPathSegments("rest/stream.view").addQueryParameter("id",navId)
            .addQueryParameter("v","1.16.1").addQueryParameter("c","MusicHub").addQueryParameter("apiKey",profile.key).build()
        return Request.Builder().url(url).build()
    }
    fun upload(ctx:Context,uri:Uri,filename:String,size:Long,meta:JSONObject):JSONObject {
        require(uri.scheme=="content" && size>0)
        val begin=req("POST","/v1/uploads",obj("filename" to filename,"size" to size)); val id=seg(begin.getString("id"))
        try {
            val payload=object: RequestBody() {
                override fun contentType()="application/octet-stream".toMediaType()
                override fun contentLength()=size
                override fun writeTo(sink:BufferedSink) {
                    var written=0L
                    ctx.contentResolver.openInputStream(uri)!!.use { input ->
                        val b=ByteArray(65536); while(true){ val n=input.read(b);if(n<0)break;written+=n;check(written<=size);sink.write(b,0,n) }
                    };check(written==size)
                }
            }
            req("PUT","/v1/uploads/"+id+"/content",payload=payload)
            return req("POST","/v1/uploads/"+id+"/commit",meta)
        } catch(e:Exception) { runCatching {req("DELETE","/v1/uploads/"+id)};throw e }
    }
}
