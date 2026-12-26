"""Optional UI acceptance check. Usage: python docs/web-smoke.py http://127.0.0.1:8000
Start Hub --demo with a disposable data directory first. Requires playwright + Chromium.
No external music or metadata calls are made. Refuses non-loopback or non-demo servers.
"""
import os
import shutil
import sys
import uuid
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect
import urllib.request, json

def main(url):
    u=urlsplit(url)
    if u.scheme not in ("http","https") or u.hostname not in ("localhost","127.0.0.1","::1") or u.username or u.password or u.query or u.fragment or u.path not in ("","/"):
        raise ValueError("Expected disposable loopback demo origin")
    url=url.rstrip("/")
    with urllib.request.urlopen(url+"/v1/config",timeout=10) as r:
        if json.load(r).get("demo") is not True:raise ValueError("Refusing to modify non-demo instance")
    with sync_playwright() as pw:
        kw={"headless":True}
        if (ex:=os.environ.get("CHROMIUM") or shutil.which("chromium")):kw["executable_path"]=ex
        browser=pw.chromium.launch(**kw);page=browser.new_page(viewport={"width":1270,"height":920},locale="ru-RU")
        faults=[];page.on("pageerror",lambda e:faults.append(str(e)))
        origins=[]
        def block_remote(route):
            uri=urlsplit(route.request.url)
            if uri.scheme in ("http","https") and uri.netloc!=u.netloc:
                origins.append(uri.netloc);route.abort()
            else:route.continue_()
        page.route("**/*",block_remote)
        page.goto(url);expect(page.get_by_role("heading",name="Что послушать дальше?")).to_be_visible(timeout=12000)
        page.get_by_role("button",name="Подобрать три альбома").click()
        expect(page.get_by_role("dialog")).to_be_visible();expect(page.get_by_role("button",name="Посмотреть треки").first).to_be_visible()
        page.get_by_role("button",name="Посмотреть треки").first.click();expect(page.get_by_role("heading",name="Трек-лист")).to_be_visible()
        page.get_by_role("button",name="Оценить альбом").click();page.get_by_label("Оценка",exact=True).select_option("5")
        page.get_by_role("dialog").get_by_role("button",name="Сохранить",exact=True).click()
        expect(page.get_by_text("Оценка сохранена.",exact=True)).to_be_visible()
        page.get_by_role("button",name="Слушать",exact=True).first.click();expect(page.locator("#dock")).to_be_visible()
        expect(page.locator("audio")).to_have_attribute("src",__import__("re").compile(r"^blob:"))
        page.wait_for_function("() => document.querySelector('audio').currentTime > 0.1")
        page.locator("#stop").click()
        page.get_by_role("link",name="Медиатека",exact=True).click();page.get_by_role("button",name="Треки",exact=True).click()
        page.get_by_role("searchbox",name="Поиск в медиатеке").fill("No such synthetic fixture "+uuid.uuid4().hex)
        page.get_by_role("button",name="Найти",exact=True).click();expect(page.get_by_text("Ничего не найдено.",exact=False)).to_be_visible()
        page.get_by_role("link",name="Импорт и файлы",exact=True).click()
        page.get_by_label("Источник",exact=True).first.select_option("csv")
        label="UI fixture "+uuid.uuid4().hex
        page.get_by_label("Экспорт метаданных").set_input_files({"name":"qa.csv","mimeType":"text/csv","buffer":("artist,title,album\nDemo,"+label+",Q\n").encode()})
        page.get_by_role("button",name="Предпросмотр импорта").click();expect(page.get_by_role("heading",name="Предпросмотр",exact=True)).to_be_visible()
        page.get_by_role("button",name="Подтвердить перенос").click();expect(page.get_by_text("Перенос подтверждён.",exact=False)).to_be_visible()
        page.get_by_role("link",name="Коллекция",exact=True).click();expect(page.get_by_text(label,exact=True).first).to_be_visible()
        page.get_by_role("searchbox",name="Поиск в коллекции").fill("Absent fixture")
        page.get_by_role("button",name="Найти",exact=True).click()
        expect(page.get_by_text("Нет перенесённых записей по запросу.")).to_be_visible()
        page.get_by_role("searchbox",name="Поиск в коллекции").fill(label)
        page.get_by_label("Сортировать по").select_option("title")
        page.get_by_role("button",name="Найти",exact=True).click()
        expect(page.get_by_text(label,exact=True).first).to_be_visible()
        page.get_by_role("link",name="Внешний поиск",exact=True).click();expect(page.get_by_role("heading",name="Внешний поиск")).to_be_visible()
        page.get_by_label("Запрос",exact=True).fill("Synthetic Example");page.get_by_role("button",name="Открыть поиск на сервисе").click()
        expect(page.get_by_role("link",name="Искать в Spotify",exact=False)).to_have_attribute("href",__import__("re").compile("^https://open.spotify.com/search/"));page.get_by_role("dialog").get_by_role("button",name="Закрыть").click()
        page.set_viewport_size({"width":390,"height":844});page.get_by_role("link",name="Настройки",exact=True).click()
        expect(page.get_by_role("heading",name="Настройки",exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),"Mobile viewport overflows"
        page.get_by_role("button",name="Завершить сеанс").click();expect(page.get_by_role("heading",name="Подключиться к своему Hub")).to_be_visible()
        assert not faults, faults
        assert not origins,origins
        browser.close();print("PASS: real demo Hub, desktop/mobile, recommendations, rating, demo playback, local search, import & wishlist, external link, logout; zero remote requests")
if __name__=="__main__":main(sys.argv[1])
