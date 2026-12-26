package app.musichub.mobile

import android.app.Application
import android.content.SharedPreferences
import android.net.Uri
import android.provider.OpenableColumns
import androidx.compose.runtime.*
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.work.*
import kotlinx.coroutines.*
import org.json.JSONObject
import java.util.concurrent.TimeUnit

private class ConnectionIssue(message:String):Exception(message)

class HubModel(app:Application):AndroidViewModel(app){
    val ctx=app
    private val vault=Vault(app)
    private val controls=app.getSharedPreferences("controls",0)
    val db=HubDB.get(app)
    var profile by mutableStateOf(runCatching{vault.get()}.getOrNull());private set
    var notice by mutableStateOf("")
    var busy by mutableStateOf(false);private set
    var demo by mutableStateOf(app.getSharedPreferences("controls",0).getBoolean("demo",false))
    var history by mutableStateOf(app.getSharedPreferences("controls",0).getBoolean("history",false))
    var unmetered by mutableStateOf(app.getSharedPreferences("controls",0).getBoolean("unmetered",true))
    var refresh by mutableIntStateOf(0)
    val saved=db.dao().saved()
    val rejected=db.dao().rejectedCount()
    var syncNeedsAuth by mutableStateOf(controls.getBoolean("outbox_auth",false));private set
    private val syncPreference=SharedPreferences.OnSharedPreferenceChangeListener { _, key ->
        if(key=="outbox_auth")syncNeedsAuth=controls.getBoolean("outbox_auth",false)
    }
    init { controls.registerOnSharedPreferenceChangeListener(syncPreference) }
    override fun onCleared(){controls.unregisterOnSharedPreferenceChangeListener(syncPreference);super.onCleared()}
    val api:Api get() = Api(requireNotNull(profile){"Нет подключения"})
    private val tasks=mutableListOf<Job>()
    fun errorText(e:Throwable):String=when(e){
        is ConnectionIssue -> e.message.orEmpty()
        is HTTPError -> when {
            e.code=="access_denied" -> "Hub заблокировал каталог. Восстанови доступ Navidrome на сервере и запусти синхронизацию."
            e.status in 300..399 -> "Укажи конечный HTTPS-адрес, на который ведёт перенаправление."
            e.status==401 || e.status==403 -> "Проверь ключ и права доступа."
            e.status==404 -> "Запись или функция недоступна."
            e.status==413 -> "Файл превышает лимит сервера."
            else -> "Сервер ответил HTTP "+e.status
        }
        is javax.net.ssl.SSLException -> "Сертификат сервера не принят. Проверь доверие к сертификату и совпадение имени сервера."
        is java.io.IOException ->"Нет соединения. Проверь адрес и сертификат сервера."
        is IllegalArgumentException ->"Некорректные данные или недопустимый адрес."
        else ->"Операция не выполнена. Проверь настройки и входные данные."
    }
    fun task(block:suspend ()->Unit){
        val job=viewModelScope.launch {busy=true; try{block()} catch(e:CancellationException){throw e}
            catch(e:Exception){notice=errorText(e)} finally{busy=false} }
        tasks.removeAll{it.isCompleted}; tasks.add(job)
    }
    fun checkHub(h:String,t:String,verified:(Profile,Boolean)->Unit)=task{
        val candidate=Profile(baseURL(h).toString().trimEnd('/'),t.trim(),"","")
        require(candidate.token.isNotBlank()){"Укажи токен Hub"}
        if(profile!=null && profile?.hub!=candidate.hub)throw ConnectionIssue("Для подключения другого Hub сначала заверши текущий сеанс.")
        val cfg=withContext(Dispatchers.IO){
            val api=Api(candidate)
            if(api.req("GET","/v1/health").str("status")!="ok")throw ConnectionIssue("По этому адресу MusicHub не ответил.")
            api.req("GET","/v1/me/history/settings")
            api.req("GET","/v1/config")
        }
        verified(candidate,cfg.optBoolean("demo"))
    }
    fun connect(checked:Profile,n:String,k:String,usingDemo:Boolean,connected:()->Unit)=task{
        if(!usingDemo && (n.isBlank()!=k.isBlank()))throw ConnectionIssue("Укажи адрес и персональный ключ Navidrome.")
        val candidate=if(usingDemo || n.isBlank())checked else checked.copy(nav=baseURL(n).toString().trimEnd('/'),key=k.trim())
        val existing=profile
        if(existing!=null && (existing.hub!=candidate.hub || existing.nav.isNotBlank() && existing.nav!=candidate.nav))
            throw ConnectionIssue("Для смены сервера сначала заверши текущий сеанс.")
        withContext(Dispatchers.IO){
            val api=Api(candidate)
            if(candidate.nav.isNotBlank())try {api.verifyNavidrome()} catch(e:Exception){
                if(e is CancellationException)throw e
                throw ConnectionIssue("Navidrome. "+errorText(e))
            }
            api.req("GET","/v1/catalog/tracks",query=mapOf("limit" to "1"))
            vault.save(candidate)
            controls.edit().remove("outbox_auth").putBoolean("demo",usingDemo).commit()
        }
        profile=candidate;demo=usingDemo;refresh++
        notice=if(demo)"Демонстрационная медиатека подключена" else "Медиатека подключена";scheduleFlush(ctx)
        connected()
    }
    fun logout(){
        tasks.forEach{it.cancel()};tasks.clear()
        task{
            WorkManager.getInstance(ctx).cancelAllWork().result.getOnIO()
            withContext(Dispatchers.IO){vault.clear();db.clearAllTables();java.io.File(ctx.filesDir,"offline").deleteRecursively()}
            ctx.getSharedPreferences("controls",0).edit().clear().commit();demo=false;history=false;profile=null;notice="Локальные данные удалены";refresh++
        }
    }
    suspend fun fetch(path:String,q:Map<String,String> = emptyMap()):JSONObject=withContext(Dispatchers.IO){api.req("GET",path,query=q)}
    suspend fun send(path:String,body:JSONObject,method:String="POST")=withContext(Dispatchers.IO){api.req(method,path,body)}
    suspend fun page(path:String,q:Map<String,String>):Pair<JSONObject,Boolean> = withContext(Dispatchers.IO){
        val key=path+q.toSortedMap().toString()
        try {
            val result=api.req("GET",path,query=q)
            db.dao().cache(Cached(key,result.toString()));db.dao().trim();result to false
        } catch(e:java.io.IOException){ if(e is HTTPError)throw e; val c=db.dao().get(key) ?: throw e;JSONObject(c.json) to true }
    }
    fun rate(kind:String,id:String,value:Int?,reaction:String)=task{
        val path="/v1/me/ratings/"+seg(kind)+"/"+seg(id)
        val data=obj("value" to value,"reaction" to reaction)
        withContext(Dispatchers.IO){db.dao().enqueue(Pending(path,path,data.toString(),"PUT",System.currentTimeMillis()))}
        scheduleFlush(ctx);notice="Оценка сохранена и поставлена в очередь синхронизации"
    }
    fun copyOffline(j:JSONObject){
        if(!j.optBoolean("local",true) || (!demo && j.str("navidrome_id").isBlank())){notice="Нет доступного локального аудиофайла";return}
        val id=j.getString("id")
        val job=OneTimeWorkRequestBuilder<OfflineWorker>().setInputData(workDataOf("id" to id,"nav" to j.str("navidrome_id"),"demo" to demo,
            "title" to j.str("title").take(200),"artist" to j.str("artist").take(200),"album" to j.str("album").take(200)))
            .setConstraints(Constraints.Builder().setRequiresBatteryNotLow(true).setRequiredNetworkType(if(unmetered)NetworkType.UNMETERED else NetworkType.CONNECTED).build())
            .addTag("offline-save").build()
        WorkManager.getInstance(ctx).enqueueUniqueWork("offline-"+id,ExistingWorkPolicy.KEEP,job);notice="Добавлено в очередь офлайн"
    }
    fun removeOffline(id:String)=task{withContext(Dispatchers.IO){privateAudio(ctx,id).delete();db.dao().remove(id)};notice="Офлайн-копия удалена"}
    fun setHistoryOptIn(enabled:Boolean)=task{
        if(!enabled){history=false;ctx.getSharedPreferences("controls",0).edit().putBoolean("history",false).commit();withContext(Dispatchers.IO){db.dao().purgeHistory()}}
        send("/v1/me/history/settings",obj("enabled" to enabled),"PUT")
        history=enabled;ctx.getSharedPreferences("controls",0).edit().putBoolean("history",enabled).apply();notice="Настройки истории сохранены"
    }
    fun fileInfo(uri:Uri):Pair<String,Long> {
        require(uri.scheme=="content")
        return ctx.contentResolver.query(uri,arrayOf(OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE),null,null,null)?.use { c->
            check(c.moveToFirst());c.getString(0).substringAfterLast('/').substringAfterLast('\\') to if(c.isNull(1))-1L else c.getLong(1)
        } ?: error("Файл недоступен")
    }
    fun upload(uri:Uri,title:String,artist:String,album:String)=task{
        val res=withContext(Dispatchers.IO){val (name,size)=fileInfo(uri)
            api.upload(ctx,uri,name,size,obj("title" to title.ifBlank{name.substringBeforeLast('.')},
                "artist" to artist.ifBlank{"Unknown"},"album" to album.ifBlank{"Singles"},"disc" to 1,"track" to 1))}
        notice="Файл принят: "+res.str("status");refresh++
    }
    suspend fun importPreview(uri:Uri,provider:String,account:String):JSONObject=withContext(Dispatchers.IO){
        val (name,size)=fileInfo(uri);require(size in 1..16_777_216L)
        val data=ctx.contentResolver.openInputStream(uri)!!.use { input ->
            val out=java.io.ByteArrayOutputStream(); val buf=ByteArray(32768)
            while(true){val n=input.read(buf);if(n<0)break;require(out.size()+n<=16_777_216);out.write(buf,0,n)}
            out.toString("UTF-8")
        }
        api.req("POST","/v1/imports",obj("provider" to provider,"source_account_key" to account,
            "filename" to name,"content" to data,"mode" to "merge"))
    }
}
private suspend fun <T> java.util.concurrent.Future<T>.getOnIO():T=withContext(Dispatchers.IO){get()}
