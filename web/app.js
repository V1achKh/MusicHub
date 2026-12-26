"use strict";
// Dependency-free and deliberately same-origin. All remote strings enter the DOM as text.
(() => {
const $ = s => document.querySelector(s), screen = $("#screen"), dialog = $("#modal"), aud = $("#audio");
const el = (tag, cls="", text) => {const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=String(text);return e;};
const put = (p,...xs) => {p.append(...xs.filter(x=>x!=null));return p};
const E = (tag,cls,...kids) => put(el(tag,cls),...kids);
const T=(s,tag="p",cls="")=>el(tag,cls,s), hint=s=>T(s,"p","hint"), note=s=>T(s,"div","notice"), empty=s=>T(s,"p","empty");
const inp=(type,placeholder,value="")=>{const x=el("input");x.type=type;if(placeholder)x.placeholder=placeholder;x.value=value;return x;};
const select=(pairs,defaultValue)=>{const x=el("select");for(const [v,t] of pairs){const o=el("option","",t);o.value=v;x.append(o);}if(defaultValue!=null)x.value=defaultValue;return x;};
const field=(name,control)=>{control.setAttribute("aria-label",name);return E("label","field",el("span","",name),control);};
const act=(name,fn,primary=false)=>{const b=el("button",primary?"primary":"",name);b.type="button";b.onclick=async()=>{if(b.disabled)return;b.disabled=true;try{await fn();}catch(e){toast(e.message||"Не удалось выполнить действие.");}finally{b.disabled=false;}};return b;};
const submit=(name)=>{const b=el("button","primary",name);b.type="submit";return b;};
const formRun=(f,fn)=>{f.onsubmit=async ev=>{ev.preventDefault();const b=f.querySelector("[type=submit]");if(b?.disabled)return;if(b)b.disabled=true;try{await fn()}catch(e){toast(e.message||"Ошибка")}finally{if(b)b.disabled=false}};return f;};
const ax=(title,href)=>{const a=el("a","button",title);a.href=href;return a;};
const out=(name,url)=>{const a=ax(name,url);a.target="_blank";a.rel="noopener noreferrer";return a;};
const safeId=id=>encodeURIComponent(String(id)), number=(n)=>Number.isFinite(Number(n))?new Intl.NumberFormat("ru").format(Number(n)):"—";
const app={config:{},token:"",navUrl:"",navKey:"",generation:0,tab:"albums",query:"",genre:"",year:"",external:{q:"",entity:"recording",response:null},recentImport:null,sourceAccount:"",me:null,seed:null,selected:null,consent:false};
let toastTimer,playing=null,audioBlob=null,eventChain=Promise.resolve(),playRequest=0,queue=[],qpos=-1;
function toast(message){$("#toast").textContent=String(message);clearTimeout(toastTimer);toastTimer=setTimeout(()=>$("#toast").textContent="",5800)}
const head=(k,t,desc)=>E("section","",T(k,"div","kicker"),T(t,"h1"),desc?T(desc,"p","lead"):null);
const mount=(...nodes)=>screen.replaceChildren(...nodes);
const titlebar=(t,extra)=>E("div","toolbar",T(t,"h2","section-title"),extra);
const row=(index,title,subtitle,...actions)=>E("article","row",index?T(index,"div","ordinal"):null,E("div","main",T(title,"strong"),T(subtitle,"small")),E("div","actions",...actions));
const encodeQ=(obj)=>new URLSearchParams(Object.entries(obj).filter(([,v])=>v!==undefined&&v!==null&&v!=="")).toString();
async function request(path,{method="GET",json,body,anon=false}={}){
 if(!path.startsWith("/v1/")||path.startsWith("//"))throw Error("Некорректный адрес Hub.");
 const headers={"Accept":"application/json"};if(app.token&&!anon)headers.Authorization="Bearer "+app.token;
 if(json!==undefined){headers["Content-Type"]="application/json";body=JSON.stringify(json);}
 const response=await fetch(path,{method,headers,body,credentials:"same-origin",redirect:"error",cache:"no-store"});
 let payload={};try{payload=await response.json()}catch{if(response.ok)throw Error("Сервер вернул не JSON. Проверьте адрес Hub.")}
 if(!response.ok){const e=Error(payload.error||("HTTP "+response.status));e.status=response.status;throw e;}return payload;
}
const post=(path,json={})=>request(path,{method:"POST",json}), save=(path,json)=>request(path,{method:"PUT",json});
const pop=(...nodes)=>{$("#modal-body").replaceChildren(...nodes);if(!dialog.open)dialog.showModal()};
const route=()=>{try{return location.hash.slice(1).split("/").map(decodeURIComponent)}catch{return ["today"]}};
function go(path){const h="#"+path;if(location.hash===h)render();else location.hash=h;}
const normalizedRoute=part=>["album","artist"].includes(part)?"library":part||"today";
function art(name,id){let h=0;for(const c of String(id))h=(h*31+c.codePointAt(0))>>>0;return E("div","art tone"+h%6,T((name||"MH").split(/\s+/).slice(0,2).map(s=>s[0]).join("").toUpperCase(),"b"))}
function albumCard(a,reason,extras=[]){return E("article","card",art(a.title,a.id),T(a.title||"Без названия","h3"),T(a.artist||"Исполнитель не указан","small"),hint([a.year,a.genre,a.track_count!=null?number(a.track_count)+" тр.":null].filter(Boolean).join(" · ")),reason?hint(reason):null,E("div","actions",ax("Открыть","#album/"+safeId(a.id)),...extras))}
function tally(n,title){return E("div","stat",T(number(n),"strong"),T(title,"small"));}
async function today(g){
 const [albums,stats]=await Promise.all([request("/v1/catalog/albums?limit=6"),request("/v1/me/stats")]);if(g!==app.generation)return;
 const hero=E("section","hero",T("01 / Обзор","div","kicker"),T("Что послушать дальше?","h1"),T("Выберите альбом целиком или продолжите дискографию исполнителя.","p","lead"),E("div","actions",ax("Открыть медиатеку","#library"),act("Подобрать три альбома",()=>getRecs(),true),app.config.demo?null:act("Найти новых исполнителей в MusicBrainz",()=>getRecs(null,"next",true))));
 mount(hero,E("div","stats",tally(albums.total??albums.items.length,"альбомов в каталоге"),tally(stats.completed_albums??0,"завершено"),tally(stats.ratings??0,"ваших оценок")),titlebar("На полке"),albums.items?.length?E("div","grid",...albums.items.map(a=>albumCard(a))):empty("В каталоге пока нет альбомов. Синхронизируйте Navidrome или добавьте свои файлы."));
}
async function job(id,box){if(!id)return;for(let i=0;i<35;i++){const j=await request("/v1/jobs/"+safeId(id));box.textContent="Задание: "+j.status+(j.error?" · "+j.error:"");if(["done","completed","succeeded","failed","error","cancelled","needs_review"].includes(j.status))return j;await new Promise(r=>setTimeout(r,700));}box.textContent="Задание ещё выполняется. ID: "+id;}
async function getRecs(seed=null,mode="next",includeDiscovery=false){
 const p=await post("/v1/recommendations",{seed_album_id:seed,mode,limit:3,include_discovery:includeDiscovery});
 const stack=E("div","stack");const m=E("section","",T("Подборка","div","kicker"),T(mode==="continue"?"Продолжить дискографию":"Три альбома для вас","h2"),stack);
 if(!p.items?.length)stack.append(empty("Недостаточно подходящих альбомов. Пополните каталог или измените исходный альбом."));
 for(const item of p.items||[]){const a=item.album;if(!a)continue;const result=hint("");
 const actions=E("div","actions",act("Посмотреть треки",async()=>{await post("/v1/recommendations/"+safeId(p.id)+"/feedback",{album_id:a.id,action:"selected"});dialog.close();go("album/"+safeId(a.id));}),act("Пропустить",async()=>{await post("/v1/recommendations/"+safeId(p.id)+"/feedback",{album_id:a.id,action:"skip"});result.textContent="Пропуск сохранён."}),act("Создать плейлист",async()=>{const out=await post("/v1/recommendations/"+safeId(p.id)+"/publish",{album_id:a.id,job_key:p.id+":"+a.id});await job(out.job_id,result);}));
 stack.append(E("article","panel",T(a.title,"h3"),T(a.artist,"p","sub"),hint(item.reason||""),actions,result));}
 if(includeDiscovery){
  const outside=E("section","stack",T("За пределами медиатеки","h2"));
  for(const item of p.discovery||[]){const link=approvedBrainz(item);if(link)outside.append(row(null,item.title,[item.artist,item.reason].join(" · "),out("Открыть MusicBrainz ↗",link),act("В желаемое",async()=>{await post("/v1/me/wishlist",{source:item.source,provider_id:item.id,title:item.title,artist:item.artist,album:item.album});toast("Сохранено в желаемое.")})));}
  if(!p.discovery?.length)outside.append(hint(p.discovery_status==="ok"?"Подходящих новых исполнителей не найдено.":"Каталог MusicBrainz пока недоступен."));
  m.append(outside);
 }
 pop(m);
}
async function library(g){
 const q=inp("search","Поиск в медиатеке",app.query);q.className="grow";q.setAttribute("aria-label","Поиск в медиатеке");
 const genre=inp("text","Жанр",app.genre);genre.setAttribute("aria-label","Жанр");genre.hidden=app.tab==="artists";
 const f=E("form","filters",q,genre,submit("Найти"));formRun(f,async()=>{app.query=q.value.trim();app.genre=genre.value.trim();await render()});
 const tabs=E("div","toolbar");for(const [k,v] of [["albums","Альбомы"],["tracks","Треки"],["artists","Исполнители"]])tabs.append(act(v,()=>{app.tab=k;return render()},app.tab===k));
 const count=T("","span","count");tabs.append(count);const results=el("div",app.tab==="albums"?"grid":"stack"),pager=el("div","pager");
 mount(head("02 / Каталог","Медиатека","Локальный поиск: запрос остаётся на вашем сервере."),f,tabs,results,pager);
 const tab=app.tab,doPage=async(cursor="")=>{
 const p=await request("/v1/catalog/"+tab+"?"+encodeQ({q:app.query,genre:tab!=="artists"?app.genre:null,cursor,limit:30}));
 if(g!==app.generation)return;count.textContent="Найдено: "+number(p.total??p.items.length);if(!p.items?.length&&!cursor)results.append(empty("Ничего не найдено. Измените запрос или проверьте синхронизацию."));
 for(const it of p.items||[]){if(tab==="albums")results.append(albumCard(it));else if(tab==="tracks")results.append(trackRow(it));else results.append(row(null,it.name,number(it.album_count??0)+" альб.",ax("Дискография","#artist/"+safeId(it.id))));}
 pager.replaceChildren();if(p.next_cursor!=null&&p.next_cursor!=="")pager.append(act("Показать ещё",()=>doPage(p.next_cursor)));};
 await doPage();
}
function trackRow(t){const time=Number(t.duration)||0;return row(t.track?String(t.track).padStart(2,"0"):null,t.title,[t.artist,t.album,time?Math.floor(time/60)+":"+String(Math.floor(time%60)).padStart(2,"0"):null].filter(Boolean).join(" · "),t.available===false?T("Нет файла","small"):act("Слушать",()=>startQueue([t])),act("Оценить",()=>rating("track",t.id,t.title)));}
async function album(id,g){
 const p=await request("/v1/albums/"+safeId(id)+"/tracks");if(g!==app.generation)return;
 const tracks=p.items||[],a=p.album||tracks[0]||{},title=p.album?.title||a.album||"Альбом";
 const progress=select([["queued","В очереди"],["started","Слушаю"],["completed","Завершён"],["skipped","Пропущен"]],p.album?.progress||"queued");
 mount(head("Медиатека / Альбом",title,[a.artist,a.year,a.genre].filter(Boolean).join(" · ")),E("div","actions",ax("← Медиатека","#library"),act("Слушать альбом",()=>startQueue(tracks.filter(t=>t.available!==false)),true),a.artist_id?ax("Дискография","#artist/"+safeId(a.artist_id)):null,act("Оценить альбом",()=>rating("album",id,title)),act("Подобрать похожее",()=>getRecs(id)),act("Продолжить дискографию",()=>getRecs(id,"continue"))),E("form","filters",field("Мой прогресс",progress),act("Сохранить отметку",async()=>{await save("/v1/me/albums/"+safeId(id)+"/progress",{status:progress.value});toast("Отметка сохранена.")})),titlebar("Трек-лист"),tracks.length?E("div","stack",...tracks.map(trackRow)):empty("У альбома ещё нет доступных треков."));
}
async function artist(id,g){const p=await request("/v1/artists/"+safeId(id)+"/discography");if(g!==app.generation)return;mount(head("Медиатека / Исполнитель",p.artist.name,"Релизы вашей локальной библиотеки."),E("div","toolbar",ax("← Медиатека","#library"),act("Оценить",()=>rating("artist",id,p.artist.name))),p.albums?.length?E("div","grid",...p.albums.map(a=>albumCard(a))):empty("Релизов пока нет."));}
async function rating(kind,id,title){const path="/v1/me/ratings/"+kind+"/"+safeId(id),pre=await request(path);const stars=select([["","Нет оценки"],...Array.from({length:5},(_,i)=>[String(i+1),(i+1)+" / 5"])],pre.value??"");const reaction=select([["none","Без отметки"],["like","Нравится"],["dislike","Не нравится"]],pre.reaction||"none");const form=E("form","",E("div","fields",field("Оценка",stars),field("Реакция",reaction)),submit("Сохранить"));formRun(form,async()=>{await save(path,{value:stars.value?Number(stars.value):null,reaction:reaction.value});dialog.close();toast("Оценка сохранена.")});pop(T("Оценить","div","kicker"),T(title,"h2"),form);}
function approvedBrainz(item){try{const u=new URL(item.official_url);return u.protocol==="https:"&&u.hostname==="musicbrainz.org"&&!u.port&&!u.username&&!u.password&&/^\/(recording|artist|release|release-group)\/[a-f0-9-]{36}$/.test(u.pathname)&&!u.search&&!u.hash?u.href:null}catch{return null}}
const offers=(query)=>E("div","actions",out("Искать в Яндекс Музыке ↗","https://music.yandex.ru/search?text="+encodeURIComponent(query)),out("Искать в YouTube Music ↗","https://music.youtube.com/search?q="+encodeURIComponent(query)),out("Искать в Spotify ↗","https://open.spotify.com/search/"+encodeURIComponent(query)));
async function discovery(g){
 const s=await request("/v1/discovery/sources");if(g!==app.generation)return;
 const mb=(Array.isArray(s)?s:s.items||s.sources||[]).find(x=>(x.id||x.source)==="musicbrainz");const capable=mb?mb.enabled!==false:true;
 const state=app.external,query=inp("search","Исполнитель, альбом или трек",state.q),kind=select([["recording","Запись"],["artist","Исполнитель"],["release-group","Альбом"],["release","Издание"]],state.entity);
 const results=el("div","stack"),page=el("div","pager"),localSection=el("section");const goSearch=submit("Найти в MusicBrainz");goSearch.disabled=!capable;
 const f=E("form","panel",T("MusicBrainz","h2"),hint("После нажатия «Найти» внешний каталог получит только ваш запрос. Здесь нет аудиофайлов."),E("div","fields",field("Запрос",query),field("Что искать",kind)),goSearch);
 const draw=(p,append=false)=>{if(!append)results.replaceChildren();if(!p.items?.length&&!append)results.append(empty("Ничего не найдено во внешнем каталоге."));
 for(const item of p.items||[]){const link=approvedBrainz(item);const what=[item.artist,item.album,item.year,item.version].filter(Boolean).join(" · ");results.append(row(null,item.title,what||"Только метаданные",link?out("Карточка MusicBrainz ↗",link):null,act("В желаемое",async()=>{await post("/v1/me/wishlist",{source:"musicbrainz",provider_id:item.id,title:item.title,artist:item.artist||"",album:item.album||""});toast("Сохранено в желаемое. Аудиофайл не загружался.")}),act("Где послушать?",()=>pop(T(item.title,"h2"),hint("Это ссылки на поиск в официальных сервисах, а не подтверждение доступности записи."),offers([item.artist,item.title].filter(Boolean).join(" "))))));}
 page.replaceChildren();if(p.next_cursor!=null)page.append(act("Следующая страница",()=>run(p.next_cursor)));};
 const lookupLocal=async(q)=>{const x=await request("/v1/catalog/tracks?"+encodeQ({q,limit:8}));if(g!==app.generation)return;localSection.replaceChildren(titlebar("Похожие названия дома"),hint("Это отдельная локальная выдача, а не утверждение, что совпали запись и издание."),x.items?.length?E("div","stack",...x.items.map(trackRow)):empty("В локальном каталоге нет совпадений по запросу."));};
 const run=async(cursor=null)=>{const q=query.value.trim();if(!q)throw Error("Введите запрос.");if(cursor==null)await lookupLocal(q);const p=await post("/v1/search/external",{source:"musicbrainz",q,entity:kind.value,limit:10,cursor});if(g!==app.generation)return;state.q=q;state.entity=kind.value;if(cursor==null)state.response=p;draw(p,cursor!=null);};
 formRun(f,()=>run());mount(head("03 / Открытия","Внешний поиск","Найдите запись, даже если её ещё нет в домашней медиатеке."),!capable?note(mb?.reason||"Поиск MusicBrainz выключен в настройках сервера."):null,f,E("div","actions",act("Проверить только дома",async()=>{const q=query.value.trim();if(!q)throw Error("Введите запрос.");await lookupLocal(q)}),act("Открыть поиск на сервисе",()=>{const q=query.value.trim();if(!q)throw Error("Введите запрос.");pop(T("Искать у провайдера","h2"),hint("Запрос попадёт только в выбранный сервис после перехода."),offers(q));})),localSection,titlebar("Внешние результаты"),results,page);
 if(state.response)draw(state.response);else results.append(empty("Запрос ещё не отправлялся."));
}
async function collection(g){
 const lists=await request("/v1/imports/playlists");if(g!==app.generation)return;
 const query=inp("search","Название, исполнитель или альбом"),sort=select([["artist","Исполнитель"],["title","Название"],["album","Альбом"]]),source=select([["","Все источники"],["csv","CSV"],["spotify","Spotify"],["yandex","Яндекс"],["musicbrainz","MusicBrainz"]]);
 const filters=E("form","filters",field("Поиск в коллекции",query),field("Сортировать по",sort),field("Источник",source),submit("Найти"));
 const section=el("div"),wishes=el("div");let generation=0;
 const load=async()=>{
  const current=++generation,params={q:query.value.trim(),sort:sort.value,source:source.value,limit:50};
  const page=async(path,target,label,cursor="")=>{
   let data;
   try{data=await request(path+"?"+encodeQ({...params,cursor}));}catch(e){
    if(cursor&&e.status===400&&g===app.generation&&current===generation){toast("Коллекция обновилась. Показана первая страница.");return page(path,target,label);}
    throw e;
   }
   if(g!==app.generation||current!==generation)return;
   if(!cursor)target.replaceChildren();else target.querySelector(".pager")?.remove();
   if(!data.items.length&&!cursor)target.append(empty(label));
   for(const i of data.items){target.append(row(null,i.title,[i.artist,i.album,(i.sources||[]).join(", ")].filter(Boolean).join(" · "),i.track_id&&i.status==="available"?act("Открыть трек",async()=>{const t=await request("/v1/tracks/"+safeId(i.track_id));pop(T(t.title,"h2"),trackRow(t))}):act("Искать",()=>{app.external={q:[i.artist,i.title].filter(Boolean).join(" "),entity:"recording",response:null};go("discovery")})));}
   if(data.next_cursor)target.append(E("div","pager",act("Показать ещё",()=>page(path,target,label,data.next_cursor))));
  };
  await Promise.all([page("/v1/me/collection",section,"Нет перенесённых записей по запросу."),page("/v1/me/wishlist",wishes,"Нет желаемых записей по запросу.")]);
 };
 formRun(filters,load);
 const playlistRows=el("div","stack");for(const pl of lists.items||[]){const result=hint("");playlistRows.append(E("div","",row(null,pl.name,[pl.provider,number(pl.track_count)+" поз."].filter(Boolean).join(" · "),act("Создать в Navidrome",async()=>{const j=await post("/v1/imports/playlists/"+safeId(pl.id)+"/publish",{});await job(j.job_id,result)})),result));}
 mount(head("04 / Полки","Моя коллекция","Списки из сервисов и собственные находки."),filters,titlebar("Перенесённые записи"),section,titlebar("Желаемое"),wishes,titlebar("Перенесённые плейлисты"),lists.items?.length?playlistRows:empty("В загруженных списках пока нет плейлистов."));
 await load();
}
function safeNav(raw){let u;try{u=new URL(raw)}catch{throw Error("Введите полный адрес своего Navidrome.")}if(u.username||u.password||u.search||u.hash||!(u.protocol==="https:"||(u.protocol==="http:"&&["localhost","127.0.0.1","[::1]"].includes(u.hostname))))throw Error("Нужен HTTPS-адрес вашего сервера (HTTP разрешён только на localhost).");return u.href.replace(/\/$/,"");}
async function startQueue(tracks){if(!tracks.length)throw Error("Нет доступных файлов.");queue=[...tracks];qpos=0;await play(queue[0]);}
async function advance(step,manual=true){if(qpos+step<0||qpos+step>=queue.length)return;if(manual&&playing)record("manual_skip");qpos+=step;await play(queue[qpos]);}
async function play(t){const seq=++playRequest;let src;
 if(t.navidrome_id){if(!app.navUrl||!app.navKey){toast("Укажите в настройках адрес и личный ключ Navidrome.");go("settings");return;}
 const u=new URL(safeNav(app.navUrl)+"/rest/stream.view");u.search=new URLSearchParams({id:t.navidrome_id,v:"1.16.1",c:"MusicHub",apiKey:app.navKey});src=u.href;
 } else if(app.config.demo){const r=await fetch("/v1/demo/audio/"+safeId(t.id),{headers:{Authorization:"Bearer "+app.token},redirect:"error",cache:"no-store"});if(!r.ok)throw Error("Демо-аудио недоступно.");const blob=await r.blob();if(seq!==playRequest)return;src=URL.createObjectURL(blob);}
 else throw Error("Нет подтверждённого файла для этого трека. Дождитесь синхронизации Navidrome.");
 if(seq!==playRequest)return;stopAudio(false);if(src.startsWith("blob:"))audioBlob=src;
 playing={id:t.id,sid:uid(),n:0,lastPlay:null,position:0,done:false};aud.src=src;$("#now-title").textContent=t.title;$("#now-artist").textContent=t.artist;$("#dock").hidden=false;$("#back-track").disabled=qpos<1;$("#next-track").disabled=qpos<0||qpos>=queue.length-1;
 try{await aud.play()}catch{toast("Нажмите Play в плеере. Для Navidrome проверьте HTTPS и ключ пользователя.");}}
function uid(){return typeof crypto.randomUUID==="function"?crypto.randomUUID():Array.from(crypto.getRandomValues(new Uint32Array(4)),x=>x.toString(16)).join("-");}
function record(type){if(!playing||!app.consent||!app.token)return;const now=performance.now(),p=playing;
 const pos=Math.max(0,Math.round((aud.currentTime||0)*1000)),dur=Number.isFinite(aud.duration)?Math.round(aud.duration*1000):0;
 const elapsed=p.lastPlay==null?0:Math.max(0,Math.round(now-p.lastPlay)),heard=Math.max(0,Math.min(elapsed,pos-p.position));
 const data={event_id:uid(),sequence:++p.n,track_id:p.id,session_id:p.sid,event_type:type,position_ms:pos,duration_ms:dur,played_delta_ms:heard,client_recorded_at:new Date().toISOString(),context:"web"};
 p.position=pos;p.lastPlay=["start","heartbeat","resume"].includes(type)?now:null;
 eventChain=eventChain.then(()=>app.consent&&app.token?post("/v1/me/playback/events",{events:[data]}):null).catch(()=>{});
}
function stopAudio(hide=true){if(playing&&playing.lastPlay!=null)record("pause");playing=null;aud.pause();aud.removeAttribute("src");aud.load();if(audioBlob)URL.revokeObjectURL(audioBlob);audioBlob=null;if(hide)$("#dock").hidden=true;}
aud.addEventListener("playing",()=>{if(playing)record(playing.n?"resume":"start")});
aud.addEventListener("pause",()=>{if(playing&&!aud.ended&&playing.lastPlay!=null)record("pause")});
aud.addEventListener("ended",()=>{if(playing&&!playing.done){playing.done=true;record("ended");advance(1,false).catch(e=>toast(e.message))}});
aud.addEventListener("timeupdate",()=>{if(playing&&playing.lastPlay!=null&&performance.now()-playing.lastPlay>10000)record("heartbeat")});
aud.addEventListener("seeking",()=>{if(playing){playing.position=Math.max(0,Math.round(aud.currentTime*1000));playing.lastPlay=aud.paused?null:performance.now()}});
$("#back-track").onclick=()=>advance(-1).catch(e=>toast(e.message));$("#next-track").onclick=()=>advance(1).catch(e=>toast(e.message));$("#stop").onclick=()=>{++playRequest;queue=[];qpos=-1;stopAudio()};
function permittedFiles(){
 const section=E("section","panel",T("Файл из разрешённого источника","h2"));
 if (!app.config.acquisition_enabled) return put(section,hint("Модуль выключен. Для выпуска он требует подтверждённых прав на конкретный файл и явного включения на сервере."));
 const src=inp("text","ID источника"),asset=inp("text","ID записи"),permission=inp("text","ID разрешения"),output=el("div");
 const f=E("form","",hint("Укажите запись из проверенного реестра администратора. Произвольные ссылки не принимаются."),E("div","fields",field("Источник",src),field("Файл",asset),field("Разрешение",permission)),submit("Проверить разрешение"));formRun(f,async()=>{
 const p=await post("/v1/acquisitions/preview",{source_id:src.value.trim(),asset_id:asset.value.trim(),permission_id:permission.value.trim()});
 const id=p.preview_id||p.id;if(!id)throw Error("Сервер не подтвердил разрешение.");
 output.replaceChildren(T(p.title||"Разрешённый файл","h3"),hint([p.artist,p.license,p.attribution,number(p.size)+" байт"].filter(Boolean).join(" · ")),act("Загрузить проверенный файл",async()=>{
 const a=await post("/v1/acquisitions/"+safeId(id)+"/commit",{confirm:true});if(!a.upload_id){output.replaceChildren(note("Задание: "+(a.job_id||a.id)+" · "+a.status));return}
 output.replaceChildren(hint("Файл принят во временную область и проверен."),act("Подтвердить добавление в библиотеку",async()=>{const r=await post("/v1/uploads/"+safeId(a.upload_id)+"/commit",{title:p.title||null,artist:p.artist||null});output.replaceChildren(note("Принято: "+r.status))},true));
 },true),act("Отменить",async()=>{await request("/v1/acquisitions/"+safeId(id),{method:"DELETE"});output.replaceChildren(note("Загрузка отменена."))}));
 });return put(section,f,output);
}
function counts(summary){return Object.entries(summary||{}).filter(([,v])=>typeof v==="number").map(([k,v])=>({total:"всего",matched:"совпало",unmatched:"нет локально",ambiguous:"спорных",imported:"добавлено",duplicate:"повторов",duplicates:"повторов",new:"новых",existing:"уже есть"}[k]||k)+": "+number(v)).join(" · ")}
async function manage(g){
 const format=select([["spotify","Spotify · JSON/CSV"],["yandex","Яндекс Музыка · JSON/CSV"],["csv","Таблица · CSV"]]),account=inp("text","Например: моя-коллекция",app.sourceAccount||"owner"),file=inp("file");file.accept=".csv,.json,application/json,text/csv";
 const report=el("div"),meta=E("form","panel",T("Перенести коллекцию","h2"),hint("Загрузите файл со списком своих треков, а не запись. Сначала покажем предварительное сопоставление; изменения сохраняются после подтверждения."),E("div","fields",field("Источник",format),field("Метка аккаунта",account),field("Экспорт метаданных",file)),submit("Предпросмотр импорта"));
 async function showBatch(id){const [p,m]=await Promise.all([request("/v1/imports/"+safeId(id)),request("/v1/imports/"+safeId(id)+"/matches")]);
 if(g!==app.generation)return;report.replaceChildren(T("Предпросмотр","h3"),hint(counts(p.summary)||("Статус: "+p.status)));
 const items=m.items||[],list=el("div","stack"),paging=el("div","pager");let start=0;const more=()=>{for(const i of items.slice(start,start+50)){
 const cs=(i.candidates||[]).map(c=>typeof c==="string"?[c,c]:[c.track_id||c.id,[c.artist,c.title,c.album,c.version].filter(Boolean).join(" / ")||c.track_id||c.id]).filter(c=>c[0]);
 const status={matched:"совпадение",ambiguous:"выберите версию",unmatched:"нет файла"}[i.status]||i.status;
 const ctrls=[];if(cs.length){const picker=select([["","Оставить без совпадения"],...cs],i.track_id||"");picker.setAttribute("aria-label","Совпадение для "+i.title);ctrls.push(picker,act("Подтвердить версию",async()=>{await save("/v1/imports/"+safeId(id)+"/matches/"+safeId(i.id),{track_id:picker.value||null});await showBatch(id)}));}
 list.append(row(null,i.title,[i.artist,i.album,status].filter(Boolean).join(" · "),...ctrls));}
 start+=50;paging.replaceChildren();if(start<items.length)paging.append(act("Показать ещё строки импорта",more));};more();report.append(list,paging);
 if(!["committed","complete","done"].includes(p.status))report.append(act("Подтвердить перенос",async()=>{const x=await post("/v1/imports/"+safeId(id)+"/commit");app.recentImport=null;report.replaceChildren(note("Перенос подтверждён. "+counts(x.summary)),ax("Открыть коллекцию","#collection"))},true));
 }
 formRun(meta,async()=>{const f=file.files[0];if(!f||!account.value.trim())throw Error("Выберите файл экспорта и укажите метку аккаунта.");if(f.size>8*1024*1024)throw Error("Для веб-импорта разделите файл на части до 8 МиБ.");app.sourceAccount=account.value.trim();
 const x=await post("/v1/imports",{provider:format.value,source_account_key:app.sourceAccount,filename:f.name,content:await f.text(),mode:"merge"});app.recentImport=x.batch_id;await showBatch(x.batch_id);});
 const audio=inp("file");audio.accept="audio/*,.flac,.wav,.mp3,.ogg,.m4a";const title=inp("text","Название"),artistName=inp("text","Исполнитель"),release=inp("text","Альбом");const ustatus=el("div","hint");const upload=E("form","panel",T("Собственный аудиофайл","h2"),hint("Только созданные вами или правомерно полученные файлы, которые разрешено хранить в этом каталоге."),E("div","fields",field("Файл",audio),field("Название",title),field("Исполнитель",artistName),field("Альбом",release)),submit("Проверить файл"),ustatus);
 formRun(upload,async()=>{const f=audio.files[0];if(!f)throw Error("Выберите файл.");if(app.config.upload_max_bytes&&f.size>app.config.upload_max_bytes)throw Error("Файл превышает лимит сервера.");
 const session=await post("/v1/uploads",{filename:f.name,size:f.size});const path="/v1/uploads/"+safeId(session.id);ustatus.textContent="Передача файла…";const chk=await request(path+"/content",{method:"PUT",body:f});ustatus.replaceChildren(T("Подготовлено к принятию: "+f.name+" · "+number(f.size)+" байт"),act("Принять в библиотеку",async()=>{const r=await post(path+"/commit",{title:title.value.trim()||chk.metadata?.tags?.title||null,artist:artistName.value.trim()||chk.metadata?.tags?.artist||null,album:release.value.trim()||chk.metadata?.tags?.album||null});ustatus.textContent="Принято: "+r.status+". Для воспроизведения дождитесь индексации Navidrome."},true),act("Отменить сессию",async()=>{await request(path,{method:"DELETE"});ustatus.textContent="Временная сессия отменена."}));});
 const syncStatus=hint(""),sync=E("section","panel",T("Синхронизация","h2"),hint("Обновить локальный указатель по доступному каталогу Navidrome."),act("Синхронизировать",async()=>{const x=await post("/v1/sync");await job(x.job_id,syncStatus)}),syncStatus);
 mount(head("05 / Управление","Импорт и файлы","Списки, собственные аудиофайлы и синхронизация проходят разными путями."),meta,report,upload,permittedFiles(),sync);
 if(app.recentImport)await showBatch(app.recentImport);
}
async function settings(g){
 const s=await request("/v1/me/history/settings");if(g!==app.generation)return;app.consent=Boolean(s.enabled);
 const addr=inp("url","https://music.example.org",app.navUrl),key=inp("password","Личный ключ",app.navKey);key.autocomplete="off";
 const nav=E("form","panel",T("Воспроизведение Navidrome","h2"),hint("Укажите только свой доверенный HTTPS-сервер. Ключ передаётся непосредственно Navidrome по его протоколу, не Hub. Учётные данные хранятся только в памяти вкладки."),E("div","fields",field("Адрес Navidrome",addr),field("Личный API-ключ Navidrome",key)),submit("Сохранить до закрытия страницы"));
 formRun(nav,async()=>{if(!addr.value.trim()&&!key.value){app.navUrl=app.navKey="";toast("Настройки плеера очищены.");return;}const checked=safeNav(addr.value.trim());if(!key.value.trim())throw Error("Введите личный API-ключ Navidrome.");app.navUrl=checked;app.navKey=key.value.trim();toast("Настройки плеера сохранены в памяти.");});
 const pref=inp("checkbox");pref.checked=app.consent;const status=hint("");pref.onchange=async()=>{const next=pref.checked;pref.disabled=true;try{await save("/v1/me/history/settings",{enabled:next});app.consent=next;if(playing){playing.position=Math.round((aud.currentTime||0)*1000);playing.lastPlay=null;}status.textContent=next?"История включена.":"Новые события не отправляются."}catch(e){pref.checked=!next;toast(e.message)}finally{pref.disabled=false}};
 const del=act("Очистить историю",()=>{const yes=act("Удалить историю",async()=>{await request("/v1/me/history",{method:"DELETE"});dialog.close();toast("История удалена.")});pop(T("Удалить историю воспроизведения?","h2"),T("Это удалит сохранённые события. Аудиофайлы останутся на месте."),yes)});
 mount(head("06 / Система","Настройки","Ключи устройств и разрешения остаются под вашим контролем."),nav,E("section","panel",T("История прослушиваний","h2"),E("label","actions",pref,T("Разрешить запись действий этого плеера","span")),hint("Внешние переходы не засчитываются как прослушивание. История не отправляется MusicBrainz."),status,del),E("section","panel",T("Сеанс веб-клиента","h2"),hint("Выход останавливает воспроизведение и очищает ключи из памяти этой вкладки."),act("Завершить сеанс",logout)));
}
function logout(){++playRequest;queue=[];qpos=-1;stopAudio();app.token=app.navUrl=app.navKey="";app.consent=false;app.recentImport=null;app.external={q:"",entity:"recording",response:null};if(dialog.open)dialog.close();render()}
function login(message=""){
 const key=inp("password","Токен Hub");key.autocomplete="off";key.required=true;
 const form=E("form","panel",T("Подключиться к своему Hub","h2"),hint("Используйте HUB_TOKEN из конфигурации сервера. Токен не записывается в URL, localStorage или файлы браузера."),field("Токен доступа",key),E("div","toolbar",submit("Подключиться"),app.config.demo?act("Открыть демо",()=>connect("demo-token")):null));
 formRun(form,()=>connect(key.value.trim()));mount(head("Личный сервер","Моя фонотека","Каталог, любимые альбомы и собственные записи в одном месте."),message?note(message):null,form);$("#connection").textContent="Не подключено";
}
async function connect(token){app.token=token;try{await request("/v1/me/stats");const s=await request("/v1/me/history/settings");app.consent=Boolean(s.enabled)}catch(e){app.token="";login(e.message);return;}await render()}
async function render(){const g=++app.generation;screen.setAttribute("aria-busy","true");const [r="today",id]=route();const cur=normalizedRoute(r);
 document.querySelectorAll("#menu a").forEach(a=>{if(a.hash==="#"+cur)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current")});if(dialog.open)dialog.close();
 try{if(!app.token){login();return;}$("#connection").textContent=app.config.demo?"Демо · локально":"Подключено";switch(r){
 case "":case "today":await today(g);break;case "library":await library(g);break;case "album":if(!id)throw Error("Не указан ID альбома.");await album(id,g);break;case "artist":await artist(id,g);break;case "discovery":await discovery(g);break;case "collection":await collection(g);break;case "manage":await manage(g);break;case "settings":await settings(g);break;default:mount(head("404","Раздел не найден"),ax("На главную","#today"));}}
 catch(e){if(g!==app.generation)return;if(e.status===401){app.token="";login("Сеанс отклонён. Проверьте токен Hub.");return;}mount(head("MusicHub","Не удалось открыть раздел"),note(e.message),act("Повторить",render));}finally{if(g===app.generation)screen.setAttribute("aria-busy","false")}}
window.addEventListener("hashchange",()=>{window.scrollTo(0,0);render()});
document.addEventListener("keydown",ev=>{if(ev.key==="/"&&!dialog.open&&!["INPUT","TEXTAREA","SELECT"].includes(ev.target.tagName)){ev.preventDefault();if(route()[0]!=="library")go("library");else document.querySelector("input[type=search]")?.focus()}});
(async()=>{try{app.config=await request("/v1/config",{anon:true});if(app.config.demo)await connect("demo-token");else await render();}catch(e){mount(head("MusicHub","Hub недоступен"),note(e.message),act("Повторить",()=>location.reload()));screen.setAttribute("aria-busy","false")}})();
})();
