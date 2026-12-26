package app.musichub.mobile

import android.net.Uri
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
import androidx.compose.ui.unit.dp
import androidx.work.WorkManager
import androidx.work.WorkInfo
import kotlinx.coroutines.delay
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

@Composable internal fun Transfers(vm:HubModel){
    var permitted by remember{mutableStateOf(false)};LaunchedEffect(vm.profile){permitted=runCatching{vm.fetch("/v1/config").optBoolean("acquisition_enabled")}.getOrDefault(false)}
    var kind by rememberSaveable{mutableStateOf("file")};var provider by rememberSaveable{mutableStateOf("spotify")}
    var account by rememberSaveable{mutableStateOf("owner")}
    var uri by remember{mutableStateOf<Uri?>(null)};var filename by remember{mutableStateOf("")}
    var title by rememberSaveable{mutableStateOf("")};var artist by rememberSaveable{mutableStateOf("")};var album by rememberSaveable{mutableStateOf("")}
    var consent by remember{mutableStateOf(false)};var batch by rememberSaveable{mutableStateOf("")}
    var preview by remember{mutableStateOf("")};var matches by remember{mutableStateOf(emptyList<JSONObject>())}
    val pick=rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()){u->
        if(u!=null){uri=u;filename=runCatching{vm.fileInfo(u).first}.getOrDefault("Выбранный файл");consent=false;batch="";matches=emptyList();preview=""}}
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(6.dp)){
        Text("Добавить в коллекцию",style=MaterialTheme.typography.headlineSmall)
        Row{TextButton(onClick={kind="file";uri=null;batch=""}){Text("Свой аудиофайл")};TextButton(onClick={kind="import";uri=null;batch=""}){Text("Перенос списка")}}
        if(permitted)TextButton(onClick={kind="acquire";uri=null;batch=""}){Text("Получить разрешённый файл")}
        if(kind=="file"){
            Text("Загружается выбранный файл с телефона, а не аудио из музыкального сервиса.")
            Button(onClick={pick.launch(arrayOf("audio/*","application/octet-stream"))}){Text("Выбрать аудиофайл")}
            if(uri!=null){Text(filename);OutlinedTextField(title,{title=it},label={Text("Название")});OutlinedTextField(artist,{artist=it},label={Text("Исполнитель")});OutlinedTextField(album,{album=it},label={Text("Альбом")})
                Row{Checkbox(consent,onCheckedChange={consent=it});Text("У меня есть право поместить этот файл в личную медиатеку.",Modifier.padding(top=10.dp))}
                Button(onClick={vm.upload(uri!!,title,artist,album)},enabled=consent && !vm.busy){Text("Загрузить на сервер")}
            }
        }else if(kind=="acquire" && permitted){ AcquisitionView(vm) }else{
            Text("Выбери JSON из личного экспорта Spotify/Яндекса или CSV. Это перенос метаданных, не скачивание музыки.")
            Row{listOf("spotify","yandex","csv").forEach{TextButton(onClick={provider=it;batch=""}){Text((if(provider==it)"✓ " else "")+it)}}}
            OutlinedTextField(account,{account=it;batch=""},label={Text("Метка аккаунта источника")},singleLine=true)
            Button(onClick={pick.launch(arrayOf("application/json","text/*","application/octet-stream","application/vnd.ms-excel"))}){Text("Выбрать экспорт")}
            if(uri!=null){Text(filename);OutlinedButton(onClick={vm.task{
                val r=vm.importPreview(uri!!,provider,account);batch=r.str("batch_id");preview=r.opt("summary").toString()
                matches=vm.fetch("/v1/imports/"+seg(batch)+"/matches").rows()
            }},enabled=!vm.busy && account.isNotBlank()){Text("Предпросмотр")}}
            if(batch.isNotEmpty()){Text("Проверка: "+preview)
                matches.take(100).forEach{m->Column(Modifier.padding(vertical=4.dp)){
                    Text(m.str("artist")+" · "+m.str("title")+"  /  "+m.str("status"))
                    if(m.str("status")=="ambiguous"){
                        val candidates=m.optJSONArray("candidates")
                        val values=(0 until minOf(6,candidates?.length() ?: 0)).mapNotNull{j->
                            val x=candidates?.opt(j)
                            if(x is JSONObject)x.str("track_id").ifBlank{x.str("id")} else x?.toString()
                        }.filter{it.isNotBlank()}
                        (values+listOf("")).forEach{tid->
                            TextButton(onClick={vm.task{
                                vm.send("/v1/imports/"+seg(batch)+"/matches/"+seg(m.str("id")),obj("track_id" to tid.takeIf{it.isNotBlank()}),"PUT")
                                matches=vm.fetch("/v1/imports/"+seg(batch)+"/matches").rows()
                            }}){Text(if(tid.isBlank())"Сохранить как отдельную версию" else "Связать с "+tid)}
                        }
                    }
                }}
                if(matches.size>100)Text("Показаны первые 100 строк предпросмотра.")
                Button(onClick={vm.task{val r=vm.send("/v1/imports/"+seg(batch)+"/commit",obj());vm.notice="Импорт сохранён: "+r.opt("summary")
                    batch="";uri=null;matches=emptyList();vm.refresh++}},enabled=!vm.busy){Text("Подтвердить перенос")}
            }
        }
    }
}
@Composable internal fun Offline(vm:HubModel,play:(List<JSONObject>,Int)->Unit){
    val saved by vm.saved.collectAsState(emptyList())
    val entries=saved.map{s->obj("id" to s.id,"title" to s.title,"artist" to s.artist,"album" to s.album,"local" to true,"available" to true)}
    var stat by remember{mutableStateOf("")}
    LaunchedEffect(Unit){while(true){
        val items=withContext(Dispatchers.IO){WorkManager.getInstance(vm.ctx).getWorkInfosByTag("offline-save").get()}
        stat="В очереди: "+items.count{!it.state.isFinished}+" · неудачно: "+items.count{it.state==WorkInfo.State.FAILED};delay(4000)
    }}
    Text("Сохранено офлайн",style=MaterialTheme.typography.headlineSmall);Text(stat)
    Text("Лимит 512 МиБ, до 128 МиБ на запись. Только файлы своей медиатеки.")
    if(saved.isEmpty())Text("Пока пусто. В медиатеке открой трек и нажми «Офлайн».")
    LazyColumn{items(saved.size){i->val s=saved[i]
        ListItem(headlineContent={Text(s.title)},supportingContent={Text(s.artist+" · "+s.bytes/1024+" КиБ")},trailingContent={Row{
            TextButton(onClick={play(entries,i)}){Text("Играть")};TextButton(onClick={vm.removeOffline(s.id)}){Text("Убрать")}
        }})
    }}
}
@Composable internal fun Settings(vm:HubModel,reconnect:()->Unit,logout:()->Unit){
    var confirm by remember{mutableStateOf("")};var stats by remember{mutableStateOf("")}
    val rejected by vm.rejected.collectAsState(0)
    val export=rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")){u->if(u!=null)vm.task{
        val value=vm.fetch("/v1/me/history")
        withContext(Dispatchers.IO){vm.ctx.contentResolver.openOutputStream(u,"w")!!.use{it.write(value.toString(2).toByteArray())}}
        vm.notice="История экспортирована (до 1000 последних событий сервера)"
    }}
    Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(8.dp)){
        Text("Настройки",style=MaterialTheme.typography.headlineSmall);Text(vm.profile?.hub.orEmpty())
        Text("Navidrome: "+vm.profile?.nav.orEmpty().ifBlank{"не настроен"})
        Text("Для смены адреса выйди и подключись заново. Ключи никогда не переносятся между серверами.")
        if(vm.syncNeedsAuth)Text("Синхронизация остановлена. Проверь ключи, чтобы отправить сохранённые изменения.")
        if(rejected>0)Text("Отклонено сервером: $rejected. Остальные изменения можно синхронизировать.")
        TextButton(onClick=reconnect){Text("Проверить подключение и обновить ключи")}
        Row{Switch(vm.history,onCheckedChange={vm.setHistoryOptIn(it)});Text("  Сохранять историю прослушиваний")}
        Row{Switch(vm.unmetered,onCheckedChange={vm.unmetered=it;vm.ctx.getSharedPreferences("controls",0).edit().putBoolean("unmetered",it).apply()});Text("  Офлайн только без тарификации")}
        TextButton(onClick={vm.task{val s=vm.fetch("/v1/me/stats");stats="Альбомов: "+s.optInt("completed_albums")+" · оценок: "+s.optInt("ratings")+" · событий: "+s.optInt("events")}}){Text("Посмотреть статистику")}
        Text(stats)
        TextButton(onClick={scheduleFlush(vm.ctx);vm.notice="Запрошена синхронизация оценок и истории"}){Text("Синхронизировать изменения")}
        TextButton(onClick={vm.task{val s=vm.send("/v1/sync",obj());vm.notice="Индексирование: "+s.str("status");vm.refresh++}}){Text("Обновить каталог с Navidrome")}
        TextButton(onClick={export.launch("musichub-history.json")}){Text("Экспортировать историю")}
        TextButton(onClick={confirm="history"}){Text("Удалить историю")}
        OutlinedButton(onClick={confirm="logout"}){Text("Выйти и очистить устройство")}
    }
    if(confirm.isNotBlank())AlertDialog(onDismissRequest={confirm=""},title={Text(if(confirm=="history")"Удалить историю на сервере?" else "Очистить этот телефон?")},
        text={Text(if(confirm=="history")"Предстоящие события также будут удалены из локальной очереди. Оценки сохранятся." else "Офлайн-копии, ещё не отправленные изменения и ключи будут удалены. Серверная коллекция не изменится.")},
        confirmButton={TextButton(onClick={
            if(confirm=="logout")logout() else vm.task{
                withContext(Dispatchers.IO){vm.db.dao().purgeHistory();vm.api.req("DELETE","/v1/me/history")};vm.notice="История удалена"
            };confirm=""
        }){Text("Подтвердить")}},dismissButton={TextButton(onClick={confirm=""}){Text("Отмена")}})
}

