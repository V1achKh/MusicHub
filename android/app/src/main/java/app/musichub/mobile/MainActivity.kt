package app.musichub.mobile

import android.content.ComponentName
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.media3.common.*
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import androidx.work.WorkManager
import com.google.common.util.concurrent.ListenableFuture
import kotlinx.coroutines.delay
import org.json.JSONObject

class MainActivity:ComponentActivity(){
    private var future:ListenableFuture<MediaController>?=null
    private var controller by mutableStateOf<MediaController?>(null)
    override fun onCreate(state:Bundle?){super.onCreate(state)
        future=MediaController.Builder(this, SessionToken(this,ComponentName(this,PlaybackService::class.java))).buildAsync().also{ f->
            f.addListener({ if(!isDestroyed) controller=runCatching{f.get()}.getOrNull() },ContextCompat.getMainExecutor(this))
        }
        setContent { val vm:HubModel=viewModel()
            MaterialTheme(colorScheme=darkColorScheme(primary=Color(0xFFA8E6CB),secondary=Color(0xFFCBC2EE),
                surface=Color(0xFF141B1B), background=Color(0xFF0D1313))) {
                Surface(Modifier.fillMaxSize(),color=MaterialTheme.colorScheme.background){Main(vm,controller)}
            }
        }
    }
    override fun onDestroy(){future?.let{MediaController.releaseFuture(it)};future=null;super.onDestroy()}
}
@Composable private fun Head(title:String,sub:String=""){Text(title,style=MaterialTheme.typography.headlineSmall,fontWeight=FontWeight.Bold)
    if(sub.isNotEmpty())Text(sub,style=MaterialTheme.typography.bodySmall,color=MaterialTheme.colorScheme.secondary)}
@Composable private fun Field(value:String,onChange:(String)->Unit,label:String,secret:Boolean=false) {
    OutlinedTextField(value,onChange,Modifier.fillMaxWidth(),singleLine=true,label={Text(label)},
        visualTransformation=if(secret)PasswordVisualTransformation() else VisualTransformation.None)
}
@Composable private fun Actions(body:@Composable RowScope.()->Unit)=Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
    horizontalArrangement=Arrangement.spacedBy(4.dp),content=body)
@Composable private fun Action(label:String,enabled:Boolean=true,click:()->Unit){TextButton(onClick=click,enabled=enabled){Text(label)}}
@Composable private fun Band(content:@Composable ColumnScope.()->Unit){Card(Modifier.fillMaxWidth()){
    Column(Modifier.fillMaxWidth().padding(12.dp),verticalArrangement=Arrangement.spacedBy(3.dp),content=content)}}
