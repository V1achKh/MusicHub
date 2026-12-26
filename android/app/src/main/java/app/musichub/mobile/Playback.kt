package app.musichub.mobile

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.media3.common.*
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.ResolvingDataSource
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import androidx.work.*
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.util.UUID
import java.util.concurrent.TimeUnit

fun mediaItem(t:JSONObject,demo:Boolean):MediaItem {
    val id=t.getString("id")
    val uri=Uri.Builder().scheme("musichub").authority("local").appendPath(id)
        .appendQueryParameter("nav", t.str("navidrome_id")).appendQueryParameter("demo",if(demo)"1" else "0").build()
    return MediaItem.Builder().setMediaId(id).setUri(uri).setMediaMetadata(MediaMetadata.Builder()
        .setTitle(t.str("title")).setArtist(t.str("artist")).setAlbumTitle(t.str("album")).build()).build()
}

@androidx.annotation.OptIn(UnstableApi::class)
class PlaybackService: MediaSessionService(){
    private lateinit var player:ExoPlayer
    private var session:MediaSession?=null
    private val handler=Handler(Looper.getMainLooper())
    private var currentId="";private var sessionId=""; private var seq=0
    private var lastTick=0L
    private val scope=CoroutineScope(SupervisorJob()+Dispatchers.IO)
    private val tick=object:Runnable { override fun run(){emit("heartbeat");handler.postDelayed(this,15000)} }
    override fun onCreate(){
        super.onCreate()
        val src=DefaultDataSource.Factory(this,OkHttpDataSource.Factory(http))
        val resolved=ResolvingDataSource.Factory(src){spec->
            val u=spec.uri
            require(u.scheme=="musichub" && u.authority=="local" && u.pathSegments.size==1)
            val id=requireNotNull(u.lastPathSegment)
            val local=privateAudio(this,id)
            if(local.isFile) spec.withUri(Uri.fromFile(local)) else {
                val api=Api(Vault(this).get() ?: error("Подключение не настроено"))
                val r=api.audio(id,u.getQueryParameter("nav").orEmpty(),u.getQueryParameter("demo")=="1")
                spec.withUri(Uri.parse(r.url.toString())).withAdditionalHeaders(r.headers.toMultimap().mapValues{it.value.first()})
            }
        }
        player=ExoPlayer.Builder(this).setMediaSourceFactory(DefaultMediaSourceFactory(resolved)).build().apply{
            setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(),true)
            setHandleAudioBecomingNoisy(true)
            addListener(object:Player.Listener {
                override fun onMediaItemTransition(item:MediaItem?,reason:Int) {
                    if(currentId.isNotBlank()) emit("pause",0)
                    currentId=item?.mediaId.orEmpty();sessionId=UUID.randomUUID().toString();seq=0;lastTick=0
                    if(currentId.isNotBlank())emit("start",0)
                    if(isPlaying) lastTick=SystemClock.elapsedRealtime()
                }
                override fun onIsPlayingChanged(isPlaying:Boolean){
                    emit(if(isPlaying)"resume" else "pause")
                    lastTick=if(isPlaying) SystemClock.elapsedRealtime() else 0
                    handler.removeCallbacks(tick);if(isPlaying)handler.postDelayed(tick,15000)
                }
                override fun onPlaybackStateChanged(state:Int){ if(state==Player.STATE_ENDED)emit("ended") }
            })
        }
        session=MediaSession.Builder(this,player).build()
    }
    private fun emit(type:String,overrideDelta:Long?=null){
        val now=SystemClock.elapsedRealtime();val delta=overrideDelta ?: if(lastTick>0)(now-lastTick).coerceIn(0,20000) else 0
        if(lastTick>0)lastTick=now
        if(currentId.isBlank() || !getSharedPreferences("controls",0).getBoolean("history",false))return
        val id=UUID.randomUUID().toString()
        val row=obj("event_id" to id,"session_id" to sessionId,"sequence" to ++seq,"track_id" to currentId,
            "event_type" to type,"position_ms" to player.currentPosition.coerceAtLeast(0),
            "duration_ms" to player.duration.coerceAtLeast(0),"played_delta_ms" to delta,
            "client_recorded_at" to Instant.now().toString(),"context" to "manual_album")
        scope.launch { if(!getSharedPreferences("controls",0).getBoolean("history",false))return@launch
            HubDB.get(this@PlaybackService).dao().enqueue(Pending(id,"/v1/me/playback/events",obj("events" to JSONArray().put(row)).toString(),"POST",System.currentTimeMillis()))
            scheduleFlush(this@PlaybackService)
        }
    }
    override fun onGetSession(controllerInfo:MediaSession.ControllerInfo):MediaSession? =
        if(controllerInfo.packageName==packageName || controllerInfo.isTrusted)session else null
    override fun onDestroy(){handler.removeCallbacks(tick);session?.release();player.release();scope.cancel();super.onDestroy()}
}