@Composable private fun AcquisitionView(vm:HubModel){
    var src by remember{mutableStateOf("")};var asset by remember{mutableStateOf("")};var grant by remember{mutableStateOf("")}
    var review by remember{mutableStateOf<JSONObject?>(null)};var up by remember{mutableStateOf("")}
    var title by remember{mutableStateOf("")};var artist by remember{mutableStateOf("")}
    Text("Только предварительно одобренные сервером файлы. Укажи идентификаторы из настроенного владельцем реестра. URL и ссылки стримингов сюда не принимаются.")
    OutlinedTextField(src,{src=it;review=null;up=""},label={Text("Источник")},singleLine=true)
    OutlinedTextField(asset,{asset=it;review=null;up=""},label={Text("Файл")},singleLine=true)
    OutlinedTextField(grant,{grant=it;review=null;up=""},label={Text("Разрешение")},singleLine=true)
    TextButton(onClick={vm.task{review=vm.send("/v1/acquisitions/preview",obj("source_id" to src,"asset_id" to asset,"permission_id" to grant));title=review?.str("title").orEmpty();artist=review?.str("artist").orEmpty()}},enabled=!vm.busy){Text("Проверить разрешение")}
    review?.let{r->
        Text(r.str("title")+" · "+r.str("artist"));Text("Лицензия: "+r.str("license")+"; источник подтверждения: "+r.str("evidence")+"; атрибуция: "+r.str("attribution"))
        if(up.isEmpty())Button(onClick={vm.task{val result=vm.send("/v1/acquisitions/"+seg(r.str("id"))+"/commit",obj("confirm" to true));up=result.str("upload_id")}},enabled=!vm.busy){Text("Подтверждаю получение")}
        if(up.isNotBlank()){OutlinedTextField(title,{title=it},label={Text("Название")});OutlinedTextField(artist,{artist=it},label={Text("Артист")})
            Button(onClick={vm.task{vm.send("/v1/uploads/"+seg(up)+"/commit",obj("title" to title,"artist" to artist,"album" to "Singles","disc" to 1,"track" to 1));up="";review=null;vm.notice="Добавлено в личную медиатеку";vm.refresh++}},enabled=!vm.busy){Text("Добавить проверенный файл")}}
    }
}