@Composable private fun Main(vm:HubModel,c:MediaController?) {
    var tab by rememberSaveable{mutableStateOf("Медиатека")}
    var album by rememberSaveable{mutableStateOf("")};var albumLabel by rememberSaveable{mutableStateOf("")}
    var playlist by rememberSaveable{mutableStateOf("")};var playlistLabel by rememberSaveable{mutableStateOf("")}
    var artist by rememberSaveable{mutableStateOf("")};var artistLabel by rememberSaveable{mutableStateOf("")}
    var rate by remember{mutableStateOf<Triple<String,String,String>?>(null)}
    var reconnect by rememberSaveable{mutableStateOf(false)}
    fun play(rows:List<JSONObject>,start:Int=0) {
        if(c==null){vm.notice="Плеер ещё подключается";return}
        val playable=rows.filter{it.optBoolean("available",true) && (vm.demo || it.str("navidrome_id").isNotBlank() || privateAudio(vm.ctx,it.str("id")).isFile)}
        if(playable.isEmpty()){vm.notice="Нет аудиофайлов. Проверь синхронизацию с Navidrome.";return}
        playable.firstOrNull()?.str("album_id")?.takeIf{it.isNotBlank()}?.let{vm.ctx.getSharedPreferences("controls",0).edit().putString("lastAlbum",it).apply()}
        val index=playable.indexOfFirst{it.str("id")==rows.getOrNull(start)?.str("id")}.coerceAtLeast(0)
        c.setMediaItems(playable.map{mediaItem(it,vm.demo)},index,0);c.prepare();c.play()
    }
    LaunchedEffect(vm.profile==null){if(vm.profile==null){tab="Медиатека";album="";artist="";playlist=""}}
    Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(horizontal=14.dp,vertical=6.dp)){
        Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween){
            Text("MUSIC / HUB",color=MaterialTheme.colorScheme.primary,fontWeight=FontWeight.Bold)
            if(vm.profile!=null)Text(if(vm.demo)"ДЕМО" else "ЛИЧНАЯ КОЛЛЕКЦИЯ",style=MaterialTheme.typography.labelSmall)
        }
        if(vm.busy)LinearProgressIndicator(Modifier.fillMaxWidth())
        if(vm.notice.isNotBlank())Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween){
            Text(vm.notice,Modifier.weight(1f).padding(vertical=5.dp),style=MaterialTheme.typography.bodySmall);Action("×"){vm.notice=""}}
        if(vm.profile==null || reconnect){
            val closeSetup:()->Unit={reconnect=false}
            Connect(vm,closeSetup.takeIf{reconnect},closeSetup)
            return@Column
        }
        Actions { listOf("Медиатека","Для тебя","Внешний поиск","Добавить","Офлайн","Настройки").forEach{name->
            if(tab==name) Button(onClick={album="";artist="";playlist=""}){Text(name)} else Action(name){tab=name;album="";artist="";playlist=""}
        }}
        Spacer(Modifier.height(5.dp))
        Column(Modifier.weight(1f)){
            when{
                playlist.isNotBlank()->PlaylistView(vm,playlist,playlistLabel,{playlist=""},{r,i->play(r,i)})
                album.isNotBlank()->AlbumView(vm,album,albumLabel,{album=""},{r,i->play(r,i)},{j->rate=Triple("track",j.str("id"),j.str("title"))},{rate=Triple("album",album,albumLabel)})
                artist.isNotBlank()->ArtistView(vm,artist,artistLabel,{artist=""},{a->album=a.str("id");albumLabel=a.str("title")})
                tab=="Медиатека"->LibraryView(vm,{r,i->play(r,i)},{j->rate=Triple("track",j.str("id"),j.str("title"))},{j->album=j.str("id");albumLabel=j.str("title")},{j->artist=j.str("id");artistLabel=j.str("name")},{j->playlist=j.str("id");playlistLabel=j.str("name")})
                tab=="Для тебя"->Recs(vm){a->album=a.str("id");albumLabel=a.str("title")}
                tab=="Внешний поиск"->Discover(vm)
                tab=="Добавить"->Transfers(vm)
                tab=="Офлайн"->Offline(vm){rows,i->play(rows,i)}
                else->Settings(vm,{reconnect=true}){c?.stop();c?.clearMediaItems();vm.logout()}
            }
        }
        MiniPlayer(c,vm)
    }
    rate?.let { (kind,id,title)->
        var n by remember(id){mutableIntStateOf(0)};var react by remember(id){mutableStateOf("none")}
        LaunchedEffect(kind,id){runCatching{vm.fetch("/v1/me/ratings/"+seg(kind)+"/"+seg(id))}.onSuccess{n=it.optInt("value",0);react=it.str("reaction").ifBlank{"none"}}}
        AlertDialog(onDismissRequest={rate=null},title={Text(title)},text={Column{Text("Оценка: "+if(n==0)"без оценки" else n.toString()+"/5")
            Actions{(0..5).forEach{Action(if(it==0)"∅" else it.toString()){n=it}}}
            Actions{listOf("none" to "Нет реакции","like" to "Нравится","dislike" to "Не нравится").forEach{(key,s)->Action((if(react==key)"✓ " else "")+s){react=key}}}
        }},confirmButton={TextButton(onClick={vm.rate(kind,id,n.takeIf{it>0},react);rate=null}){Text("Сохранить")}},dismissButton={Action("Отмена"){rate=null}})
    }
}
@Composable private fun Connect(vm:HubModel,cancel:(()->Unit)?,done:()->Unit){
    var h by rememberSaveable{mutableStateOf(vm.profile?.hub.orEmpty())}
    var n by rememberSaveable{mutableStateOf(vm.profile?.nav.orEmpty())}
    var t by remember{mutableStateOf(vm.profile?.token.orEmpty())}
    var k by remember{mutableStateOf(vm.profile?.key.orEmpty())}
    var checked by remember{mutableStateOf<Profile?>(null)}
    var usingDemo by remember{mutableStateOf(false)}
    Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(8.dp)){
        val hub=checked
        if(hub==null){
            Head("Шаг 1 из 2 · MusicHub","Адрес Hub и токен открывают каталог и оценки.")
            Field(h,{h=it;t=""},"Адрес MusicHub (https://…)");Field(t,{t=it},"Токен Hub",true)
            Button(onClick={vm.checkHub(h,t){profile,demo->
                usingDemo=demo;checked=profile
            }},enabled=!vm.busy){Text("Проверить MusicHub")}
            if(BuildConfig.DEBUG && vm.profile==null)OutlinedButton(onClick={h="http://10.0.2.2:8080";t="demo-token";n="";k=""}){Text("Заполнить для эмулятора")}
        }else if(usingDemo){
            Head("Шаг 2 из 2 · Демо","Hub доступен. Демо воспроизводит тестовые звуки с MusicHub.")
            Button(onClick={vm.connect(hub,"","",true,done)},enabled=!vm.busy){Text("Открыть демо")}
            Action("Назад к MusicHub",!vm.busy){checked=null}
        }else{
            Head("Шаг 2 из 2 · Navidrome","MusicHub доступен. Проверь сервер, с которого телефон будет получать аудио.")
            Field(n,{n=it;k=""},"Адрес Navidrome (https://…)");Field(k,{k=it},"Персональный ключ Navidrome",true)
            Button(onClick={vm.connect(hub,n,k,false,done)},enabled=!vm.busy && n.isNotBlank() && k.isNotBlank()){Text("Проверить и подключить")}
            if(vm.profile?.nav.isNullOrEmpty())Action("Подключить только каталог",!vm.busy){vm.connect(hub,"","",false,done)}
            Action("Назад к MusicHub",!vm.busy){checked=null}
        }
        if(cancel!=null)Action("Отмена",!vm.busy,cancel)
    }
}
@Composable private fun MiniPlayer(c:MediaController?,vm:HubModel){
    if(c==null)return
    var tick by remember{mutableIntStateOf(0)}
    LaunchedEffect(c){while(true){delay(550);tick++}}
    val item=remember(tick,c){c.currentMediaItem} ?: return
    val playing=remember(tick){c.isPlaying}
    val duration=c.duration.takeIf{it>0} ?: 0L
    Column(Modifier.fillMaxWidth()){
        HorizontalDivider();Text(item.mediaMetadata.title?.toString() ?: "Текущий трек",fontWeight=FontWeight.Bold,maxLines=1)
        if(duration>0){var drag by remember(item.mediaId){mutableStateOf<Float?>(null)}
            Slider(drag ?: (c.currentPosition.toFloat()/duration).coerceIn(0f,1f),{drag=it},
                onValueChangeFinished={drag?.let{c.seekTo((duration*it).toLong())};drag=null})}
        Actions{Action("Назад",c.hasPreviousMediaItem()){c.seekToPreviousMediaItem()}
            Action(if(playing)"Пауза" else "Играть"){if(playing)c.pause() else {c.prepare();c.play()}}
            Action("Дальше",c.hasNextMediaItem()){c.seekToNextMediaItem()}
            Text("  "+(c.currentMediaItemIndex+1)+"/"+c.mediaItemCount,Modifier.padding(top=14.dp))
            if(c.playerError!=null)Action("Ошибка · что делать?"){vm.notice="Проверь отдельный ключ Navidrome, сертификат и доступность файла."}
        }
    }
}
@Composable private fun LibraryView(vm:HubModel,play:(List<JSONObject>,Int)->Unit,rate:(JSONObject)->Unit,
    album:(JSONObject)->Unit,artist:(JSONObject)->Unit,playlist:(JSONObject)->Unit){
    var kind by rememberSaveable{mutableStateOf("albums")};var q by rememberSaveable{mutableStateOf("")}
    var cursor by remember{mutableStateOf("")};var next by remember{mutableStateOf("")}
    var rows by remember{mutableStateOf(emptyList<JSONObject>())};var info by remember{mutableStateOf("")}
    LaunchedEffect(kind,q,vm.refresh){cursor="";next="";rows=emptyList()}
    LaunchedEffect(kind,q,cursor,vm.refresh){
        delay(220)
        try{
            val list=kind in setOf("tracks","albums","artists")
            val paginated=kind!="playlists"
            val path=if(list)"/v1/catalog/"+kind else if(!paginated)"/v1/playlists" else "/v1/me/"+kind
            val (res,cached)=vm.page(path,if(paginated)mapOf("q" to q,"limit" to "50","cursor" to cursor) else emptyMap())
            rows=(if(cursor.isEmpty())emptyList() else rows)+res.rows()
            if(!paginated && q.isNotBlank())rows=rows.filter{it.str("name").contains(q,true)}
            next=res.str("next_cursor");info=when {
                cached -> "Офлайн · сохранённая страница"
                res.has("total") -> "Найдено: "+res.optInt("total")
                else -> "Загружено: "+rows.size
            }
        }catch(e:kotlinx.coroutines.CancellationException){throw e}
        catch(e:Exception){
            if(e is HTTPError && e.status==400 && cursor.isNotEmpty()){
                cursor="";next="";rows=emptyList();vm.notice="Медиатека обновилась. Показана первая страница."
            }else info=vm.errorText(e)
        }
    }
    Head("Медиатека");Field(q,{q=it},"Поиск по названию или исполнителю")
    Actions{listOf("albums" to "Альбомы","artists" to "Артисты","tracks" to "Треки","playlists" to "Плейлисты","collection" to "Коллекция","wishlist" to "Желаемое").forEach{(k,v)->
        Action((if(kind==k)"● " else "")+v){kind=k;q=""}}}
    Text(info,style=MaterialTheme.typography.bodySmall)
    LazyColumn(verticalArrangement=Arrangement.spacedBy(6.dp)){
        items(rows.size){i->val j=rows[i];Band{
            Text(j.str("title").ifBlank{j.str("name")},fontWeight=FontWeight.Bold)
            Text(j.str("artist").ifBlank{if(kind=="artists")"Альбомов: "+j.optInt("album_count") else j.str("status")},style=MaterialTheme.typography.bodySmall)
            Actions{when(kind){
                "albums" -> Action("Открыть альбом"){album(j)}
                "artists" -> Action("Дискография"){artist(j)}
                "playlists" -> Action("Открыть плейлист"){playlist(j)}
                "tracks" -> {Action("Играть",j.optBoolean("available",true)){play(rows,i)};Action("Оценка"){rate(j)};Action("Офлайн"){vm.copyOffline(j)}}
                else -> Text(j.str("album"),style=MaterialTheme.typography.bodySmall)
            }}
        }}
        if(next.isNotEmpty())item{OutlinedButton(onClick={cursor=next}){Text("Ещё 50")}}
    }
}
@Composable private fun ArtistView(vm:HubModel,id:String,name:String,back:()->Unit,album:(JSONObject)->Unit){
    var rows by remember(id){mutableStateOf(emptyList<JSONObject>())}
    LaunchedEffect(id){try{rows=vm.page("/v1/artists/"+seg(id)+"/discography",emptyMap()).first.rows("albums")}catch(e:Exception){vm.notice=vm.errorText(e)}}
    Action("‹ Назад",click=back);Head(name,"Дискография")
    LazyColumn{items(rows){a->ListItem(headlineContent={Text(a.str("title"))},supportingContent={Text(a.str("year"))},modifier=Modifier.clickable{album(a)})}}
}
@Composable private fun AlbumView(vm:HubModel,id:String,title:String,back:()->Unit,play:(List<JSONObject>,Int)->Unit,rate:(JSONObject)->Unit,albumRate:()->Unit){
    var rows by remember(id){mutableStateOf(emptyList<JSONObject>())}
    LaunchedEffect(id){try{rows=vm.page("/v1/albums/"+seg(id)+"/tracks",emptyMap()).first.rows()}catch(e:Exception){vm.notice=vm.errorText(e)}}
    Action("‹ Назад",click=back);Head(title,rows.firstOrNull()?.str("artist").orEmpty())
    Actions{Action("Играть альбом",rows.isNotEmpty()){play(rows,0)};Action("Оценить альбом",click=albumRate)
        Action("Прослушан"){vm.task{vm.send("/v1/me/albums/"+seg(id)+"/progress",obj("status" to "completed"),"PUT");vm.notice="Альбом отмечен прослушанным"}}}
    LazyColumn(verticalArrangement=Arrangement.spacedBy(4.dp)){items(rows.size){i->val j=rows[i];Band{
        Text(j.optInt("disc",1).toString()+"."+j.optInt("track",i+1)+"   "+j.str("title"))
        Actions{Action("Играть",j.optBoolean("available",true)){play(rows,i)};Action("Оценить"){rate(j)};Action("Офлайн"){vm.copyOffline(j)}}
    }}}
}
@Composable private fun Recs(vm:HubModel,album:(JSONObject)->Unit){
    var rows by remember{mutableStateOf(emptyList<JSONObject>())};var run by remember{mutableStateOf("")}
    var outside by remember{mutableStateOf(emptyList<JSONObject>())}
    var showOutside by remember{mutableStateOf(false)}
    val ctx=LocalContext.current
    fun refresh(mode:String,includeDiscovery:Boolean=false){vm.task{
        val r=vm.send("/v1/recommendations",obj("mode" to mode,"limit" to 3,"include_discovery" to includeDiscovery,
            "seed_album_id" to vm.ctx.getSharedPreferences("controls",0).getString("lastAlbum",null)))
        rows=r.rows();run=r.str("id");outside=r.rows("discovery");showOutside=includeDiscovery
        if(includeDiscovery && r.str("discovery_status")!="ok")vm.notice="Каталог MusicBrainz пока недоступен."
    }}
    Head("Что слушать дальше?","Три альбома из личной медиатеки с объяснением выбора.")
    Actions{Action("Подобрать"){refresh("next")};Action("Продолжить"){refresh("continue")}
        if(!vm.demo)Action("Найти в MusicBrainz"){refresh("next",true)}}
    LazyColumn(verticalArrangement=Arrangement.spacedBy(6.dp)){
        items(rows){r->val a=r.optJSONObject("album") ?: JSONObject(); Band{
        Text(a.str("title"),fontWeight=FontWeight.Bold);Text(a.str("artist"));Text(r.str("reason"),style=MaterialTheme.typography.bodySmall)
        Actions{Action("Трек-лист"){album(a)};Action("Пропустить"){vm.task{vm.send("/v1/recommendations/"+seg(run)+"/feedback",obj("album_id" to a.str("id"),"action" to "skip"));rows=rows-r}}
            Action("В плейлист"){vm.task{val j=vm.send("/v1/recommendations/"+seg(run)+"/publish",obj("album_id" to a.str("id")));vm.notice="Создание плейлиста: "+j.str("status")}}}
        }}
        if(showOutside)item{Text("За пределами медиатеки",style=MaterialTheme.typography.titleMedium)}
        items(outside){r->Band{
            Text(r.str("title"),fontWeight=FontWeight.Bold);Text(r.str("artist"));Text(r.str("reason"))
            val url=r.str("official_url")
            if(officialLink(url))Action("Открыть MusicBrainz"){
                runCatching{ctx.startActivity(Intent(Intent.ACTION_VIEW,Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE))}
                    .onFailure{vm.notice="Нет приложения для ссылки"}
            }
        }}
    }
}
@Composable private fun Discover(vm:HubModel){
    val ctx=LocalContext.current;var q by rememberSaveable{mutableStateOf("")};var rows by remember{mutableStateOf(emptyList<JSONObject>())}
    Head("За пределами коллекции","Поиск метаданных MusicBrainz. Внешние записи открываются в официальном сервисе, не в локальном плеере.")
    Field(q,{q=it},"Исполнитель или релиз")
    Action("Искать",q.trim().length>=2){vm.task{val r=vm.send("/v1/search/external",obj("q" to q,"source" to "musicbrainz","limit" to 25))
        rows=r.rows();if(rows.isEmpty())vm.notice=r.str("message").ifBlank{"Нет результатов или источник выключен"}}}
    LazyColumn(verticalArrangement=Arrangement.spacedBy(5.dp)){items(rows){r->Band{
        Text(r.str("title"),fontWeight=FontWeight.Bold);Text(r.str("artist"));Text(r.str("source")+" · "+r.str("status"))
        if(r.str("source")=="musicbrainz")Action("В желаемое"){vm.task{vm.send("/v1/me/wishlist",obj("source" to "musicbrainz","id" to r.str("id"),"title" to r.str("title"),"artist" to r.str("artist"),"album" to r.str("album")));vm.notice="Добавлено в желаемое"}}
        val url=r.str("official_url");if(officialLink(url))Action("Открыть официальный источник"){
            runCatching{ctx.startActivity(Intent(Intent.ACTION_VIEW,Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE))}.onFailure{vm.notice="Нет приложения для ссылки"}}
    }}}
}

@Composable private fun PlaylistView(vm:HubModel,id:String,name:String,back:()->Unit,play:(List<JSONObject>,Int)->Unit){
    var rows by remember(id){mutableStateOf(emptyList<JSONObject>())}
    LaunchedEffect(id){try{rows=vm.page("/v1/playlists/"+seg(id)+"/tracks",emptyMap()).first.rows()}catch(e:Exception){vm.notice=vm.errorText(e)}}
    Action("‹ Назад",click=back);Head(name,"Сохранённый плейлист")
    Action("Играть по порядку",rows.isNotEmpty()){play(rows,0)}
    LazyColumn{items(rows.size){i->val t=rows[i];ListItem(headlineContent={Text(t.str("title"))},supportingContent={Text(t.str("artist"))},modifier=Modifier.clickable{play(rows,i)})}}
}