fun scheduleFlush(ctx:Context){
    val job=OneTimeWorkRequestBuilder<OutboxWorker>().setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
        .setBackoffCriteria(BackoffPolicy.EXPONENTIAL,20,TimeUnit.SECONDS).build()
    WorkManager.getInstance(ctx).enqueueUniqueWork("flush",ExistingWorkPolicy.APPEND_OR_REPLACE,job)
}
class OutboxWorker(ctx:Context, params:WorkerParameters):CoroutineWorker(ctx,params){
    override suspend fun doWork():Result=withContext(Dispatchers.IO){
        val vault=Vault(applicationContext)
        val p=vault.get() ?: return@withContext Result.success()
        val controls=applicationContext.getSharedPreferences("controls",0)
        if(controls.getBoolean("outbox_auth",false))return@withContext Result.success()
        val dao=HubDB.get(applicationContext).dao();val api=Api(p)
        while(!isStopped){
            val pending=dao.first()
            if(pending.isEmpty())break
            for(item in pending){
                ensureActive()
                if(isStopped || vault.get()!=p)return@withContext Result.success()
                val historyEvent=item.path=="/v1/me/playback/events"
                try {
                    if(!historyEvent || controls.getBoolean("history",false)) {
                        api.req(item.method,item.path,JSONObject(item.json))
                    }
                    dao.done(item.key,item.at,item.json)
                }catch(e:HTTPError){
                    when(outboxAction(e.status,e.code,historyEvent)){
                        OutboxAction.RETRY -> return@withContext Result.retry()
                        OutboxAction.REAUTHORIZE -> {
                            if(vault.get()==p)controls.edit().putBoolean("outbox_auth",true).commit()
                            return@withContext Result.success()
                        }
                        OutboxAction.REJECT -> {
                            if(historyEvent && e.code=="forbidden")dao.done(item.key,item.at,item.json)
                            else dao.rejectPending(item,e.status)
                        }
                    }
                }catch(e:org.json.JSONException){
                    // A malformed queued payload cannot succeed on retry.
                    dao.rejectPending(item,400)
                }catch(e:IllegalArgumentException){
                    dao.rejectPending(item,400)
                }catch(e:java.io.IOException){
                    return@withContext Result.retry()
                }
            }
        }
        Result.success()
    }
}
/** Files are always obtained from the user's configured Navidrome or its own demo.
 * No general-purpose downloader/URL input. One transfer at a time enforces the quota. */
class OfflineWorker(ctx:Context,params:WorkerParameters):CoroutineWorker(ctx,params){
    companion object {private val lock=Mutex();private const val QUOTA=512L*1024*1024;private const val MAX=128L*1024*1024}
    override suspend fun doWork():Result=withContext(Dispatchers.IO) { lock.withLock {
        val ctx=applicationContext;val p=Vault(ctx).get() ?: return@withLock Result.failure()
        val id=inputData.getString("id") ?: return@withLock Result.failure()
        val nav=inputData.getString("nav").orEmpty();val demo=inputData.getBoolean("demo",false)
        val f=privateAudio(ctx,id);val part=java.io.File(f.parentFile,f.name+".part")
        val dao=HubDB.get(ctx).dao()
        try {
            val cap=minOf(MAX,QUOTA-dao.space()+if(f.isFile)f.length() else 0)
            require(cap>0)
            http.newCall(Api(p).audio(id,nav,demo)).execute().use{r->
                if(!r.isSuccessful)throw HTTPError(r.code)
                val b=requireNotNull(r.body);val mime=b.contentType()
                require(mime?.type !in setOf("text","image") && mime?.subtype !in setOf("json","xml","html"))
                require(b.contentLength()<=cap)
                var total=0L;b.byteStream().use{input->part.outputStream().use{output->
                    val buf=ByteArray(65536);while(true){ensureActive();if(isStopped)throw CancellationException()
                        val n=input.read(buf);if(n<0)break;total+=n;require(total<=cap);output.write(buf,0,n)}
                }}
                require(total>0 && (b.contentLength()<0 || b.contentLength()==total))
                check(Vault(ctx).get()==p);check(part.renameTo(f))
                dao.save(SavedTrack(id,inputData.getString("title").orEmpty(),inputData.getString("artist").orEmpty(),inputData.getString("album").orEmpty(),total))
            };Result.success()
        }catch(e:CancellationException){throw e}
        catch(e:Exception){if(e is java.io.IOException && e !is HTTPError && runAttemptCount<3)Result.retry() else Result.failure()}
        finally{part.delete()}
    }}
}
