"""Testy Telegram bota (PostgreSQL, marker pg; Telegram přes httpx.MockTransport, Meta falešná, bez sítě)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
from collections import Counter
from pathlib import Path

import httpx
import pytest

from hlidac_reels.meta import MetaError

PUBLIC_BASE = "https://cosepece.cz/reels-media"
CHAT = 4242
OTHER_CHAT = 999
TOKEN = "123456:SECRET-bot-token"
pg = pytest.mark.pg


# --- falešný Telegram ----------------------------------------------------

class FakeTelegramApi:
    """Zaznamená volání Bot API a vrací ok s rostoucím message_id."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.next_id = 100
        self.updates: list[dict] = []
        self.fail: dict[str, Exception] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[1]
        if method in self.fail:
            f = self.fail[method]
            if isinstance(f, httpx.Response):
                return f
            raise f
        ctype = request.headers.get("content-type", "")
        if ctype.startswith("application/json"):
            body = json.loads(request.content)
        else:
            # multipart (sendVideo): stačí poznat pole caption a chat_id
            raw = request.read().decode("utf-8", "replace")
            body = {"_multipart": raw}
        self.calls.append((method, body))
        if method == "getUpdates":
            ups, self.updates = self.updates, []
            return httpx.Response(200, json={"ok": True, "result": ups})
        if method in ("sendMessage", "sendVideo"):
            self.next_id += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": self.next_id}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def methods(self) -> list[str]:
        return [m for m, _ in self.calls]

    def sent(self, method: str = "sendMessage") -> list[dict]:
        return [b for m, b in self.calls if m == method]

    def texts(self) -> list[str]:
        return [b["text"] for b in self.sent()]


def _buttons(body: dict) -> list[str]:
    markup = body.get("reply_markup") or {}
    return [b["callback_data"] for row in markup.get("inline_keyboard", []) for b in row]


class FakeMeta:
    def __init__(self):
        self.calls: Counter[str] = Counter()
        self.fail: dict[str, Exception] = {}
        self.fb_captions: list[str] = []
        self.ig_captions: list[str] = []
        self.ig_link = "https://www.instagram.com/reel/M1/"

    def _call(self, name):
        self.calls[name] += 1
        if name in self.fail:
            raise self.fail[name]

    def ig_create(self, video_url, caption):
        self.ig_captions.append(caption)
        self._call("ig_create")
        return "C1"

    def ig_wait(self, container_id, timeout=600, interval=10):
        self._call("ig_wait")

    def ig_publish(self, container_id):
        self._call("ig_publish")
        return "M1", self.ig_link

    def fb_upload_reel(self, path, description):
        self.fb_captions.append(description)
        self._call("fb_upload_reel")
        return "V1", "https://www.facebook.com/reel/V1"

    def ig_find_recent(self, caption_prefix, since):
        self._call("ig_find_recent")
        return None

    def fb_find_recent(self, caption_prefix, since):
        self._call("fb_find_recent")
        return None


# --- fixture -------------------------------------------------------------

@pytest.fixture
def conn():
    if os.environ.get("REELS_TEST_DB") != "1":
        pytest.skip("chybí REELS_TEST_DB=1 (testy mažou tabulky reel_queue a reel_state)")
    from hlidac_reels import db
    c = db.connect()
    db.migrate(c)
    with c.cursor() as cur:
        cur.execute("TRUNCATE reel_queue RESTART IDENTITY; TRUNCATE reel_state; "
                    "TRUNCATE reel_jobs RESTART IDENTITY; TRUNCATE reel_events RESTART IDENTITY")
        created = []
        for name, ddl in _PHP_TABLES.items():
            cur.execute("SELECT to_regclass(%s) IS NOT NULL", (name,))
            if not cur.fetchone()[0]:
                cur.execute(ddl)
                created.append(name)
    c.commit()
    yield c
    if created:
        # minimální tabulky jen pro testy (v produkci je vlastní PHP); test mohl spojení zavřít
        if c.closed:
            c = db.connect()
        c.rollback()
        with c.cursor() as cur:
            for name in created:
                cur.execute(f"DROP TABLE IF EXISTS {name}")
        c.commit()
    c.close()


_PHP_TABLES = {
    "tisky": "CREATE TABLE tisky (ct integer)",
    "pn": "CREATE TABLE pn (id_dokument integer PRIMARY KEY, cislo integer NOT NULL, ct integer NOT NULL, "
          "id_osoba integer, osoba varchar(120), cas varchar(19), klub varchar(40))",
    "pn_text": "CREATE TABLE pn_text (id_dokument integer PRIMARY KEY, ct integer NOT NULL, cislo integer NOT NULL, "
               "ai_json text, text text, druh_dokumentu varchar(20), druh_signaly text, laws text, praxe_json text, "
               "praxe_zobrazit integer NOT NULL DEFAULT 1)",
}


@pytest.fixture
def media_dir(tmp_path):
    d = tmp_path / "media"
    (d / "videos").mkdir(parents=True)
    return d


@pytest.fixture
def api():
    return FakeTelegramApi()


@pytest.fixture
def meta():
    return FakeMeta()


@pytest.fixture
def bot(conn, api, meta, media_dir):
    from hlidac_reels.bot import Bot
    from hlidac_reels.telegram import Telegram
    tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(api)))
    return Bot(conn, tg, meta, CHAT, str(media_dir), PUBLIC_BASE)


def _add(conn, media_dir: Path, n: int = 1, caption: str = "Sněmovna zkrátila lhůtu na 4 roky",
         ct: int | None = 221) -> int:
    from hlidac_reels import queue
    video = media_dir / "videos" / f"v{n}.mp4"
    video.write_bytes(b"fake mp4 " + str(n).encode())
    return queue.add(conn, video_path=str(video), video_sha256=f"sha{n}", caption=caption,
                     ct=ct, format="v3")


_uid = iter(range(1, 10_000))


def _cb(data: str, chat: int = CHAT, msg_id: int = 1, markup: dict | None = None) -> dict:
    """Stisk tlačítka; markup = reply_markup zprávy (Telegram ho posílá s každým callback_query)."""
    message = {"message_id": msg_id, "chat": {"id": chat}}
    if markup is not None:
        message["reply_markup"] = markup
    return {"update_id": next(_uid), "callback_query": {
        "id": f"cb{next(_uid)}", "from": {"id": chat}, "data": data, "message": message}}


def _msg(text: str, chat: int = CHAT, reply_to: int | None = None) -> dict:
    m = {"message_id": next(_uid) + 5000, "chat": {"id": chat}, "text": text}
    if reply_to is not None:
        m["reply_to_message"] = {"message_id": reply_to}
    return {"update_id": next(_uid), "message": m}


def _bodies(api) -> list[str]:
    """Texty zpráv bez hlavičky „Ke schválení …“ (má ji jen zpráva s tlačítky)."""
    return [t.split("\n\n", 1)[1] if t.startswith("Ke schválení") else t for t in api.texts()]


def _heads(api) -> list[str]:
    """První odstavec každé zprávy (u zamítnutí za ním následuje výpis videí)."""
    return [t.split("\n\n")[0] for t in api.texts()]


def _get(conn, rid):
    from hlidac_reels import queue
    return queue.get(conn, rid)


# --- testy ---------------------------------------------------------------

@pg
def test_cizi_chat_ignorovan(bot, conn, api, meta, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    assert _get(conn, rid).status == "pending"
    api.calls.clear()
    bot.handle(_cb(f"ok:{rid}", chat=OTHER_CHAT))
    bot.handle(_cb(f"no:{rid}", chat=OTHER_CHAT))
    bot.handle(_msg("/dalsi", chat=OTHER_CHAT))
    bot.handle(_msg("hack", chat=OTHER_CHAT, reply_to=_get(conn, rid).telegram_msg_id))
    assert api.calls == []
    assert sum(meta.calls.values()) == 0
    r = _get(conn, rid)
    assert r.status == "pending" and r.caption == "Sněmovna zkrátila lhůtu na 4 roky"


@pg
def test_schvalit_publikuje_a_posle_odkazy(bot, conn, api, meta, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    preview_id = _get(conn, rid).telegram_msg_id
    api.calls.clear()
    bot.handle(_cb(f"ok:{rid}", msg_id=preview_id))
    r = _get(conn, rid)
    assert r.status == "published" and r.decided_at is not None
    assert "answerCallbackQuery" in api.methods()
    texts = api.texts()
    assert texts[0].startswith("Zveřejňuji #")
    assert "https://www.facebook.com/reel/V1" in texts[1]
    assert "https://www.instagram.com/reel/M1/" in texts[1]
    # tlačítka u náhledu zmizela
    assert any(m == "editMessageReplyMarkup" and b["message_id"] == preview_id for m, b in api.calls)
    # druhé ťuknutí na Schválit nic nezveřejní, jen zastaví točení tlačítka
    api.calls.clear()
    bot.handle(_cb(f"ok:{rid}", msg_id=preview_id))
    assert meta.calls["fb_upload_reel"] == 1
    assert api.methods() == ["answerCallbackQuery"]


@pg
def test_schvalit_bez_ig_odkazu(bot, conn, api, meta, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    meta.ig_link = ""
    bot.handle(_cb(f"ok:{rid}"))
    assert _get(conn, rid).status == "published"
    assert "odkaz se nepodařilo načíst" in api.texts()[-1]


@pg
def test_chyba_publikace_posle_chybu_a_retry(bot, conn, api, meta, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    meta.fail["ig_create"] = MetaError("(#100) chybný parametr", status=400)
    api.calls.clear()
    bot.handle(_cb(f"ok:{rid}"))
    assert _get(conn, rid).status == "failed"
    last = api.sent()[-1]
    assert "chybný parametr" in last["text"]
    assert _buttons(last) == [f"retry:{rid}"]
    # Zkusit znovu: dohledá, pak zveřejní
    del meta.fail["ig_create"]
    api.calls.clear()
    bot.handle(_cb(f"retry:{rid}"))
    assert _get(conn, rid).status == "published"
    assert api.texts()[0].startswith("Zveřejňuji #")
    assert "https://www.facebook.com/reel/V1" in api.texts()[-1]
    # retry na zveřejněné položce nic nedělá
    api.calls.clear()
    bot.handle(_cb(f"retry:{rid}"))
    assert api.methods() == ["answerCallbackQuery"]
    assert meta.calls["fb_upload_reel"] == 1


@pg
def test_zamitnout_posle_dalsi(bot, conn, api, meta, media_dir):
    r1 = _add(conn, media_dir, 1)
    r2 = _add(conn, media_dir, 2)
    bot.send_next()
    preview_id = _get(conn, r1).telegram_msg_id
    api.calls.clear()
    bot.handle(_cb(f"no:{r1}", msg_id=preview_id))
    a = _get(conn, r1)
    assert a.status == "rejected" and a.decided_at is not None
    assert _get(conn, r2).status == "pending"
    assert "answerCallbackQuery" in api.methods()
    assert any(m == "editMessageReplyMarkup" and b["message_id"] == preview_id for m, b in api.calls)
    assert len(api.sent("sendVideo")) == 1
    assert sum(meta.calls.values()) == 0
    # zamítnout zamítnuté nic nezmění
    bot.handle(_cb(f"no:{r1}"))
    assert _get(conn, r1).status == "rejected" and _get(conn, r2).status == "pending"


@pg
def test_reply_zmeni_popisek_a_posle_nahled(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    r = _get(conn, rid)
    old_preview = r.telegram_msg_id
    api.calls.clear()
    bot.handle(_msg("Nový popisek", reply_to=r.telegram_video_msg_id))
    r2 = _get(conn, rid)
    assert r2.caption == "Nový popisek" and r2.status == "pending"
    last = api.sent()[-1]
    assert "Nový popisek" in last["text"]
    assert _buttons(last) == [f"ok:{rid}", f"edit:{rid}", f"no:{rid}"]
    assert r2.telegram_msg_id != old_preview
    # starý náhled přišel o tlačítka
    assert any(m == "editMessageReplyMarkup" and b["message_id"] == old_preview for m, b in api.calls)
    # odpověď na nový náhled taky funguje
    bot.handle(_msg("Třetí verze", reply_to=r2.telegram_msg_id))
    assert _get(conn, rid).caption == "Třetí verze"


@pg
def test_reply_prilis_dlouhy_odmitnut(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    r = _get(conn, rid)
    api.calls.clear()
    bot.handle(_msg("x" * 2001, reply_to=r.telegram_msg_id))
    assert _get(conn, rid).caption == "Sněmovna zkrátila lhůtu na 4 roky"
    assert "2 001" in api.texts()[-1] and "2 000" in api.texts()[-1]
    assert _get(conn, rid).telegram_msg_id == r.telegram_msg_id
    # přesně na limitu projde
    bot.handle(_msg("y" * 2000, reply_to=r.telegram_msg_id))
    assert _get(conn, rid).caption == "y" * 2000


@pg
def test_reply_na_nepending_nemeni(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    r = _get(conn, rid)
    bot.handle(_cb(f"no:{rid}"))
    bot.handle(_msg("Pozdní úprava", reply_to=r.telegram_msg_id))
    assert _get(conn, rid).caption == "Sněmovna zkrátila lhůtu na 4 roky"


@pg
def test_upravit_posle_pre_a_reply_na_ni_zmeni_popisek(bot, conn, api, media_dir):
    rid = _add(conn, media_dir, caption="A <b> & C")
    bot.send_next()
    api.calls.clear()
    bot.handle(_cb(f"edit:{rid}"))
    assert "answerCallbackQuery" in api.methods()
    body = api.sent()[-1]
    assert body["parse_mode"] == "HTML"
    assert "<pre>A &lt;b&gt; &amp; C</pre>" in body["text"]
    assert "Uprav a pošli jako odpověď na tuto zprávu." in body["text"]
    edit_msg_id = api.next_id
    bot.handle(_msg("Upravený popisek", reply_to=edit_msg_id))
    assert _get(conn, rid).caption == "Upravený popisek"
    assert _buttons(api.sent()[-1]) == [f"ok:{rid}", f"edit:{rid}", f"no:{rid}"]


@pg
def test_nahled_obsahuje_konec_fb_i_ig(bot, conn, api, media_dir):
    from hlidac_reels import bot as botmod
    from hlidac_reels import queue
    from hlidac_reels.caption import IG_ENDING, for_network
    rid = _add(conn, media_dir)
    text = botmod.preview_text(queue.get(conn, rid))
    fb = for_network("Sněmovna zkrátila lhůtu na 4 roky", 221, "fb")
    assert "Facebook:\n" + fb in text
    assert "Instagram" in text and IG_ENDING.strip() in text
    assert text.index("Facebook:") < text.index("Instagram")
    # FB odkaz se v IG části neopakuje
    assert text.count("/tisk/221") == 1

    # dlouhý náhled: dvě zprávy, tlačítka u druhé
    long_id = _add(conn, media_dir, 2, caption="z" * 4000)
    assert len(botmod.preview_text(queue.get(conn, long_id))) > 4096
    bot.send_next()  # pošle první (krátký)
    bot.handle(_cb(f"no:{rid}"))
    long_msgs = api.sent()[-2:]
    assert all(len(b["text"]) <= 4096 for b in long_msgs)
    assert "reply_markup" not in long_msgs[0]
    assert _buttons(long_msgs[1]) == [f"ok:{long_id}", f"edit:{long_id}", f"no:{long_id}"]
    # odpověď na první část náhledu taky mění popisek
    first_part_id = api.next_id - 1
    bot.handle(_msg("Kratší", reply_to=first_part_id))
    assert _get(conn, long_id).caption == "Kratší"


@pg
def test_video_popisek(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    raw = api.sent("sendVideo")[0]["_multipart"]
    assert f"#{rid} · tisk 221 · v3" in raw
    assert str(CHAT) in raw


@pg
def test_schvaleni_po_uprave_publikuje_novy_popisek(bot, conn, api, meta, media_dir):
    from hlidac_reels.caption import for_network
    rid = _add(conn, media_dir)
    bot.send_next()
    bot.handle(_msg("Opravený text", reply_to=_get(conn, rid).telegram_msg_id))
    bot.handle(_cb(f"ok:{rid}"))
    assert _get(conn, rid).status == "published"
    assert meta.fb_captions == [for_network("Opravený text", 221, "fb")]
    assert meta.ig_captions == [for_network("Opravený text", 221, "ig")]


@pg
def test_jen_jedno_pending(bot, conn, api, media_dir):
    """Jedno volání = nejvýš jedna jednotka (R3); čekající položka další neblokuje (R1)."""
    from hlidac_reels import queue
    _add(conn, media_dir, 1)
    _add(conn, media_dir, 2)
    bot.send_next()
    assert queue.counts(conn) == {"pending": 1, "queued": 1}
    assert len(api.sent("sendVideo")) == 1
    bot.send_next()
    assert queue.counts(conn) == {"pending": 2}
    assert len(api.sent("sendVideo")) == 2


@pg
def test_dalsi_posle_i_kdyz_ceka(bot, conn, api, media_dir):
    from hlidac_reels import queue
    _add(conn, media_dir, 1)
    _add(conn, media_dir, 2)
    bot.send_next()
    bot.handle(_msg("/dalsi"))
    assert queue.counts(conn) == {"pending": 2}
    bot.handle(_msg("/dalsi"))
    assert "Fronta je prázdná." in api.texts()[-1]
    api.calls.clear()
    bot.handle(_msg("/fronta"))
    assert "Čeká na tebe (2)" in api.texts()[0]
    # ke každé čekající položce znovu náhled s tlačítky (až po Poslat tlačítka znovu)
    api.calls.clear()
    bot.handle(_cb("resend:0"))
    assert len([b for b in api.sent() if _buttons(b)]) == 2


@pg
def test_po_restartu_unknown_s_tlacitkem(bot, conn, api, meta, media_dir):
    from hlidac_reels import queue
    rid = _add(conn, media_dir)
    assert queue.transition(conn, rid, "queued", "pending")
    assert queue.transition(conn, rid, "pending", "approved")
    assert queue.transition(conn, rid, "approved", "publishing")
    nxt = _add(conn, media_dir, 2)
    orphan = media_dir / "public" / "stary-token.mp4"
    orphan.parent.mkdir()
    orphan.write_bytes(b"x")
    bot.start()
    assert _get(conn, rid).status == "unknown"
    assert not orphan.exists()
    announce = [b for b in api.sent() if f"retry:{rid}" in _buttons(b)]
    assert len(announce) == 1 and f"#{rid}" in announce[0]["text"]
    # další položku ke schválení pošle až smyčka (R3)
    assert _get(conn, nxt).status == "queued"
    bot.maybe_send_next()
    assert _get(conn, nxt).status == "pending"
    assert sum(meta.calls.values()) == 0


@pg
def test_offset_ulozen_a_update_se_neopakuje(bot, conn, api, meta, media_dir):
    from hlidac_reels import queue
    rid = _add(conn, media_dir)
    bot.send_next()
    upd = _cb(f"ok:{rid}")
    api.updates = [upd]
    bot.poll_once()
    assert queue.get_state(conn, "tg_offset") == str(upd["update_id"] + 1)
    gu = api.sent("getUpdates")[-1]
    assert gu["offset"] == 0 and gu["allowed_updates"] == ["message", "callback_query"]
    bot.poll_once()
    assert api.sent("getUpdates")[-1]["offset"] == upd["update_id"] + 1


@pg
def test_chyba_v_handleru_posune_offset(bot, conn, api, media_dir, monkeypatch):
    from hlidac_reels import queue

    def boom(update):
        raise RuntimeError("rozbité")
    monkeypatch.setattr(bot, "handle", boom)
    upd = _msg("/fronta")
    api.updates = [upd]
    bot.poll_once()
    assert queue.get_state(conn, "tg_offset") == str(upd["update_id"] + 1)


@pg
def test_chyba_site_neprozradi_token(bot, api, caplog):
    from hlidac_reels.telegram import TelegramError

    class Stop(Exception):
        pass

    api.fail["getUpdates"] = httpx.ConnectError(f"spojení selhalo https://api.telegram.org/bot{TOKEN}/getUpdates")
    with pytest.raises(TelegramError) as ei:
        bot.tg.get_updates(0)
    assert TOKEN not in str(ei.value) and "SECRET" not in str(ei.value)
    assert ei.value.__cause__ is None

    slept = []

    def sleep(s):
        slept.append(s)
        raise Stop
    caplog.set_level(logging.DEBUG)
    with pytest.raises(Stop):
        bot.loop(sleep=sleep)
    assert slept == [10]
    assert "SECRET" not in caplog.text
    assert "getUpdates" in caplog.text or "ConnectError" in caplog.text


def test_telegram_api_chyba_je_telegram_error(api):
    from hlidac_reels.telegram import Telegram, TelegramError

    def handler(request):
        return httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"})
    tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(TelegramError) as ei:
        tg.send_text(CHAT, "x")
    assert "chat not found" in str(ei.value) and "SECRET" not in str(ei.value)


def test_edit_text_payload(api):
    from hlidac_reels.telegram import Telegram
    tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(api)))
    tg.edit_text(CHAT, 77, "Zadání č. 5: model")
    tg.edit_text(CHAT, 77, "Zadání č. 5: render", [("Zrušit", "jobcancel:5")])
    assert api.methods() == ["editMessageText", "editMessageText"]
    bare, with_buttons = api.sent("editMessageText")
    assert bare == {"chat_id": CHAT, "message_id": 77, "text": "Zadání č. 5: model",
                    "link_preview_options": {"is_disabled": True}, "reply_markup": {"inline_keyboard": []}}
    assert with_buttons["text"] == "Zadání č. 5: render"
    assert with_buttons["reply_markup"] == {"inline_keyboard": [[{"text": "Zrušit", "callback_data": "jobcancel:5"}]]}


@pytest.mark.parametrize("missing", ["META_SYSTEM_TOKEN", "REELS_TELEGRAM_TOKEN", "REELS_TELEGRAM_CHAT_ID",
                                     "REELS_PUBLIC_BASE", "META_PAGE_ID", "META_IG_USER_ID"])
def test_main_bez_promennych_konci_chybou(monkeypatch, capsys, missing):
    from hlidac_reels import bot as botmod
    env = {
        "META_SYSTEM_TOKEN": "meta-secret", "META_PAGE_ID": "1", "META_IG_USER_ID": "2",
        "REELS_TELEGRAM_TOKEN": TOKEN, "REELS_TELEGRAM_CHAT_ID": "4242",
        "REELS_PUBLIC_BASE": PUBLIC_BASE,
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv(missing)
    monkeypatch.setattr(botmod.db, "connect", lambda: pytest.fail("nemá se připojovat"))
    with pytest.raises(SystemExit) as ei:
        botmod.main()
    assert ei.value.code not in (0, None)
    err = capsys.readouterr().err
    assert missing in err and "Chybí" in err
    assert "meta-secret" not in err and "SECRET" not in err


def test_main_spatne_chat_id(monkeypatch, capsys):
    from hlidac_reels import bot as botmod
    for k, v in {"META_SYSTEM_TOKEN": "m", "META_PAGE_ID": "1", "META_IG_USER_ID": "2",
                 "REELS_TELEGRAM_TOKEN": TOKEN, "REELS_TELEGRAM_CHAT_ID": "abc",
                 "REELS_PUBLIC_BASE": PUBLIC_BASE}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(botmod.db, "connect", lambda: pytest.fail("nemá se připojovat"))
    with pytest.raises(SystemExit) as ei:
        botmod.main()
    assert ei.value.code not in (0, None)
    assert "REELS_TELEGRAM_CHAT_ID" in capsys.readouterr().err


# --- oprava 1: položky uvízlé v approved, ztráta DB, /fronta s tlačítky ----

@pg
def test_po_restartu_approved_je_failed_s_tlacitkem(bot, conn, api, meta, media_dir):
    from hlidac_reels import queue
    rid = _add(conn, media_dir)
    assert queue.transition(conn, rid, "queued", "pending")
    assert queue.transition(conn, rid, "pending", "approved")
    bot.start()
    r = _get(conn, rid)
    assert r.status == "failed" and r.error == "přerušeno před zveřejněním"
    announce = [b for b in api.sent() if f"retry:{rid}" in _buttons(b)]
    assert len(announce) == 1 and f"#{rid}" in announce[0]["text"]
    assert sum(meta.calls.values()) == 0
    # Zkusit znovu nejdřív dohledá, pak zveřejní
    bot.handle(_cb(f"retry:{rid}"))
    assert _get(conn, rid).status == "published"
    assert meta.calls["fb_find_recent"] == 1 and meta.calls["ig_find_recent"] == 1


@pg
def test_ztrata_db_ukonci_bota(bot, conn, api):
    import psycopg
    conn.close()
    with pytest.raises(SystemExit) as ei:
        bot.loop(sleep=lambda s: pytest.fail("nemá čekat, má skončit"))
    assert ei.value.code not in (0, None)

    # chyba DB uvnitř zpracování zprávy taky ukončí bota (ne zalogovat a pokračovat)
    from hlidac_reels import db
    bot.conn = db.connect()
    api.updates = [_msg("/fronta")]

    def lost(update):
        raise psycopg.OperationalError("server closed the connection unexpectedly")
    bot.handle = lost
    with pytest.raises(SystemExit):
        bot.loop(sleep=lambda s: pytest.fail("nemá čekat"))
    bot.conn.close()


@pg
def test_chyba_cteni_udela_rollback(bot, conn, api, monkeypatch):
    from hlidac_reels import queue
    calls = []
    real = conn.rollback
    monkeypatch.setattr(conn, "rollback", lambda: (calls.append(1), real()))

    def boom(update):
        raise RuntimeError("rozbité")
    monkeypatch.setattr(bot, "handle", boom)
    api.updates = [_msg("/fronta")]
    bot.poll_once()
    assert calls
    assert queue.get_state(conn, "tg_offset") is not None


@pg
def test_fronta_ukaze_failed_unknown_s_tlacitkem(bot, conn, api, media_dir):
    from hlidac_reels import queue
    f = _add(conn, media_dir, 1)
    u = _add(conn, media_dir, 2)
    _add(conn, media_dir, 3)
    for rid in (f, u):
        queue.transition(conn, rid, "queued", "pending")
        queue.transition(conn, rid, "pending", "approved")
        queue.transition(conn, rid, "approved", "publishing")
    queue.transition(conn, f, "publishing", "failed", error="(#100) chybný parametr")
    queue.transition(conn, u, "publishing", "unknown", error="síťová chyba")
    api.calls.clear()
    bot.handle(_msg("/fronta"))
    overview = api.texts()[0]
    assert "Problémy (2)" in overview and "chybný parametr" in overview and "nejistý" in overview
    api.calls.clear()
    bot.handle(_cb("resend:0"))
    msgs = api.sent()
    by_btn = {tuple(_buttons(b)): b["text"] for b in msgs}
    assert ("retry:%d" % f,) in by_btn and ("retry:%d" % u,) in by_btn
    assert "chybný parametr" in by_btn[("retry:%d" % f,)] and "tisk 221" in by_btn[("retry:%d" % f,)]
    assert len(msgs) == 2


@pg
def test_callback_odpovi_i_pri_chybe_db(bot, conn, api, media_dir, monkeypatch):
    import psycopg
    from hlidac_reels import queue
    rid = _add(conn, media_dir)
    bot.send_next()
    api.calls.clear()

    def broken(*a, **kw):
        raise psycopg.errors.QueryCanceled("zrušeno")
    monkeypatch.setattr(queue, "transition", broken)
    monkeypatch.setattr(queue, "approve", broken)  # Schválit jde přes queue.approve
    with pytest.raises(psycopg.Error):
        bot.handle(_cb(f"ok:{rid}"))
    assert api.methods() == ["answerCallbackQuery"]


@pg
def test_start_se_opakuje_pri_vypadku_telegramu(bot, conn, api, media_dir):
    """Výpadek Telegramu při startu neblokuje polling; video se pošle samo, až Telegram ožije."""
    from hlidac_reels import queue

    class Stop(Exception):
        pass
    rid = _add(conn, media_dir)
    api.fail["sendVideo"] = httpx.ConnectError("down")
    api.fail["getUpdates"] = httpx.ConnectError("down")
    t = iter(range(0, 10_000, 100))
    bot.clock = lambda: next(t)
    from datetime import datetime, timedelta, timezone
    now = [datetime.now(timezone.utc)]
    bot.now = lambda: now[0]
    slept = []

    def sleep(s):
        slept.append(s)
        if len(slept) == 1:
            del api.fail["sendVideo"]
            now[0] += timedelta(minutes=2)  # odklad po chybě uplynul
            return
        raise Stop
    with pytest.raises(Stop):
        bot.loop(sleep=sleep)
    assert slept == [10, 10]
    r = queue.get(conn, rid)
    # síťová chyba položku nevyřadí, další pokus ji pošle
    assert r.status == "pending" and r.error is None


# --- finální vlna oprav ------------------------------------------------------

@pg
def test_neodeslatelne_video_vyrazeno_a_pokracuje(bot, conn, api, media_dir):
    from hlidac_reels import queue
    bad = _add(conn, media_dir, 1)
    Path(_get(conn, bad).video_path).unlink()
    good = _add(conn, media_dir, 2)
    bot.send_next()
    r = _get(conn, bad)
    assert r.status == "rejected" and r.error.startswith("nelze poslat do Telegramu")
    assert any(f"#{bad} vyřazeno, video na výšku nelze poslat" in t for t in api.texts())
    # další jednotka až v dalším cyklu (R3)
    assert _get(conn, good).status == "queued"
    bot.send_next()
    assert _get(conn, good).status == "pending"
    assert queue.counts(conn) == {"rejected": 1, "pending": 1}


@pg
def test_telegram_odmitne_video_omezeny_pocet_pokusu(bot, conn, api, media_dir):
    """Odmítnuté video spotřebuje cyklus: za volání se vyřadí nejvýš jedna jednotka (R3)."""
    ids = [_add(conn, media_dir, n) for n in range(1, 4)]
    api.fail["sendVideo"] = httpx.Response(413, json={"ok": False, "description": "Request Entity Too Large"})
    bot.send_next()
    assert [_get(conn, i).status for i in ids] == ["rejected", "queued", "queued"]
    assert "Request Entity Too Large" in _get(conn, ids[0]).error
    bot.send_next()
    assert [_get(conn, i).status for i in ids] == ["rejected", "rejected", "queued"]


@pg
def test_vypadek_site_video_nevyradi(bot, conn, api, media_dir):
    """Přechodná chyba položku odloží (R4), výjimka nejde ven a před koncem odkladu se nic nezkouší."""
    from datetime import datetime, timedelta, timezone
    now = [datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)]
    bot.now = lambda: now[0]
    rid = _add(conn, media_dir)
    api.fail["sendVideo"] = httpx.ConnectError("down")
    bot.send_next()
    r = _get(conn, rid)
    assert r.status == "queued" and r.send_attempts == 1 and r.error is None
    assert r.next_send_at == now[0] + timedelta(minutes=1) and "ConnectError" in r.send_error
    api.fail["sendVideo"] = httpx.Response(502, json={"ok": False, "description": "Bad Gateway"})
    bot.send_next()  # odklad ještě běží: žádný pokus
    assert _get(conn, rid).send_attempts == 1
    now[0] += timedelta(minutes=1)
    bot.send_next()
    r = _get(conn, rid)
    assert r.status == "queued" and r.send_attempts == 2 and "Bad Gateway" in r.send_error
    # start() nic neposílá, pokus přijde ve smyčce
    now[0] += timedelta(minutes=5)
    bot.start()
    assert _get(conn, rid).send_attempts == 2
    bot.maybe_send_next()
    assert _get(conn, rid).status == "queued"
    assert _get(conn, rid).send_attempts == 3


@pg
def test_nove_video_dorazi_samo(bot, conn, api, media_dir):
    from hlidac_reels import queue
    now = [1000.0]
    bot.clock = lambda: now[0]
    bot.start()  # prázdná fronta
    rid = _add(conn, media_dir, 1)
    bot.maybe_send_next()
    assert _get(conn, rid).status == "pending"
    # nejvýš jednou za 50 s
    queue.transition(conn, rid, "pending", "rejected")
    r2 = _add(conn, media_dir, 2)
    now[0] += 10
    bot.maybe_send_next()
    assert _get(conn, r2).status == "queued"
    now[0] += 50
    bot.maybe_send_next()
    assert _get(conn, r2).status == "pending"


@pg
def test_reply_selhani_nahledu_nic_nezmeni(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    r = _get(conn, rid)
    api.calls.clear()
    api.fail["sendMessage"] = httpx.ConnectError("down")
    bot.handle(_msg("Nový", reply_to=r.telegram_msg_id))
    r2 = _get(conn, rid)
    assert r2.caption == r.caption and r2.telegram_msg_id == r.telegram_msg_id
    assert "editMessageReplyMarkup" not in api.methods()


@pg
def test_reply_tlacitka_stareho_nahledu_az_po_novem(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    old = _get(conn, rid).telegram_msg_id
    api.calls.clear()
    bot.handle(_msg("Nový", reply_to=old))
    methods = api.methods()
    assert methods.index("sendMessage") < methods.index("editMessageReplyMarkup")


@pg
def test_fronta_znovu_posle_nahled_a_vypise_ostatni(bot, conn, api, media_dir):
    from datetime import datetime, timedelta, timezone
    from hlidac_reels import queue
    p = _add(conn, media_dir, 1)
    bot.send_next()
    old_preview = _get(conn, p).telegram_msg_id
    a = _add(conn, media_dir, 2)
    queue.transition(conn, a, "queued", "approved")
    pub = _add(conn, media_dir, 3)
    queue.transition(conn, pub, "queued", "publishing",
                     decided_at=datetime.now(timezone.utc) - timedelta(minutes=20))
    fresh = _add(conn, media_dir, 4)
    queue.transition(conn, fresh, "queued", "publishing", decided_at=datetime.now(timezone.utc))
    api.calls.clear()
    _fronta_resend(bot, api)
    msgs = api.sent()
    pend = [b for b in msgs if _buttons(b) == [f"ok:{p}", f"edit:{p}", f"no:{p}"]]
    assert len(pend) == 1
    assert _get(conn, p).telegram_msg_id not in (None, old_preview)
    appr = [b for b in msgs if f"#{a} " in b["text"]]
    assert len(appr) == 1 and "čeká na zveřejnění" in appr[0]["text"] and not _buttons(appr[0])
    pubm = [b for b in msgs if f"#{pub} " in b["text"]]
    assert len(pubm) == 1 and "možná přerušeno" in pubm[0]["text"] and not _buttons(pubm[0])
    assert not [b for b in msgs if f"#{fresh} " in b["text"]]


@pg
def test_upravit_selhani_odeslani_nevyhodi(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    api.fail["sendMessage"] = httpx.ConnectError("down")
    bot.handle(_cb(f"edit:{rid}"))  # nevyhodí
    assert "answerCallbackQuery" in api.methods()


# --- Threads (náhled, výsledek, token, doplnění) -----------------------------

TH_LINK = "https://www.threads.net/@cosepece/post/T1"


class FakeThreads:
    """Falešný klient Threads pro bota a doplnění (bez sítě)."""

    def __init__(self, media_dir: Path | None = None):
        self.calls: Counter[str] = Counter()
        self.fail: dict[str, Exception] = {}
        self.media_dir = media_dir
        self.texts: list[str] = []
        self.public_existed: list[bool] = []
        self.found: tuple[str, str] | None = None
        self.find_args: list = []
        self.link = TH_LINK
        self.refresh_result = ("novy-token-threads", 5_184_000)
        self.refreshed: list[str] = []
        self._known: set[str] = set()

    def _call(self, name):
        self.calls[name] += 1
        if name in self.fail:
            raise self.fail[name]

    def create_video(self, video_url, text):
        self.texts.append(text)
        if self.media_dir is not None:
            name = video_url.rsplit("/", 1)[1]
            self.public_existed.append((self.media_dir / "public" / name).exists())
        self._call("create_video")
        return "TC1"

    def wait(self, container_id, timeout=600, interval=10):
        self._call("wait")

    def publish(self, container_id):
        self._call("publish")
        return "T1", self.link

    def find_recent(self, text_prefix, since):
        self.find_args.append((text_prefix, since))
        self._call("find_recent")
        return self.found

    def refresh_token(self, token):
        self.refreshed.append(token)
        self._call("refresh_token")
        return self.refresh_result


def _make_bot(conn, api, meta, media_dir, threads=None, env_token=None):
    from hlidac_reels.bot import Bot
    from hlidac_reels.telegram import Telegram
    tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(api)))
    return Bot(conn, tg, meta, CHAT, str(media_dir), PUBLIC_BASE, threads=threads,
               threads_env_token=env_token)


def _published(conn, media_dir, n=1):
    """Položka zveřejněná jen na FB a IG (jako videa 1–3 před Threads)."""
    from datetime import datetime, timezone
    from hlidac_reels import queue
    rid = _add(conn, media_dir, n)
    now = datetime.now(timezone.utc)
    assert queue.transition(conn, rid, "queued", "published", sent_at=now, published_at=now,
                            ig_media_id="M1", ig_permalink="https://www.instagram.com/reel/M1/",
                            fb_video_id="V1", fb_permalink="https://www.facebook.com/reel/V1")
    return rid


def _get_pending(conn):
    from hlidac_reels import queue
    return queue.by_status(conn, ("pending",))[0].id


@pg
def test_nahled_obsahuje_threads(conn, api, meta, media_dir):
    from hlidac_reels import queue
    from hlidac_reels.caption import for_network
    caption = "Sněmovna zkrátila lhůtu na 4 roky. Platí i zpětně.\n\nDruhý odstavec jen pro FB a IG."
    bot = _make_bot(conn, api, meta, media_dir, threads=FakeThreads())
    rid = _add(conn, media_dir, caption=caption)
    bot.send_next()
    text = api.sent()[-1]["text"]
    assert "Threads (video na výšku):\n" + for_network(caption, 221, "threads") in text
    assert text.index("Instagram") < text.index("Threads (video")
    assert _buttons(api.sent()[-1]) == [f"ok:{rid}", f"edit:{rid}", f"no:{rid}"]
    # úprava popisku změní i text pro Threads
    bot.handle(_msg("Nový text.", reply_to=queue.get(conn, rid).telegram_msg_id))
    assert "Threads (video na výšku):\n" + for_network("Nový text.", 221, "threads") in api.sent()[-1]["text"]


@pg
def test_vysledek_tri_odkazy(conn, api, meta, media_dir):
    import dataclasses
    from hlidac_reels.messages import result_text
    th = FakeThreads(media_dir)
    bot = _make_bot(conn, api, meta, media_dir, threads=th)
    rid = _add(conn, media_dir)
    bot.send_next()
    bot.handle(_cb(f"ok:{rid}"))
    r = _get(conn, rid)
    assert r.status == "published" and r.threads_media_id == "T1"
    last = api.sent()[-1]
    lines = last["text"].splitlines()
    assert "Facebook: https://www.facebook.com/reel/V1" in lines
    assert "Instagram: https://www.instagram.com/reel/M1/" in lines
    assert f"Threads: {TH_LINK}" in lines
    assert not _buttons(last)
    assert th.calls["create_video"] == 1
    # prázdný odkaz Threads
    text = result_text(dataclasses.replace(r, threads_permalink=""), threads=True)
    assert "Threads: odkaz se nepodařilo načíst" in text.splitlines()


@pg
def test_vysledek_threads_chyba_s_tlacitkem(conn, api, meta, media_dir):
    from hlidac_reels.threads import ThreadsError
    th = FakeThreads(media_dir)
    th.fail["create_video"] = ThreadsError("Invalid parameter (video_url)", status=400)
    bot = _make_bot(conn, api, meta, media_dir, threads=th)
    rid = _add(conn, media_dir)
    bot.send_next()
    bot.handle(_cb(f"ok:{rid}"))
    r = _get(conn, rid)
    assert r.status == "failed" and r.fb_video_id == "V1" and r.ig_media_id == "M1"
    last = api.sent()[-1]
    lines = last["text"].splitlines()
    assert "Facebook: https://www.facebook.com/reel/V1" in lines
    assert "Instagram: https://www.instagram.com/reel/M1/" in lines
    assert "Threads: nepublikováno – Invalid parameter (video_url)" in lines
    assert _buttons(last) == [f"retry:{rid}"]
    # Zkusit znovu: nejdřív dohledá, pak publikuje jen Threads
    del th.fail["create_video"]
    bot.handle(_cb(f"retry:{rid}"))
    r = _get(conn, rid)
    assert r.status == "published" and r.threads_media_id == "T1"
    assert th.calls["find_recent"] == 1 and th.calls["create_video"] == 2
    assert meta.calls["fb_upload_reel"] == 1 and meta.calls["ig_create"] == 1
    assert f"Threads: {TH_LINK}" in api.sent()[-1]["text"].splitlines()


@pg
def test_threads_bez_tokenu_selze_viditelne(conn, api, meta, media_dir):
    """THREADS_USER_ID je, token chybí: FB a IG vyjdou, Threads failed s tlačítkem, API se nevolá."""
    from hlidac_reels import bot as botmod
    from hlidac_reels.threads import Threads

    def no_network(request):
        pytest.fail("bez tokenu se Threads API nesmí volat")
    th = Threads("TH_USER", lambda: botmod.threads_token(conn),
                 client=httpx.Client(transport=httpx.MockTransport(no_network)))
    bot = _make_bot(conn, api, meta, media_dir, threads=th)
    _add(conn, media_dir)
    bot.start()
    bot.maybe_send_next()
    rid = _get_pending(conn)
    bot.handle(_cb(f"ok:{rid}"))
    r = _get(conn, rid)
    assert r.status == "failed" and r.fb_video_id == "V1" and r.ig_media_id == "M1"
    last = api.sent()[-1]
    assert any(line.startswith("Threads: nepublikováno – chybí token Threads")
               for line in last["text"].splitlines())
    assert _buttons(last) == [f"retry:{rid}"]


@pg
def test_threads_neni_nastavene_bot_bezi(conn, api, meta, media_dir, monkeypatch):
    from hlidac_reels import publish, queue
    seen = []
    real_run = publish.run

    def spy(*a, **kw):
        seen.append(kw.get("threads", "chybí"))
        return real_run(*a, **kw)
    monkeypatch.setattr(publish, "run", spy)
    bot = _make_bot(conn, api, meta, media_dir, threads=None, env_token="tok-bez-uzivatele")
    rid = _add(conn, media_dir)
    bot.start()
    bot.maybe_send_next()
    assert "Threads" not in api.sent()[-1]["text"]
    bot.handle(_cb(f"ok:{rid}"))
    assert seen == [None]
    assert _get(conn, rid).status == "published"
    assert "Threads" not in api.sent()[-1]["text"]
    # bez THREADS_USER_ID se token neukládá ani neprodlužuje
    bot.maybe_refresh_threads_token()
    assert queue.get_state(conn, "threads_token") is None


def _main_env(monkeypatch, **extra):
    env = {"META_SYSTEM_TOKEN": "m", "META_PAGE_ID": "1", "META_IG_USER_ID": "2",
           "REELS_TELEGRAM_TOKEN": TOKEN, "REELS_TELEGRAM_CHAT_ID": "4242",
           "REELS_PUBLIC_BASE": PUBLIC_BASE}
    for k in ("THREADS_USER_ID", "THREADS_TOKEN", "THREADS_GRAPH_VERSION"):
        monkeypatch.delenv(k, raising=False)
    for k, v in {**env, **extra}.items():
        monkeypatch.setenv(k, v)


def test_main_threads_jen_s_user_id(monkeypatch):
    from hlidac_reels import bot as botmod
    from hlidac_reels.threads import Threads
    made = []
    monkeypatch.setattr(botmod.db, "connect", lambda: object())
    monkeypatch.setattr(botmod.Bot, "loop", lambda self: made.append(self))
    _main_env(monkeypatch)
    botmod.main()
    assert made[-1].threads is None
    _main_env(monkeypatch, THREADS_USER_ID="TH_USER", THREADS_TOKEN="env-token-threads")
    botmod.main()
    b = made[-1]
    assert isinstance(b.threads, Threads) and b.threads.version == "v1.0"
    assert b.threads_env_token == "env-token-threads"
    assert "env-token-threads" in b._secrets
    _main_env(monkeypatch, THREADS_USER_ID="TH_USER", THREADS_GRAPH_VERSION="v2.0")
    botmod.main()
    assert made[-1].threads.version == "v2.0" and made[-1].threads_env_token is None


@pg
def test_token_z_env_do_state(conn, api, meta, media_dir):
    from datetime import datetime
    from hlidac_reels import bot as botmod
    from hlidac_reels import queue
    bot = _make_bot(conn, api, meta, media_dir, threads=FakeThreads(), env_token="env-tok")
    assert botmod.threads_token(conn) == ""
    bot.start()
    assert queue.get_state(conn, "threads_token") == "env-tok"
    assert botmod.threads_token(conn) == "env-tok"
    stamp = datetime.fromisoformat(queue.get_state(conn, "threads_token_refreshed_at"))
    assert stamp.tzinfo is not None
    # uložený (třeba prodloužený) token env nepřepíše
    queue.set_state(conn, "threads_token", "prodlouzeny")
    bot2 = _make_bot(conn, api, meta, media_dir, threads=FakeThreads(), env_token="env-tok")
    bot2.start()
    assert botmod.threads_token(conn) == "prodlouzeny"
    assert "env-tok" not in " ".join(api.texts()) and "prodlouzeny" not in " ".join(api.texts())


def _set_token(conn, token, age_days, now):
    from datetime import timedelta
    from hlidac_reels import queue
    queue.set_state(conn, "threads_token", token)
    queue.set_state(conn, "threads_token_refreshed_at", (now - timedelta(days=age_days)).isoformat())


@pg
def test_refresh_tokenu_jednou_denne(conn, api, meta, media_dir, caplog):
    from datetime import datetime, timedelta, timezone
    from hlidac_reels import queue
    th = FakeThreads()
    bot = _make_bot(conn, api, meta, media_dir, threads=th)
    now = [datetime(2026, 11, 20, 8, 0, tzinfo=timezone.utc)]
    bot.now = lambda: now[0]
    # mladší než 7 dní: nic
    _set_token(conn, "stary-token-threads", 6, now[0])
    bot.maybe_refresh_threads_token()
    assert th.calls["refresh_token"] == 0
    # starší než 7 dní: prodlouží jednou
    caplog.set_level(logging.DEBUG)
    _set_token(conn, "stary-token-threads", 8, now[0])
    bot.maybe_refresh_threads_token()
    bot.maybe_refresh_threads_token()
    assert th.refreshed == ["stary-token-threads"]
    assert queue.get_state(conn, "threads_token") == "novy-token-threads"
    assert datetime.fromisoformat(queue.get_state(conn, "threads_token_refreshed_at")) == now[0]
    # za den je token pořád mladý: nic
    now[0] += timedelta(days=1, minutes=1)
    bot.maybe_refresh_threads_token()
    assert th.calls["refresh_token"] == 1
    assert "novy-token-threads" not in caplog.text and "stary-token-threads" not in caplog.text
    assert api.texts() == []  # úspěch je tichý


@pg
def test_refresh_chyba_upozorni_jednou(conn, api, meta, media_dir, caplog):
    from datetime import datetime, timedelta, timezone
    from hlidac_reels import queue
    from hlidac_reels.threads import ThreadsError
    th = FakeThreads()
    th.fail["refresh_token"] = ThreadsError(
        "Error validating access token stary-token-threads", status=400)
    bot = _make_bot(conn, api, meta, media_dir, threads=th)
    now = [datetime(2026, 11, 20, 8, 0, tzinfo=timezone.utc)]
    bot.now = lambda: now[0]
    _set_token(conn, "stary-token-threads", 10, now[0])
    caplog.set_level(logging.DEBUG)
    for _ in range(3):
        bot.maybe_refresh_threads_token()
        now[0] += timedelta(hours=2)
    assert th.calls["refresh_token"] == 1
    warn = [t for t in api.texts() if "Threads" in t]
    assert len(warn) == 1 and "prodloužení" in warn[0].lower()
    assert "stary-token-threads" not in warn[0] and "stary-token-threads" not in caplog.text
    assert queue.get_state(conn, "threads_token") == "stary-token-threads"
    # další den nový pokus a nejvýš jedna další zpráva
    now[0] += timedelta(days=1)
    bot.maybe_refresh_threads_token()
    bot.maybe_refresh_threads_token()
    assert th.calls["refresh_token"] == 2
    assert len([t for t in api.texts() if "Threads" in t]) == 2


@pg
def test_refresh_bezi_ve_smycce(conn, api, meta, media_dir):
    from datetime import datetime, timezone
    th = FakeThreads()
    bot = _make_bot(conn, api, meta, media_dir, threads=th)
    now = datetime(2026, 11, 20, 8, 0, tzinfo=timezone.utc)
    bot.now = lambda: now
    _set_token(conn, "stary-token-threads", 30, now)

    class Stop(Exception):
        pass
    api.fail["getUpdates"] = httpx.ConnectError("down")

    def sleep(s):
        raise Stop
    with pytest.raises(Stop):
        bot.loop(sleep=sleep)
    assert th.calls["refresh_token"] == 1


# --- reels-threads-backfill --------------------------------------------------

def _backfill(monkeypatch, media_dir, th, argv, token="tok-threads-env", user="TH_USER"):
    from hlidac_reels import backfill
    for k in ("THREADS_USER_ID", "THREADS_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    if user:
        monkeypatch.setenv("THREADS_USER_ID", user)
    if token:
        monkeypatch.setenv("THREADS_TOKEN", token)
    monkeypatch.setenv("REELS_MEDIA_DIR", str(media_dir))
    monkeypatch.setenv("REELS_PUBLIC_BASE", PUBLIC_BASE)
    made = []

    def factory(user_id, token_provider, version="v1.0", **kw):
        made.append((user_id, token_provider(), version))
        return th
    monkeypatch.setattr(backfill, "Threads", factory)
    return backfill.main(argv), made


def _public_files(media_dir):
    public = media_dir / "public"
    return list(public.iterdir()) if public.is_dir() else []


@pg
def test_backfill_publikuje_jen_threads(conn, media_dir, monkeypatch, capsys):
    from hlidac_reels.caption import for_network
    rid = _published(conn, media_dir)
    th = FakeThreads(media_dir)
    code, made = _backfill(monkeypatch, media_dir, th, ["--id", str(rid)])
    assert code == 0
    assert made == [("TH_USER", "tok-threads-env", "v1.0")]
    r = _get(conn, rid)
    assert r.status == "published" and r.threads_media_id == "T1" and r.threads_permalink == TH_LINK
    assert r.fb_video_id == "V1" and r.ig_media_id == "M1"
    assert th.calls["find_recent"] == 1 and th.calls["create_video"] == 1 and th.calls["publish"] == 1
    assert th.texts == [for_network(r.caption, 221, "threads")]
    assert th.find_args[0] == (th.texts[0][:80], r.published_at)
    # veřejná kopie existovala při vytvoření kontejneru a pak zmizela
    assert th.public_existed == [True]
    assert _public_files(media_dir) == []
    out = capsys.readouterr()
    assert TH_LINK in out.out and "tok-threads-env" not in out.out + out.err
    # druhé spuštění nic nezveřejní
    code, _ = _backfill(monkeypatch, media_dir, th, ["--id", str(rid)])
    assert code == 1 and th.calls["create_video"] == 1


@pg
def test_backfill_najde_existujici(conn, media_dir, monkeypatch, capsys):
    from hlidac_reels import queue
    rid = _published(conn, media_dir)
    queue.set_state(conn, "threads_token", "tok-ze-state")
    th = FakeThreads(media_dir)
    th.found = ("T9", "https://www.threads.net/@cosepece/post/T9")
    code, made = _backfill(monkeypatch, media_dir, th, ["--id", str(rid)], token="tok-env")
    assert code == 0
    assert made[0][1] == "tok-ze-state"  # token z reel_state má přednost (může být prodloužený)
    r = _get(conn, rid)
    assert r.status == "published" and r.threads_media_id == "T9"
    assert th.calls["create_video"] == 0
    assert _public_files(media_dir) == []
    assert "post/T9" in capsys.readouterr().out


@pg
def test_backfill_odmitne_neschvalene(conn, media_dir, monkeypatch, capsys):
    from hlidac_reels import queue
    th = FakeThreads(media_dir)
    pending = _add(conn, media_dir, 1)
    queue.transition(conn, pending, "queued", "pending")
    failed = _add(conn, media_dir, 2)
    queue.transition(conn, failed, "queued", "failed", fb_video_id="V2")
    for rid in (pending, failed, 999):
        code, _ = _backfill(monkeypatch, media_dir, th, ["--id", str(rid)])
        assert code == 1
    assert sum(th.calls.values()) == 0
    assert _get(conn, pending).status == "pending" and _get(conn, failed).status == "failed"
    assert "published" in capsys.readouterr().err
    # chybí konfigurace Threads
    rid = _published(conn, media_dir, 3)
    code, _ = _backfill(monkeypatch, media_dir, th, ["--id", str(rid)], user=None)
    assert code == 1 and "THREADS_USER_ID" in capsys.readouterr().err
    code, _ = _backfill(monkeypatch, media_dir, th, ["--id", str(rid)], token=None)
    assert code == 1 and "token" in capsys.readouterr().err.lower()
    assert sum(th.calls.values()) == 0


@pg
def test_backfill_chyba_threads_kod_1_a_uklid(conn, media_dir, monkeypatch, capsys):
    from hlidac_reels.threads import ThreadsError
    rid = _published(conn, media_dir)
    th = FakeThreads(media_dir)
    th.fail["wait"] = ThreadsError("kontejner Threads TC1 skončil ve stavu ERROR", status=400)
    code, _ = _backfill(monkeypatch, media_dir, th, ["--id", str(rid)])
    assert code == 1
    r = _get(conn, rid)
    assert r.status == "published" and r.threads_media_id is None and r.threads_container_id == "TC1"
    assert _public_files(media_dir) == []
    assert "ERROR" in capsys.readouterr().err


# --- opravy po review větve ---------------------------------------------------

def _dropped(api) -> list[int]:
    return [b["message_id"] for m, b in api.calls if m == "editMessageReplyMarkup"]


@pg
def test_fronta_novy_nahled_vezme_staremu_tlacitka(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    old = _get(conn, rid).telegram_msg_id
    api.calls.clear()
    _fronta_resend(bot, api)
    new = _get(conn, rid).telegram_msg_id
    assert new not in (None, old)
    assert _dropped(api) == [old]
    # když se nový náhled nepošle, starý si tlačítka nechá
    api.calls.clear()
    api.fail["sendMessage"] = httpx.ConnectError("down")
    _fronta_resend(bot, api)
    assert _get(conn, rid).telegram_msg_id == new and _dropped(api) == []


@pg
def test_start_po_zapnuti_threads_obnovi_nahledy(conn, api, meta, media_dir):
    from hlidac_reels import queue
    from hlidac_reels.caption import for_network
    # náhled poslaný ještě bez Threads
    old_bot = _make_bot(conn, api, meta, media_dir)
    rid = _add(conn, media_dir)
    old_bot.send_next()
    old = _get(conn, rid).telegram_msg_id
    assert "Threads" not in api.sent()[-1]["text"]
    api.calls.clear()
    bot = _make_bot(conn, api, meta, media_dir, threads=FakeThreads())
    bot.start()
    r = _get(conn, rid)
    assert r.telegram_msg_id not in (None, old)
    preview = [b for b in api.sent() if _buttons(b) == [f"ok:{rid}", f"edit:{rid}", f"no:{rid}"]]
    assert len(preview) == 1
    assert "Threads (video na výšku):\n" + for_network(r.caption, 221, "threads") in preview[0]["text"]
    assert _dropped(api) == [old]
    assert queue.get_state(conn, "preview_has_threads") == "1"
    # další start už nic znovu neposílá
    api.calls.clear()
    _make_bot(conn, api, meta, media_dir, threads=FakeThreads()).start()
    assert api.sent() == [] and _dropped(api) == []


@pg
def test_start_bez_threads_nahledy_neobnovuje(conn, api, meta, media_dir):
    from hlidac_reels import queue
    bot = _make_bot(conn, api, meta, media_dir)
    rid = _add(conn, media_dir)
    bot.send_next()
    old = _get(conn, rid).telegram_msg_id
    api.calls.clear()
    _make_bot(conn, api, meta, media_dir).start()
    assert _get(conn, rid).telegram_msg_id == old and api.sent() == []
    assert queue.get_state(conn, "preview_has_threads") is None


@pg
def test_start_obnova_nahledu_selze_zkusi_znovu(conn, api, meta, media_dir):
    from hlidac_reels import queue
    _add(conn, media_dir)
    _make_bot(conn, api, meta, media_dir).send_next()
    api.fail["sendMessage"] = httpx.ConnectError("down")
    _make_bot(conn, api, meta, media_dir, threads=FakeThreads()).start()
    assert queue.get_state(conn, "preview_has_threads") is None
    del api.fail["sendMessage"]
    _make_bot(conn, api, meta, media_dir, threads=FakeThreads()).start()
    assert queue.get_state(conn, "preview_has_threads") == "1"


@pg
def test_backfill_zamek(conn, media_dir, monkeypatch, capsys):
    from hlidac_reels import backfill, db
    rid = _published(conn, media_dir)
    other = db.connect()
    try:
        with other.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(%s, %s)", (backfill.LOCK_CLASS, rid))
        other.commit()
        th = FakeThreads(media_dir)
        code, _ = _backfill(monkeypatch, media_dir, th, ["--id", str(rid)])
        assert code == 1 and "backfill už běží" in capsys.readouterr().err
        assert sum(th.calls.values()) == 0
    finally:
        other.close()
    # po uvolnění zámku projde a zámek po sobě uvolní
    code, _ = _backfill(monkeypatch, media_dir, th, ["--id", str(rid)])
    assert code == 0
    with conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(%s, %s)", (backfill.LOCK_CLASS, rid))
        assert cur.fetchone()[0] is True
        cur.execute("SELECT pg_advisory_unlock(%s, %s)", (backfill.LOCK_CLASS, rid))
    conn.commit()


def test_duvod_threads_se_strednikem():
    import dataclasses
    from datetime import datetime, timezone
    from hlidac_reels.messages import result_text
    from hlidac_reels.queue import Reel
    base = Reel(*([None] * len(dataclasses.fields(Reel))))
    reel = dataclasses.replace(
        base, id=7, status="failed", caption="x", attempts=1, created_at=datetime.now(timezone.utc),
        fb_video_id="V1", fb_permalink="https://www.facebook.com/reel/V1",
        ig_media_id="M1", ig_permalink="https://www.instagram.com/reel/M1/",
        error="Threads: Invalid parameter; video_url nelze stáhnout")
    lines = result_text(reel, threads=True).splitlines()
    assert "Threads: nepublikováno – Invalid parameter; video_url nelze stáhnout" in lines
    assert not any(line.startswith("Chyba:") for line in lines)
    # i s jinou chybou před ní (publish.run dává Threads na konec)
    reel = dataclasses.replace(reel, fb_video_id=None,
                               error="(#100) FB chyba; detail; Threads: a; b")
    lines = result_text(reel, threads=True).splitlines()
    assert "Threads: nepublikováno – a; b" in lines
    assert "Chyba: (#100) FB chyba; detail" in lines


# --- sady variant z generátoru (část 2) ---------------------------------------

_set_seq = iter(range(1, 10_000))


def _add_set(conn, media_dir: Path, set_id: int, n: int = 3, ct: int = 221, source: str = "fresh") -> list[int]:
    """Sada n variant: 1 a 3 template_v3, 2 template_v2."""
    from hlidac_reels import queue
    ids = []
    for v in range(1, n + 1):
        k = next(_set_seq)
        video = media_dir / "videos" / f"s{set_id}-{v}-{k}.mp4"
        video.write_bytes(b"fake set mp4 " + str(k).encode())
        v3 = v != 2
        ids.append(queue.add(conn, video_path=str(video), video_sha256=f"set{set_id}-{v}-{k}",
                             caption=f"Varianta {v} řádek 1\nřádek 2 varianty {v}\nřádek 3 se nevypíše",
                             ct=ct, format="vysledek" if v3 else "v2", source=source, set_id=set_id,
                             variant=v, template="template_v3" if v3 else "template_v2"))
    return ids


def _set_msg(api) -> dict:
    """Poslední zpráva s tlačítky pick:."""
    return [b for b in api.sent() if any(d.startswith("pick:") for d in _buttons(b))][-1]


def _set_msg_id(conn, rid) -> int:
    return _get(conn, rid).telegram_msg_id


@pg
def test_sada_se_posle_najednou(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    videos = api.sent("sendVideo")
    assert len(videos) == 3
    assert "#7 · varianta 1 · v3 vysledek" in videos[0]["_multipart"]
    assert "#7 · varianta 2 · v2" in videos[1]["_multipart"]
    msgs = [b for b in api.sent() if _buttons(b)]
    assert len(msgs) == 1
    assert _buttons(msgs[0]) == [f"pick:{i}" for i in ids] + ["doneset:7"]
    text = msgs[0]["text"]
    assert "tisk 221" in text and "Varianta 2 řádek 1\nřádek 2 varianty 2" in text
    assert "řádek 3 se nevypíše" not in text
    reels = [_get(conn, i) for i in ids]
    assert {r.status for r in reels} == {"pending"}
    assert len({r.telegram_msg_id for r in reels}) == 1 and reels[0].telegram_msg_id
    assert len({r.telegram_video_msg_id for r in reels}) == 3
    assert all(r.sent_at is not None for r in reels)


def _edits(api) -> list[tuple[int, list[str]]]:
    """Úpravy tlačítek: (message_id, callback_data); prázdný seznam = tlačítka odebrána."""
    return [(b["message_id"], _buttons(b)) for m, b in api.calls if m == "editMessageReplyMarkup"]


def _previews(api) -> list[dict]:
    return [b for b in api.sent() if any(d.startswith("ok:") for d in _buttons(b))]


@pg
def test_vybrat_vice_variant(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    api.calls.clear()
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=set_msg))
    # ostatní varianty dál čekají, zpráva sady přijde jen o tlačítko vybrané
    assert [_get(conn, i).status for i in ids] == ["pending"] * 3
    assert _edits(api) == [(set_msg, [f"pick:{ids[1]}", f"pick:{ids[2]}", "doneset:7"])]
    assert [_buttons(b)[0] for b in _previews(api)] == [f"ok:{ids[0]}"]
    assert _get(conn, ids[0]).telegram_msg_id != set_msg
    assert {_get(conn, i).telegram_msg_id for i in ids[1:]} == {set_msg}
    api.calls.clear()
    bot.handle(_cb(f"pick:{ids[2]}", msg_id=set_msg))
    assert _edits(api) == [(set_msg, [f"pick:{ids[1]}", "doneset:7"])]
    assert [_buttons(b)[0] for b in _previews(api)] == [f"ok:{ids[2]}"]
    # znovu Vybrat u už vybrané varianty nic nepošle
    api.calls.clear()
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=set_msg))
    assert _previews(api) == [] and _edits(api) == []
    # Hotovo zamítne zbylou nevybranou, vybrané čekají na schválení
    bot.handle(_cb("doneset:7", msg_id=set_msg))
    assert [_get(conn, i).status for i in ids] == ["pending", "rejected", "pending"]
    assert (set_msg, []) in _edits(api)
    assert "Sada #7: zbylé varianty zamítnuty." in _heads(api)


@pg
def test_vybrat_posledni_variantu_odebere_tlacitka(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7, n=2)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    api.calls.clear()
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=set_msg))
    assert _edits(api) == [(set_msg, [])]
    assert [_get(conn, i).status for i in ids] == ["pending", "pending"]
    # Hotovo už nemá co zamítnout
    bot.handle(_cb("doneset:7", msg_id=set_msg))
    assert [_get(conn, i).status for i in ids] == ["pending", "pending"]


@pg
def test_vybrane_jde_schvalit_nevybrane_ne(bot, conn, api, meta, media_dir):
    from hlidac_reels import queue
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=set_msg))
    bot.handle(_cb(f"pick:{ids[2]}", msg_id=set_msg))
    bot.handle(_cb(f"ok:{ids[1]}"))
    assert _get(conn, ids[1]).status == "pending"
    assert sum(meta.calls.values()) == 0
    bot.handle(_cb(f"ok:{ids[0]}"))
    assert _get(conn, ids[0]).status == "published"
    # sada má dál nevyřízenou vybranou variantu
    assert [_get(conn, i).status for i in ids[1:]] == ["pending", "pending"]
    bot.handle(_cb(f"ok:{ids[2]}"))
    assert _get(conn, ids[2]).status == "published"
    assert _get(conn, ids[1]).status == "pending"


@pg
def test_odpoved_po_vyberu(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    # odpověď na zprávu sady needituje žádnou variantu, odpověď na náhled vybrané ano
    bot.handle(_msg("Nový popisek", reply_to=set_msg))
    assert all(_get(conn, i).caption.startswith("Varianta") for i in ids)
    assert "Nejdřív vyber variantu" in api.texts()[-1]
    # odpověď na video nevybrané varianty taky ne
    bot.handle(_msg("Nový popisek", reply_to=_get(conn, ids[0]).telegram_video_msg_id))
    assert _get(conn, ids[0]).caption.startswith("Varianta")
    bot.handle(_msg("Nový popisek", reply_to=_get(conn, ids[1]).telegram_msg_id))
    assert _get(conn, ids[1]).caption == "Nový popisek"
    assert _get(conn, ids[0]).caption.startswith("Varianta")


@pg
def test_stare_noset_funguje_i_po_vyberu(bot, conn, api, media_dir):
    """Zpráva sady odeslaná před nasazením má noset:<set_id>; zamítne zbylé nevybrané varianty."""
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    bot.handle(_cb("noset:7", msg_id=set_msg))
    assert [_get(conn, i).status for i in ids] == ["rejected", "pending", "rejected"]


@pg
def test_stary_vyber_jednim_cislem(bot, conn, api, meta, media_dir):
    """Hodnota set_picked:<set_id> z dřívějška je jedno id; čte se stejně jako seznam."""
    from hlidac_reels import queue
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    queue.set_state(conn, "set_picked:7", str(ids[1]))
    assert queue.picked(conn, 7) == {ids[1]}
    bot.handle(_cb(f"ok:{ids[0]}"))
    assert _get(conn, ids[0]).status == "pending"
    bot.handle(_cb(f"ok:{ids[1]}"))
    assert _get(conn, ids[1]).status == "published"
    # další výběr se ke starému přidá
    queue.mark_picked(conn, 7, ids[2])
    assert queue.picked(conn, 7) == {ids[1], ids[2]}
    assert queue.get_state(conn, "set_picked:7") == f"{ids[1]},{ids[2]}"


@pg
def test_fronta_po_vyberu_nabidne_zbyle_varianty(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    api.calls.clear()
    _fronta_resend(bot, api)
    msgs = [_buttons(b) for b in api.sent() if _buttons(b)]
    assert [f"pick:{ids[0]}", f"pick:{ids[2]}", "doneset:7"] in msgs
    assert [f"ok:{ids[1]}", f"edit:{ids[1]}", f"no:{ids[1]}"] in msgs
    assert len(msgs) == 2
    new_set = _set_msg_id(conn, ids[0])
    assert new_set != set_msg and _set_msg_id(conn, ids[2]) == new_set
    assert set_msg in _dropped(api)
    # nová zpráva sady: text jen se zbylými variantami, výběr platí jen z ní
    text = [b["text"] for b in api.sent() if "doneset:7" in _buttons(b)][0]
    assert "Varianta 1 řádek 1" in text and "Varianta 2 řádek 1" not in text
    bot.handle(_cb(f"pick:{ids[2]}", msg_id=set_msg))
    assert _get(conn, ids[2]).telegram_msg_id == new_set
    bot.handle(_cb(f"pick:{ids[2]}", msg_id=new_set))
    assert _get(conn, ids[2]).telegram_msg_id != new_set


def _remaining(api) -> list[dict]:
    """Zprávy „Sada #N: zbývá…“."""
    return [b for b in api.sent() if "zbývá" in b.get("text", "") or "zbývají" in b.get("text", "")]


@pg
def test_po_rozhodnuti_zbyva_varianta(bot, conn, api, meta, media_dir):
    """Incident: 2 ze 3 vybrané a schválené, varianta 1 zůstala bez připomenutí."""
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    bot.handle(_cb(f"pick:{ids[2]}", msg_id=set_msg))
    api.calls.clear()
    bot.handle(_cb(f"ok:{ids[1]}"))
    # druhá vybraná ještě čeká: zatím žádná připomínka
    assert _remaining(api) == []
    bot.handle(_cb(f"no:{ids[2]}"))
    rem = _remaining(api)
    assert len(rem) == 1
    assert "Sada #7: zbývá varianta 1. Vybrat, nebo Hotovo." in rem[0]["text"]
    assert _buttons(rem[0]) == [f"pick:{ids[0]}", "doneset:7"]
    new_msg = _set_msg_id(conn, ids[0])
    assert new_msg != set_msg and set_msg in _dropped(api)
    # nová zpráva platí, Vybrat z ní funguje
    api.calls.clear()
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=new_msg))
    assert [_buttons(b)[0] for b in _previews(api)] == [f"ok:{ids[0]}"]


@pg
def test_zbyva_i_kdyz_publikace_selze(bot, conn, api, meta, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    api.calls.clear()
    meta.fail["ig_create"] = MetaError("(#100) chybný parametr", status=400)
    bot.handle(_cb(f"ok:{ids[1]}"))
    assert _get(conn, ids[1]).status == "failed"
    assert len(_remaining(api)) == 1


@pg
def test_nezbyva_nic_bez_zpravy(bot, conn, api, meta, media_dir):
    ids = _add_set(conn, media_dir, 7, n=2)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=set_msg))
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    api.calls.clear()
    bot.handle(_cb(f"ok:{ids[0]}"))
    bot.handle(_cb(f"no:{ids[1]}"))
    assert _remaining(api) == []
    assert not [b for b in api.sent() if any(d.startswith("pick:") for d in _buttons(b))]


@pg
def test_pick_zapise_picked_at(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    assert _get(conn, ids[0]).picked_at is None
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=_set_msg_id(conn, ids[0])))
    assert _get(conn, ids[0]).picked_at is not None
    assert _get(conn, ids[1]).picked_at is None


@pg
def test_vybrana_varianta_jde_schvalit(bot, conn, api, meta, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    bot.handle(_cb(f"pick:{ids[2]}", msg_id=_set_msg_id(conn, ids[0])))
    bot.handle(_cb(f"ok:{ids[2]}"))
    assert _get(conn, ids[2]).status == "published"


@pg
def test_odpoved_pred_vyberem_needituje(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    bot.handle(_msg("Nový popisek", reply_to=_set_msg_id(conn, ids[0])))
    bot.handle(_msg("Nový popisek", reply_to=_get(conn, ids[1]).telegram_video_msg_id))
    assert all(_get(conn, i).caption.startswith("Varianta") for i in ids)
    assert "Nejdřív vyber variantu" in api.texts()[-1]


@pg
@pytest.mark.parametrize("action", ["doneset", "noset"])
def test_zamitnout_vse(bot, conn, api, media_dir, action):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"{action}:7", msg_id=set_msg))
    assert [_get(conn, i).status for i in ids] == ["rejected"] * 3
    assert set_msg in _dropped(api)
    assert "Sada #7 zamítnuta." in _heads(api)


@pg
def test_denni_limit(bot, conn, api, media_dir):
    from hlidac_reels import queue
    a = _add_set(conn, media_dir, 1)
    b = _add_set(conn, media_dir, 2)
    c = _add_set(conn, media_dir, 3)
    bot.send_next()
    bot.handle(_cb("noset:1", msg_id=_set_msg_id(conn, a[0])))
    # po zamítnutí šla sama další sada
    assert _get(conn, b[0]).status == "pending"
    bot.handle(_cb("noset:2", msg_id=_set_msg_id(conn, b[0])))
    assert queue.sets_sent_on(conn, queue.local_date(conn, bot.now())) == 2
    bot.send_next()
    assert _get(conn, c[0]).status == "queued"
    # samostatné video limit nemá
    solo = _add(conn, media_dir, 1)
    bot.send_next()
    assert _get(conn, solo).status == "pending"
    bot.handle(_cb(f"no:{solo}"))
    assert _get(conn, c[0]).status == "queued"
    bot.handle(_msg("/dalsi"))
    assert [_get(conn, i).status for i in c] == ["pending"] * 3


@pg
def test_rucni_sada_limit_neomezuje_a_nepocita_se(bot, conn, api, media_dir):
    """Sada ruční úlohy (/video) jde i po vyčerpání limitu a do limitu se nepočítá (dnešní chyba)."""
    from hlidac_reels import queue
    a = _add_set(conn, media_dir, 1)
    b = _add_set(conn, media_dir, 2)
    bot.send_next()
    bot.handle(_cb("noset:1", msg_id=_set_msg_id(conn, a[0])))
    bot.handle(_cb("noset:2", msg_id=_set_msg_id(conn, b[0])))
    m = _add_set(conn, media_dir, 3, source="manual")
    auto = _add_set(conn, media_dir, 4)
    bot.send_next()
    assert [_get(conn, i).status for i in m] == ["pending"] * 3
    # automatická sada čeká: denní limit je vyčerpaný
    bot.send_next()
    assert _get(conn, auto[0]).status == "queued"
    bot.handle(_cb("noset:3", msg_id=_set_msg_id(conn, m[0])))
    assert queue.sets_sent_on(conn, queue.local_date(conn, bot.now())) == 2
    assert _get(conn, auto[0]).status == "queued"


@pg
def test_rucni_sada_v_limitu_nespotrebuje_misto(bot, conn, api, media_dir):
    m = _add_set(conn, media_dir, 1, source="manual")
    bot.send_next()
    bot.handle(_cb("noset:1", msg_id=_set_msg_id(conn, m[0])))
    a = _add_set(conn, media_dir, 2)
    b = _add_set(conn, media_dir, 3)
    bot.send_next()
    bot.handle(_cb("noset:2", msg_id=_set_msg_id(conn, a[0])))
    assert _get(conn, b[0]).status == "pending"


@pg
def test_cekani_na_limit_ohlasi_jednou(bot, conn, api, media_dir):
    a = _add_set(conn, media_dir, 1)
    b = _add_set(conn, media_dir, 2)
    c = _add_set(conn, media_dir, 3)
    bot.send_next()
    bot.handle(_cb("noset:1", msg_id=_set_msg_id(conn, a[0])))
    bot.handle(_cb("noset:2", msg_id=_set_msg_id(conn, b[0])))
    bot.send_next()
    bot.send_next()
    notes = [t for t in api.texts() if "denní limit" in t]
    assert len(notes) == 1 and "/dalsi" in notes[0] and "#3" in notes[0]
    assert _get(conn, c[0]).status == "queued"
    # jiná sada, která čeká kvůli limitu, se ohlásí znovu (jednou za sadu)
    _add_set(conn, media_dir, 4)
    bot.handle(_cb("noset:3", msg_id=_set_msg_id(conn, c[0])))  # sada 3 ještě neodešla: nic se nezmění
    from hlidac_reels import queue
    for i in c:
        queue.transition(conn, i, "queued", "rejected")
    bot.send_next()
    notes = [t for t in api.texts() if "denní limit" in t]
    assert len(notes) == 2 and "#4" in notes[1]


@pg
def test_denni_limit_podle_prazskeho_dne(conn, media_dir):
    from datetime import date, datetime, timezone
    from hlidac_reels import queue
    ids = _add_set(conn, media_dir, 1)
    _add_set(conn, media_dir, 2)  # neodeslaná sada se nepočítá
    # 23:30 UTC 20. 11. je v Praze už 21. 11.
    t = datetime(2026, 11, 20, 23, 30, tzinfo=timezone.utc)
    for i in ids:
        queue.transition(conn, i, "queued", "rejected", sent_at=t)
    assert queue.local_date(conn, t) == date(2026, 11, 21)
    assert queue.sets_sent_on(conn, date(2026, 11, 21)) == 1
    assert queue.sets_sent_on(conn, date(2026, 11, 20)) == 0


@pg
def test_jedna_nevyrizena_sada(bot, conn, api, media_dir):
    """Automatickou sadu brzdí jen nedotčená předchozí automatická sada (R2); po výběru odejde."""
    a = _add_set(conn, media_dir, 1)
    b = _add_set(conn, media_dir, 2)
    bot.send_next()
    bot.send_next()
    bot.send_next()
    assert _get(conn, b[0]).status == "queued"
    assert len(api.sent("sendVideo")) == 3
    notes = [t for t in api.texts() if t.startswith("Sada #2 čeká, dokud nevybereš")]
    assert len(notes) == 1 and "/dalsi" in notes[0]
    bot.handle(_cb(f"pick:{a[0]}", msg_id=_set_msg_id(conn, a[0])))
    bot.send_next()  # další cyklus
    assert [_get(conn, i).status for i in b] == ["pending"] * 3


@pg
def test_vyzadana_sada_neceka_na_automatickou(bot, conn, api, media_dir):
    """Vyžádaná sada (R1) jde i vedle nedotčené automatické sady."""
    _add_set(conn, media_dir, 1)
    m = _add_set(conn, media_dir, 2, source="manual")
    bot.send_next()
    bot.send_next()
    assert [_get(conn, i).status for i in m] == ["pending"] * 3


def _clocked(bot):
    """Řízený čas bota: tick(s) posune hodiny smyčky i bot.now."""
    from datetime import datetime, timedelta, timezone
    t = {"mono": 1000.0, "now": datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)}
    bot.clock = lambda: t["mono"]
    bot.now = lambda: t["now"]

    def tick(seconds: float = 60):
        t["mono"] += seconds
        t["now"] += timedelta(seconds=seconds)
    return tick


def _set_offers(api) -> list[dict]:
    return [b for b in api.sent() if any(d.startswith("pick:") for d in _buttons(b))]


def _statuses(conn, ids) -> list[str]:
    return [_get(conn, i).status for i in ids]


@pg
def test_incident_nevybrana_varianta_neblokuje(bot, conn, api, media_dir):
    """Incident 24. 11.: nevybraná varianta sady #6 nesmí zdržet další hotové sady; za cyklus jedna (R3)."""
    from hlidac_reels import queue
    tick = _clocked(bot)
    s6 = _add_set(conn, media_dir, 6, source="manual")
    queue.transition(conn, s6[0], "queued", "pending", sent_at=bot.now(), telegram_video_msg_id=1,
                     telegram_msg_id=2)
    for i in s6[1:]:
        queue.mark_picked(conn, 6, i)
        queue.transition(conn, i, "queued", "published", sent_at=bot.now(), decided_at=bot.now())
    later = [_add_set(conn, media_dir, n, source="manual") for n in (8, 9, 10)]
    for k in range(3):
        if k:
            tick()
        bot.maybe_send_next()
        for j, ids in enumerate(later):
            assert _statuses(conn, ids) == ["pending" if j <= k else "queued"] * 3, (k, j)
        assert len(api.sent("sendVideo")) == 3 * (k + 1)
    assert _get(conn, s6[0]).status == "pending"
    assert len(_set_offers(api)) == 3


def _video_handler(api, decide):
    """Telegram, kde decide(n, caption) vrátí odpověď pro n-té sendVideo (None = normální odpověď)."""
    count = [0]

    def handler(request):
        if request.url.path.endswith("/sendVideo"):
            count[0] += 1
            resp = decide(count[0], request.read().decode("utf-8", "replace"))
            if resp is not None:
                return resp
        return api(request)
    return handler, count


@pg
def test_restart_uprostred_sady(conn, api, meta, media_dir):
    """Review Focus 1: 2 ze 3 videí odešla, pak 502 a restart: pošle se jen 3. video a jedna zpráva sady."""
    from hlidac_reels.bot import Bot
    from hlidac_reels.telegram import Telegram
    handler, count = _video_handler(
        api, lambda n, raw: httpx.Response(502, json={"ok": False, "description": "Bad Gateway"}) if n == 3 else None)
    tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler)))
    bot = Bot(conn, tg, meta, CHAT, str(media_dir), PUBLIC_BASE)
    _clocked(bot)
    ids = _add_set(conn, media_dir, 7, source="manual")
    bot.maybe_send_next()
    reels = [_get(conn, i) for i in ids]
    assert [r.status for r in reels] == ["queued"] * 3
    assert reels[0].telegram_video_msg_id and reels[1].telegram_video_msg_id
    assert not reels[2].telegram_video_msg_id
    # restart: nový bot nad touž frontou
    bot = Bot(conn, tg, meta, CHAT, str(media_dir), PUBLIC_BASE)
    tick2 = _clocked(bot)
    tick2(120)
    bot.maybe_send_next()
    tick2()
    bot.maybe_send_next()
    assert count[0] == 4
    assert len(_set_offers(api)) == 1
    assert _statuses(conn, ids) == ["pending"] * 3


@pg
def test_start_a_prevzeti_neobchazi_r3(bot, conn, api, media_dir, monkeypatch):
    """Restart s plnou frontou a převzetí několika sad z mezisložky: do posunu hodin o SEND_INTERVAL
    odejde právě jedna jednotka (R3, ochrana před zahlcením chatu po výpadku PC)."""
    from hlidac_reels import inbox
    from hlidac_reels.bot import SEND_INTERVAL
    tick = _clocked(bot)
    _add(conn, media_dir, 1)
    _add_set(conn, media_dir, 2, source="manual")
    sets = []

    def ingest(c, i, m, autopilot_on=False):
        out = []
        for n in (11, 12, 13):
            ids = _add_set(c, media_dir, n, source="manual")
            sets.append(ids)
            out.append(inbox.IngestResult(n, ids, {}, True))
        return out
    monkeypatch.setattr(inbox, "ingest_all", ingest)
    bot.inbox_dir = str(media_dir / "inbox")
    api.fail["getUpdates"] = httpx.ConnectError("down")

    def units() -> int:
        return len(_previews(api)) + len(_set_offers(api))
    bot.start()
    for _ in range(3):  # obrátky smyčky během jednoho SEND_INTERVAL
        bot.maybe_send_next()
        bot.maybe_ingest()
        bot.maybe_autopublish()
        tick(SEND_INTERVAL / 4)
    assert len(sets) == 3
    assert units() == 1
    tick(SEND_INTERVAL)
    bot.maybe_send_next()
    bot.maybe_ingest()
    assert units() == 2


@pg
def test_trvala_prechodna_chyba(conn, api, meta, media_dir):
    """Review Focus 2: 429 u první sady ji odkládá, druhá odejde v dalším cyklu; po 5 pokusech held
    a právě jedna zpráva s tlačítky."""
    from hlidac_reels import queue
    from hlidac_reels.bot import SEND_INTERVAL, Bot
    from hlidac_reels.telegram import Telegram
    handler, count = _video_handler(
        api, lambda n, raw: httpx.Response(429, json={"ok": False, "description": "Too Many Requests"})
        if "#1 · varianta" in raw else None)
    tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler)))
    bot = Bot(conn, tg, meta, CHAT, str(media_dir), PUBLIC_BASE)
    tick = _clocked(bot)
    first = _add_set(conn, media_dir, 1, source="manual")
    second = _add_set(conn, media_dir, 2, source="manual")
    bot.maybe_send_next()
    assert _statuses(conn, first) == ["queued"] * 3 and _get(conn, first[0]).send_attempts == 1
    assert _statuses(conn, second) == ["queued"] * 3
    tick(SEND_INTERVAL)
    bot.maybe_send_next()
    assert _statuses(conn, second) == ["pending"] * 3
    # další cykly, dokud první sada nepřejde do held (odklady 1, 5, 15, 60 min)
    for _ in range(200):
        tick(SEND_INTERVAL)
        bot.maybe_send_next()
    assert _statuses(conn, first) == ["held"] * 3
    assert _get(conn, first[0]).send_attempts == queue.SEND_MAX_ATTEMPTS
    # první video sady se zkusilo jednou za pokus, druhá sada 3 videa
    assert count[0] == queue.SEND_MAX_ATTEMPTS + 3
    held_msgs = [b for b in api.sent() if any(d.startswith("sendretry:") for d in _buttons(b))]
    assert len(held_msgs) == 1
    assert _buttons(held_msgs[0]) == [f"sendretry:{first[0]}", f"drop:{first[0]}"]
    assert "Sada #1" in held_msgs[0]["text"] and "Too Many Requests" in held_msgs[0]["text"]


@pg
def test_vsechna_videa_odmitnuta(conn, api, meta, media_dir):
    """Review Focus 5: všechna videa sady 400 → jedna zpráva o vyřazení, další jednotka v příštím cyklu."""
    from hlidac_reels.bot import Bot
    from hlidac_reels.telegram import Telegram
    handler, count = _video_handler(
        api, lambda n, raw: httpx.Response(400, json={"ok": False, "description": "Bad Request: wrong file"})
        if "varianta" in raw else None)
    tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler)))
    bot = Bot(conn, tg, meta, CHAT, str(media_dir), PUBLIC_BASE)
    tick = _clocked(bot)
    ids = _add_set(conn, media_dir, 7, source="manual")
    solo = _add(conn, media_dir)
    bot.maybe_send_next()
    assert _statuses(conn, ids) == ["rejected"] * 3
    notes = [t for t in api.texts() if "vyřazen" in t]
    assert len(notes) == 1 and notes[0].startswith("Sada #7 vyřazena")
    assert _get(conn, solo).status == "queued"
    tick()
    bot.maybe_send_next()
    assert _get(conn, solo).status == "pending"
    assert count[0] == 4


@pg
def test_ztracena_zprava_sady_se_doplni(bot, conn, api, media_dir):
    """Zpráva sady neodešla: další cyklus ji pošle sám, bez /fronta; videa podruhé ne."""
    tick = _clocked(bot)
    ids = _add_set(conn, media_dir, 7, source="manual")
    api.fail["sendMessage"] = httpx.ConnectError("down")
    bot.maybe_send_next()
    assert _statuses(conn, ids) == ["pending"] * 3
    assert {_get(conn, i).telegram_msg_id for i in ids} == {None}
    del api.fail["sendMessage"]
    tick()
    bot.maybe_send_next()
    offers = _set_offers(api)
    assert len(offers) == 1
    assert _buttons(offers[0]) == [f"pick:{i}" for i in ids] + ["doneset:7"]
    msg_id = _get(conn, ids[0]).telegram_msg_id
    assert msg_id and {_get(conn, i).telegram_msg_id for i in ids} == {msg_id}
    assert len(api.sent("sendVideo")) == 3
    # další cyklus už nic neposílá
    tick()
    bot.maybe_send_next()
    assert len(_set_offers(api)) == 1


@pg
def test_ztraceny_nahled_se_doplni(bot, conn, api, media_dir):
    """Náhled samostatného videa neodešel: video zůstane odeslané jednou a náhled doplní další cyklus."""
    tick = _clocked(bot)
    rid = _add(conn, media_dir)
    api.fail["sendMessage"] = httpx.ConnectError("down")
    bot.maybe_send_next()
    r = _get(conn, rid)
    assert r.status == "pending" and r.telegram_video_msg_id and r.telegram_msg_id is None
    del api.fail["sendMessage"]
    tick()
    bot.maybe_send_next()
    assert len(_previews(api)) == 1 and _get(conn, rid).telegram_msg_id
    assert len(api.sent("sendVideo")) == 1


def _message_handler(api, decide):
    """Telegram, kde decide(n) vrátí odpověď pro n-té sendMessage (None = normální odpověď)."""
    count = [0]

    def handler(request):
        if request.url.path.endswith("/sendMessage"):
            count[0] += 1
            resp = decide(count[0])
            if resp is not None:
                return resp
        return api(request)
    return handler


# popisek delší než zpráva Telegramu: náhled má víc částí (preview_parts)
LONG_CAPTION = "Dlouhý popisek. " + "x" * 5000


def _pending_long(conn, media_dir) -> int:
    from datetime import datetime, timezone
    from hlidac_reels import queue
    rid = _add(conn, media_dir, caption=LONG_CAPTION)
    assert queue.transition(conn, rid, "queued", "pending", sent_at=datetime.now(timezone.utc),
                            telegram_video_msg_id=1)
    return rid


@pg
def test_vicedilny_nahled_neopakuje_prvni_cast(conn, api, meta, media_dir):
    """Druhá část náhledu neodešla (5xx): opravná smyčka pošle jen chybějící části, první už ne."""
    from hlidac_reels import queue
    from hlidac_reels.messages import approval_buttons, preview_parts
    bad = httpx.Response(502, json={"ok": False, "description": "Bad Gateway"})
    bot = _make_bot(conn, _message_handler(api, lambda n: bad if n == 2 else None), meta, media_dir)
    rid = _add(conn, media_dir, caption=LONG_CAPTION)
    bot.send_next()
    parts = preview_parts(_get(conn, rid))
    assert len(parts) >= 3
    r = _get(conn, rid)
    assert r.status == "pending" and r.telegram_msg_id is None
    first_id = api.next_id  # poslední přidělené id = první část náhledu (druhá neodešla)
    assert api.texts() == [parts[0]]
    key = f"{queue.PREVIEW_SENT_KEY}{rid}"
    saved = json.loads(queue.get_state(conn, key))
    assert saved["sent"] == [first_id] and len(saved["sha"]) == 64
    bot._repair_messages()
    assert _bodies(api) == parts
    assert api.texts().count(parts[0]) == 1
    last = api.sent()[-1]
    assert _buttons(last) == [d for _, d in approval_buttons(rid)]
    assert not any(_buttons(b) for b in api.sent()[:-1])
    assert _get(conn, rid).telegram_msg_id == api.next_id
    assert queue.get_state(conn, key) is None
    # na každou nekoncovou část jde odpovědět novým popiskem
    assert queue.get_state(conn, f"edit_msg:{first_id}") == str(rid)
    # další cyklus už nic neposílá
    bot._repair_messages()
    assert len(api.sent()) == len(parts)


@pg
def test_vicedilny_nahled_po_zmene_textu_posle_vse(bot, conn, api, media_dir):
    """Uložené části patří jinému textu (jiný sha): náhled se pošle celý od první části."""
    from hlidac_reels import queue
    from hlidac_reels.messages import preview_parts
    rid = _pending_long(conn, media_dir)
    key = f"{queue.PREVIEW_SENT_KEY}{rid}"
    queue.set_state(conn, key, json.dumps({"sha": "0" * 64, "sent": [55, 56]}))
    bot._repair_messages()
    assert _bodies(api) == preview_parts(_get(conn, rid))
    assert queue.get_state(conn, key) is None


@pg
def test_vicedilny_nahled_vadny_zaznam_posle_vse(conn, api, meta, media_dir):
    """Nečitelný záznam preview_sent se bere jako žádný: odejdou všechny části."""
    from hlidac_reels import queue
    from hlidac_reels.messages import preview_parts
    bad = httpx.Response(502, json={"ok": False, "description": "Bad Gateway"})
    bot = _make_bot(conn, _message_handler(api, lambda n: bad if n == 2 else None), meta, media_dir)
    rid = _pending_long(conn, media_dir)
    bot._repair_messages()
    key = f"{queue.PREVIEW_SENT_KEY}{rid}"
    sha = json.loads(queue.get_state(conn, key))["sha"]
    parts = preview_parts(_get(conn, rid))
    for raw in ("{", "[1]", json.dumps({"sha": sha, "sent": "x"}), json.dumps({"sha": sha, "sent": [1, "a"]})):
        api.calls.clear()
        queue.set_fields(conn, rid, telegram_msg_id=None)
        queue.set_state(conn, key, raw)
        bot._repair_messages()
        assert _bodies(api) == parts, raw
        assert queue.get_state(conn, key) is None


@pg
def test_sendretry_a_drop(bot, conn, api, media_dir):
    """Zkusit znovu vrátí celou held sadu do fronty s nulovými pokusy, Zahodit ji zamítne; jinde „už nečeká“."""
    from datetime import timedelta
    from hlidac_reels import queue
    _clocked(bot)
    ids = _add_set(conn, media_dir, 7, n=2, source="manual")
    solo = _add(conn, media_dir, 1)
    for i in [*ids, solo]:
        queue.set_fields(conn, i, send_attempts=5, send_error="HTTP 429",
                         next_send_at=bot.now() + timedelta(hours=1))
        queue.transition(conn, i, "queued", "held")
    waiting = _add(conn, media_dir, 2)
    bot.send_next()
    assert _get(conn, waiting).status == "pending"

    def answer():
        return api.sent("answerCallbackQuery")[-1].get("text", "")

    # na čekající položce tlačítka nic nemění
    for action in ("sendretry", "drop"):
        bot.handle(_cb(f"{action}:{waiting}"))
        assert "už nečeká" in answer()
        assert _get(conn, waiting).status == "pending"
    # Zahodit: samostatné video
    bot.handle(_cb(f"drop:{solo}", msg_id=55))
    r = _get(conn, solo)
    assert r.status == "rejected" and r.error == "zahozeno"
    assert f"#{solo} zahozeno." in api.texts()
    assert (55, []) in _edits(api)
    bot.handle(_cb(f"sendretry:{solo}"))
    assert "už nečeká" in answer() and _get(conn, solo).status == "rejected"
    # Zkusit znovu: celá sada zpět, pokusy vynulované, hned se pošle
    bot.handle(_cb(f"sendretry:{ids[1]}", msg_id=56))
    assert (56, []) in _edits(api)
    reels = [_get(conn, i) for i in ids]
    assert [r.status for r in reels] == ["pending"] * 2
    assert [r.send_attempts for r in reels] == [0, 0] and {r.next_send_at for r in reels} == {None}
    bot.handle(_cb(f"drop:{ids[0]}"))
    assert "už nečeká" in answer() and _statuses(conn, ids) == ["pending"] * 2


@pg
def test_fronta_ukaze_held_s_tlacitky(bot, conn, api, media_dir):
    from hlidac_reels import queue
    ids = _add_set(conn, media_dir, 7, n=2, source="manual")
    for i in ids:
        queue.transition(conn, i, "queued", "held", send_attempts=5)
    _fronta_resend(bot, api)
    held = [b for b in api.sent() if any(d.startswith("sendretry:") for d in _buttons(b))]
    assert len(held) == 1 and _buttons(held[0]) == [f"sendretry:{ids[0]}", f"drop:{ids[0]}"]


@pg
def test_fronta_obnovi_tlacitka_sady(bot, conn, api, media_dir):
    """Review Focus 5: videa sady odešla, zpráva s tlačítky ne (výpadek, restart)."""
    ids = _add_set(conn, media_dir, 7)
    api.fail["sendMessage"] = httpx.ConnectError("down")
    bot.send_next()
    assert [_get(conn, i).status for i in ids] == ["pending"] * 3
    del api.fail["sendMessage"]
    bot.send_next()  # čeká sada, nic dalšího se nepošle
    assert len(api.sent("sendVideo")) == 3
    api.calls.clear()
    _fronta_resend(bot, api)
    msgs = [b for b in api.sent() if _buttons(b)]
    # jen zpráva sady, žádné náhledy se Schválit
    assert len(msgs) == 1
    assert _buttons(msgs[0]) == [f"pick:{i}" for i in ids] + ["doneset:7"]
    new_id = _get(conn, ids[0]).telegram_msg_id
    assert new_id and {_get(conn, i).telegram_msg_id for i in ids} == {new_id}
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=new_id))
    bot.handle(_cb("doneset:7", msg_id=new_id))
    assert [_get(conn, i).status for i in ids] == ["pending", "rejected", "rejected"]
    # po výběru a Hotovo /fronta ukáže jen náhled vybrané varianty
    api.calls.clear()
    _fronta_resend(bot, api)
    assert [_buttons(b) for b in api.sent() if _buttons(b)] == [
        [f"ok:{ids[0]}", f"edit:{ids[0]}", f"no:{ids[0]}"]]


@pg
def test_fronta_znovu_nabidne_sadu_a_stara_zprava_neplati(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    old = _set_msg_id(conn, ids[0])
    _fronta_resend(bot, api)
    new = _set_msg_id(conn, ids[0])
    assert new != old and old in _dropped(api)
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=old))
    assert {_get(conn, i).status for i in ids} == {"pending"}


@pg
def test_samostatne_video_beze_zmeny(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    r = _get(conn, rid)
    assert r.status == "pending"
    assert len(api.sent("sendVideo")) == 1
    assert _buttons(api.sent()[-1]) == [f"ok:{rid}", f"edit:{rid}", f"no:{rid}"]
    assert r.telegram_msg_id != r.telegram_video_msg_id


@pg
def test_sada_odmitnute_video_vyradi_jen_variantu(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7)
    Path(_get(conn, ids[1]).video_path).unlink()
    bot.send_next()
    assert [_get(conn, i).status for i in ids] == ["pending", "rejected", "pending"]
    assert _buttons(_set_msg(api)) == [f"pick:{ids[0]}", f"pick:{ids[2]}", "doneset:7"]


@pg
def test_sada_bez_poslatelneho_videa_vyrazena(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7, n=2)
    api.fail["sendVideo"] = httpx.Response(413, json={"ok": False, "description": "Request Entity Too Large"})
    bot.send_next()
    assert [_get(conn, i).status for i in ids] == ["rejected", "rejected"]
    assert any(t.startswith("Sada #7 vyřazena") for t in api.texts())


@pg
def test_sada_vypadek_site_necha_queued(bot, conn, api, media_dir):
    """Výpadek sítě: celá sada zůstane queued a odloží se jako celek (R4), výjimka nejde ven."""
    ids = _add_set(conn, media_dir, 7)
    api.fail["sendVideo"] = httpx.ConnectError("down")
    bot.send_next()
    reels = [_get(conn, i) for i in ids]
    assert [r.status for r in reels] == ["queued"] * 3
    assert [r.send_attempts for r in reels] == [1] * 3
    assert len({r.next_send_at for r in reels}) == 1 and reels[0].next_send_at is not None


@pg
def test_smycka_inbox_a_cerstve(conn, api, meta, media_dir, tmp_path, monkeypatch):
    from hlidac_reels import fresh, inbox
    from hlidac_reels.bot import Bot
    from hlidac_reels.telegram import Telegram
    tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(api)))
    bot = Bot(conn, tg, meta, CHAT, str(media_dir), PUBLIC_BASE, inbox_dir=str(tmp_path / "inbox"))
    calls = []
    monkeypatch.setattr(inbox, "ingest_all", lambda c, i, m, autopilot_on=False: calls.append(("ingest", i, m)) or [])
    monkeypatch.setattr(fresh, "detect", lambda c, now: calls.append(("detect",)) or [])
    monkeypatch.setattr(fresh, "retire", lambda c, now: calls.append(("retire",)) or [])
    t = [1000.0]
    bot.clock = lambda: t[0]

    class Stop(Exception):
        pass
    api.fail["getUpdates"] = httpx.ConnectError("down")
    n = [0]

    def sleep(s):
        n[0] += 1
        t[0] += 61
        if n[0] >= 3:
            raise Stop
    with pytest.raises(Stop):
        bot.loop(sleep=sleep)
    names = [c[0] for c in calls]
    assert names.count("ingest") == 3
    assert names.count("detect") == 1 and names.count("retire") == 1
    assert calls[0][1] == tmp_path / "inbox" and calls[0][2] == media_dir


def _to(conn, rid, status):
    from hlidac_reels import queue
    return queue.transition(conn, rid, ("queued", "pending"), status)


@pg
def test_cerstve_stazeni_sady(bot, conn, api, media_dir, monkeypatch):
    from hlidac_reels import fresh
    a = _add_set(conn, media_dir, 1)
    bot.send_next()
    set_msg = _set_msg_id(conn, a[0])

    def retire(c, now):
        for i in a:
            _to(c, i, "withdrawn")
        return [(1, "withdrawn")]
    monkeypatch.setattr(fresh, "detect", lambda c, now: [])
    monkeypatch.setattr(fresh, "retire", retire)
    bot.maybe_fresh()
    assert "#1 staženo: nález už není mezi hlavními" in _heads(api)
    assert set_msg in _dropped(api)


def _later(bot, **delta):
    """Hodiny bota posunuté dopředu (lhůty queue.expire počítají s bot.now)."""
    from datetime import datetime, timedelta, timezone
    at = datetime.now(timezone.utc) + timedelta(**delta)
    bot.now = lambda: at
    bot._next_fresh = float("-inf")


@pg
def test_vyprseni_posle_zpravu_a_odebere_tlacitka(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 1)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    # těsně před lhůtou (7 dní od odeslání automatické sady) nic
    _later(bot, days=7, minutes=-5)
    api.calls.clear()
    bot.maybe_fresh()
    assert {_get(conn, i).status for i in ids} == {"pending"}
    _later(bot, days=7, minutes=5)
    bot.maybe_fresh()
    assert {_get(conn, i).status for i in ids} == {"expired"}
    assert "Sada #1 vypršela: 7 dní bez výběru." in _heads(api)
    assert set_msg in _dropped(api)
    # podruhé už nic
    api.calls.clear()
    _later(bot, days=8)
    bot.maybe_fresh()
    assert api.calls == []


@pg
def test_vyprseni_zbylych_variant_po_rozhodnuti(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=set_msg))
    preview = _get(conn, ids[0]).telegram_msg_id
    bot.handle(_cb(f"no:{ids[0]}", msg_id=preview))
    # po rozhodnutí přišla nová zpráva sady se zbylými variantami
    rest_msg = _set_msg_id(conn, ids[1])
    api.calls.clear()
    _later(bot, hours=25)
    bot.maybe_fresh()
    assert "Sada #7: nevybrané varianty vypršely (24 h od posledního rozhodnutí)." in _heads(api)
    assert _dropped(api) == [rest_msg]
    assert [_get(conn, i).status for i in ids] == ["rejected", "expired", "expired"]


@pg
def test_stare_tlacitko_po_vyprseni(bot, conn, api, meta, media_dir):
    ids = _add_set(conn, media_dir, 7, source="manual")
    bot.send_next()
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=_set_msg_id(conn, ids[0])))
    preview = _get(conn, ids[0]).telegram_msg_id
    api.calls.clear()
    _later(bot, days=14, minutes=5)
    bot.maybe_fresh()
    assert _get(conn, ids[0]).status == "expired"
    assert "Sada #7: vybraná varianta #%d vypršela (14 dní bez schválení)." % ids[0] in _heads(api)
    assert preview in _dropped(api)
    # Review Focus 3: staré Schválit na vypršelé položce nic nezmění
    api.calls.clear()
    bot.handle(_cb(f"ok:{ids[0]}", msg_id=preview))
    assert api.sent("answerCallbackQuery")[-1].get("text") == "Položka už nečeká na schválení."
    assert _get(conn, ids[0]).status == "expired"
    assert sum(meta.calls.values()) == 0


@pg
def test_vyprseni_held_zamitne_a_odebere_tlacitka(bot, conn, api, media_dir):
    from hlidac_reels import queue
    rid = _add(conn, media_dir)
    api.fail["sendVideo"] = httpx.Response(429, json={"ok": False, "description": "Too Many Requests"})
    for _ in range(queue.SEND_MAX_ATTEMPTS):
        bot.send_next()
        queue.set_fields(conn, rid, next_send_at=None)
    assert _get(conn, rid).status == "held"
    held_msg = int(queue.get_state(conn, f"{queue.HELD_MSG_KEY}{rid}"))
    queue.set_fields(conn, rid, next_send_at=bot.now())
    api.fail.pop("sendVideo")
    api.calls.clear()
    _later(bot, days=7, minutes=5)
    bot.maybe_fresh()
    r = _get(conn, rid)
    assert r.status == "rejected"
    assert f"#{rid} zamítnuto: 7 dní se nepodařilo poslat ke schválení." in _heads(api)
    assert held_msg in _dropped(api)
    # staré Zkusit znovu už nic nezmění
    bot.handle(_cb(f"sendretry:{rid}", msg_id=held_msg))
    assert api.sent("answerCallbackQuery")[-1].get("text") == "Položka už nečeká na odeslání."
    assert _get(conn, rid).status == "rejected"


@pg
def test_pripominka_automaticke_sady_jednou(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 3)
    bot.send_next()
    api.calls.clear()
    _later(bot, hours=12, minutes=5)
    bot.maybe_fresh()
    _later(bot, hours=13)
    bot.maybe_fresh()
    assert sum(t.startswith("Sada #3 čeká 12 h. Vybrat, nebo Hotovo.") for t in api.texts()) == 1
    assert {_get(conn, i).status for i in ids} == {"pending"}


@pg
def test_pripominka_12h_s_tlacitky(bot, conn, api, media_dir):
    """Připomínka nedotčené automatické sady je nová zpráva sady s tlačítky; stará zpráva o ně přijde."""
    from hlidac_reels import jobs
    j = jobs.add(conn, source="manual", ct=221)
    detail = {"variants": [1, 2, 3], "skipped": [{"n": 4, "format": "zmena", "errors": ["chybí text"]}]}
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='done', finished_at=now(), detail=%s WHERE id=%s",
                    (json.dumps(detail, ensure_ascii=False), j))
    conn.commit()
    ids = _add_set(conn, media_dir, j)
    bot.send_next()
    old_msg = _set_msg_id(conn, ids[0])
    api.calls.clear()
    _later(bot, hours=13)
    bot._remind()
    (body,) = api.sent()
    text = body["text"]
    assert text.startswith(f"Sada #{j} čeká 12 h. Vybrat, nebo Hotovo.\nTisk 221\n\n")
    assert "Varianta 2 řádek 1\nřádek 2 varianty 2" in text and "řádek 3 se nevypíše" not in text
    # nevzniklé varianty patří jen do první zprávy sady
    assert "nevznikla" not in text
    assert _buttons(body) == [f"pick:{i}" for i in ids] + [f"doneset:{j}"]
    new_msg = _set_msg_id(conn, ids[0])
    assert new_msg != old_msg and {_set_msg_id(conn, i) for i in ids} == {new_msg}
    assert _edits(api) == [(old_msg, [])]
    # druhá připomínka se neposílá
    api.calls.clear()
    bot._remind()
    assert api.calls == []
    # Vybrat z připomínky funguje, staré tlačítko ne
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=old_msg))
    assert _previews(api) == []
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=new_msg))
    assert [_buttons(b)[0] for b in _previews(api)] == [f"ok:{ids[1]}"]
    assert _edits(api) == [(new_msg, [f"pick:{ids[0]}", f"pick:{ids[2]}", f"doneset:{j}"])]


@pg
def test_pripominka_neodeslana_zkusi_se_znovu(bot, conn, api, media_dir):
    """Připomínka, která neodešla, se nezapíše jako odeslaná a stará zpráva sady si tlačítka nechá."""
    from hlidac_reels import queue
    ids = _add_set(conn, media_dir, 3)
    bot.send_next()
    old_msg = _set_msg_id(conn, ids[0])
    api.calls.clear()
    _later(bot, hours=13)
    api.fail["sendMessage"] = httpx.Response(502, json={"ok": False, "description": "Bad Gateway"})
    bot._remind()
    assert queue.get_state(conn, f"{queue.REMINDED_KEY}3") is None
    assert _edits(api) == [] and _set_msg_id(conn, ids[0]) == old_msg
    del api.fail["sendMessage"]
    bot._remind()
    assert len(_set_offers(api)) == 1 and queue.get_state(conn, f"{queue.REMINDED_KEY}3") == "1"


@pg
def test_chyba_inboxu_jen_zaloguje(bot, conn, api, media_dir, monkeypatch, caplog):
    from hlidac_reels import inbox

    def boom(*a, **k):
        raise RuntimeError("disk")
    monkeypatch.setattr(inbox, "ingest_all", boom)
    bot.inbox_dir = str(media_dir / "inbox")
    with caplog.at_level(logging.WARNING):
        bot.maybe_ingest()
    assert "disk" in caplog.text


@pg
def test_inbox_nova_sada_se_hned_posle(bot, conn, api, media_dir, monkeypatch):
    from hlidac_reels import inbox
    ids = []

    def ingest(c, i, m, autopilot_on=False):
        ids.extend(_add_set(c, media_dir, 9))
        return [inbox.IngestResult(9, list(ids), {}, True)]
    monkeypatch.setattr(inbox, "ingest_all", ingest)
    bot.inbox_dir = str(media_dir / "inbox")
    bot.maybe_ingest()
    # převzatou sadu pošle smyčka (maybe_send_next), ne převzetí samo (R3)
    assert {_get(conn, i).status for i in ids} == {"queued"}
    bot.maybe_send_next()
    assert {_get(conn, i).status for i in ids} == {"pending"}


@pg
def test_ingest_preda_stav_autopilota(bot, conn, media_dir, monkeypatch):
    from hlidac_reels import inbox, queue
    from hlidac_reels.bot import AUTOPILOT_KEY
    seen = []
    monkeypatch.setattr(inbox, "ingest_all", lambda c, i, m, autopilot_on: seen.append(autopilot_on) or [])
    bot.inbox_dir = str(media_dir / "inbox")
    bot._ingest()
    queue.set_state(conn, AUTOPILOT_KEY, "1")
    bot._ingest()
    queue.set_state(conn, AUTOPILOT_KEY, "0")
    bot._ingest()
    assert seen == [False, True, False]


def test_texty_sady():
    from datetime import datetime, timezone
    from hlidac_reels.messages import set_buttons, set_text, set_video_caption
    from hlidac_reels.queue import Reel
    now = datetime.now(timezone.utc)

    def reel(i, v, tpl, fmt, caption):
        return Reel(id=i, source="fresh", ct=221, format=fmt, video_path="x", video_sha256=str(i),
                    caption=caption, status="pending", telegram_video_msg_id=None, telegram_msg_id=None,
                    ig_container_id=None, ig_media_id=None, ig_permalink=None, fb_video_id=None,
                    fb_permalink=None, public_token=None, error=None, attempts=0, created_at=now,
                    sent_at=None, decided_at=None, published_at=None, threads_container_id=None,
                    threads_media_id=None, threads_permalink=None, video_landscape_path=None,
                    video_landscape_sha256=None, telegram_landscape_msg_id=None,
                    telegram_landscape_sha256=None, set_id=5, variant=v, template=tpl)
    items = [reel(11, 1, "template_v2", "v2", "a\nb\nc"), reel(12, 2, "template_v3", "dopad", "x" * 5000)]
    assert set_video_caption(items[0]) == "#5 · varianta 1 · v2"
    assert set_video_caption(items[1]) == "#5 · varianta 2 · v3 dopad"
    assert set_buttons(items) == [("Vybrat 1", "pick:11"), ("Vybrat 2", "pick:12"),
                                  ("Hotovo, zbytek zamítnout", "doneset:5")]
    text = set_text(items)
    assert len(text) <= 4096 and "a\nb" in text and "\nc" not in text


@pg
def test_schvalit_nevybranou_variantu_nejde(bot, conn, api, meta, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    bot.handle(_cb(f"ok:{ids[0]}"))
    assert {_get(conn, i).status for i in ids} == {"pending"}
    assert sum(meta.calls.values()) == 0


@pg
def test_stazeni_neodeslane_sady_bez_zpravy(bot, conn, api, media_dir, monkeypatch):
    from hlidac_reels import fresh
    a = _add_set(conn, media_dir, 1)
    b = _add_set(conn, media_dir, 2, source="manual")

    def retire(c, now):
        for i in a:
            _to(c, i, "withdrawn")
        return [(1, "withdrawn")]
    monkeypatch.setattr(fresh, "detect", lambda c, now: [])
    monkeypatch.setattr(fresh, "retire", retire)
    # neodeslaná sada nevyprší ani po měsíci (lhůty běží od sent_at) a stažení je bez zprávy
    _later(bot, days=30)
    bot.maybe_fresh()
    assert api.calls == []
    assert {_get(conn, i).status for i in a} == {"withdrawn"}
    assert {_get(conn, i).status for i in b} == {"queued"}


@pg
def test_sada_vypadek_site_u_druheho_videa(bot, conn, api, media_dir):
    """1. video sady odešlo, u 2. výpadek: sada zůstane queued, id 1. videa je uložené a znovu se nepošle."""
    from datetime import datetime, timedelta, timezone
    now = [datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)]
    bot.now = lambda: now[0]
    ids = _add_set(conn, media_dir, 7)
    orig = api.__call__
    down = [True]

    def flaky(request):
        if request.url.path.endswith("/sendVideo") and down[0] and len(api.sent("sendVideo")) >= 1:
            raise httpx.ConnectError("down")
        return orig(request)
    bot.tg._client = httpx.Client(transport=httpx.MockTransport(flaky))
    bot.send_next()
    assert len(api.sent("sendVideo")) == 1
    reels = [_get(conn, i) for i in ids]
    assert [r.status for r in reels] == ["queued"] * 3
    assert reels[0].telegram_video_msg_id and not reels[1].telegram_video_msg_id
    down[0] = False
    now[0] += timedelta(minutes=1)
    bot.send_next()
    assert len(api.sent("sendVideo")) == 3
    assert [_get(conn, i).status for i in ids] == ["pending"] * 3


# --- příkazy generátoru (Task 7) -----------------------------------------

def _tisk(conn, ct: int) -> None:
    with conn.cursor() as cur:
        cur.execute("INSERT INTO tisky (ct) VALUES (%s)", (ct,))
    conn.commit()


def _accepted_text(conn, job_id: int, what: str, queue_line: str = "1. ve frontě",
                   worker: str = "PC zatím nebylo vidět") -> str:
    """Odpověď na nové zadání (stavová zpráva): hlavička, řádek přijetí s časem události accepted, stav PC."""
    from hlidac_reels import events
    (ev,) = [e for e in events.for_job(conn, job_id) if e.kind == "accepted"]
    return f"Zadání #{job_id} · {what}\n{ev.hm} přijato, {queue_line}\n{worker}"


@pg
def test_video_zalozi_ulohu(bot, conn, api):
    from hlidac_reels import jobs
    _tisk(conn, 221)
    bot.handle(_msg("/video 221 pn"))
    (job,) = jobs.pending(conn)
    assert (job.source, job.ct, job.format_hint) == ("manual", 221, "pn")
    assert api.texts()[-1] == _accepted_text(conn, job.id, "tisk 221")


@pg
def test_video_neznamy_tisk(bot, conn, api):
    from hlidac_reels import jobs
    bot.handle(_msg("/video 99999"))
    assert api.texts()[-1] == "Tisk 99999 neznám."
    assert jobs.pending(conn) == []
    bot.handle(_msg("/video"))
    assert api.texts()[-1].startswith("Použití: /video")
    bot.handle(_msg("/video abc"))
    assert api.texts()[-1].startswith("Použití: /video")


@pg
def test_video_cislo_mimo_rozsah(bot, conn, api):
    from hlidac_reels import jobs
    for text in ("/video 99999999999", "/video 1000000", "/video -5", "/video 0"):
        bot.handle(_msg(text))
        assert api.texts()[-1].startswith("Použití: /video"), text
    assert jobs.pending(conn) == []
    bot.handle(_msg("/video 999999"))
    assert api.texts()[-1] == "Tisk 999999 neznám."


@pg
def test_video_spatny_format(bot, conn, api):
    from hlidac_reels import jobs
    _tisk(conn, 221)
    bot.handle(_msg("/video 221 xyz"))
    assert "cesta, pn, zmena, rozprava" in api.texts()[-1]
    assert jobs.pending(conn) == []


@pg
def test_video_duplicitni(bot, conn, api):
    from hlidac_reels import jobs
    _tisk(conn, 221)
    bot.handle(_msg("/video 221"))
    bot.handle(_msg("/video 221"))
    assert api.texts()[-1] == "Tisk 221 už ve frontě je."
    assert len(jobs.pending(conn)) == 1


@pg
def test_vyber(bot, conn, api):
    from hlidac_reels import jobs
    bot.handle(_msg("/vyber"))
    (job,) = jobs.pending(conn)
    assert job.source == "auto_pick" and job.ct is None
    assert api.texts()[-1] == _accepted_text(conn, job.id, "automatický výběr")


@pg
def test_fronta_ukaze_ulohy_a_pc(bot, conn, api):
    from hlidac_reels import jobs, queue
    _tisk(conn, 221)
    bot.handle(_msg("/fronta"))
    assert "Fronta je prázdná." in api.texts()[-1] and "PC zatím nebylo vidět" in api.texts()[-1]
    a = jobs.add(conn, source="manual", ct=221)
    queue.set_state(conn, "worker_seen_at", "2026-11-20T14:05:00+01:00")
    bot.handle(_msg("/fronta"))
    text = api.texts()[-1]
    assert f"Ve frontě zadání (1)\n#{a} tisk 221 · 1. v pořadí" in text
    # heartbeat starý víc než 30 min (F5): PC neodpovídá
    assert text.splitlines()[-1] == "PC neodpovídá od 20. 11. 14:05"


@pg
def test_hlaseni_chyby_jednou(bot, conn, api):
    from hlidac_reels import jobs
    j = jobs.add(conn, source="manual", ct=221)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='failed', error=%s, finished_at=now() WHERE id=%s",
                    ("x" * 400, j))
    conn.commit()
    t = [1000.0]
    bot.clock = lambda: t[0]
    # selhání bez události (jako inbox._fail_job): bot ho převezme (adopt_failed) a ohlásí jednou
    bot.maybe_events()
    msgs = [x for x in api.texts() if "se nepodařilo" in x]
    assert msgs == [f"Zadání #{j} (tisk 221) se nepodařilo: " + "x" * 300]
    t[0] += 61
    bot.maybe_events()
    assert len([x for x in api.texts() if "se nepodařilo" in x]) == 1


@pg
def test_cizi_chat_prikaz_ignoruje(bot, conn, api):
    from hlidac_reels import jobs
    _tisk(conn, 221)
    bot.handle(_msg("/video 221", chat=OTHER_CHAT))
    bot.handle(_msg("/vyber", chat=OTHER_CHAT))
    assert api.calls == [] and jobs.pending(conn) == []


# --- /pn: video k vybraným PN -------------------------------------------------

_PN_TEXT = "Pozměňovací návrh poslance Test Poslance\n\nV § 5 se slovo „a“ nahrazuje slovem „b“."


def _pn(conn, cislo: int, ct: int, osoba: str = "Jan Novák", cas: str = "2026-11-23 20:09:00",
        titulek: str | None = "Shrnutí AI k PN", text: str | None = _PN_TEXT, klub: str | None = None,
        druh: str | None = "bezny", signaly: dict | None = None, praxe: dict | None = None,
        zobrazit: int = 1) -> None:
    # výchozí PN má text, uložený druh „bezny“ a shrnutí AI (titulek rozboru); PN bez rozboru = titulek=None,
    # text bez uloženého druhu = druh=None, PN bez stažené řádky pn_text = titulek=None, text=None, druh=None
    with conn.cursor() as cur:
        cur.execute("INSERT INTO pn (id_dokument, cislo, ct, osoba, cas, klub) VALUES (%s,%s,%s,%s,%s,%s)",
                    (30000 + cislo, cislo, ct, osoba, cas, klub))
        if titulek is not None or text is not None or druh is not None:
            ai = json.dumps({"titulek": titulek}, ensure_ascii=False) if titulek is not None else None
            cur.execute("INSERT INTO pn_text (id_dokument, ct, cislo, ai_json, text, druh_dokumentu, druh_signaly, "
                        "praxe_json, praxe_zobrazit) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (30000 + cislo, ct, cislo, ai, text, druh,
                         json.dumps(signaly) if signaly is not None else None,
                         json.dumps(praxe) if praxe is not None else None, zobrazit))
    conn.commit()


def _pn_bot(bot):
    from datetime import datetime, timezone
    # 24. 11. 2026 10:00 UTC = 11:00 v Praze; okno 48 h sahá do 22. 11. 11:00
    bot.now = lambda: datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)
    return bot


@pg
def test_pn_jedno(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 2376, 300)
    bot.handle(_msg("/pn 2376"))
    (job,) = jobs.pending(conn)
    assert (job.source, job.ct, job.focus_pn, job.format_hint) == ("manual", 300, [2376], None)
    assert api.texts()[-1] == _accepted_text(conn, job.id, "PN 2376, tisk 300")


@pg
def test_pn_vic_samostatnych(bot, conn, api):
    from hlidac_reels import jobs
    for n in (2376, 2377, 2378):
        _pn(conn, n, 300)
    bot.handle(_msg("/pn 2376 2377 2378"))
    assert [j.focus_pn for j in jobs.pending(conn)] == [[2376], [2377], [2378]]
    assert len([t for t in api.texts() if t.startswith("Zadání #")]) == 3


@pg
def test_pn_jedno_video_z_vic(bot, conn, api):
    from hlidac_reels import jobs
    for n in (2376, 2377, 2378):
        _pn(conn, n, 300)
    bot.handle(_msg("/pn 2378+2376"))
    (job,) = jobs.pending(conn)
    assert job.focus_pn == [2376, 2378] and job.ct == 300
    assert api.texts()[-1] == _accepted_text(conn, job.id, "PN 2376+2378, tisk 300")
    # mezery kolem + nevadí; jiná množina je nová úloha
    bot.handle(_msg("/pn 2376 + 2377"))
    assert [j.focus_pn for j in jobs.pending(conn)] == [[2376, 2378], [2376, 2377]]


@pg
def test_pn_neznamy(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 2376, 300)
    bot.handle(_msg("/pn 9999"))
    assert api.texts()[-1] == "PN 9999 zatím neznám (sync běží každou hodinu)."
    bot.handle(_msg("/pn 2376+9999"))
    assert api.texts()[-1] == "PN 9999 zatím neznám (sync běží každou hodinu)."
    assert jobs.pending(conn) == []


@pg
def test_pn_ruzne_tisky(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 2376, 300)
    _pn(conn, 2100, 250)
    bot.handle(_msg("/pn 2376+2100"))
    assert "různým tiskům" in api.texts()[-1] and "tisk 300" in api.texts()[-1] and "tisk 250" in api.texts()[-1]
    assert jobs.pending(conn) == []


@pg
def test_pn_nejvys_pet(bot, conn, api):
    from hlidac_reels import jobs
    for n in range(2370, 2376):
        _pn(conn, n, 300)
    bot.handle(_msg("/pn 2370+2371+2372+2373+2374+2375"))
    assert api.texts()[-1] == "Do jednoho videa nejvýš 5 PN."
    assert jobs.pending(conn) == []
    bot.handle(_msg("/pn 2370+2371+2372+2373+2374"))
    assert jobs.pending(conn)[0].focus_pn == [2370, 2371, 2372, 2373, 2374]


@pg
def test_pn_spatne_cislo(bot, conn, api):
    from hlidac_reels import jobs
    for text in ("/pn abc", "/pn 2376+", "/pn 0", "/pn 99999999999", "/pn " + " ".join(["1"] * 11)):
        bot.handle(_msg(text))
        assert api.texts()[-1].startswith("Použití: /pn"), text
    assert jobs.pending(conn) == []


@pg
def test_pn_duplicitni(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 2376, 300)
    _pn(conn, 2377, 300)
    bot.handle(_msg("/pn 2376+2377"))
    bot.handle(_msg("/pn 2377+2376"))
    assert api.texts()[-1] == "PN 2376+2377 (tisk 300) už ve frontě je."
    # úloha k celému tisku a k jinému PN jdou vedle
    with conn.cursor() as cur:
        cur.execute("INSERT INTO tisky (ct) VALUES (300)")
    conn.commit()
    bot.handle(_msg("/video 300"))
    bot.handle(_msg("/pn 2376"))
    assert len(jobs.pending(conn)) == 3


@pg
def test_pn_seznam_48h(bot, conn, api):
    _pn_bot(bot)
    _pn(conn, 2376, 300, osoba="Jana Malá", cas="2026-11-23 20:09:00", titulek="Mění daň z nemovitostí")
    _pn(conn, 2377, 300, cas="2026-11-23 21:00:00")
    _pn(conn, 2378, 300, cas="2026-11-23 22:20:00")
    _pn(conn, 2380, 310, cas="2026-11-24 09:00:00")
    _pn(conn, 2300, 300, cas="2026-11-22 10:59:00")  # mimo okno 48 h
    bot.handle(_msg("/pn"))
    body = api.sent()[-1]
    text = body["text"]
    assert text.index("PN 2380") < text.index("PN 2378") < text.index("PN 2377") < text.index("PN 2376")
    assert "PN 2300" not in text
    assert "PN 2376 · tisk 300 · Jana Malá · 23. 11. 20:09" in text
    assert "Mění daň z nemovitostí" in text
    # „Všechny“ = samostatné video ke každému PN seznamu, ne jedno společné video
    assert _buttons(body) == ["pn:2380", "pn:2378", "pn:2377", "pn:2376", "pnall:2380,2378,2377,2376"]
    labels = [b["text"] for row in body["reply_markup"]["inline_keyboard"] for b in row]
    assert labels[0] == "Video k PN 2380" and labels[-1] == "Všechny zvlášť (4 videa)"


@pg
def test_pn_seznam_uryvek_bez_rozboru(bot, conn, api):
    # PN bez rozboru AI: místo titulku začátek textu za „se mění takto:“, bez hlavičky s předkladateli
    _pn_bot(bot)
    body = ("PARLAMENT ČESKÉ REPUBLIKY Poslanecká sněmovna Pozměňovací návrh poslance Benjamina Činčily "
            "k vládnímu návrhu zákona o státním rozpočtu (ST 324)\nVládní návrh zákona (ST 324) se mění takto:\n"
            "1. V kapitole 313 – Ministerstvo práce a sociálních věcí se zvyšuje ukazatel „Výdaje celkem“ "
            "o částku 500 000 000 Kč. " + "Další text. " * 40)
    _pn(conn, 2422, 324, cas="2026-11-24 10:00:00", titulek=None, text=body)
    _pn(conn, 2423, 324, cas="2026-11-24 10:01:00", titulek=None, text="Text bez obvyklé formulace.")
    _pn(conn, 2424, 324, cas="2026-11-24 10:02:00", titulek="Titulek AI", text=body)
    bot.handle(_msg("/pn"))
    text = api.sent()[-1]["text"]
    assert "„V kapitole 313 – Ministerstvo práce" in text
    assert "(text PN, rozbor AI zatím chybí)" in text
    assert "Činčily" not in text
    assert "PN 2423 · tisk 324 · Jan Novák · 24. 11. 10:01\n(rozbor AI zatím chybí)" in text
    assert "Titulek AI (shrnutí AI)" in text
    # tlačítko jen PN se shrnutím AI
    assert _buttons(api.sent()[-1]) == ["pn:2424"]


@pg
def test_pn_bez_shrnuti_ai_nezalozi(bot, conn, api):
    # PN bez shrnutí AI (rozbor nedorazil nebo nedal titulek): zadání se nezaloží, PN zůstane pro /pnnew
    from hlidac_reels import jobs
    _pn(conn, 2376, 300, titulek=None)
    _pn(conn, 2377, 300)
    bot.handle(_msg("/pn 2376"))
    assert jobs.pending(conn) == []
    assert api.texts()[-1] == "PN 2376 zatím nemá shrnutí AI, video nezakládám. Až rozbor dorazí, najdeš ho v /pnnew."
    bot.handle(_msg("/pn 2376+2377"))
    assert jobs.pending(conn) == []
    bot.handle(_cb("pnall:2376,2377"))
    assert [j.focus_pn for j in jobs.pending(conn)] == [[2377]]


@pg
def test_pn_seznam_klub(bot, conn, api):
    # klub autora ke dni podání (pn.klub z webu) s popiskem jako na webu; bez klubu řádek jako dřív
    _pn_bot(bot)
    _pn(conn, 2376, 300, osoba="Jana Malá", cas="2026-11-23 20:09:00", klub="ANO2011")
    _pn(conn, 2377, 300, cas="2026-11-23 21:00:00")
    bot.handle(_msg("/pn"))
    text = api.sent()[-1]["text"]
    assert "PN 2376 · tisk 300 · Jana Malá (ANO) · 23. 11. 20:09" in text
    assert "PN 2377 · tisk 300 · Jan Novák · 23. 11. 21:00" in text
    assert "ANO2011" not in text


def test_pn_uryvek_delka():
    from hlidac_reels.bot import PN_EXCERPT, _pn_excerpt
    long = _pn_excerpt("se mění takto: " + "slovo " * 100)
    assert len(long) <= PN_EXCERPT + 1 and long.endswith("slovo…")
    assert _pn_excerpt("Zákon se doplňuje takto: a) krátce.") == "krátce."
    assert _pn_excerpt(None) == "" and _pn_excerpt("bez formulace") == ""
    # bez „takto:“: za odkazem na tisk v hlavičce
    assert _pn_excerpt("Pozměňovací návrh poslance X k návrhu (Sněmovní tisk č. 324/0). V kapitole 329 se zvyšují výdaje.") \
        == "V kapitole 329 se zvyšují výdaje."
    # „(ST 324) Vládní návrh … se mění takto:“ a datum na začátku
    assert _pn_excerpt("PN (ST 324) Vládní návrh zákona o rozpočtu se mění takto: I. V příloze č. 4 x.") == "V příloze č. 4 x."
    assert _pn_excerpt("k tisku (sněmovní tisk 300) Datum: 23. 11. 2026 V části první x.") == "V části první x."


@pg
def test_pn_seznam_prazdny(bot, conn, api):
    _pn_bot(bot)
    _pn(conn, 2300, 300, cas="2026-11-20 10:00:00")
    bot.handle(_msg("/pn"))
    assert api.texts()[-1] == "Za posledních 48 h žádný nový PN."


@pg
def test_pn_seznam_nejvys_10_a_vsechny_zvlast(bot, conn, api):
    _pn_bot(bot)
    for k in range(12):
        _pn(conn, 2400 + k, 300, cas=f"2026-11-24 0{k // 6}:{k % 6}0:00")  # 00:00 až 01:50
    bot.handle(_msg("/pn"))
    body = api.sent()[-1]
    buttons = _buttons(body)
    assert buttons[:10] == [f"pn:{2411 - k}" for k in range(10)]
    # Všechny zvlášť = všech 10 PN ze seznamu, každé vlastní video
    assert buttons[10:] == ["pnall:" + ",".join(str(2411 - k) for k in range(10))]
    assert len(buttons[10].encode()) <= 64  # limit callback_data v Telegramu


@pg
def test_pn_tlacitko(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 2376, 300)
    _pn(conn, 2377, 300)
    bot.handle(_cb("pn:2376"))
    # 2376 se už dělá: tlačítko společné video s ním nezaloží (pojistka proti duplikátu ze starého seznamu)
    bot.handle(_cb("pn:2376+2377"))
    assert [j.focus_pn for j in jobs.pending(conn)] == [[2376]]
    assert api.texts()[-1] == ("PN 2376 už video má nebo se právě dělá, nové nezakládám. "
                               "Další video zadej příkazem /pn 2376+2377.")
    assert api.methods().count("answerCallbackQuery") == 2
    bot.handle(_cb("pn:2377"))
    assert [j.focus_pn for j in jobs.pending(conn)] == [[2376], [2377]]
    bot.handle(_cb("pn:abc"))
    assert len(jobs.pending(conn)) == 2


@pg
def test_pn_tlacitko_nezdvoji_hotove_video(bot, conn, api):
    # PN 2693, 15. 12.: tlačítko ze starého seznamu po zveřejnění autopilotem založilo druhé video
    from hlidac_reels import jobs
    _pn(conn, 2693, 260)
    _pn(conn, 2692, 260)
    done = jobs.add(conn, source="manual", ct=260, focus_pn=[2693])
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='done' WHERE id = %s", (done,))
        cur.execute("INSERT INTO reel_queue (source, ct, format, video_path, video_sha256, caption, status, set_id) "
                    "VALUES ('manual', 260, 'pribeh', '/x.mp4', md5(random()::text), 'x', 'published', %s)",
                    (done,))
    conn.commit()
    bot.handle(_cb("pn:2693"))
    assert jobs.pending(conn) == []
    assert api.texts()[-1].startswith("PN 2693 už video má nebo se právě dělá")
    # Všechny zvlášť: PN s videem se přeskočí, ostatní se zadají
    bot.handle(_cb("pnall:2693,2692"))
    assert [j.focus_pn for j in jobs.pending(conn)] == [[2692]]
    # příkaz /pn pojistku nemá: další video k PN jde zadat záměrně
    bot.handle(_msg("/pn 2693"))
    assert [j.focus_pn for j in jobs.pending(conn)] == [[2692], [2693]]


@pg
def test_pnnew_jen_pn_bez_videa(bot, conn, api):
    # /pnnew: jen PN, ke kterým video není ani se nedělá; /pn dál ukazuje všechna
    from hlidac_reels import jobs
    _pn_bot(bot)
    for k, cislo in enumerate((2401, 2402, 2403, 2404, 2405, 2406, 2407)):
        _pn(conn, cislo, 300, cas=f"2026-11-24 0{k}:00:00")
    _pn(conn, 2408, 300, cas="2026-11-24 08:00:00", titulek=None)  # bez shrnutí AI: jen v počtu na konci
    active = jobs.add(conn, source="manual", ct=300, focus_pn=[2401])          # generuje se
    published = jobs.add(conn, source="manual", ct=300, focus_pn=[2402, 2403])  # společné video, zveřejněné
    rejected = jobs.add(conn, source="manual", ct=300, focus_pn=[2404])         # všechny varianty zamítnuté
    failed = jobs.add(conn, source="manual", ct=300, focus_pn=[2405])           # selhalo
    ingest = jobs.add(conn, source="manual", ct=300, focus_pn=[2406])           # hotové, sada ještě není ve frontě
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='done' WHERE id = ANY(%s)", ([published, rejected, ingest],))
        cur.execute("UPDATE reel_jobs SET status='failed' WHERE id = %s", (failed,))
        for set_id, status in ((published, "published"), (published, "rejected"), (rejected, "rejected"), (rejected, "expired")):
            cur.execute("INSERT INTO reel_queue (source, ct, format, video_path, video_sha256, caption, status, set_id) "
                        "VALUES ('manual', 300, 'pn', '/x.mp4', md5(random()::text), 'x', %s, %s)", (status, set_id))
    conn.commit()
    assert active
    bot.handle(_msg("/pnnew"))
    body = api.sent()[-1]
    assert body["text"].startswith("PN bez videa za poslední 4 dny:")
    assert _buttons(body) == ["pn:2407", "pn:2405", "pn:2404", "pnall:2407,2405,2404"]
    assert "PN 2408" not in body["text"]
    assert body["text"].endswith("Na shrnutí AI čeká ještě PN bez videa: 1.")
    bot.handle(_msg("/pn"))
    assert len([b for b in _buttons(api.sent()[-1]) if b.startswith("pn:")]) == 7  # 2408 bez tlačítka


@pg
def test_pnnew_nic_noveho(bot, conn, api):
    from hlidac_reels import jobs
    _pn_bot(bot)
    _pn(conn, 2401, 300, cas="2026-11-24 01:00:00")
    jobs.add(conn, source="manual", ct=300, focus_pn=[2401])
    bot.handle(_msg("/pnnew"))
    assert api.texts()[-1] == "Za poslední 4 dny žádný PN se shrnutím AI bez videa."


@pg
def test_pnnew_okno_4_dny_a_argument(bot, conn, api):
    # /pnnew sahá 4 dny zpět (po víkendu s vynechaným pátkem nic neuteče), /pn dál 48 h; /pnnew 7 = 7 dní
    _pn_bot(bot)  # 24. 11. 11:00 Praha
    _pn(conn, 2401, 300, cas="2026-11-23 20:00:00")
    _pn(conn, 2402, 300, cas="2026-11-21 09:00:00")  # 3 dny zpět: jen /pnnew
    _pn(conn, 2403, 300, cas="2026-11-18 09:00:00")  # 6 dní zpět: jen /pnnew 7
    bot.handle(_msg("/pnnew"))
    assert _buttons(api.sent()[-1]) == ["pn:2401", "pn:2402", "pnall:2401,2402"]
    bot.handle(_msg("/pn"))
    assert [b for b in _buttons(api.sent()[-1]) if b.startswith("pn:")] == ["pn:2401"]
    bot.handle(_msg("/pnnew 7"))
    body = api.sent()[-1]
    assert body["text"].startswith("PN bez videa za posledních 7 dní:")
    assert [b for b in _buttons(body) if b.startswith("pn:")] == ["pn:2401", "pn:2402", "pn:2403"]
    for bad in ("/pnnew 0", "/pnnew 15", "/pnnew x"):
        bot.handle(_msg(bad))
        assert api.texts()[-1].startswith("Použití: /pnnew")


def test_window_text():
    from hlidac_reels.bot import _window_text
    assert _window_text(48) == "posledních 48 h"
    assert _window_text(72) == "poslední 3 dny"
    assert _window_text(96) == "poslední 4 dny"
    assert _window_text(168) == "posledních 7 dní"


@pg
def test_pn_tlacitko_vsechny_zvlast(bot, conn, api):
    # pnall: každé PN vlastní úloha (vlastní video), i PN k různým tiskům; neznámé PN a nesmysl se přeskočí
    from hlidac_reels import jobs
    _pn(conn, 2376, 300)
    _pn(conn, 2377, 300)
    _pn(conn, 2380, 310)
    bot.handle(_cb("pnall:2380,2377,2376"))
    assert sorted((j.ct, j.focus_pn) for j in jobs.pending(conn)) == [(300, [2376]), (300, [2377]), (310, [2380])]
    assert api.methods().count("answerCallbackQuery") == 1
    # druhý stisk úlohy nezdvojí
    bot.handle(_cb("pnall:2380,2377,2376"))
    assert len(jobs.pending(conn)) == 3
    bot.handle(_cb("pnall:abc"))
    assert len(jobs.pending(conn)) == 3


def _story(job) -> bool:
    """Vyrobí generátor k úloze příběh jednoho PN (template_pn_v1)? Údaje PN jako v claimu nového serveru."""
    from hlidac_reels.generator.formats import story_variant
    info = [{"cislo": n, "has_text": True, "vysledek": None} for n in job.focus_pn or []]
    return story_variant(job.focus_pn, info) == ("template_pn_v1", "pribeh")


@pg
def test_pnall_kazdy_pn_vlastni_video_pribeh(bot, conn, api):
    # „Všechny zvlášť“: úloha s jedním PN pro každý z nich = jedno video pribeh na PN; společné video zůstává v2 + v3
    from hlidac_reels import jobs
    for cislo in (2376, 2377, 2378):
        _pn(conn, cislo, 300)
    bot.handle(_cb("pnall:2378,2377,2376"))
    pending = jobs.pending(conn)
    assert sorted(j.focus_pn for j in pending) == [[2376], [2377], [2378]]
    assert all(_story(j) for j in pending)
    bot.handle(_msg("/pn 2376+2377"))
    (common,) = [j for j in jobs.pending(conn) if len(j.focus_pn) == 2]
    assert not _story(common)


@pg
def test_pnnew_tlacitka_vyrobi_pribeh(bot, conn, api):
    # /pnnew jde stejnou cestou jako /pn: tlačítko jednoho PN i „Všechny zvlášť“ = úlohy s jedním PN
    from hlidac_reels import jobs
    _pn_bot(bot)
    for k, cislo in enumerate((2401, 2402, 2403)):
        _pn(conn, cislo, 300, cas=f"2026-11-24 0{k}:00:00")
    bot.handle(_msg("/pnnew"))
    assert _buttons(api.sent()[-1]) == ["pn:2403", "pn:2402", "pn:2401", "pnall:2403,2402,2401"]
    bot.handle(_cb("pn:2403"))
    (job,) = jobs.pending(conn)
    assert job.focus_pn == [2403] and _story(job)
    bot.handle(_cb("pnall:2403,2402,2401"))
    pending = jobs.pending(conn)
    assert sorted(j.focus_pn for j in pending) == [[2401], [2402], [2403]] and all(_story(j) for j in pending)


@pg
def test_pn_v_napovede_fronte_a_chybe(bot, conn, api):
    from hlidac_reels import jobs
    bot.handle(_msg("/neco"))
    assert "/pn" in api.texts()[-1]
    j = jobs.add(conn, source="manual", ct=300, focus_pn=[2377, 2376])
    bot.handle(_msg("/fronta"))
    assert f"#{j} PN 2376+2377 · 1. v pořadí" in api.texts()[-1]
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='failed', error='x' WHERE id=%s", (j,))
    conn.commit()
    bot.maybe_events()
    assert api.texts()[-1] == f"Zadání #{j} (PN 2376+2377, tisk 300) se nepodařilo: x"


# --- video na šířku (16:9) ---------------------------------------------------

def _add_landscape(conn, media_dir: Path, rid: int, n: int = 1) -> Path:
    from hlidac_reels import queue
    land = media_dir / "videos" / f"w{n}.mp4"
    land.write_bytes(b"fake landscape " + str(n).encode())
    assert queue.set_landscape(conn, rid, str(land), f"wsha{n}")
    return land


def _video_captions(api) -> list[str]:
    return [b["_multipart"] for b in api.sent("sendVideo")]


@pg
def test_send_next_posle_obe_videa(conn, api, meta, media_dir):
    bot = _make_bot(conn, api, meta, media_dir, threads=FakeThreads())
    rid = _add(conn, media_dir)
    _add_landscape(conn, media_dir, rid)
    bot.send_next()
    assert api.methods() == ["sendVideo", "sendVideo", "sendMessage"]
    caps = _video_captions(api)
    assert "na šířku (Threads)" not in caps[0]
    assert f"#{rid} · tisk 221 · v3 · na šířku (Threads)" in caps[1]
    assert _buttons(api.sent()[-1]) == [f"ok:{rid}", f"edit:{rid}", f"no:{rid}"]
    r = _get(conn, rid)
    assert r.status == "pending"
    assert r.telegram_landscape_msg_id is not None
    assert r.telegram_video_msg_id < r.telegram_landscape_msg_id < r.telegram_msg_id


@pg
def test_send_next_bez_sirky_jedno_video(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    assert api.methods() == ["sendVideo", "sendMessage"]
    assert _get(conn, rid).telegram_landscape_msg_id is None


@pg
def test_send_next_sirka_odmitnuta_vyradi_polozku(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    land = _add_landscape(conn, media_dir, rid)
    land.unlink()  # soubor šířky nejde přečíst → OSError
    good = _add(conn, media_dir, 2)
    bot.send_next()
    r = _get(conn, rid)
    assert r.status == "rejected" and r.error.startswith("nelze poslat do Telegramu")
    assert any(f"#{rid} vyřazeno, video na šířku nelze poslat" in t for t in api.texts())
    bot.send_next()
    assert _get(conn, good).status == "pending"


@pg
def test_send_next_sirka_vypadek_site_polozka_zustane(bot, conn, api, media_dir):
    from hlidac_reels.telegram import TelegramError
    rid = _add(conn, media_dir)
    _add_landscape(conn, media_dir, rid)
    real = api.__call__
    count = [0]

    def flaky(request):
        if request.url.path.endswith("/sendVideo"):
            count[0] += 1
            if count[0] == 2:
                raise httpx.ConnectError("down")
        return real(request)

    from hlidac_reels.telegram import Telegram
    from datetime import datetime, timedelta, timezone
    now = [datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)]
    bot.now = lambda: now[0]
    bot.tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(flaky)))
    bot.send_next()
    r = _get(conn, rid)
    assert r.status == "queued" and r.telegram_video_msg_id and r.send_attempts == 1
    # další pokus pošle jen šířku, video na výšku podruhé ne
    now[0] += timedelta(minutes=1)
    bot.send_next()
    r = _get(conn, rid)
    assert count[0] == 3
    assert r.status == "pending" and r.telegram_landscape_msg_id and r.telegram_msg_id


@pg
def test_nahled_rika_format_threads(conn, api, meta, media_dir):
    from hlidac_reels import queue
    from hlidac_reels.messages import preview_text
    rid = _add(conn, media_dir)
    text = preview_text(queue.get(conn, rid), threads=True)
    assert "Threads (video na výšku):" in text and "na šířku" not in text
    _add_landscape(conn, media_dir, rid)
    text = preview_text(queue.get(conn, rid), threads=True)
    assert "Threads (video na šířku):" in text and "na výšku" not in text
    # bez Threads se o formátu nepíše
    assert "Threads" not in preview_text(queue.get(conn, rid))


@pg
def test_doplnena_sirka_u_pending_jednou(conn, api, meta, media_dir):
    # šířka jde do chatu jednou a jen pro informaci: žádný nový náhled, původní tlačítka platí dál
    bot = _make_bot(conn, api, meta, media_dir, threads=FakeThreads())
    now = [1000.0]
    bot.clock = lambda: now[0]
    rid = _add(conn, media_dir)
    bot.maybe_send_next()
    old = _get(conn, rid).telegram_msg_id
    _add_landscape(conn, media_dir, rid)
    api.calls.clear()
    bot.maybe_send_next()  # ještě v intervalu: nic
    assert api.calls == []
    for _ in range(3):
        now[0] += 60
        bot.maybe_send_next()
    caps = _video_captions(api)
    assert len(caps) == 1 and "na šířku (Threads)" in caps[0]
    r = _get(conn, rid)
    assert r.telegram_landscape_msg_id is not None and r.telegram_msg_id == old
    assert api.sent("sendMessage") == [] and _dropped(api) == []


@pg
def test_doplnena_sirka_vypadek_zkusi_znovu(conn, api, meta, media_dir):
    bot = _make_bot(conn, api, meta, media_dir, threads=FakeThreads())
    now = [1000.0]
    bot.clock = lambda: now[0]
    rid = _add(conn, media_dir)
    bot.maybe_send_next()
    _add_landscape(conn, media_dir, rid)
    api.calls.clear()
    api.fail["sendVideo"] = httpx.ConnectError("down")
    now[0] += 60
    bot.maybe_send_next()
    assert _get(conn, rid).telegram_landscape_msg_id is None
    del api.fail["sendVideo"]
    now[0] += 60
    bot.maybe_send_next()
    assert _get(conn, rid).telegram_landscape_msg_id is not None
    assert api.sent("sendMessage") == []


@pg
def test_doplnena_sirka_chyba_videa_zkusi_znovu(conn, api, meta, media_dir):
    bot = _make_bot(conn, api, meta, media_dir)
    now = [1000.0]
    bot.clock = lambda: now[0]
    rid = _add(conn, media_dir)
    bot.maybe_send_next()
    _add_landscape(conn, media_dir, rid)
    api.fail["sendVideo"] = httpx.ConnectError("down")
    now[0] += 60
    bot.maybe_send_next()
    assert _get(conn, rid).telegram_landscape_msg_id is None
    assert _get(conn, rid).status == "pending"
    del api.fail["sendVideo"]
    now[0] += 60
    bot.maybe_send_next()
    assert _get(conn, rid).telegram_landscape_msg_id is not None


@pg
def test_odpoved_na_video_na_sirku_meni_popisek(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    _add_landscape(conn, media_dir, rid)
    bot.send_next()
    land_id = _get(conn, rid).telegram_landscape_msg_id
    bot.handle(_msg("Nový popisek", reply_to=land_id))
    assert _get(conn, rid).caption == "Nový popisek"


@pg
def test_schvalit_plati_i_pro_doplnenou_sirku(conn, api, meta, media_dir):
    # rozhodnutí 2026-11-24: šířka se znovu neschvaluje, ani když dorazí po náhledu
    bot = _make_bot(conn, api, meta, media_dir, threads=FakeThreads(media_dir))
    now = [1000.0]
    bot.clock = lambda: now[0]
    rid = _add(conn, media_dir)
    bot.maybe_send_next()
    old = _get(conn, rid).telegram_msg_id
    _add_landscape(conn, media_dir, rid)
    api.calls.clear()
    bot.handle(_cb(f"ok:{rid}", msg_id=old))
    assert _get(conn, rid).status == "published"
    assert [b.get("text") for b in api.sent("answerCallbackQuery")] == ["Schváleno"]


def _count_video_requests(bot, api, reject: list[bool]):
    """Telegram, který počítá sendVideo a dokud reject[0], odpoví 400 (trvalé odmítnutí)."""
    from hlidac_reels.telegram import Telegram
    count = [0]

    def handler(request):
        if request.url.path.endswith("/sendVideo"):
            count[0] += 1
            if reject[0]:
                return httpx.Response(400, json={"ok": False, "description": "Bad Request: wrong file"})
        return api(request)

    bot.tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler)))
    return count


@pg
def test_doplnena_sirka_odmitnuta_ohlasi_jednou(conn, api, meta, media_dir):
    bot = _make_bot(conn, api, meta, media_dir, threads=FakeThreads())
    now = [1000.0]
    bot.clock = lambda: now[0]
    rid = _add(conn, media_dir)
    bot.maybe_send_next()
    _add_landscape(conn, media_dir, rid)
    reject = [True]
    count = _count_video_requests(bot, api, reject)
    api.calls.clear()
    for _ in range(3):
        now[0] += 60
        bot.maybe_send_next()
    assert count[0] == 1
    msgs = [t for t in api.texts() if "video na šířku Telegram odmítl" in t]
    assert len(msgs) == 1 and f"#{rid}" in msgs[0] and "wrong file" in msgs[0]
    assert "reels-add-landscape" in msgs[0]
    assert _get(conn, rid).status == "pending"
    # nový soubor se zkusí znovu
    reject[0] = False
    _add_landscape(conn, media_dir, rid, n=2)
    now[0] += 60
    bot.maybe_send_next()
    assert count[0] == 2
    assert _get(conn, rid).telegram_landscape_msg_id is not None


@pg
def test_doplnena_sirka_chybi_soubor_ohlasi_jednou(conn, api, meta, media_dir):
    bot = _make_bot(conn, api, meta, media_dir)
    now = [1000.0]
    bot.clock = lambda: now[0]
    rid = _add(conn, media_dir)
    bot.maybe_send_next()
    _add_landscape(conn, media_dir, rid).unlink()
    api.calls.clear()
    for _ in range(3):
        now[0] += 60
        bot.maybe_send_next()
    assert len([t for t in api.texts() if "video na šířku nejde přečíst" in t]) == 1
    assert _get(conn, rid).telegram_landscape_msg_id is None


# --- finální kontrola větve: otisk odeslané šířky ----------------------------

@pg
def test_sirka_vymenena_behem_send_next_schvaleni_projde(conn, api, meta, media_dir):
    from hlidac_reels import queue
    from hlidac_reels.telegram import Telegram
    th = FakeThreads(media_dir)
    bot = _make_bot(conn, api, meta, media_dir, threads=th)
    rid = _add(conn, media_dir)
    _add_landscape(conn, media_dir, rid, n=1)
    second = media_dir / "videos" / "w2.mp4"
    second.write_bytes(b"fake landscape 2")
    count = [0]

    def handler(request):
        if request.url.path.endswith("/sendVideo"):
            count[0] += 1
            if count[0] == 2:
                # reels-add-landscape vymění šířku, zatímco bot posílá tu původní
                assert queue.set_landscape(conn, rid, str(second), "wsha2")
        return api(request)

    bot.tg = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler)))
    bot.send_next()
    r = _get(conn, rid)
    assert r.status == "pending" and r.video_landscape_sha256 == "wsha2"
    bot.handle(_cb(f"ok:{rid}", msg_id=r.telegram_msg_id))
    assert _get(conn, rid).status == "published"


@pg
def test_send_next_ulozi_otisk_odeslane_sirky(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    _add_landscape(conn, media_dir, rid)
    bot.send_next()
    assert _get(conn, rid).telegram_landscape_sha256 == "wsha1"


@pg
def test_trvala_chyba_sirky_bez_otisku_ohlasi_jednou(conn, api, meta, media_dir):
    from hlidac_reels import queue
    bot = _make_bot(conn, api, meta, media_dir)
    now = [1000.0]
    bot.clock = lambda: now[0]
    rid = _add(conn, media_dir)
    bot.maybe_send_next()
    land = media_dir / "videos" / "w9.mp4"
    land.write_bytes(b"x")
    assert queue.set_landscape(conn, rid, str(land), None)
    count = _count_video_requests(bot, api, [True])
    api.calls.clear()
    for _ in range(3):
        now[0] += 60
        bot.maybe_send_next()
    assert count[0] == 1
    assert len([t for t in api.texts() if "video na šířku Telegram odmítl" in t]) == 1


@pg
def test_schvalit_po_odmitnute_sirce_projde(conn, api, meta, media_dir):
    # Telegram šířku odmítl (např. velikost); schválení na tom nezávisí
    bot = _make_bot(conn, api, meta, media_dir)
    now = [1000.0]
    bot.clock = lambda: now[0]
    rid = _add(conn, media_dir)
    bot.maybe_send_next()
    old = _get(conn, rid).telegram_msg_id
    _add_landscape(conn, media_dir, rid)
    _count_video_requests(bot, api, [True])
    now[0] += 60
    bot.maybe_send_next()
    bot.handle(_cb(f"ok:{rid}", msg_id=old))
    assert _get(conn, rid).status != "pending"


@pg
def test_sirka_a_b_a_zkusi_a_znovu(conn, api, meta, media_dir):
    from hlidac_reels import queue
    bot = _make_bot(conn, api, meta, media_dir)
    now = [1000.0]
    bot.clock = lambda: now[0]
    rid = _add(conn, media_dir)
    bot.maybe_send_next()
    a = _add_landscape(conn, media_dir, rid, n=1)
    reject = [True]
    count = _count_video_requests(bot, api, reject)
    now[0] += 60
    bot.maybe_send_next()  # A odmítnuto
    assert count[0] == 1
    reject[0] = False
    _add_landscape(conn, media_dir, rid, n=2)  # B projde
    now[0] += 60
    bot.maybe_send_next()
    assert count[0] == 2
    assert queue.get_state(conn, f"landscape_failed:{rid}") is None
    assert queue.set_landscape(conn, rid, str(a), "wsha1")  # zpět A (třeba už opravené)
    now[0] += 60
    bot.maybe_send_next()
    assert count[0] == 3
    assert _get(conn, rid).telegram_landscape_sha256 == "wsha1"


# --- sada variant a video na šířku --------------------------------------------

@pg
def test_sada_bez_sirky_posle_jen_videa_na_vysku(bot, conn, api, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    caps = _video_captions(api)
    assert len(caps) == 3 and not any("na šířku" in c for c in caps)
    assert all(_get(conn, i).telegram_landscape_msg_id is None for i in ids)


@pg
def test_sirka_u_varianty_sady_az_po_vyberu(conn, api, meta, media_dir):
    bot = _make_bot(conn, api, meta, media_dir, threads=FakeThreads(media_dir))
    now = [1000.0]
    bot.clock = lambda: now[0]
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    _add_landscape(conn, media_dir, ids[1])
    api.calls.clear()
    now[0] += 60
    bot.maybe_send_next()
    # před výběrem se šířka neposílá a zpráva sady zůstane platná
    assert _video_captions(api) == []
    assert _set_msg_id(conn, ids[1]) == set_msg
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    picked_preview = _get(conn, ids[1]).telegram_msg_id
    # po výběru jde šířka jen pro informaci; Schválit z náhledu vybrané varianty platí i pro ni
    now[0] += 60
    bot.maybe_send_next()
    caps = _video_captions(api)
    assert len(caps) == 1 and "na šířku (Threads)" in caps[0]
    assert _get(conn, ids[1]).telegram_msg_id == picked_preview
    bot.handle(_cb(f"ok:{ids[1]}", msg_id=picked_preview))
    assert _get(conn, ids[1]).status == "published"


@pg
def test_autopilot_prepinac(bot, conn, api):
    from hlidac_reels import messages, queue
    from hlidac_reels.bot import AUTOPILOT_KEY
    assert bot._autopilot_on() is False
    bot.handle(_msg("/autopilot on"))
    assert queue.get_state(conn, AUTOPILOT_KEY) == "1"
    assert bot._autopilot_on() is True
    assert api.texts()[-1] == messages.autopilot_text(True)
    assert "bez schválení" in api.texts()[-1] and "/autopilot off" in api.texts()[-1]
    # bez argumentu: jen stav
    bot.handle(_msg("/autopilot"))
    assert api.texts()[-1] == messages.autopilot_text(True)
    bot.handle(_msg("/autopilot off"))
    assert queue.get_state(conn, AUTOPILOT_KEY) == "0"
    assert bot._autopilot_on() is False
    assert api.texts()[-1] == "Autopilot vypnut: sady jdou ke schválení."
    bot.handle(_msg("/autopilot"))
    assert api.texts()[-1] == messages.autopilot_text(False)
    # nápověda zmiňuje přepínač
    bot.handle(_msg("/neznamy"))
    assert "/autopilot" in api.texts()[-1]


@pg
def test_autopilot_off_smaze_priznak_rozpracovanych_uloh(bot, conn, api, tmp_path, monkeypatch):
    # on -> /pn X -> off (PC offline) -> on -> sada X se převezme: nesmí se zveřejnit bez schválení
    import json as _json
    from hlidac_reels import inbox, jobs, media, messages, queue
    from hlidac_reels.media import VideoInfo
    bot.handle(_msg("/autopilot on"))
    jid = jobs.add(conn, source="manual", ct=311, focus_pn=[2376], autopilot=True)
    done = jobs.add(conn, source="manual", ct=312, autopilot=True)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='done' WHERE id=%s", (done,))
    conn.commit()
    bot.handle(_msg("/autopilot off"))
    assert api.texts()[-1] == messages.autopilot_text(False, 0, 1)
    assert "Rozpracované úlohy autopilota (1)" in api.texts()[-1]
    by_id = {j.id: j for j in jobs.pending(conn)}
    assert by_id[jid].autopilot is False
    with conn.cursor() as cur:
        cur.execute("SELECT autopilot FROM reel_jobs WHERE id=%s", (done,))
        assert cur.fetchone()[0] is True  # hotová úloha se nemění
    conn.commit()
    bot.handle(_msg("/autopilot on"))
    # worker úlohu dokončil a sadu odevzdal do mezisložky
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='done' WHERE id=%s", (jid,))
    conn.commit()
    folder = tmp_path / "inbox" / str(jid)
    folder.mkdir(parents=True)
    variants = []
    for n in (1, 2):
        (folder / f"variant-{n}.mp4").write_bytes(f"ok-{n}".encode())
        variants.append({"n": n, "template": "template_v3", "format": "pn", "caption": f"Popisek {n}", "card": {}})
    (folder / "manifest.json").write_text(
        _json.dumps({"job_id": jid, "ct": 311, "source": "manual", "variants": variants}), encoding="utf-8")
    monkeypatch.setattr(media, "probe", lambda path: VideoInfo("h264", "aac", 1080, 1920, 30.0, 10))
    res = inbox.ingest_all(conn, tmp_path / "inbox", tmp_path / "media", autopilot_on=bot._autopilot_on())
    assert res[0].ok and res[0].autopilot is False
    assert [(r.status, r.autopilot) for r in queue.set_items(conn, jid)] == [("queued", False)] * 2


# --- /pn a autopilot -----------------------------------------------------------

@pg
def test_pn_s_autopilotem_zalozi_priznak(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 2376, 300)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 2376"))
    (job,) = jobs.pending(conn)
    assert job.autopilot is True
    assert api.texts()[-1] == (_accepted_text(conn, job.id, "PN 2376, tisk 300")
                               + "\nAutopilot: po vygenerování se rovnou zveřejní.")


@pg
def test_pn_bez_autopilota_bez_priznaku(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 2376, 300)
    bot.handle(_msg("/pn 2376"))
    (job,) = jobs.pending(conn)
    assert job.autopilot is False
    assert "Autopilot" not in api.texts()[-1]


@pg
def test_pn_nejasny_bez_autopilota(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 9776, 300, druh="nejasny")
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 9776"))
    (job,) = jobs.pending(conn)
    assert job.autopilot is False and job.focus_pn == [9776]
    assert "nejasný druh dokumentu: půjde ke schválení" in api.texts()[-1]
    assert "Autopilot: po vygenerování" not in api.texts()[-1]


@pg
@pytest.mark.parametrize("druh, text", [
    ("stazeny", "PN 9790 je stažený, video nedělám."),
    ("bez_textu", "PN 9790 je bez textu, video nedělám."),
    ("dodatek", "PN 9790 je doplnění k jinému PN, video nedělám."),
])
def test_pn_stazeny_nezalozi(bot, conn, api, druh, text):
    from hlidac_reels import jobs
    _pn(conn, 9790, 300, druh=druh)
    bot.handle(_msg("/pn 9790"))
    assert api.texts()[-1] == text
    assert jobs.pending(conn) == []


@pg
def test_pn_vic_pn_jeden_stazeny(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 9701, 300)
    _pn(conn, 9790, 300, druh="stazeny")
    bot.handle(_msg("/pn 9701+9790"))
    assert api.texts()[-1] == "PN 9790 je stažený, video nedělám. Zadej PN bez něj."
    assert jobs.pending(conn) == []


_STOPA = {"ma_text": True, "zmena": False, "odkaz_pn": [9701], "lobby": True}


@pg
def test_pn_stopa_s_vysvetlenim_ke_schvaleni(bot, conn, api):
    # druh po pojistce shody jako na serveru (ReelJobs::pnInfo): stopa s vysvětlením „v praxi“ je nejasná,
    # /pn ji neodmítne a úloha jde ke schválení; skryté vysvětlení (praxe_zobrazit = 0) se nepočítá
    from hlidac_reels import jobs
    _pn(conn, 9775, 300, druh="stopa", signaly=_STOPA, praxe={"typ": "vecna_zmena"})
    _pn(conn, 9776, 300, druh="stopa", signaly=_STOPA, praxe={"typ": "vecna_zmena"}, zobrazit=0)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 9775"))
    (job,) = jobs.pending(conn)
    assert job.autopilot is False and job.focus_pn == [9775]
    assert "PN 9775 – nejasný druh dokumentu: půjde ke schválení" in api.texts()[-1]
    assert "Autopilot: po vygenerování" not in api.texts()[-1]
    # stopa bez vysvětlení zůstane stopou: od F2 se vyrábí formát stopa, vždy ke schválení
    bot.handle(_msg("/pn 9776"))
    assert "PN 9776 – legislativní stopa: půjde ke schválení" in api.texts()[-1]
    assert len(jobs.pending(conn)) == 2 and not any(j.autopilot for j in jobs.pending(conn))


@pg
def test_pn_stopa_bez_autopilota(bot, conn, api):
    # legislativní stopa (bez vysvětlení, zákonů a závažnosti AI) jde vždy ke schválení, i se zapnutým autopilotem
    from hlidac_reels import jobs
    _pn(conn, 9775, 300, druh="stopa", signaly=_STOPA)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 9775"))
    (job,) = jobs.pending(conn)
    assert job.autopilot is False and job.focus_pn == [9775]
    assert "PN 9775 – legislativní stopa: půjde ke schválení" in api.texts()[-1]
    assert "Autopilot: po vygenerování" not in api.texts()[-1]


@pg
def test_pn_stopa_jen_samostatne(bot, conn, api):
    # společné video víc PN by stopě dalo rámování v2 + v3 s důvody skóre tisku (#168): celé zadání se odmítne
    from hlidac_reels import jobs
    _pn_bot(bot)
    _pn(conn, 9701, 300, cas="2026-11-24 01:00:00")
    _pn(conn, 9775, 300, cas="2026-11-24 02:00:00", druh="stopa", signaly=_STOPA)
    bot.handle(_msg("/pn 9775+9701"))
    assert api.texts()[-1] == "PN 9775 je legislativní stopa, video k ní dělám jen samostatně. Zadej ji zvlášť."
    assert jobs.pending(conn) == []
    bot.handle(_cb("pn:9701+9775"))  # tlačítko se stejným zadáním
    assert api.texts()[-1] == "PN 9775 je legislativní stopa, video k ní dělám jen samostatně. Zadej ji zvlášť."
    assert jobs.pending(conn) == []
    # /pnnew nabízí jen tlačítka jednoho PN a „Všechny zvlášť“: stopa dostane vlastní úlohu, nikdy společnou
    bot.handle(_msg("/pnnew"))
    assert _buttons(api.sent()[-1]) == ["pn:9775", "pn:9701", "pnall:9775,9701"]
    bot.handle(_cb("pnall:9775,9701"))
    assert sorted(j.focus_pn for j in jobs.pending(conn)) == [[9701], [9775]]


# --- /pn N <scénář>: ruční volba scénáře videa jednoho PN (Reels v2 F3) ----------

@pg
def test_pn_se_scenarem(bot, conn, api):
    from hlidac_reels import jobs
    from hlidac_reels.bot import PN_SCENARIOS
    assert PN_SCENARIOS == ("pribeh", "predpo", "priklad")
    _pn(conn, 9702, 300)
    _pn(conn, 9703, 300)
    bot.handle(_msg("/pn 9702 priklad"))
    (job,) = jobs.pending(conn)
    assert (job.ct, job.focus_pn, job.format_hint, job.autopilot) == (300, [9702], "priklad", False)
    assert api.texts()[-1] == _accepted_text(conn, job.id, "PN 9702, tisk 300") + "\nScénář: priklad (zvolený ručně)"
    # velikost písmen nevadí
    bot.handle(_msg("/pn 9703 PredPo"))
    assert [(j.focus_pn, j.format_hint) for j in jobs.pending(conn)] == [([9702], "priklad"), ([9703], "predpo")]


@pg
def test_pn_scenar_u_vic_pn(bot, conn, api):
    from hlidac_reels import jobs
    for n in (2376, 2377):
        _pn(conn, n, 300)
    for text in ("/pn 2376+2377 priklad", "/pn 2376 2377 priklad", "/pn 2376 + 2377 pribeh"):
        bot.handle(_msg(text))
        assert api.texts()[-1] == "Scénář jde zvolit jen u jednoho PN.", text
    assert jobs.pending(conn) == []


@pg
def test_pn_neznamy_scenar(bot, conn, api):
    from hlidac_reels import jobs
    from hlidac_reels.bot import PN_USAGE
    _pn(conn, 9702, 300)
    # neznámé slovo, scénář jinde než na konci a scénář bez PN = nápověda
    for text in ("/pn 9702 bla", "/pn priklad 9702", "/pn priklad", "/pn 9702 priklad predpo"):
        bot.handle(_msg(text))
        assert api.texts()[-1] == PN_USAGE, text
    assert jobs.pending(conn) == []


@pg
def test_pn_scenar_stopa_u_stopy_jako_bez_scenare(bot, conn, api):
    # „stopa“ u legislativní stopy = totéž co /pn N: bez format_hint, formát stopa dá server
    from hlidac_reels import jobs
    _pn(conn, 9775, 300, druh="stopa", signaly=_STOPA)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 9775 stopa"))
    (job,) = jobs.pending(conn)
    assert (job.focus_pn, job.format_hint, job.autopilot) == ([9775], None, False)
    assert api.texts()[-1] == (_accepted_text(conn, job.id, "PN 9775, tisk 300")
                               + "\nPN 9775 – legislativní stopa: půjde ke schválení")


@pg
def test_pn_scenar_stopa_u_jineho_druhu(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 9702, 300)
    _pn(conn, 9776, 300, druh="nejasny")
    bot.handle(_msg("/pn 9702 stopa"))
    assert api.texts()[-1] == "Scénář stopa je jen pro legislativní stopu; PN 9702 je druhu „pozměňovací návrh“."
    bot.handle(_msg("/pn 9776 stopa"))
    assert api.texts()[-1] == ("Scénář stopa je jen pro legislativní stopu; "
                               "PN 9776 je druhu „nejasný druh dokumentu“.")
    # stopa s vysvětlením v praxi je po pojistce nejasná (jako na serveru): scénář stopa ne
    _pn(conn, 9777, 300, druh="stopa", signaly=_STOPA, praxe={"typ": "vecna_zmena"})
    bot.handle(_msg("/pn 9777 stopa"))
    assert api.texts()[-1] == ("Scénář stopa je jen pro legislativní stopu; "
                               "PN 9777 je druhu „nejasný druh dokumentu“.")
    assert jobs.pending(conn) == []


@pg
@pytest.mark.parametrize("scenar", ["pribeh", "predpo", "priklad"])
def test_pn_jiny_scenar_u_stopy(bot, conn, api, scenar):
    from hlidac_reels import jobs
    _pn(conn, 9775, 300, druh="stopa", signaly=_STOPA)
    bot.handle(_msg(f"/pn 9775 {scenar}"))
    assert api.texts()[-1] == "PN 9775 je legislativní stopa, video k ní má vždy formát stopa."
    assert jobs.pending(conn) == []


@pg
def test_pn_scenar_druh_bez_videa_a_bez_shrnuti(bot, conn, api):
    # druh bez videa a chybějící shrnutí AI platí i se scénářem (druh bez videa má přednost i před „stopa“)
    from hlidac_reels import jobs
    _pn(conn, 9790, 300, druh="stazeny")
    _pn(conn, 9791, 300, titulek=None)
    for text in ("/pn 9790 priklad", "/pn 9790 stopa"):
        bot.handle(_msg(text))
        assert api.texts()[-1] == "PN 9790 je stažený, video nedělám.", text
    bot.handle(_msg("/pn 9791 predpo"))
    assert api.texts()[-1] == ("PN 9791 zatím nemá shrnutí AI, video nezakládám. "
                               "Až rozbor dorazí, najdeš ho v /pnnew.")
    assert jobs.pending(conn) == []


@pg
def test_pn_scenar_druh_k_rucni_kontrole(bot, conn, api):
    # nejasný druh se scénářem: úloha vznikne se scénářem, ale bez autopilota a s poznámkou o schválení
    from hlidac_reels import jobs
    _pn(conn, 9776, 300, druh="nejasny")
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 9776 predpo"))
    (job,) = jobs.pending(conn)
    assert (job.format_hint, job.autopilot) == ("predpo", False)
    assert api.texts()[-1] == (_accepted_text(conn, job.id, "PN 9776, tisk 300")
                               + "\nPN 9776 – nejasný druh dokumentu: půjde ke schválení\nScénář: predpo (zvolený ručně)")


@pg
def test_pn_scenar_s_autopilotem(bot, conn, api):
    # scénář autopilota nevypíná (první video nového formátu drží až inbox, rozhodnutí 6)
    from hlidac_reels import jobs
    _pn(conn, 9702, 300)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 9702 priklad"))
    (job,) = jobs.pending(conn)
    assert (job.format_hint, job.autopilot) == ("priklad", True)
    assert api.texts()[-1] == (_accepted_text(conn, job.id, "PN 9702, tisk 300")
                               + "\nAutopilot: po vygenerování se rovnou zveřejní.\nScénář: priklad (zvolený ručně)")


@pg
def test_pnnew_stopa_s_vysvetlenim_ma_tlacitko(bot, conn, api):
    _pn_bot(bot)
    _pn(conn, 9775, 300, cas="2026-11-24 01:00:00", druh="stopa", signaly=_STOPA, praxe={"typ": "vecna_zmena"})
    bot.handle(_msg("/pnnew"))
    body = api.sent()[-1]
    assert "PN 9775 · tisk 300 · Jan Novák · 24. 11. 01:00 (nejasný druh dokumentu, k ruční kontrole)" in body["text"]
    assert _buttons(body) == ["pn:9775"]


@pg
def test_pn_text_bez_druhu_s_autopilotem_ke_schvaleni(bot, conn, api):
    # text bez uloženého druhu (ještě nepřepočtený) je nejasný jako na serveru: bot neslíbí zveřejnění bez schválení
    from hlidac_reels import jobs
    _pn(conn, 9793, 300, druh=None)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 9793"))
    (job,) = jobs.pending(conn)
    assert job.autopilot is False
    assert "PN 9793 – nejasný druh dokumentu: půjde ke schválení" in api.texts()[-1]
    assert "rovnou zveřejní" not in api.texts()[-1]
    # PN bez stažené řádky pn_text: jako dřív čeká na shrnutí AI, ne „bez textu“
    _pn(conn, 9794, 300, titulek=None, text=None, druh=None)
    bot.handle(_msg("/pn 9794"))
    assert api.texts()[-1] == ("PN 9794 zatím nemá shrnutí AI, video nezakládám. "
                               "Až rozbor dorazí, najdeš ho v /pnnew.")


@pg
def test_pnnew_oznaci_netypicky(bot, conn, api):
    _pn_bot(bot)
    _pn(conn, 9801, 300, cas="2026-11-24 01:00:00")
    _pn(conn, 9802, 300, cas="2026-11-24 02:00:00", druh="nejasny")
    _pn(conn, 9803, 300, cas="2026-11-24 03:00:00", druh="stazeny")
    _pn(conn, 9804, 300, cas="2026-11-24 04:00:00", druh="oprava")
    bot.handle(_msg("/pnnew"))
    body = api.sent()[-1]
    assert "PN 9802 · tisk 300 · Jan Novák · 24. 11. 02:00 (nejasný druh dokumentu, k ruční kontrole)\n" in body["text"]
    assert "(oprava / nové znění, k ruční kontrole)" in body["text"]
    # PN, ke kterému se video nedělá, /pnnew nevypíše, jen ho započítá na konci (R2: /pn ho ukáže bez tlačítka)
    assert "PN 9803" not in body["text"] and "video se nedělá)" not in body["text"]
    assert body["text"].endswith("Bez videa zůstávají PN, ke kterým se video nedělá "
                                 "(stažené, bez textu, doplnění): 1.")
    assert _buttons(body) == ["pn:9804", "pn:9802", "pn:9801", "pnall:9804,9802,9801"]
    bot.handle(_msg("/pn"))
    body = api.sent()[-1]
    assert "PN 9803 · tisk 300 · Jan Novák · 24. 11. 03:00 (stažený, video se nedělá)" in body["text"]
    assert "pn:9803" not in _buttons(body)
    assert "Bez videa zůstávají" not in body["text"]


@pg
def test_pnnew_pn_bez_videa_nezaberou_misto(bot, conn, api):
    # 10 běžných PN se shrnutím AI a novější PN, ke kterým se video nedělá: /pnnew ukáže všech 10 běžných
    # (stažené nezaberou místa v PN_LIST) a PN bez videa jen spočítá, i bez shrnutí AI (nečekají na něj)
    from hlidac_reels.bot import PN_LIST
    _pn_bot(bot)
    assert PN_LIST == 10
    for k in range(10):
        _pn(conn, 2400 + k, 300, cas=f"2026-11-24 0{k // 6}:{k % 6}0:00")  # 00:00 až 01:30
    _pn(conn, 9790, 300, cas="2026-11-24 05:00:00", druh="stazeny")
    _pn(conn, 9791, 300, cas="2026-11-24 05:10:00", druh="stazeny")
    _pn(conn, 9792, 300, cas="2026-11-24 06:00:00", titulek=None, text=None, druh="bez_textu")
    _pn(conn, 2420, 300, cas="2026-11-24 06:10:00", titulek=None)  # běžný PN bez shrnutí AI
    bot.handle(_msg("/pnnew"))
    body = api.sent()[-1]
    newest_first = [str(2409 - k) for k in range(10)]
    assert _buttons(body) == [f"pn:{n}" for n in newest_first] + ["pnall:" + ",".join(newest_first)]
    assert all(f"PN {n} " not in body["text"] for n in (9790, 9791, 9792, 2420))
    assert body["text"].endswith("\n\nNa shrnutí AI čeká ještě PN bez videa: 1.\nBez videa zůstávají PN, ke kterým "
                                 "se video nedělá (stažené, bez textu, doplnění): 3.")


@pg
def test_pn_dvakrat_stejne(bot, conn, api):
    from hlidac_reels import jobs
    _pn(conn, 2376, 300)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_cb("pn:2376"))
    bot.handle(_msg("/pn 2376"))
    assert len(jobs.pending(conn)) == 1
    assert api.texts()[-1] == "PN 2376 (tisk 300) už ve frontě je."


@pg
def test_video_a_vyber_nikdy_autopilot(bot, conn, api):
    from hlidac_reels import jobs
    _tisk(conn, 300)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/video 300"))
    assert [j.autopilot for j in jobs.pending(conn)] == [False]
    assert "Autopilot" not in api.texts()[-1]
    bot._add_job("auto_pick", None, None)
    assert all(j.autopilot is False for j in jobs.pending(conn))


@pg
def test_pn_seznam_hlavicka_autopilota(bot, conn, api):
    _pn_bot(bot)
    _pn(conn, 2376, 300)
    bot.handle(_msg("/pn"))
    assert "Autopilot zapnut" not in api.texts()[-1]
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn"))
    assert api.texts()[-1].startswith("PN za posledních 48 h:\nAutopilot zapnut: vybrané PN se zveřejní bez schválení.")


# --- autopilot: zveřejnění a hlášení ---------------------------------------------

def _autopilot_set(conn, media_dir: Path, set_id: int, n: int = 2, focus_pn=None) -> list[int]:
    """Sada autopilota jako po převzetí (Task 4): položky approved s autopilot=true, úloha s PN."""
    ids = _add_set(conn, media_dir, set_id, n=n, ct=300, source="manual")
    with conn.cursor() as cur:
        cur.execute("INSERT INTO reel_jobs (id, source, ct, focus_pn, autopilot, status) "
                    "VALUES (%s,'manual',300,%s,true,'done')", (set_id, focus_pn))
        cur.execute("UPDATE reel_queue SET status='approved', autopilot=true, decided_at=now(), sent_at=now() "
                    "WHERE id = ANY(%s)", (ids,))
    conn.commit()
    from hlidac_reels import queue
    from hlidac_reels.bot import AUTOPILOT_KEY
    queue.set_state(conn, AUTOPILOT_KEY, "1")  # převzetí jako approved jen se zapnutým přepínačem
    return ids


def _autopilot_bot(conn, api, meta, media_dir, threads=None, fb_gap=0):
    """fb_gap = minimální rozestup FB v s; starší testy ho vypínají (položky jdou po SEND_INTERVAL)."""
    b = _make_bot(conn, api, meta, media_dir, threads=threads)
    t = [1000.0]
    b.clock = lambda: t[0]
    b.fb_min_gap = timedelta(seconds=fb_gap)
    return b, t


def _fb_published(conn, media_dir, n: int, ago: timedelta) -> None:
    """n položek zveřejněných na FB před dobou ago (pro limit FB za 24 h)."""
    from hlidac_reels import queue
    at = datetime.now(timezone.utc) - ago
    for _ in range(n):
        rid = _add(conn, media_dir, next(_set_seq) + 1000)
        assert queue.transition(conn, rid, "queued", "published", sent_at=at, published_at=at,
                                fb_video_id=f"F{rid}", ig_media_id=f"I{rid}")


@pg
def test_autopilot_strop_fb_za_24h(conn, api, meta, media_dir):
    from hlidac_reels.bot import FB_DAILY_CAP
    assert FB_DAILY_CAP == 25
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    _fb_published(conn, media_dir, 25, timedelta(hours=23))
    _fb_published(conn, media_dir, 3, timedelta(hours=25))  # mimo okno 24 h se nepočítá
    ids = _autopilot_set(conn, media_dir, 41, n=1)
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "approved" and meta.calls["ig_create"] == 0


@pg
def test_autopilot_pod_stropem_zverejni(conn, api, meta, media_dir):
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    _fb_published(conn, media_dir, 24, timedelta(hours=23))
    ids = _autopilot_set(conn, media_dir, 42, n=1)
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "published"


@pg
def test_autopilot_rozestup_fb_5_minut(conn, api, meta, media_dir):
    from hlidac_reels.bot import FB_MIN_GAP
    assert FB_MIN_GAP == timedelta(minutes=5)
    bot, t = _autopilot_bot(conn, api, meta, media_dir, fb_gap=300)
    _fb_published(conn, media_dir, 1, timedelta(minutes=4))
    ids = _autopilot_set(conn, media_dir, 43, n=1)
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "approved"
    with conn.cursor() as cur:  # poslední FB je teď 6 minut starý
        cur.execute("UPDATE reel_queue SET published_at = now() - interval '6 minutes' WHERE fb_video_id IS NOT NULL")
    conn.commit()
    t[0] += 50
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "published"


@pg
def test_autopilot_limit_meta_odlozi_fb_a_dopublikuje(conn, api, meta, media_dir):
    from hlidac_reels import queue
    from hlidac_reels.bot import FB_LIMIT_KEY
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 44, n=2)
    meta.fail["fb_upload_reel"] = MetaError("Abychom komunitu chránili před spamem…", status=400, code=368)
    bot.maybe_autopublish()
    r = _get(conn, ids[0])
    assert r.status == "failed" and r.ig_media_id and not r.fb_video_id
    assert r.error.startswith("Facebook: limit Meta (kód 368)")
    assert "Facebook odložen" in api.texts()[-1] and "selhalo" not in api.texts()[-1]
    assert queue.get_state(conn, FB_LIMIT_KEY) is not None
    # během blokace se nezveřejní nic dalšího
    t[0] += 50
    bot.maybe_autopublish()
    assert _get(conn, ids[1]).status == "approved" and meta.calls["ig_create"] == 1
    # blokace vypršela: nejdřív se dopublikuje odložený FB (bez nového IG), pak další položka
    del meta.fail["fb_upload_reel"]
    queue.set_state(conn, FB_LIMIT_KEY, (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())
    t[0] += 50
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "published" and meta.calls["ig_create"] == 1
    assert _get(conn, ids[1]).status == "approved"
    t[0] += 50
    bot.maybe_autopublish()
    assert _get(conn, ids[1]).status == "published"


@pg
def test_autopilot_publikuje_a_hlasi_odkazy(conn, api, meta, media_dir):
    from hlidac_reels import queue
    th = FakeThreads(media_dir)
    bot, t = _autopilot_bot(conn, api, meta, media_dir, threads=th)
    ids = _autopilot_set(conn, media_dir, 7, focus_pn=[2376])
    queue.set_state(conn, "autopilot_skipped:7",
                    json.dumps([{"n": 3, "format": "pn", "errors": ["render selhal"]}]))
    bot.maybe_autopublish()
    r = _get(conn, ids[0])
    assert r.status == "published"
    done = [x for x in api.texts() if x.startswith("Autopilot zveřejnil")]
    assert done == [f"Autopilot zveřejnil #{ids[0]} (PN 2376, tisk 300, varianta vysledek): "
                    f"FB https://www.facebook.com/reel/V1 · IG https://www.instagram.com/reel/M1/ · "
                    f"Threads {TH_LINK}"]
    # video zveřejněné autopilotem přijde do chatu; hlášení s odkazy a Na X je odpověď na něj
    (video,) = api.sent("sendVideo")
    assert f"Autopilot zveřejnil #{ids[0]} (PN 2376, tisk 300)" in video["_multipart"]
    report = next(b for b in api.sent() if b["text"].startswith("Autopilot zveřejnil"))
    assert report["reply_parameters"]["message_id"] == api.next_id - 1
    assert _buttons(report) == [f"x:{ids[0]}"]
    # nevzniklá varianta se ohlásí až po poslední položce sady
    assert not any("nevznikla" in x for x in api.texts())
    t[0] += 50
    bot.maybe_autopublish()
    assert _get(conn, ids[1]).status == "published"
    assert f"#{ids[1]} (PN 2376, tisk 300, varianta v2)" in api.texts()[-2]
    assert api.texts()[-1] == "Varianta 3 (pn) nevznikla: render selhal"
    assert queue.get_state(conn, "autopilot_skipped:7") is None
    # už není co zveřejnit: nic dalšího
    n = len(api.calls)
    t[0] += 50
    bot.maybe_autopublish()
    assert len(api.calls) == n
    assert meta.calls["fb_upload_reel"] == 2


@pg
def test_autopilot_done_bez_chybejicich_odkazu(conn, media_dir):
    import dataclasses
    from hlidac_reels.messages import autopilot_done
    r = dataclasses.replace(_get(conn, _add(conn, media_dir, ct=300)), format="v2", fb_permalink="https://fb/x",
                            ig_permalink=None, threads_permalink="")
    assert autopilot_done(r, None) == f"Autopilot zveřejnil #{r.id} (tisk 300, varianta v2): FB https://fb/x"


@pg
def test_autopilot_chyba_publikace_pokracuje(conn, api, meta, media_dir):
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 8)
    meta.fail["ig_create"] = MetaError("(#2) služba nedostupná", status=500)
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "failed"
    last = api.sent()[-1]
    assert "služba nedostupná" in last["text"] and _buttons(last) == [f"retry:{ids[0]}"]
    assert _get(conn, ids[1]).status == "approved"
    del meta.fail["ig_create"]
    t[0] += 50
    bot.maybe_autopublish()
    assert _get(conn, ids[1]).status == "published"
    assert _get(conn, ids[0]).status == "failed"
    assert api.texts()[-1].startswith(f"Autopilot zveřejnil #{ids[1]}")


@pg
def test_autopilot_restart_publishing(conn, api, meta, media_dir, monkeypatch):
    from hlidac_reels import publish, queue
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 9, n=1)
    assert queue.transition(conn, ids[0], "approved", "publishing")
    bot.start()
    assert _get(conn, ids[0]).status == "unknown"
    assert any(f"retry:{ids[0]}" in _buttons(b) for b in api.sent())
    called = []
    monkeypatch.setattr(publish, "run", lambda *a, **k: called.append(a))
    bot.maybe_autopublish()
    assert called == [] and sum(meta.calls.values()) == 0
    assert _get(conn, ids[0]).status == "unknown"


@pg
def test_autopilot_po_jedne_za_cyklus(conn, api, meta, media_dir):
    from hlidac_reels.bot import SEND_INTERVAL
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 10, n=3)
    bot.maybe_autopublish()
    bot.maybe_autopublish()
    assert [_get(conn, i).status for i in ids] == ["published", "approved", "approved"]
    t[0] += SEND_INTERVAL - 1
    bot.maybe_autopublish()
    assert _get(conn, ids[1]).status == "approved"
    t[0] += 1
    bot.maybe_autopublish()
    assert [_get(conn, i).status for i in ids] == ["published", "published", "approved"]


@pg
def test_start_nechá_approved_autopilota(conn, api, meta, media_dir):
    from hlidac_reels import queue
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 11, n=1)
    manual = _add(conn, media_dir, 77)
    assert queue.transition(conn, manual, "queued", "pending")
    assert queue.transition(conn, manual, "pending", "approved")
    bot.start()
    assert _get(conn, ids[0]).status == "approved"
    assert _get(conn, manual).status == "failed"
    assert sum(meta.calls.values()) == 0
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "published"


@pg
def test_next_autopilot_nejstarsi(conn, media_dir):
    from hlidac_reels import queue
    assert queue.next_autopilot(conn) is None
    plain = _add(conn, media_dir, 88)
    assert queue.transition(conn, plain, "queued", "pending")
    assert queue.transition(conn, plain, "pending", "approved")
    assert queue.next_autopilot(conn) is None
    ids = _autopilot_set(conn, media_dir, 13)
    assert queue.next_autopilot(conn).id == ids[0]


@pg
def test_fronta_autopilot_ceka_na_zverejneni(conn, api, meta, media_dir):
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 12, n=1)
    bot.handle(_msg("/fronta"))
    (text,) = api.texts()
    assert "Čeká na tebe" not in text
    assert "Hotové, čekají na odeslání (1)\n#12 tisk 300 · varianta 1 · čeká na automatické zveřejnění" in text


@pg
def test_ingest_ulozi_nevznikle_varianty_autopilota(bot, conn, media_dir, monkeypatch):
    from hlidac_reels import inbox, queue
    from hlidac_reels.inbox import IngestResult
    skipped = [{"n": 2, "format": "pn", "errors": ["a", "b"]}]
    monkeypatch.setattr(inbox, "ingest_all", lambda c, i, m, autopilot_on: [
        IngestResult(5, [1], ok=True, autopilot=True, skipped=skipped),
        IngestResult(6, [2], ok=True, autopilot=False, skipped=skipped)])
    monkeypatch.setattr(bot, "_safe_send_next", lambda: None)
    bot.inbox_dir = str(media_dir / "inbox")
    bot._ingest()
    assert json.loads(queue.get_state(conn, "autopilot_skipped:5")) == skipped
    assert queue.get_state(conn, "autopilot_skipped:6") is None


@pg
def test_ingest_hlasi_prvni_video_noveho_formatu(bot, api, media_dir, monkeypatch):
    # rozhodnutí 6: sada autopilota s prvním videem nového formátu šla ke schválení; druh dokumentu s příznakem
    from hlidac_reels import inbox
    from hlidac_reels.inbox import IngestResult
    monkeypatch.setattr(inbox, "ingest_all", lambda c, i, m, autopilot_on: [
        IngestResult(7, [1], ok=True, first_format_hold="predpo", formats=["predpo"]),
        IngestResult(8, [2], ok=True, kind_held=True, kind_hold="stopa", formats=["stopa"]),
        IngestResult(9, [3], ok=True, kind_held=True, kind_hold="oprava", formats=["pribeh"]),
        IngestResult(10, [], ok=False, first_format_hold="priklad"),
        IngestResult(11, [4], ok=True, first_style_hold="podpis", formats=["predpo"])])
    monkeypatch.setattr(bot, "_safe_send_next", lambda: None)
    bot.inbox_dir = str(media_dir / "inbox")
    bot._ingest()
    assert api.texts() == [
        "🆕 Sada #7: první video formátu „co by se změnilo“, autopilot ho nezveřejnil. Jde ke schválení.",
        "⚠️ Sada #8: autopilot nezveřejnil, dokument je legislativní stopa. Jde ke schválení.\n"
        "🆕 NOVÝ FORMÁT: legislativní stopa",
        "⚠️ Sada #9: autopilot nezveřejnil, dokument je oprava / nové znění. Jde ke schválení.",
        "🆕 Sada #11: první video stylu „podpis“, autopilot ho nezveřejnil. Jde ke schválení."]


def test_texty_nevzniklych_variant():
    from hlidac_reels.messages import autopilot_skipped
    assert autopilot_skipped([{"n": 2, "format": "pn", "errors": ["a", "b"]},
                              {"n": 1, "errors": []}]) == ("Varianta 2 (pn) nevznikla: a; b\n"
                                                          "Varianta 1 nevznikla: důvod neuveden")
    assert autopilot_skipped([]) == ""


@pg
def test_smycka_vola_autopublish_po_ingestu(conn, api, meta, media_dir, monkeypatch):
    bot = _make_bot(conn, api, meta, media_dir)
    order = []
    for name in ("maybe_send_next", "maybe_ingest", "maybe_autopublish", "maybe_events"):
        monkeypatch.setattr(bot, name, lambda n=name: order.append(n))

    class Stop(Exception):
        pass

    def stop():
        raise Stop

    monkeypatch.setattr(bot, "start", lambda: None)
    monkeypatch.setattr(bot, "maybe_fresh", stop)
    monkeypatch.setattr(bot, "_db_lost", lambda e: isinstance(e, Stop))
    with pytest.raises(SystemExit):
        bot.loop(sleep=lambda s: None)
    assert order == ["maybe_send_next", "maybe_ingest", "maybe_autopublish", "maybe_events"]


@pg
def test_autopilot_nevznikle_hlaseni_zkusi_znovu(conn, api, meta, media_dir):
    from hlidac_reels import queue
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 14, n=1)
    queue.set_state(conn, "autopilot_skipped:14", json.dumps([{"n": 2, "format": "pn", "errors": ["x"]}]))
    api.fail["sendMessage"] = httpx.ConnectError("down")
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "published"
    assert queue.get_state(conn, "autopilot_skipped:14") is not None
    del api.fail["sendMessage"]
    t[0] += 50
    bot.maybe_autopublish()
    assert api.texts() == ["Varianta 2 (pn) nevznikla: x"]
    assert queue.get_state(conn, "autopilot_skipped:14") is None


@pg
def test_autopilot_vypnuty_nezverejni_nic(conn, api, meta, media_dir):
    from hlidac_reels import queue
    from hlidac_reels.bot import AUTOPILOT_KEY
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 15, n=1)
    queue.set_state(conn, AUTOPILOT_KEY, "0")
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "approved"
    assert sum(meta.calls.values()) == 0 and api.calls == []


@pg
def test_autopilot_off_vrati_sadu_ke_schvaleni(conn, api, meta, media_dir):
    from hlidac_reels import queue
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 16)
    queue.set_state(conn, "autopilot_skipped:16", json.dumps([{"n": 3, "format": "pn", "errors": ["x"]}]))
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "published"
    api.calls.clear()
    bot.handle(_msg("/autopilot off"))
    r = _get(conn, ids[1])
    assert r.autopilot is False and r.decided_at is None
    off = api.texts()[0]
    assert off.startswith("Autopilot vypnut: sady jdou ke schválení. Dosud nezveřejněná videa autopilota (1) "
                          "půjdou ke schválení.")
    assert "Varianta 3 (pn) nevznikla: x" in off
    assert queue.get_state(conn, "autopilot_skipped:16") is None
    # běžná cesta ke schválení: sada (zbylá varianta) odešla do Telegramu hned po odpovědi
    assert _get(conn, ids[1]).status == "pending"
    assert any(f"pick:{ids[1]}" in _buttons(b) for b in api.sent())
    t[0] += 50
    bot.maybe_autopublish()
    assert _get(conn, ids[1]).status == "pending"
    assert meta.calls["fb_upload_reel"] == 1
    # ani znovu zapnutý autopilot ji nezveřejní (už není autopilot)
    bot.handle(_msg("/autopilot on"))
    t[0] += 50
    bot.maybe_autopublish()
    assert meta.calls["fb_upload_reel"] == 1


@pg
def test_autopilot_off_nesahne_na_publishing(conn, api, meta, media_dir):
    from hlidac_reels import queue
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 17, n=1)
    assert queue.transition(conn, ids[0], "approved", "publishing")
    bot.handle(_msg("/autopilot off"))
    r = _get(conn, ids[0])
    assert r.status == "publishing" and r.autopilot is True
    assert api.texts()[-1] == "Autopilot vypnut: sady jdou ke schválení."


@pg
def test_autopilot_vadny_klic_nevznikle_smazan(conn, api, meta, media_dir):
    from hlidac_reels import queue
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    _autopilot_set(conn, media_dir, 18, n=1)
    queue.set_state(conn, "autopilot_skipped:abc", "[]")
    bot.maybe_autopublish()
    assert queue.get_state(conn, "autopilot_skipped:abc") is None


@pg
def test_denni_souhrn_obsahuje_frontu(bot, conn, api, media_dir, monkeypatch):
    from hlidac_reels import hlidani, queue
    ids = _add_set(conn, media_dir, 5)
    for i in ids:
        queue.transition(conn, i, "queued", "withdrawn", decided_at=bot.now())
    monkeypatch.setattr(hlidani, "summary_due", lambda c, now: "2026-11-24")
    monkeypatch.setattr(hlidani, "summary_text", lambda c, now: "Stav dat")
    bot._daily_summary()
    text = api.texts()[-1]
    assert text.startswith("Stav dat") and "Sada #5 stažena: nález už není mezi hlavními" in text


@pg
def test_neodeslana_zprava_o_vyprseni_do_logu(bot, conn, api, media_dir, caplog):
    ids = _add_set(conn, media_dir, 1)
    bot.send_next()
    api.fail["sendMessage"] = httpx.Response(500, json={"ok": False, "description": "down"})
    _later(bot, days=8)
    with caplog.at_level(logging.WARNING):
        bot.maybe_fresh()
    assert {_get(conn, i).status for i in ids} == {"expired"}
    assert "zpráva o vypršení" in caplog.text


# --- Task 6 (F1): výjimka publikace, uvízlé položky za běhu, jediná instance ----

@pg
def test_publish_vyjimka_na_unknown(bot, conn, api, meta, media_dir, monkeypatch):
    from hlidac_reels import publish, queue

    def boom(c, m, reel_id, **kw):
        assert queue.transition(c, reel_id, "approved", "publishing")
        raise RuntimeError(f"spadlo s tokenem {TOKEN}")

    monkeypatch.setattr(publish, "run", boom)
    rid = _add(conn, media_dir)
    bot.send_next()
    api.calls.clear()
    bot.handle(_cb(f"ok:{rid}"))
    r = _get(conn, rid)
    assert r.status == "unknown"
    assert "RuntimeError" in r.error and "spadlo" in r.error and TOKEN not in r.error
    msg = [b for b in api.sent() if f"retry:{rid}" in _buttons(b)]
    assert len(msg) == 1 and "nejistý" in msg[0]["text"] and TOKEN not in msg[0]["text"]

    # výjimka ještě před začátkem publikace (položka zůstala approved) skončí stejně
    monkeypatch.setattr(publish, "run", lambda *a, **k: (_ for _ in ()).throw(ValueError("x")))
    rid2 = _add(conn, media_dir, 2)
    bot.send_next()
    bot.handle(_cb(f"ok:{rid2}"))
    assert _get(conn, rid2).status == "unknown"
    assert any(f"retry:{rid2}" in _buttons(b) for b in api.sent())


@pg
def test_publish_vyjimka_autopilot(conn, api, meta, media_dir, monkeypatch):
    from hlidac_reels import publish
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 21, n=1)
    monkeypatch.setattr(publish, "run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("síť")))
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "unknown"
    assert any(f"retry:{ids[0]}" in _buttons(b) for b in api.sent())


@pg
def test_uvizle_publishing_za_behu(conn, api, meta, media_dir):
    from datetime import datetime, timedelta, timezone
    from hlidac_reels import queue
    from hlidac_reels.bot import SEND_INTERVAL
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    old = datetime.now(timezone.utc) - timedelta(minutes=20)
    new = datetime.now(timezone.utc)
    pub_old = _add(conn, media_dir, 1)
    queue.transition(conn, pub_old, "queued", "publishing", decided_at=old)
    pub_new = _add(conn, media_dir, 2)
    queue.transition(conn, pub_new, "queued", "publishing", decided_at=new)
    appr_old = _add(conn, media_dir, 3)
    queue.transition(conn, appr_old, "queued", "approved", decided_at=old)
    appr_new = _add(conn, media_dir, 4)
    queue.transition(conn, appr_new, "queued", "approved", decided_at=new)
    auto = _autopilot_set(conn, media_dir, 22, n=1)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_queue SET decided_at=%s WHERE id=%s", (old, auto[0]))
    conn.commit()
    bot.maybe_send_next()
    assert _get(conn, pub_old).status == "unknown"
    assert _get(conn, pub_new).status == "publishing"
    r = _get(conn, appr_old)
    assert r.status == "failed" and r.error == "přerušeno před zveřejněním"
    assert _get(conn, appr_new).status == "approved"
    # approved autopilota zveřejní maybe_autopublish, ne převod na failed
    assert _get(conn, auto[0]).status == "approved"
    for rid in (pub_old, appr_old):
        assert len([b for b in api.sent() if f"retry:{rid}" in _buttons(b)]) == 1
    assert sum(meta.calls.values()) == 0
    # další cyklus už nic znovu neohlásí
    t[0] += SEND_INTERVAL
    bot.maybe_send_next()
    for rid in (pub_old, appr_old):
        assert len([b for b in api.sent() if f"retry:{rid}" in _buttons(b)]) == 1


@pg
def test_druha_instance_skonci(bot, conn, api, meta, media_dir):
    from hlidac_reels import db
    from hlidac_reels.bot import Bot
    from hlidac_reels.telegram import Telegram
    bot.start()
    api2 = FakeTelegramApi()
    c2 = db.connect()
    try:
        tg2 = Telegram(TOKEN, client=httpx.Client(transport=httpx.MockTransport(api2)))
        bot2 = Bot(c2, tg2, meta, CHAT, str(media_dir), PUBLIC_BASE)
        with pytest.raises(SystemExit) as e:
            bot2.start()
        assert e.value.code == 0
        assert api2.calls == []
        # opakovaný start téže instance zámek znovu získá
        bot.start()
    finally:
        c2.close()


# --- /fronta jako přehled (Task 7) -------------------------------------------

def _fronta_resend(bot, api) -> None:
    """/fronta a pod přehledem tlačítko Poslat tlačítka znovu (resend:0); zaznamenaná volání jsou jen z obnovy."""
    bot.handle(_msg("/fronta"))
    api.calls.clear()
    bot.handle(_cb("resend:0"))


def _sections(text: str) -> list[str]:
    """Nadpisy sekcí přehledu (první řádek každého bloku kromě stavu PC)."""
    return [b.splitlines()[0] for b in text.split("\n\n") if not b.startswith("PC")]


@pg
def test_fronta_prehled_sekce(bot, conn, api, media_dir):
    from hlidac_reels import jobs, queue
    # Čeká na tebe: nedotčená sada v Telegramu
    mine = _add_set(conn, media_dir, 7)
    bot.send_next()
    # Hotové, čekají na odeslání: samostatné video ve frontě
    ready = _add(conn, media_dir, 1, ct=174)
    # Problémy: sada, kterou nejde doručit
    held = _add_set(conn, media_dir, 9, n=2, source="manual", ct=311)
    for i in held:
        queue.transition(conn, i, "queued", "held", send_attempts=5, send_error="Telegram timeout")
    # Generuje se + Ve frontě zadání
    gen = jobs.add(conn, source="manual", ct=300, focus_pn=[2377])
    waiting = jobs.add(conn, source="manual", ct=90)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='claimed', claimed_at=now() WHERE id=%s", (gen,))
    conn.commit()
    api.calls.clear()
    bot.handle(_msg("/fronta"))
    (msg,) = api.sent()
    text = msg["text"]
    assert _sections(text) == ["Čeká na tebe (1)", "Hotové, čekají na odeslání (1)", "Generuje se",
                               "Ve frontě zadání (1)", "Problémy (1)"]
    assert "#7 tisk 221 · nedotčená" in text
    assert f"#{ready} tisk 174 · na řadě" in text
    assert f"#{gen} PN 2377 · generuje se" in text
    assert f"#{waiting} tisk 90 · 1. v pořadí" in text
    assert "#9 tisk 311 · nejde doručit (Telegram timeout, 5×) · Zkusit znovu / Zahodit" in text
    assert text.splitlines()[-1].startswith("PC ")
    assert _buttons(msg) == ["resend:0"]
    # prázdná sekce se vynechá
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='done' WHERE id=%s", (gen,))
    conn.commit()
    api.calls.clear()
    bot.handle(_msg("/fronta"))
    assert "Generuje se" not in _sections(api.texts()[0])


@pg
def test_fronta_neposila_tlacitka_sama(bot, conn, api, media_dir):
    p = _add(conn, media_dir, 1)
    bot.send_next()
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    api.calls.clear()
    bot.handle(_msg("/fronta"))
    assert len(api.sent()) == 1 and _buttons(api.sent()[0]) == ["resend:0"]
    assert "editMessageReplyMarkup" not in api.methods()
    api.calls.clear()
    bot.handle(_cb("resend:0"))
    btns = [_buttons(b) for b in api.sent() if _buttons(b)]
    assert [f"ok:{p}", f"edit:{p}", f"no:{p}"] in btns
    assert [f"pick:{i}" for i in ids] + ["doneset:7"] in btns
    assert "answerCallbackQuery" in api.methods()


@pg
def test_fronta_ceka_na_tebe_radky(bot, conn, api, media_dir):
    """Každý řádek říká, na co položka čeká: zbývá varianta, vybraná čeká na schválení, samostatné video."""
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    solo = _add(conn, media_dir, 1)
    bot.send_next()
    api.calls.clear()
    bot.handle(_msg("/fronta"))
    text = api.texts()[0]
    assert "Čeká na tebe (3)" in text
    assert "#7 tisk 221 · vybraná varianta 2 čeká na schválení" in text
    assert "#7 tisk 221 · zbývají varianty 1, 3" in text and "Hotovo?" in text
    assert f"#{solo} tisk 221 · čeká na schválení" in text


@pg
def test_fronta_automaticka_ceka_na_limit(bot, conn, api, media_dir, monkeypatch):
    from hlidac_reels import bot as bot_mod
    monkeypatch.setattr(bot_mod, "SETS_PER_DAY", 1)
    first = _add_set(conn, media_dir, 7)
    bot.send_next()
    bot.handle(_cb(f"pick:{first[0]}", msg_id=_set_msg_id(conn, first[0])))
    _add_set(conn, media_dir, 8, ct=174)
    api.calls.clear()
    bot.handle(_msg("/fronta"))
    text = api.texts()[0]
    assert "#8 tisk 174 (automatická) · čeká: denní limit 1/1 · /dalsi" in text


@pg
def test_fronta_odlozene_po_chybe(bot, conn, api, media_dir):
    """Jednotka odložená po chybě odeslání: řádek řekne, do kdy (Europe/Prague) a kolikátý pokus."""
    from datetime import datetime, timezone
    from hlidac_reels import queue
    rid = _add(conn, media_dir, 1)
    queue.defer_send(conn, rid, "timeout", datetime(2026, 11, 24, 13, 0, tzinfo=timezone.utc))
    bot.now = lambda: datetime(2026, 11, 24, 13, 0, 30, tzinfo=timezone.utc)
    bot.handle(_msg("/fronta"))
    assert f"#{rid} tisk 221 · odloženo do 14:01 (chyba odeslání, pokus 1)" in api.texts()[0]


# --- závěrečná revize F1: R3 u autopilota, pořadí připomínky, nečekaná chyba odeslání ----------

@pg
def test_autopilot_a_fronta_jedna_jednotka_za_cyklus(conn, api, meta, media_dir):
    """R3: zveřejnění autopilota v témže cyklu nepošle další jednotku navíc."""
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    auto = _autopilot_set(conn, media_dir, 20, n=1)
    a = _add_set(conn, media_dir, 21, n=2, source="manual")
    b = _add_set(conn, media_dir, 22, n=2, source="manual")
    api.calls.clear()
    # jeden cyklus smyčky se stojícími hodinami
    bot.maybe_send_next()
    bot.maybe_autopublish()
    assert _get(conn, auto[0]).status == "published"
    assert len(_set_offers(api)) == 1
    sent_sets = {s for s in (20, 21, 22) for v in api.sent("sendVideo") if f"#{s} ·" in v["_multipart"]}
    assert sent_sets == {21}
    assert _statuses(conn, a) == ["pending", "pending"]
    assert _statuses(conn, b) == ["queued", "queued"]
    # další jednotka až v dalším cyklu
    from hlidac_reels.bot import SEND_INTERVAL
    t[0] += SEND_INTERVAL
    bot.maybe_send_next()
    assert _statuses(conn, b) == ["pending", "pending"]


@pg
def test_zbyva_prijde_hned_po_schvaleni_pred_dalsi_sadou(bot, conn, api, meta, media_dir):
    """Připomínka zbylé varianty přijde hned po zveřejnění, ne pod videi jiné sady."""
    ids = _add_set(conn, media_dir, 6, n=2, source="manual")
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    other = _add_set(conn, media_dir, 8, n=2, source="manual")
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    api.calls.clear()
    bot.handle(_cb(f"ok:{ids[1]}"))
    assert _get(conn, ids[1]).status == "published"
    sends = [(m, b) for m, b in api.calls if m in ("sendMessage", "sendVideo")]
    texts = [b.get("text", "") for _, b in sends]
    assert texts[0].startswith("Zveřejňuji #")
    assert "https://www.facebook.com/reel/V1" in texts[1]
    # hned po výsledku publikace připomínka téže sady, žádné video jiné sady mezi tím
    assert sends[2][0] == "sendMessage" and "Sada #6: zbývá varianta 1" in texts[2]
    # tlačítko pak frontu posune jako ostatní rozhodnutí
    assert any(m == "sendVideo" and "#8 ·" in b["_multipart"] for m, b in sends[3:])
    assert _statuses(conn, other) == ["pending", "pending"]


@pg
def test_necekana_chyba_odeslani_odlozi_jednotku(bot, conn, api, media_dir, monkeypatch):
    """Výjimka mimo TelegramError (vadná data) jednotku odloží, fronta jde dál."""
    from hlidac_reels import queue
    a = _add_set(conn, media_dir, 30, n=2, source="manual")
    b = _add_set(conn, media_dir, 31, n=2, source="manual")
    orig = bot._send_set

    def broken(set_id):
        if set_id == 30:
            raise ValueError("vadná data sady")
        return orig(set_id)

    monkeypatch.setattr(bot, "_send_set", broken)
    bot.send_next()
    ra = _get(conn, a[0])
    assert ra.status == "queued" and ra.send_attempts == 1 and ra.next_send_at is not None
    assert "ValueError" in (ra.send_error or "")
    assert _statuses(conn, b) == ["queued", "queued"]
    # další cyklus: odložená A nepřekáží, odejde B
    bot.send_next()
    assert _statuses(conn, b) == ["pending", "pending"]
    assert _get(conn, a[0]).status == "queued"
    assert queue.get(conn, a[1]).send_attempts == 1


# --- F3: selhání a stav PC z událostí (Task 9) -----------------------------------

def _failed_job(conn, source: str = "manual", ct: int = 221, error: str = "obsah neprošel kontrolou",
                event: bool = True) -> int:
    """Úloha ve stavu failed; event=True zapíše i událost jako server (ReelJobs::failedEvent)."""
    from hlidac_reels import events, jobs
    j = jobs.add(conn, source=source, ct=ct)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='failed', error=%s, fail_kind='content', finished_at=now() "
                    "WHERE id=%s", (error, j))
    conn.commit()
    if event:
        events.add(conn, "failed", job_id=j,
                   detail={"kind": "content", "error": error, "attempts": 1, "env_retries": 0, "stage": "kontrola"},
                   urgency=events.SUMMARY if source == "fresh" else events.URGENT, dedupe=f"failed:{j}")
    return j


def _notified_at(conn, job_id: int):
    with conn.cursor() as cur:
        cur.execute("SELECT notified_at FROM reel_jobs WHERE id=%s", (job_id,))
        value = cur.fetchone()[0]
    conn.commit()
    return value


def _event_clock(bot):
    """Hodiny smyčky bota; tick() je posune o víc než EVENTS_INTERVAL."""
    t = [1000.0]
    bot.clock = lambda: t[0]

    def tick():
        t[0] += 61
    return tick


def test_texty_udalosti():
    from hlidac_reels import messages as m
    assert m.failed_text(12, "tisk 221", "x" * 400) == "Zadání #12 (tisk 221) se nepodařilo: " + "x" * 300
    assert m.failed_buttons(12) == [("Zkusit znovu", "jobretry:12"), ("Zahodit", "jobcancel:12")]
    head = "PC s generátorem je pozastavené: "
    tail = ". Zadání ve frontě počkají."
    assert m.worker_paused_text("limit", None, "15:00") == head + "vyčerpaný limit předplatného (do 15:00)" + tail
    assert m.worker_paused_text("login", None, None) == head + "Claude Code není přihlášený" + tail
    assert m.worker_paused_text("mcp", "", None) == head + "nefunguje MCP server" + tail
    assert m.worker_paused_text("nastroje", "ffmpeg", None) == head + "chybí nástroje (ffmpeg)" + tail
    assert m.worker_paused_text("env", "y" * 300, "9:05") == head + f"chyba prostředí ({'y' * 200}) (do 9:05)" + tail
    assert m.WORKER_RESUMED == "PC s generátorem zase generuje."
    assert m.silent_text(12, "tisk 221", "14:02") == "PC neodpovídá od 14:02, zadání #12 (tisk 221) počká."
    assert m.outage_text(4, [12, 15], True) == ("Během výpadku: hotové sady: 4; nepovedená zadání: #12, #15; "
                                                "PC se pozastavilo. /fronta")
    assert m.outage_text(0, [], True) == "Během výpadku: PC se pozastavilo. /fronta"
    assert m.outage_text(0, [], False) == ""
    assert m.outage_buttons(list(range(1, 8))) == [(f"Zkusit znovu #{i}", f"jobretry:{i}") for i in range(1, 6)]
    assert m.summary_event_line("failed", 7, "tisk 90", "z" * 300) == (
        "Zadání #7 (tisk 90, automatické) se nepodařilo: " + "z" * 200)
    assert m.summary_event_line("expired", 8, "tisk 91", "") == "Zadání #8 (tisk 91) vypršelo: 7 dní ve frontě"
    assert m.summary_event_line("done", 9, "tisk 92", "") is None


@pg
def test_selhani_z_udalosti_s_tlacitky(bot, conn, api):
    from hlidac_reels import events
    tick = _event_clock(bot)
    j = _failed_job(conn)
    bot.maybe_events()
    (body,) = api.sent()
    assert body["text"] == f"Zadání #{j} (tisk 221) se nepodařilo: obsah neprošel kontrolou"
    assert _buttons(body) == [f"jobretry:{j}", f"jobcancel:{j}"]
    assert _notified_at(conn, j) is not None and events.unsent(conn, events.URGENT) == []
    tick()
    bot.maybe_events()
    assert len(api.sent()) == 1
    # Zkusit znovu: nová úloha s vlastní stavovou zprávou, zpráva o selhání přijde o tlačítka
    from hlidac_reels import jobs
    fail_msg = api.next_id
    bot.handle(_cb(f"jobretry:{j}", msg_id=fail_msg))
    (new,) = jobs.pending(conn)
    assert new.id != j and api.texts()[-1] == _accepted_text(conn, new.id, "tisk 221")
    assert api.sent("editMessageReplyMarkup")[-1]["message_id"] == fail_msg


@pg
def test_neodeslana_udalost_zastavi_pruchod(bot, conn, api, monkeypatch):
    from hlidac_reels import events
    tick = _event_clock(bot)
    a = _failed_job(conn, ct=221)
    b = _failed_job(conn, ct=222, error="druhá chyba")
    tried = []
    real_send = bot.tg.send_text

    def down(chat_id, text, *args, **kw):
        tried.append(text)
        raise httpx.ConnectError("down")
    monkeypatch.setattr(bot.tg, "send_text", down)
    bot.maybe_events()
    # první neodeslaná zpráva ukončí průchod: druhá se nezkouší, obě zůstanou neodeslané
    assert len(tried) == 1 and api.sent() == []
    assert _notified_at(conn, a) is None and _notified_at(conn, b) is None
    assert [e.job_id for e in events.unsent(conn, events.URGENT)] == [a, b]
    monkeypatch.setattr(bot.tg, "send_text", real_send)
    tick()
    bot.maybe_events()
    assert api.texts() == [f"Zadání #{a} (tisk 221) se nepodařilo: obsah neprošel kontrolou",
                           f"Zadání #{b} (tisk 222) se nepodařilo: druhá chyba"]
    assert _notified_at(conn, a) is not None and _notified_at(conn, b) is not None
    tick()
    bot.maybe_events()
    assert len(api.texts()) == 2


@pg
def test_udalost_pri_chybe_telegramu_zustane(bot, conn, api):
    from hlidac_reels import events
    tick = _event_clock(bot)
    j = _failed_job(conn)
    api.fail["sendMessage"] = httpx.ConnectError("down")
    bot.maybe_events()
    assert api.sent() == [] and _notified_at(conn, j) is None
    assert [e.job_id for e in events.unsent(conn, events.URGENT)] == [j]
    del api.fail["sendMessage"]
    tick()
    bot.maybe_events()
    assert api.texts() == [f"Zadání #{j} (tisk 221) se nepodařilo: obsah neprošel kontrolou"]
    assert _notified_at(conn, j) is not None
    tick()
    bot.maybe_events()
    assert len(api.texts()) == 1


@pg
def test_odmitnuta_udalost_nezastavi_dalsi(bot, conn, api, monkeypatch, caplog):
    # Telegram zprávu trvale odmítl (4xx mimo 429): událost se označí jako vyřízená, průchod pokračuje další
    from hlidac_reels import events
    from hlidac_reels.telegram import TelegramError
    tick = _event_clock(bot)
    a = _failed_job(conn, ct=221)
    b = _failed_job(conn, ct=222, error="druhá chyba")
    real_send = bot.tg.send_text
    tried: list[str] = []

    def failing(*errors):
        queue_ = list(errors)

        def send(chat_id, text, *args, **kw):
            tried.append(text)
            if queue_:
                raise queue_.pop(0)
            return real_send(chat_id, text, *args, **kw)
        return send

    # přechodná chyba (síť, 5xx, 429): nic neodejde ani se neoznačí, průchod skončí u první události
    for err in (httpx.ConnectError("down"), TelegramError("sendMessage: ConnectError"),
                TelegramError("sendMessage: HTTP 502: Bad Gateway", status=502),
                TelegramError("sendMessage: HTTP 429: Too Many Requests", status=429)):
        tried.clear()
        monkeypatch.setattr(bot.tg, "send_text", failing(err))
        tick()
        bot.maybe_events()
        assert len(tried) == 1 and api.sent() == [], err
        assert [e.job_id for e in events.unsent(conn, events.URGENT)] == [a, b]
        assert _notified_at(conn, a) is None and _notified_at(conn, b) is None
    # odmítnutí první zprávy: označí se (i notified_at úlohy), druhá odejde ve stejném průchodu
    tried.clear()
    monkeypatch.setattr(bot.tg, "send_text", failing(
        TelegramError(f"sendMessage: HTTP 400: Bad Request: chat bot{TOKEN} nenalezen", status=400)))
    tick()
    with caplog.at_level(logging.INFO, logger="hlidac_reels.bot"):
        bot.maybe_events()
    assert len(tried) == 2
    assert api.texts() == [f"Zadání #{b} (tisk 222) se nepodařilo: druhá chyba"]
    assert events.unsent(conn, events.URGENT) == []
    assert _notified_at(conn, a) is not None and _notified_at(conn, b) is not None
    assert "Telegram odmítl" in caplog.text and TOKEN not in caplog.text
    tick()
    bot.maybe_events()
    assert len(tried) == 2  # nic dalšího se nezkouší


@pg
def test_adopce_selhani_z_inboxu(bot, conn, api):
    from hlidac_reels import events, inbox, jobs
    j = jobs.add(conn, source="manual", ct=221)
    inbox._fail_job(conn, j, "varianta 1: chybí video")
    bot.maybe_events()
    (body,) = api.sent()
    assert body["text"] == f"Zadání #{j} (tisk 221) se nepodařilo: varianta 1: chybí video"
    assert _buttons(body) == [f"jobretry:{j}", f"jobcancel:{j}"]
    assert _notified_at(conn, j) is not None
    assert [e.dedupe for e in events.for_job(conn, j)] == [f"failed:{j}"]


def _notify_old_bot(conn, *job_ids: int) -> None:
    """Selhání ohlásil starý bot (_notify_failed) během výměny kontejnerů: reel_jobs.notified_at je vyplněné."""
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET notified_at = now() - interval '1 minute' WHERE id = ANY(%s)",
                    (list(job_ids),))
    conn.commit()


@pg
def test_selhani_ohlasene_starym_botem(bot, conn, api, monkeypatch):
    from hlidac_reels import events, hlidani
    old = _failed_job(conn, ct=221)
    new = _failed_job(conn, ct=222, error="druhá chyba")
    auto = _failed_job(conn, source="fresh", ct=90, error="automatická chyba")
    _notify_old_bot(conn, old, auto)
    bot.maybe_events()
    # ohlášené selhání se jen označí, žádná druhá zpráva
    assert api.texts() == [f"Zadání #{new} (tisk 222) se nepodařilo: druhá chyba"]
    assert events.unsent(conn, events.URGENT) == []
    # denní souhrn: ohlášené automatické selhání bez řádku, událost se označí
    monkeypatch.setattr(hlidani, "summary_due", lambda c, now: "2026-11-25")
    monkeypatch.setattr(hlidani, "summary_text", lambda c, now: "Stav dat")
    bot._daily_summary()
    assert api.texts()[-1] == "Stav dat"
    assert events.unsent(conn, events.SUMMARY) == []


@pg
def test_selhani_ohlasene_starym_botem_po_vypadku(bot, conn, api):
    from hlidac_reels import events
    old = _failed_job(conn, ct=221)
    new = _failed_job(conn, ct=222)
    _notify_old_bot(conn, old)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_events SET at = now() - interval '7 hours'")
    conn.commit()
    bot.maybe_events()
    (body,) = api.sent()
    assert body["text"] == f"Během výpadku: nepovedená zadání: #{new}. /fronta"
    assert _buttons(body) == [f"jobretry:{new}"]
    assert events.unsent(conn, events.URGENT) == []


@pg
def test_slouceni_po_vypadku(bot, conn, api):
    from hlidac_reels import events
    j = _failed_job(conn)
    events.add(conn, "worker_paused", detail={"reason": "limit", "detail": None, "until_hm": "15:00"},
               urgency=events.URGENT)
    events.add(conn, "worker_resumed", urgency=events.URGENT)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_events SET at = now() - interval '7 hours' WHERE kind = 'failed'")
    conn.commit()
    # hotové sady: dvě v okně výpadku, jedna před ním se nepočítá
    for hours in (8, 5, 1):
        eid = events.add(conn, "done", job_id=900 + hours)
        with conn.cursor() as cur:
            cur.execute("UPDATE reel_events SET at = now() - make_interval(hours => %s) WHERE id = %s", (hours, eid))
        conn.commit()
    bot.maybe_events()
    (body,) = api.sent()
    assert body["text"].startswith("Během výpadku:") and "hotové sady: 2" in body["text"]
    assert body["text"] == f"Během výpadku: hotové sady: 2; nepovedená zadání: #{j}; PC se pozastavilo. /fronta"
    assert _buttons(body) == [f"jobretry:{j}"]
    assert events.unsent(conn, events.URGENT) == [] and _notified_at(conn, j) is not None


@pg
def test_slouceni_po_vypadku_pri_chybe_telegramu_zustane(bot, conn, api):
    from hlidac_reels import events
    tick = _event_clock(bot)
    _failed_job(conn)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_events SET at = now() - interval '7 hours'")
    conn.commit()
    api.fail["sendMessage"] = httpx.ConnectError("down")
    bot.maybe_events()
    assert len(events.unsent(conn, events.URGENT)) == 1
    del api.fail["sendMessage"]
    tick()
    bot.maybe_events()
    assert len(api.texts()) == 1 and api.texts()[0].startswith("Během výpadku:")
    assert events.unsent(conn, events.URGENT) == []


@pg
def test_automaticke_selhani_jen_v_souhrnu(bot, conn, api, monkeypatch):
    from hlidac_reels import events, hlidani, jobs
    j = _failed_job(conn, source="fresh", ct=90, error="žádná platná varianta")
    gone = jobs.add(conn, source="fresh", ct=91)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='expired', finished_at=now() WHERE id=%s", (gone,))
    conn.commit()
    events.add(conn, "expired", job_id=gone, urgency=events.SUMMARY, dedupe=f"expired:{gone}")
    bot.maybe_events()
    assert api.sent() == []
    monkeypatch.setattr(hlidani, "summary_due", lambda c, now: "2026-11-25")
    monkeypatch.setattr(hlidani, "summary_text", lambda c, now: "Stav dat")
    # souhrn neodešel: události zůstanou na další pokus
    api.fail["sendMessage"] = httpx.ConnectError("down")
    bot._daily_summary()
    assert len(events.unsent(conn, events.SUMMARY)) == 2 and _notified_at(conn, j) is None
    del api.fail["sendMessage"]
    bot._daily_summary()
    text = api.texts()[-1]
    assert text.startswith("Stav dat\n\nFronta Reels:\n")
    assert f"- Zadání #{j} (tisk 90, automatické) se nepodařilo: žádná platná varianta" in text
    assert f"- Zadání #{gone} (tisk 91) vypršelo: 7 dní ve frontě" in text
    assert events.unsent(conn, events.SUMMARY) == [] and _notified_at(conn, j) is not None


@pg
def test_pozastaveni_workeru_jedna_zprava(bot, conn, api):
    from hlidac_reels import events
    tick = _event_clock(bot)
    # naléhavá událost druhu bez textu se označí bez zprávy
    events.add(conn, "claimed", job_id=5, urgency=events.URGENT)
    events.add(conn, "worker_paused", detail={"reason": "limit", "detail": None, "until_hm": "15:00"},
               urgency=events.URGENT)
    bot.maybe_events()
    events.add(conn, "worker_resumed", urgency=events.URGENT)
    tick()
    bot.maybe_events()
    tick()
    bot.maybe_events()
    assert api.texts() == ["PC s generátorem je pozastavené: vyčerpaný limit předplatného (do 15:00). "
                           "Zadání ve frontě počkají.",
                           "PC s generátorem zase generuje."]
    assert events.unsent(conn, events.URGENT) == []


@pg
def test_pc_neodpovida(bot, conn, api):
    from hlidac_reels import events, jobs, queue
    tick = _event_clock(bot)
    j = jobs.add(conn, source="manual", ct=221)
    f = jobs.add(conn, source="fresh", ct=90)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='claimed', attempts=1, claim_token='t', "
                    "claimed_at='2026-11-24 12:00:00+00', stage='render', stage_at='2026-11-24 12:30:00+00', "
                    "lease_until=now() - interval '1 minute' WHERE id IN (%s, %s)", (j, f))
    conn.commit()
    # poslední známka života = nejpozdější z vydání, fáze a heartbeat workeru (14:45 v Praze)
    queue.set_state(conn, "worker_seen_at", "2026-11-24T13:45:00+00:00")
    bot.maybe_events()
    assert api.texts() == [f"PC neodpovídá od 14:45, zadání #{j} (tisk 221) počká."]
    tick()
    bot.maybe_events()
    assert len(api.texts()) == 1
    # automatická úloha: jen do historie, žádná zpráva
    (silent_f,) = [e for e in events.for_job(conn, f) if e.kind == "silent"]
    assert silent_f.urgency == events.HISTORY and silent_f.detail == {"since_hm": "14:45"}
    # nové vydání téže úlohy, které zase zmlkne: nová zpráva (dedupe silent:<id>:<čas vydání>)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET attempts=2, claimed_at='2026-11-24 14:50:00+00', "
                    "stage_at='2026-11-24 15:00:00+00' WHERE id=%s", (j,))
    conn.commit()
    tick()
    bot.maybe_events()
    assert api.texts()[-1] == f"PC neodpovídá od 16:00, zadání #{j} (tisk 221) počká."
    assert len(api.texts()) == 2


@pg
def test_pc_neodpovida_po_navratu_env(bot, conn, api):
    # návrat env/infra sníží attempts: další vydání má stejné číslo pokusu, ale jiný čas vydání = nová zpráva
    from hlidac_reels import jobs
    tick = _event_clock(bot)
    j = jobs.add(conn, source="manual", ct=221)

    def issue(claimed_at: str) -> None:
        with conn.cursor() as cur:
            cur.execute("UPDATE reel_jobs SET status='claimed', attempts=1, claim_token='t', claimed_at=%s, "
                        "lease_until=now() - interval '1 minute' WHERE id=%s", (claimed_at, j))
        conn.commit()

    issue("2026-11-24 12:00:00+00")
    bot.maybe_events()
    assert api.texts() == [f"PC neodpovídá od 13:00, zadání #{j} (tisk 221) počká."]
    # fail env (PC se ozvalo): zpět do fronty, pokus se vrací
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='queued', attempts=0, claim_token=NULL, claimed_at=NULL, "
                    "lease_until=NULL, fail_kind='env', env_retries=1 WHERE id=%s", (j,))
    conn.commit()
    tick()
    bot.maybe_events()
    assert len(api.texts()) == 1
    issue("2026-11-24 14:00:00+00")
    tick()
    bot.maybe_events()
    assert api.texts() == [f"PC neodpovídá od 13:00, zadání #{j} (tisk 221) počká.",
                           f"PC neodpovídá od 15:00, zadání #{j} (tisk 221) počká."]
    tick()
    bot.maybe_events()
    assert len(api.texts()) == 2


@pg
def test_udalosti_bez_tokenu(bot, conn, api):
    from hlidac_reels import events
    j = _failed_job(conn, error=f"HTTP 401 pro bot{TOKEN}/sendVideo")
    events.add(conn, "worker_paused", detail={"reason": "env", "detail": f"token {TOKEN}", "until_hm": None},
               urgency=events.URGENT)
    bot.maybe_events()
    texts = api.texts()
    assert texts == [f"Zadání #{j} (tisk 221) se nepodařilo: HTTP 401 pro bot***/sendVideo",
                     "PC s generátorem je pozastavené: chyba prostředí (token ***). Zadání ve frontě počkají."]
    assert all(TOKEN not in t for t in texts)


# --- F3: stavová zpráva zadání, Zrušit, Zkusit znovu, /zrus (Task 10) -------------

def test_texty_stavove_zpravy():
    from datetime import datetime, timezone
    from hlidac_reels import messages as m
    from hlidac_reels.events import Event
    at = datetime(2026, 11, 25, 13, 2, tzinfo=timezone.utc)

    def ev(event_kind, hm="14:02", **detail):
        return Event(1, at, event_kind, 12, None, None, detail, None, 0, None, hm)

    history = [ev("accepted", position=2, before=[11]), ev("claimed", "14:16", attempt=1),
               ev("stage", "14:16", stage="model", note=None), ev("stage", "14:24", stage="kontrola", note="v2"),
               ev("stage", "14:25", stage="oprava", note="varianta 2 přetéká"),
               ev("stage", "14:27", stage="render", note="2/3"), ev("stage", "14:29", stage="upload", note=None),
               ev("done", "14:31", variants=3, skipped=[])]
    assert m.job_status_text(12, "PN 2376, tisk 300", history) == (
        "Zadání #12 · PN 2376, tisk 300\n"
        "14:02 přijato, 2. ve frontě (před ním #11)\n"
        "14:16 generuje se\n"
        "14:16 model píše varianty\n"
        "14:24 kontrola\n"
        "14:25 oprava: varianta 2 přetéká\n"
        "14:27 render: 2/3\n"
        "14:29 nahrávání videí\n"
        "14:31 hotovo: 3 varianty")
    pc = "PC naposledy: 25. 11. 14:05"

    def lines(*evs):
        return m.job_status_text(5, "tisk 221", list(evs), pc).split("\n")[1:]

    assert lines(ev("accepted", position=1, before=[]), ev("claimed", "9:00", attempt=2),
                 ev("waiting", "9:01", reason="ai_title", next_hm="9:31"),
                 ev("requeued", "9:02", kind="env", error="e", next_hm="9:17", env_retries=1),
                 ev("requeued", "9:03", kind="infra", error="e", next_hm="9:18", env_retries=2),
                 ev("requeued", "9:04", kind="content", error="e", next_hm="9:04", env_retries=0),
                 ev("lease", "9:05", next_hm="9:15", attempts=1, stage="render"),
                 ev("silent", "9:06", since_hm="8:50"), ev("done", "9:07", variants=1, skipped=[{"n": 2}]),
                 ev("worker_paused", "9:08")) == [
        "14:02 přijato, 1. ve frontě", "9:00 generuje se (2. pokus)",
        "9:01 čeká na rozbor AI (další pokus 9:31)", "9:02 chyba prostředí, další pokus 9:17",
        "9:03 chyba sítě, další pokus 9:18", "9:04 chyba, další pokus 9:04",
        "9:05 PC nedokončilo vydání, další pokus 9:15", "9:06 PC neodpovídá", "9:07 hotovo: 1 varianta", pc]
    assert lines(ev("done", "9:07", variants=2), ev("failed", "9:08", kind="content", error="x" * 300),
                 ev("cancelled", "9:09"), ev("expired", "9:10")) == [
        "9:07 hotovo: 2 varianty", "9:08 nepodařilo se: " + "x" * 200, "9:09 zrušeno",
        "9:10 vypršelo (7 dní ve frontě)", pc]
    assert lines(ev("accepted", position=6, before=[1, 2, 3, 4, 5]))[0] == (
        "14:02 přijato, 6. ve frontě (před ním #1, #2, #3 a 2 další)")
    # dlouhá historie: zkrátí se od nejstarších řádků, hlavička a stav PC zůstanou
    long = m.job_status_text(5, "tisk 221", [ev("failed", error="y" * 200)] * 40, "PC")
    assert len(long) <= m.STATUS_TEXT_LIMIT and long.startswith("Zadání #5 · tisk 221\n…\n") and long.endswith("\nPC")
    assert long.split("\n")[-2] == "14:02 nepodařilo se: " + "y" * 200  # poslední událost zůstane celá
    assert m.job_cancel_buttons(5) == [("Zrušit", "jobcancel:5")]


def test_text_requeued_bez_casu():
    # fail bez druhu (starý worker, varianta čeká jen na render) vrací úlohu bez odkladu: server next_hm neposílá
    from datetime import datetime, timezone
    from hlidac_reels import messages as m
    from hlidac_reels.events import Event
    at = datetime(2026, 11, 25, 13, 2, tzinfo=timezone.utc)
    history = [Event(1, at, "requeued", 5, None, None, {"kind": "content", "error": "pád", "env_retries": 0},
                     None, 0, None, "14:05"),
               Event(2, at, "requeued", 5, None, None, {"kind": "env", "error": "e", "next_hm": ""}, None, 0, None,
                     "14:06")]
    assert m.job_status_text(5, "tisk 221", history).split("\n")[1:] == [
        "14:05 chyba, zkusí se znovu", "14:06 chyba prostředí, zkusí se znovu"]


def test_text_requeued_scenar_data():
    # fail scenar_data: server vrátí úlohu bez odkladu a v claimu vybere jiný scénář (ReelJobs::fail)
    from datetime import datetime, timezone
    from hlidac_reels import messages as m
    from hlidac_reels.events import Event
    at = datetime(2026, 11, 25, 13, 2, tzinfo=timezone.utc)
    history = [Event(1, at, "requeued", 5, None, None,
                     {"kind": "scenar_data", "error": "data: chybí vysvětlení v praxi", "env_retries": 0},
                     None, 0, None, "14:05")]
    assert m.job_status_text(5, "PN 9702, tisk 300", history).split("\n")[1:] == [
        "14:05 scénáři chybí data, server zkusí jiný"]


def _claim(conn, job_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='claimed', attempts=1, claim_token='t', claimed_at=now() "
                    "WHERE id=%s", (job_id,))
    conn.commit()


def _finish(conn, job_id: int, status: str = "done") -> None:
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status=%s, finished_at=now(), claim_token=NULL WHERE id=%s",
                    (status, job_id))
    conn.commit()


@pg
def test_stavova_zprava_se_prepisuje(bot, conn, api):
    from hlidac_reels import events, jobs, queue
    tick = _event_clock(bot)
    _tisk(conn, 221)
    bot.handle(_msg("/video 221"))
    (job,) = jobs.pending(conn)
    (body,) = api.sent()
    assert body["text"] == _accepted_text(conn, job.id, "tisk 221")
    assert _buttons(body) == [f"jobcancel:{job.id}"]
    msg_id = api.next_id
    assert jobs.get(conn, job.id).status_msg_id == msg_id
    # bez nové události se zpráva nepřepisuje
    bot.maybe_events()
    assert "editMessageText" not in api.methods()
    _claim(conn, job.id)
    events.add(conn, "claimed", job_id=job.id, detail={"attempt": 1})
    events.add(conn, "stage", job_id=job.id, detail={"stage": "render", "note": "2/3"})
    tick()
    bot.maybe_events()
    (edit,) = api.sent("editMessageText")
    assert (edit["chat_id"], edit["message_id"]) == (CHAT, msg_id)
    lines = edit["text"].split("\n")
    assert lines[0] == f"Zadání #{job.id} · tisk 221" and " přijato, 1. ve frontě" in lines[1]
    assert lines[2].endswith(" generuje se") and lines[3].endswith(" render: 2/3")
    assert lines[4] == "PC zatím nebylo vidět" and len(lines) == 5
    assert _buttons(edit) == [f"jobcancel:{job.id}"]
    tick()
    bot.maybe_events()
    assert len(api.sent("editMessageText")) == 1
    # hotovo: poslední přepis bez tlačítek a bez stavu PC, potom se zpráva nesleduje
    _finish(conn, job.id)
    events.add(conn, "done", job_id=job.id, detail={"variants": 2, "skipped": []})
    tick()
    bot.maybe_events()
    last = api.sent("editMessageText")[-1]
    assert last["text"].endswith(" hotovo: 2 varianty") and _buttons(last) == []
    assert queue.get_state(conn, f"job_status:{job.id}") is None
    tick()
    bot.maybe_events()
    assert len(api.sent("editMessageText")) == 2 and len(api.sent()) == 1


@pg
def test_stavova_zprava_ceka_na_konecnou_udalost(bot, conn, api):
    # server zapíše stav a událost dvěma příkazy: konečný stav bez konečné události se ještě sleduje
    from hlidac_reels import events, jobs, queue
    tick = _event_clock(bot)
    _tisk(conn, 221)
    bot.handle(_msg("/video 221"))
    (job,) = jobs.pending(conn)
    _claim(conn, job.id)
    events.add(conn, "stage", job_id=job.id, detail={"stage": "upload", "note": None})
    _finish(conn, job.id)
    bot.maybe_events()
    assert _buttons(api.sent("editMessageText")[-1]) == []
    assert queue.get_state(conn, f"job_status:{job.id}") is not None
    events.add(conn, "done", job_id=job.id, detail={"variants": 1, "skipped": []})
    tick()
    bot.maybe_events()
    assert api.sent("editMessageText")[-1]["text"].endswith(" hotovo: 1 varianta")
    assert queue.get_state(conn, f"job_status:{job.id}") is None
    # konečná událost nepřišla ani po STATUS_FINAL_WAIT: zpráva se přestane sledovat bez přepisu
    _tisk(conn, 222)
    bot.handle(_msg("/video 222"))
    (other,) = jobs.pending(conn)
    with conn.cursor() as cur:
        # notified_at: selhání bez události by jinak převzal adopt_failed (a vykreslilo by se)
        cur.execute("UPDATE reel_jobs SET status='failed', notified_at=now(), "
                    "finished_at=now() - interval '11 minutes' WHERE id=%s", (other.id,))
    conn.commit()
    edits = len(api.sent("editMessageText"))
    tick()
    bot.maybe_events()
    assert len(api.sent("editMessageText")) == edits
    assert queue.get_state(conn, f"job_status:{other.id}") is None


@pg
def test_automaticka_uloha_s_prubehem(bot, conn, api):
    # zadání s autopilotem má stavovou zprávu s průběhem jako ruční (Telegram = místo, kde se zadání sledují)
    from hlidac_reels import events, jobs
    from hlidac_reels.messages import AUTOPILOT_QUEUED
    tick = _event_clock(bot)
    _pn(conn, 2376, 300)
    fresh = jobs.add(conn, source="fresh", ct=90)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 2376"))
    (auto,) = [j for j in jobs.pending(conn) if j.autopilot]
    body = api.sent()[-1]
    assert body["text"].endswith("\n" + AUTOPILOT_QUEUED) and _buttons(body) == [f"jobcancel:{auto.id}"]
    msg_id = jobs.get(conn, auto.id).status_msg_id
    assert msg_id == api.next_id
    sent = len(api.sent())
    for j in (fresh, auto.id):
        _claim(conn, j)
        events.add(conn, "claimed", job_id=j, detail={"attempt": 1})
        events.add(conn, "stage", job_id=j, detail={"stage": "model", "note": None})
    bot.maybe_events()
    tick()
    bot.maybe_events()
    # přepíše se jen zpráva zadání s autopilotem (fresh zprávu nemá), řádek autopilota zůstane; nic nového se nepošle
    (edit,) = api.sent("editMessageText")
    assert edit["message_id"] == msg_id and edit["text"].endswith("\n" + AUTOPILOT_QUEUED)
    assert "generuje se" in edit["text"] and len(api.sent()) == sent
    # konečný stav: bez řádku autopilota a bez tlačítek
    _finish(conn, auto.id)
    events.add(conn, "done", job_id=auto.id, detail={"variants": 1, "skipped": []})
    tick()
    bot.maybe_events()
    last = api.sent("editMessageText")[-1]
    assert last["message_id"] == msg_id and AUTOPILOT_QUEUED not in last["text"] and _buttons(last) == []


@pg
def test_stavova_zprava_smazana_nebo_stejna(bot, conn, api):
    from hlidac_reels import events, jobs, queue
    tick = _event_clock(bot)
    _tisk(conn, 221)
    _tisk(conn, 222)
    bot.handle(_msg("/video 221"))
    bot.handle(_msg("/video 222"))
    a, b = [j.id for j in jobs.pending(conn)]
    assert api.texts()[-1] == _accepted_text(conn, b, "tisk 222", f"2. ve frontě (před ním #{a})")
    accepted = queue.get_state(conn, f"job_status:{a}")
    # přechodná chyba (síť): zkusí se v dalším cyklu
    api.fail["editMessageText"] = httpx.ConnectError("down")
    claimed = events.add(conn, "claimed", job_id=a, detail={"attempt": 1})
    bot.maybe_events()
    assert queue.get_state(conn, f"job_status:{a}") == accepted
    # Telegram přepis odmítne (zpráva smazaná nebo „message is not modified“): vyřízené
    api.fail["editMessageText"] = httpx.Response(
        400, json={"ok": False, "description": "Bad Request: message is not modified"})
    tick()
    bot.maybe_events()
    assert queue.get_state(conn, f"job_status:{a}") == str(claimed)
    del api.fail["editMessageText"]
    tick()
    bot.maybe_events()
    assert api.sent("editMessageText") == []
    # jiná úloha se přepisuje dál
    events.add(conn, "claimed", job_id=b, detail={"attempt": 1})
    tick()
    bot.maybe_events()
    assert [e["message_id"] for e in api.sent("editMessageText")] == [jobs.get(conn, b).status_msg_id]


@pg
def test_zrusit_tlacitkem_a_prikazem(bot, conn, api):
    from hlidac_reels import events, jobs, queue
    tick = _event_clock(bot)
    _tisk(conn, 221)
    bot.handle(_msg("/video 221"))
    (job,) = jobs.pending(conn)
    msg_id = jobs.get(conn, job.id).status_msg_id
    bot.handle(_cb(f"jobcancel:{job.id}", msg_id=msg_id))
    assert api.sent("answerCallbackQuery")[-1]["text"] == "Zrušeno."
    assert jobs.get(conn, job.id).status == "cancelled"
    assert [e.kind for e in events.for_job(conn, job.id)] == ["accepted", "cancelled"]
    # stavová zpráva se přepíše hned (zrušeno, bez tlačítek) a dál se nesleduje
    (edit,) = api.sent("editMessageText")
    assert edit["message_id"] == msg_id and edit["text"].endswith(" zrušeno") and _buttons(edit) == []
    assert queue.get_state(conn, f"job_status:{job.id}") is None
    tick()
    bot.maybe_events()
    assert len(api.sent("editMessageText")) == 1
    # Zahodit u zprávy o selhání: úloha se nemění, zpráva jen přijde o tlačítka
    from hlidac_reels import messages
    from hlidac_reels.telegram import _markup
    j = _failed_job(conn, ct=222)
    bot.handle(_cb(f"jobcancel:{j}", msg_id=77, markup=_markup(messages.failed_buttons(j))))
    assert api.sent("answerCallbackQuery")[-1]["text"] == "Zahozeno."
    assert jobs.get(conn, j).status == "failed" and events.for_job(conn, j)[-1].kind == "failed"
    assert api.sent("editMessageReplyMarkup")[-1] == {"chat_id": CHAT, "message_id": 77,
                                                       "reply_markup": {"inline_keyboard": []}}
    # Zrušit u zadání s autopilotem: jeho stavová zpráva se přepíše jako u ručního zadání
    _pn(conn, 2376, 300)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 2376"))
    (auto,) = jobs.pending(conn)
    reply = api.next_id
    assert jobs.get(conn, auto.id).status_msg_id == reply
    bot.handle(_cb(f"jobcancel:{auto.id}", msg_id=reply))
    assert api.sent("answerCallbackQuery")[-1]["text"] == "Zrušeno."
    assert jobs.get(conn, auto.id).status == "cancelled"
    edit = api.sent("editMessageText")[-1]
    assert edit["message_id"] == reply and edit["text"].endswith(" zrušeno") and _buttons(edit) == []
    # /zrus
    _tisk(conn, 223)
    bot.handle(_msg("/video 223"))
    (k,) = [j.id for j in jobs.pending(conn)]
    bot.handle(_msg(f"/zrus {k}"))
    assert api.texts()[-1] == f"Zadání #{k} zrušeno."
    assert jobs.get(conn, k).status == "cancelled" and events.for_job(conn, k)[-1].kind == "cancelled"
    assert api.sent("editMessageText")[-1]["text"].endswith(" zrušeno")
    d = jobs.add(conn, source="manual", ct=224)
    _finish(conn, d)
    bot.handle(_msg(f"/zrus {d}"))
    assert api.texts()[-1] == f"Zadání #{d} už neběží (stav done)."
    bot.handle(_msg(f"/zrus {k}"))
    assert api.texts()[-1] == f"Zadání #{k} už neběží (stav cancelled)."
    for text in ("/zrus", "/zrus abc", f"/zrus {d} {k}", "/zrus ²", "/zrus 99999999999999999999"):
        bot.handle(_msg(text))
        assert api.texts()[-1] == "Použití: /zrus <číslo zadání>", text
    bot.handle(_msg("/zrus 999"))
    assert api.texts()[-1] == "Zadání #999 neznám."
    bot.handle(_msg("/neco"))
    assert "/zrus <číslo zadání>" in api.texts()[-1]


@pg
def test_zrusit_u_skonceneho_zadani(bot, conn, api):
    # Zrušit u odpovědi na zadání s autopilotem (stavová zpráva u něj není) po skončení úlohy: „už neběží“
    from hlidac_reels import jobs
    _pn(conn, 2376, 300)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 2376"))
    (auto,) = jobs.pending(conn)
    reply = api.sent()[-1]
    assert _buttons(reply) == [f"jobcancel:{auto.id}"]
    reply_id = api.next_id
    _finish(conn, auto.id)
    sent = len(api.sent())
    bot.handle(_cb(f"jobcancel:{auto.id}", msg_id=reply_id, markup=reply["reply_markup"]))
    assert api.sent("answerCallbackQuery")[-1]["text"] == "Zadání už neběží."
    assert jobs.get(conn, auto.id).status == "done" and len(api.sent()) == sent
    assert api.sent("editMessageReplyMarkup")[-1] == {"chat_id": CHAT, "message_id": reply_id,
                                                       "reply_markup": {"inline_keyboard": []}}
    # zpráva o selhání (Zkusit znovu + Zahodit): Zahodit dál „Zahozeno.“
    j = _failed_job(conn, ct=222)
    bot.maybe_events()
    fail = api.sent()[-1]
    assert _buttons(fail) == [f"jobretry:{j}", f"jobcancel:{j}"]
    fail_id = api.next_id
    bot.handle(_cb(f"jobcancel:{j}", msg_id=fail_id, markup=fail["reply_markup"]))
    assert api.sent("answerCallbackQuery")[-1]["text"] == "Zahozeno."
    assert jobs.get(conn, j).status == "failed"
    assert api.sent("editMessageReplyMarkup")[-1]["message_id"] == fail_id


@pg
def test_zkusit_znovu(bot, conn, api):
    from hlidac_reels import jobs, queue
    _pn(conn, 2376, 300)
    bot.handle(_msg("/autopilot on"))
    bot.handle(_msg("/pn 2376"))
    (old,) = jobs.pending(conn)
    assert old.autopilot is True
    # aktivní úloha se neopakuje
    bot.handle(_cb(f"jobretry:{old.id}", msg_id=50))
    assert api.sent("answerCallbackQuery")[-1]["text"] == "Zadání ještě běží."
    assert len(jobs.pending(conn)) == 1
    _finish(conn, old.id, "failed")
    bot.handle(_cb(f"jobretry:{old.id}", msg_id=50))
    (new,) = jobs.pending(conn)
    assert new.id != old.id
    assert (new.source, new.ct, new.focus_pn, new.autopilot) == ("manual", 300, [2376], False)
    # odpověď jako u nového zadání: stavová zpráva se Zrušit; stará zpráva přijde o tlačítka
    body = api.sent()[-1]
    assert body["text"] == _accepted_text(conn, new.id, "PN 2376, tisk 300")
    assert _buttons(body) == [f"jobcancel:{new.id}"]
    assert jobs.get(conn, new.id).status_msg_id == api.next_id
    assert queue.get_state(conn, f"job_status:{new.id}") is not None
    assert api.sent("editMessageReplyMarkup")[-1] == {"chat_id": CHAT, "message_id": 50,
                                                       "reply_markup": {"inline_keyboard": []}}
    # druhý stisk téhož Zkusit znovu (tlačítko se nepodařilo odebrat): jen odpověď tlačítkem, nic nového
    sent = len(api.sent())
    bot.handle(_cb(f"jobretry:{old.id}", msg_id=51))
    assert api.sent("answerCallbackQuery")[-1]["text"] == f"Zadání už se opakuje (#{new.id})."
    assert len(api.sent()) == sent and [j.id for j in jobs.pending(conn)] == [new.id]
    assert api.sent("editMessageReplyMarkup")[-1]["message_id"] == 51
    # stejné zadání už ve frontě je (jiná úloha se stejným PN): odpověď tlačítkem, bez zprávy v chatu
    with conn.cursor() as cur:
        cur.execute("INSERT INTO reel_jobs (source, ct, focus_pn, status, finished_at) "
                    "VALUES ('manual', 300, '{2376}', 'failed', now()) RETURNING id")
        other = cur.fetchone()[0]
    conn.commit()
    bot.handle(_cb(f"jobretry:{other}", msg_id=53))
    assert api.sent("answerCallbackQuery")[-1]["text"] == "PN 2376 (tisk 300) už ve frontě je."
    assert len(api.sent()) == sent and [j.id for j in jobs.pending(conn)] == [new.id]
    assert queue.get_state(conn, f"job_retried:{other}") is None  # opakovat půjde, až fronta zadání pustí
    # hotová úloha: není co opakovat
    _finish(conn, new.id)
    bot.handle(_cb(f"jobretry:{new.id}", msg_id=52))
    assert api.sent("answerCallbackQuery")[-1]["text"] == "Není co opakovat."
    assert jobs.pending(conn) == []


@pg
def test_zkusit_znovu_auto_pick_jednou(bot, conn, api):
    # auto_pick bez tisku unikátní index nehlídá: dvojí stisk založí jen jedno zadání
    from hlidac_reels import jobs
    a = jobs.add(conn, source="auto_pick")
    _finish(conn, a, "failed")
    bot.handle(_cb(f"jobretry:{a}", msg_id=60))
    bot.handle(_cb(f"jobretry:{a}", msg_id=60))
    (new,) = jobs.pending(conn)
    assert (new.source, new.ct) == ("auto_pick", None)
    assert api.sent("answerCallbackQuery")[-1]["text"] == f"Zadání už se opakuje (#{new.id})."
    assert api.texts() == [_accepted_text(conn, new.id, "automatický výběr")]  # jen stavová zpráva nového


@pg
def test_zkusit_znovu_ze_zpravy_po_vypadku(bot, conn, api):
    # zpráva po výpadku má Zkusit znovu u více zadání: stisk odebere jen tlačítko stisknutého zadání
    from hlidac_reels import jobs
    tick = _event_clock(bot)
    a = _failed_job(conn, ct=221)
    b = _failed_job(conn, ct=222)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_events SET at = now() - interval '7 hours'")
    conn.commit()
    bot.maybe_events()
    (body,) = api.sent()
    assert body["text"].startswith("Během výpadku:") and _buttons(body) == [f"jobretry:{a}", f"jobretry:{b}"]
    outage = api.next_id
    bot.handle(_cb(f"jobretry:{a}", msg_id=outage, markup=body["reply_markup"]))
    assert [(j.ct, j.source) for j in jobs.pending(conn)] == [(221, "manual")]
    edit = api.sent("editMessageReplyMarkup")[-1]
    assert edit["message_id"] == outage
    assert edit["reply_markup"] == {"inline_keyboard": [[{"text": f"Zkusit znovu #{b}",
                                                          "callback_data": f"jobretry:{b}"}]]}
    # poslední tlačítko: zpráva přijde o všechna
    bot.handle(_cb(f"jobretry:{b}", msg_id=outage, markup=edit["reply_markup"]))
    assert sorted(j.ct for j in jobs.pending(conn)) == [221, 222]
    edit = api.sent("editMessageReplyMarkup")[-1]
    assert edit["message_id"] == outage and _buttons(edit) == []
    # zpráva o selhání jednoho zadání (Zkusit znovu + Zahodit): po Zkusit znovu bez tlačítek jako dřív
    c = _failed_job(conn, ct=223)
    tick()
    bot.maybe_events()
    fail = api.sent()[-1]
    assert _buttons(fail) == [f"jobretry:{c}", f"jobcancel:{c}"]
    fail_msg = api.next_id
    bot.handle(_cb(f"jobretry:{c}", msg_id=fail_msg, markup=fail["reply_markup"]))
    edit = api.sent("editMessageReplyMarkup")[-1]
    assert edit["message_id"] == fail_msg and _buttons(edit) == []


@pg
def test_zkusit_znovu_po_30_dnech_odmitne(bot, conn, api):
    # úklid maže job_retried:<id> 30 dní po konečném stavu úlohy: starší zadání Zkusit znovu odmítne, jinak by po
    # smazání klíče šlo opakovat podruhé
    from datetime import timedelta
    from hlidac_reels import jobs, queue, uklid
    assert jobs.RETRY_MAX_AGE == uklid.STATE_MAX_AGE == timedelta(days=30)
    old = jobs.add(conn, source="manual", ct=221)
    young = jobs.add(conn, source="manual", ct=222)
    no_end = jobs.add(conn, source="manual", ct=223)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='failed', finished_at = now() - interval '31 days' WHERE id=%s",
                    (old,))
        cur.execute("UPDATE reel_jobs SET status='failed', finished_at = now() - interval '29 days' WHERE id=%s",
                    (young,))
        # bez finished_at rozhoduje čas založení (jako úklid)
        cur.execute("UPDATE reel_jobs SET status='expired', finished_at = NULL, "
                    "created_at = now() - interval '31 days' WHERE id=%s", (no_end,))
    conn.commit()
    with pytest.raises(jobs.RetryTooOld):
        jobs.retry(conn, no_end, now=bot.now())
    # zpráva po výpadku se Zkusit znovu u dvou zadání: staré jen odpoví a přijde o svoje tlačítko, nic nezaloží
    markup = {"inline_keyboard": [[{"text": f"Zkusit znovu #{old}", "callback_data": f"jobretry:{old}"}],
                                  [{"text": f"Zkusit znovu #{young}", "callback_data": f"jobretry:{young}"}]]}
    sent = len(api.sent())
    bot.handle(_cb(f"jobretry:{old}", msg_id=70, markup=markup))
    assert api.sent("answerCallbackQuery")[-1]["text"] == f"Zadání #{old} je starší než 30 dní, zadej ho znovu."
    assert jobs.pending(conn) == [] and len(api.sent()) == sent
    assert queue.get_state(conn, f"job_retried:{old}") is None
    edit = api.sent("editMessageReplyMarkup")[-1]
    assert edit["message_id"] == 70 and _buttons(edit) == [f"jobretry:{young}"]
    # mladší než 30 dní: nové zadání jako dřív
    bot.handle(_cb(f"jobretry:{young}", msg_id=70, markup=edit["reply_markup"]))
    (new,) = jobs.pending(conn)
    assert (new.ct, new.source) == (222, "manual")
    assert queue.get_state(conn, f"job_retried:{young}") == str(new.id)
    # zpráva o selhání jednoho zadání (Zkusit znovu + Zahodit) přijde o obě tlačítka
    fail = {"inline_keyboard": [[{"text": "Zkusit znovu", "callback_data": f"jobretry:{no_end}"},
                                 {"text": "Zahodit", "callback_data": f"jobcancel:{no_end}"}]]}
    bot.handle(_cb(f"jobretry:{no_end}", msg_id=71, markup=fail))
    assert api.sent("answerCallbackQuery")[-1]["text"] == f"Zadání #{no_end} je starší než 30 dní, zadej ho znovu."
    edit = api.sent("editMessageReplyMarkup")[-1]
    assert edit["message_id"] == 71 and _buttons(edit) == []
    assert [j.id for j in jobs.pending(conn)] == [new.id]


# --- F3: /fronta s úlohami a stavem PC, zpráva sady s nevzniklými variantami (Task 11) ---

def test_texty_fronty_uloh():
    from datetime import datetime, timedelta, timezone
    from hlidac_reels import messages as m
    from hlidac_reels.jobs import Job
    now = datetime(2026, 11, 25, 13, 0, tzinfo=timezone.utc)
    later = now + timedelta(minutes=20)

    def job(i, status="queued", **kw):
        base = dict(id=i, source="manual", ct=100 + i, format_hint=None, reason_keys=None, status=status,
                    claimed_at=None, claim_token=None, attempts=0, error=None, set_id=None,
                    created_at=now - timedelta(hours=3), finished_at=None, notified_at=None)
        return Job(**{**base, **kw})

    claimed = dict(status="claimed", claimed_at=now - timedelta(minutes=30), lease_until=now + timedelta(minutes=10))
    active = [
        job(1, **claimed, stage="model", stage_at=now - timedelta(minutes=3)),
        job(2, **claimed, stage="upload", stage_at=now - timedelta(minutes=1)),
        # vydání bez lease_until (starý worker) propadá po claimed_at + 60 min
        job(3, status="claimed", claimed_at=now - timedelta(minutes=70)),
        job(4, status="claimed", claimed_at=now - timedelta(minutes=20), lease_until=now - timedelta(minutes=1),
            stage="oprava", stage_at=now - timedelta(minutes=16)),
        job(5, status="claimed", claimed_at=now - timedelta(minutes=50)),
        job(6, not_before=later, wait_reason="env"),
        job(7, not_before=later, wait_reason="limit"),
        job(8, not_before=later, wait_reason="retry"),
        job(9, not_before=later, wait_reason=None),
        job(10, not_before=later, wait_reason="ai_title", focus_pn=[2378]),
        # po návratu do fronty zůstává wait_reason a fail_kind; rozhoduje not_before
        job(11, not_before=now - timedelta(minutes=1), wait_reason="env", fail_kind="env"),
        job(12, fail_kind="content"),
    ]
    text = m.queue_overview([], active, "PC", now, hm=lambda t: f"{t.hour + 1}:{t.minute:02d}")
    assert text.split("\n\n") == [
        "Generuje se\n"
        "#1 tisk 101 · model píše varianty · 3 min\n"
        "#2 tisk 102 · nahrávání videí · 1 min\n"
        "#3 tisk 103 · generuje se · 1 h · PC neodpovídá\n"
        "#4 tisk 104 · oprava · 16 min · PC neodpovídá\n"
        "#5 tisk 105 · generuje se · 50 min",
        "Ve frontě zadání (7)\n"
        "#11 tisk 111 · 1. v pořadí\n"
        "#12 tisk 112 · 2. v pořadí\n"
        "#6 tisk 106 · čeká po chybě prostředí (další pokus 14:20)\n"
        "#7 tisk 107 · čeká na limit předplatného (další pokus 14:20)\n"
        "#8 tisk 108 · další pokus 14:20\n"
        "#9 tisk 109 · další pokus 14:20\n"
        "#10 PN 2378 · čeká na rozbor AI (další pokus 14:20)",
        "PC"]
    # stav PC: kdy bylo vidět a stav generátoru z worker_state (důvody jako ve zprávě o pozastavení)
    assert m.worker_line(None) == "PC zatím nebylo vidět"
    assert m.worker_line("25. 11. 14:05") == "PC naposledy: 25. 11. 14:05"
    assert m.worker_line("25. 11. 14:05", {"state": "running"}) == "PC naposledy: 25. 11. 14:05 · generátor běží"
    assert m.worker_line("1. 1. 9:00", {"state": "paused", "reason": "login"}) == (
        "PC naposledy: 1. 1. 9:00 · pozastaveno: Claude Code není přihlášený")
    assert m.worker_line("1. 1. 9:00", {"state": "paused", "reason": "nastroje", "detail": "ffmpeg"}, "15:30") == (
        "PC naposledy: 1. 1. 9:00 · pozastaveno: chybí nástroje (ffmpeg) (do 15:30)")
    assert m.worker_line("1. 1. 9:00", {"state": "paused", "reason": None}) == "PC naposledy: 1. 1. 9:00 · pozastaveno"
    # nečitelný stav: jen kdy bylo PC vidět, nečitelný důvod se vynechá
    assert m.worker_line("1. 1. 9:00", {"state": "paused", "reason": ["x"], "detail": 5}) == (
        "PC naposledy: 1. 1. 9:00 · pozastaveno")
    assert m.worker_line("1. 1. 9:00", {"state": 5}) == "PC naposledy: 1. 1. 9:00"


@pg
def test_fronta_ulohy_a_pc(bot, conn, api):
    import json
    from datetime import datetime, timezone
    from hlidac_reels import jobs, queue
    now = datetime(2026, 11, 25, 13, 40, tzinfo=timezone.utc)  # 14:40 v Praze
    bot.now = lambda: now
    gen = jobs.add(conn, source="manual", ct=300)
    silent = jobs.add(conn, source="manual", ct=311)
    wait = jobs.add(conn, source="manual", ct=221)
    ready = jobs.add(conn, source="manual", ct=90)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='claimed', attempts=1, claim_token='t', "
                    "claimed_at=%(now)s - interval '30 minutes', stage='render', "
                    "stage_at=%(now)s - interval '5 minutes', lease_until=%(now)s + interval '10 minutes' "
                    "WHERE id=%(id)s", {"now": now, "id": gen})
        # vydání bez lease_until (starý worker) propadá po claimed_at + 60 min
        cur.execute("UPDATE reel_jobs SET status='claimed', attempts=1, claim_token='t', "
                    "claimed_at=%(now)s - interval '2 hours' WHERE id=%(id)s", {"now": now, "id": silent})
        cur.execute("UPDATE reel_jobs SET not_before=%(now)s + interval '20 minutes', wait_reason='ai_title' "
                    "WHERE id=%(id)s", {"now": now, "id": wait})
    conn.commit()
    queue.set_state(conn, "worker_seen_at", "2026-11-25T14:05:00+01:00")
    queue.set_state(conn, "worker_state", json.dumps({
        "state": "paused", "reason": "limit", "detail": None, "until": "2026-11-25T15:30:00+01:00",
        "at": "2026-11-25T14:05:00+01:00"}))
    bot.handle(_msg("/fronta"))
    text = api.texts()[-1]
    assert (f"Generuje se\n#{gen} tisk 300 · render · 5 min\n"
            f"#{silent} tisk 311 · generuje se · 2 h · PC neodpovídá") in text
    assert (f"Ve frontě zadání (2)\n#{ready} tisk 90 · 1. v pořadí\n"
            f"#{wait} tisk 221 · čeká na rozbor AI (další pokus 15:00)") in text
    assert text.splitlines()[-1] == (
        "PC naposledy: 25. 11. 14:05 · pozastaveno: vyčerpaný limit předplatného (do 15:30)")
    # stavová zpráva nového zadání má stejný řádek stavu PC
    _tisk(conn, 400)
    bot.handle(_msg("/video 400"))
    assert api.texts()[-1].splitlines()[-1] == text.splitlines()[-1]
    # běžící worker posílá heartbeat průběžně (35 min starý by už byl „PC neodpovídá“)
    queue.set_state(conn, "worker_seen_at", "2026-11-25T14:35:00+01:00")
    queue.set_state(conn, "worker_state", json.dumps({"state": "running", "reason": None, "detail": None,
                                                      "until": None, "at": "2026-11-25T14:35:00+01:00"}))
    bot.handle(_msg("/fronta"))
    assert api.texts()[-1].splitlines()[-1] == "PC naposledy: 25. 11. 14:35 · generátor běží"
    # nečitelný worker_state: jen kdy bylo PC vidět; nečitelné until se vynechá
    queue.set_state(conn, "worker_state", "{")
    bot.handle(_msg("/fronta"))
    assert api.texts()[-1].splitlines()[-1] == "PC naposledy: 25. 11. 14:35"
    queue.set_state(conn, "worker_state", json.dumps({"state": "paused", "reason": "limit", "until": 5}))
    bot.handle(_msg("/fronta"))
    assert api.texts()[-1].splitlines()[-1] == (
        "PC naposledy: 25. 11. 14:35 · pozastaveno: vyčerpaný limit předplatného")


# --- F5: /fronta s neviděným PC a dlouhý přehled (Task 4) ---

def test_worker_line_dlouho_nevideno():
    from hlidac_reels import messages as m
    assert m.worker_line("21. 11. 13:05", {"state": "running"}, stale=True) == "PC neodpovídá od 21. 11. 13:05"
    # stav generátoru se u neviděného PC nevypisuje (heartbeat je starý, stav nemusí platit)
    assert m.worker_line("21. 11. 13:05", {"state": "paused", "reason": "limit"}, "15:30", stale=True) == (
        "PC neodpovídá od 21. 11. 13:05")
    assert m.worker_line("21. 11. 13:05", stale=True) == "PC neodpovídá od 21. 11. 13:05"
    # bez času heartbeat beze změny
    assert m.worker_line(None, stale=True) == "PC zatím nebylo vidět"


@pg
def test_fronta_pc_neodpovida_po_30_min(bot, conn, api):
    import json
    from datetime import datetime, timedelta, timezone
    from hlidac_reels import queue
    now = datetime(2026, 11, 25, 13, 40, tzinfo=timezone.utc)  # 14:40 v Praze
    bot.now = lambda: now

    def pc_line(seen_ago: timedelta, state: dict) -> str:
        queue.set_state(conn, "worker_seen_at", (now - seen_ago).isoformat())
        queue.set_state(conn, "worker_state", json.dumps(state))
        bot.handle(_msg("/fronta"))
        return api.texts()[-1].splitlines()[-1]

    running = {"state": "running", "reason": None, "detail": None, "until": None}
    line = pc_line(timedelta(minutes=40), running)
    assert line.startswith("PC neodpovídá od") and "generátor běží" not in line
    assert line == "PC neodpovídá od 25. 11. 14:00"
    assert pc_line(timedelta(minutes=10), running) == "PC naposledy: 25. 11. 14:30 · generátor běží"
    # pozastavené PC posílá heartbeat jen jednou a spí do until: starý heartbeat do until + 30 min není výpadek
    paused = {"state": "paused", "reason": "limit", "detail": None, "until": (now + timedelta(hours=1)).isoformat()}
    line = pc_line(timedelta(minutes=40), paused)
    assert "pozastaveno" in line and "neodpovídá" not in line
    assert line == "PC naposledy: 25. 11. 14:00 · pozastaveno: vyčerpaný limit předplatného (do 15:40)"
    # pauza skončila před víc než 30 min a heartbeat pořád nepřišel: PC neodpovídá
    paused["until"] = (now - timedelta(minutes=40)).isoformat()
    assert pc_line(timedelta(hours=3), paused) == "PC neodpovídá od 25. 11. 11:40"
    # pauza bez until (chybí nástroje) posílá heartbeat dál, starý heartbeat = PC neodpovídá
    assert pc_line(timedelta(minutes=40), {"state": "paused", "reason": "nastroje", "detail": "ffmpeg"}) == (
        "PC neodpovídá od 25. 11. 14:00")


def _overview_units(state: str, ids, ct: int = 221, **kw):
    from datetime import datetime, timezone
    from hlidac_reels.queue import Unit
    since = datetime(2026, 11, 25, 13, 0, tzinfo=timezone.utc)
    return [Unit(None, [i], "manual", ct, state, since, **kw) for i in ids]


def test_prehled_dlouhy_necha_problemy():
    import re
    from datetime import datetime, timezone
    from hlidac_reels import messages as m
    now = datetime(2026, 11, 25, 13, 0, tzinfo=timezone.utc)
    pc = "PC naposledy: 25. 11. 14:05 · generátor běží"
    ready = _overview_units("next", range(1, 201))
    held = _overview_units("held", (301, 302), note="Telegram timeout", attempts=5)
    mine = _overview_units("approval", (401, 402, 403))
    text = m.queue_overview(mine + ready + held, [], pc, now)
    assert len(text) <= 4096
    assert text.splitlines()[-1] == pc
    # Problémy celé, těsně před stavem PC
    assert text.endswith("Problémy (2)\n"
                         "#301 tisk 221 · nejde doručit (Telegram timeout, 5×) · Zkusit znovu / Zahodit\n"
                         "#302 tisk 221 · nejde doručit (Telegram timeout, 5×) · Zkusit znovu / Zahodit\n\n" + pc)
    # ubírá se nejdřív z Hotové: Čeká na tebe zůstane celé
    assert text.startswith("Čeká na tebe (3)\n#401 tisk 221 · čeká na schválení · 0 min\n"
                           "#402 tisk 221 · čeká na schválení · 0 min\n#403 tisk 221 · čeká na schválení · 0 min\n\n"
                           "Hotové, čekají na odeslání (200)\n#1 tisk 221 · na řadě\n")
    (more,) = re.findall(r"\n… a další (\d+)\n\nProblémy", text)
    shown = re.findall(r"^#\d+ tisk 221 · na řadě$", text, re.M)
    assert len(shown) + int(more) == 200 and shown[-1] == f"#{len(shown)} tisk 221 · na řadě"
    # když nestačí ani prázdné Hotové, ubírá se z Čeká na tebe; Problémy pořád celé
    mine = _overview_units("approval", range(401, 551))
    text = m.queue_overview(mine + ready + held, [], pc, now)
    assert len(text) <= 4096 and text.splitlines()[-1] == pc
    assert "\n\nHotové, čekají na odeslání (200)\n… a další 200\n\nProblémy (2)\n#301 " in text
    (more,) = re.findall(r"\n… a další (\d+)\n\nHotové", text)
    assert len(re.findall("čeká na schválení", text)) + int(more) == 150


def test_prehled_jen_problemy_pres_limit():
    """Review Focus 5: nevejdou se ani samotné Problémy, ořízne se jejich konec a stav PC zůstane poslední."""
    import re
    from datetime import datetime, timezone
    from hlidac_reels import messages as m
    now = datetime(2026, 11, 25, 13, 0, tzinfo=timezone.utc)
    pc = "PC naposledy: 25. 11. 14:05 · generátor běží"
    held = _overview_units("held", range(1, 301), note="Telegram timeout", attempts=5)
    text = m.queue_overview(held, [], pc, now)
    assert len(text) <= 4096
    assert text.splitlines()[-1] == pc
    assert text.startswith("Problémy (300)\n#1 tisk 221 · nejde doručit")
    (more,) = re.findall(r"\n… a další (\d+)\n\n" + re.escape(pc) + "$", text)
    assert len(re.findall("nejde doručit", text)) + int(more) == 300


@pg
def test_skipped_z_detailu_ulohy(conn):
    from hlidac_reels import jobs
    j = jobs.add(conn, source="manual", ct=221)
    for detail, expected in [
        (None, []), ("{", []), ('{"variants": [1]}', []), ('{"skipped": "x"}', []), ("[1]", []),
        ('{"skipped": [1, {"n": 2, "format": "pn", "errors": ["e"]}]}', [{"n": 2, "format": "pn", "errors": ["e"]}]),
    ]:
        with conn.cursor() as cur:
            cur.execute("UPDATE reel_jobs SET detail=%s WHERE id=%s", (detail, j))
        conn.commit()
        assert jobs.skipped(conn, j) == expected, detail
    assert jobs.skipped(conn, j + 100) == []


@pg
def test_zprava_sady_s_vynechanymi(bot, conn, api, media_dir):
    import json
    from hlidac_reels import jobs
    j = jobs.add(conn, source="manual", ct=221)
    detail = {"variants": [1, 2], "skipped": [{"n": 3, "format": "zmena", "errors": ["text PN zatím není v datech"]}]}
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='done', finished_at=now(), detail=%s WHERE id=%s",
                    (json.dumps(detail, ensure_ascii=False), j))
    conn.commit()
    ids = _add_set(conn, media_dir, j, n=2, source="manual")
    bot.send_next()
    body = _set_msg(api)
    assert body["text"].startswith(f"Sada #{j} · tisk 221")
    assert body["text"].endswith("\n\nVarianta 3 (zmena) nevznikla: text PN zatím není v datech")
    # Poslat tlačítka znovu: zpráva sady znovu i s nevzniklou variantou
    _fronta_resend(bot, api)
    assert _set_msg(api)["text"].endswith("\n\nVarianta 3 (zmena) nevznikla: text PN zatím není v datech")
    # zpráva „zbývá varianta“ po rozhodnutí o vybrané variantě ji neopakuje
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=set_msg))
    api.calls.clear()
    bot.handle(_cb(f"no:{ids[1]}"))
    (rem,) = _remaining(api)
    assert f"Sada #{j}: zbývá varianta 1." in rem["text"] and "nevznikla" not in rem["text"]


def test_texty_sady_s_vynechanymi():
    from datetime import datetime, timezone
    from hlidac_reels.messages import TEXT_LIMIT, set_text
    from hlidac_reels.queue import Reel
    now = datetime.now(timezone.utc)
    items = [Reel(id=11 + v, source="manual", ct=221, format="v2", video_path="x", video_sha256=str(v),
                  caption="x" * 5000, status="pending", telegram_video_msg_id=None, telegram_msg_id=None,
                  ig_container_id=None, ig_media_id=None, ig_permalink=None, fb_video_id=None,
                  fb_permalink=None, public_token=None, error=None, attempts=0, created_at=now,
                  sent_at=None, decided_at=None, published_at=None, threads_container_id=None,
                  threads_media_id=None, threads_permalink=None, video_landscape_path=None,
                  video_landscape_sha256=None, telegram_landscape_msg_id=None,
                  telegram_landscape_sha256=None, set_id=5, variant=v, template="template_v2") for v in (1, 2)]
    skipped = [{"n": 3, "format": "zmena", "errors": ["e" * 400]}]
    # dlouhé popisky se zkrátí, řádek nevzniklé varianty zůstane celý na konci
    text = set_text(items, skipped=skipped)
    assert len(text) <= TEXT_LIMIT and text.endswith("\n\nVarianta 3 (zmena) nevznikla: " + "e" * 300)
    assert set_text(items, skipped=[]) == set_text(items)


# --- F5: vadné video na šířku ve zprávě sady -----------------------------------

def _inbox_set(tmp_path, jid: int, land: dict[int, str]) -> None:
    """Složka sady v mezisložce: varianty 1 a 2 na výšku; land = n -> obsah videa na šířku (wide = 16:9)."""
    folder = tmp_path / "inbox" / str(jid)
    folder.mkdir(parents=True)
    variants = []
    for n in (1, 2):
        (folder / f"variant-{n}.mp4").write_bytes(f"ok-{n}".encode())
        v = {"n": n, "template": "template_v3", "format": "pn", "caption": f"Popisek {n}", "card": {}}
        if n in land:
            v["landscape"] = True
            (folder / f"variant-{n}-sirka.mp4").write_bytes(f"{land[n]}-{n}".encode())
        variants.append(v)
    (folder / "manifest.json").write_text(
        json.dumps({"job_id": jid, "ct": 311, "source": "manual", "variants": variants}), encoding="utf-8")


@pg
def test_zprava_sady_uvadi_vadnou_sirku(bot, conn, api, tmp_path, monkeypatch):
    from hlidac_reels import jobs, media, queue
    from hlidac_reels.media import VideoInfo
    assert queue.SET_WARNINGS_KEY == "set_warnings:"

    def probe(path):
        # obsah „wide“ = 16:9, jinak 9:16 (šířka s poměrem 9:16 je vadná)
        wide = Path(path).read_bytes().startswith(b"wide")
        return VideoInfo("h264", "aac", 1920 if wide else 1080, 1080 if wide else 1920, 30.0, 10)
    monkeypatch.setattr(media, "probe", probe)
    jid = jobs.add(conn, source="manual", ct=311)
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_jobs SET status='done' WHERE id=%s", (jid,))
    conn.commit()
    _inbox_set(tmp_path, jid, {1: "wide", 2: "ok"})
    bot.inbox_dir = str(tmp_path / "inbox")
    bot._ingest()
    assert json.loads(queue.get_state(conn, f"set_warnings:{jid}")) == {
        "2": ["poměr stran musí být 16:9, je 1080×1920"]}
    bot.send_next()
    text = _set_msg(api)["text"]
    assert text.endswith("\n\nVarianta 2: video na šířku vynecháno: poměr stran musí být 16:9, je 1080×1920")
    assert "Varianta 1: video na šířku" not in text


@pg
def test_ingest_varovani_jen_u_sady_ke_schvaleni(bot, conn, media_dir, monkeypatch):
    from hlidac_reels import inbox, queue
    from hlidac_reels.inbox import IngestResult
    warns = {1: ["soubor videa na šířku chybí"]}
    monkeypatch.setattr(inbox, "ingest_all", lambda c, i, m, autopilot_on: [
        IngestResult(5, [1], ok=True, warnings=warns),
        IngestResult(6, [2], ok=True, autopilot=True, warnings=warns),  # autopilot: zpráva sady není
        IngestResult(7, [], ok=False, warnings=warns),  # nepřevzatá sada
        IngestResult(8, [3], ok=True)])
    bot.inbox_dir = str(media_dir / "inbox")
    bot._ingest()
    assert json.loads(queue.get_state(conn, "set_warnings:5")) == {"1": ["soubor videa na šířku chybí"]}
    assert [queue.get_state(conn, f"set_warnings:{j}") for j in (6, 7, 8)] == [None] * 3


@pg
def test_zbyva_varianta_bez_varovani(bot, conn, api, media_dir):
    from hlidac_reels import queue
    ids = _add_set(conn, media_dir, 8, n=2, source="manual")
    queue.set_state(conn, f"{queue.SET_WARNINGS_KEY}8", json.dumps({"2": ["poměr stran musí být 16:9"]}))
    bot.send_next()
    line = "\n\nVarianta 2: video na šířku vynecháno: poměr stran musí být 16:9"
    assert _set_msg(api)["text"].endswith(line)
    # Poslat tlačítka znovu je první zpráva sady: varování znovu
    _fronta_resend(bot, api)
    assert _set_msg(api)["text"].endswith(line)
    # připomínka varování neopakuje
    api.calls.clear()
    assert bot._offer_set(8, reminder=True)
    assert "vynecháno" not in _set_msg(api)["text"]
    # zpráva „zbývá varianta“ po rozhodnutí o vybrané variantě taky ne
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=_set_msg_id(conn, ids[0])))
    api.calls.clear()
    bot.handle(_cb(f"no:{ids[1]}"))
    (rem,) = _remaining(api)
    assert "Sada #8: zbývá varianta 1." in rem["text"] and "vynecháno" not in rem["text"]


@pg
def test_varovani_sirky_jen_u_variant_ve_zprave(bot, conn, api, media_dir):
    # zpráva sady jmenuje vadnou šířku jen u variant, které v ní mají tlačítko
    from hlidac_reels import queue
    ids = _add_set(conn, media_dir, 9, n=3, source="manual")
    queue.set_state(conn, f"{queue.SET_WARNINGS_KEY}9", json.dumps({"2": ["poměr stran"], "3": ["soubor chybí"]}))
    Path(_get(conn, ids[2]).video_path).unlink()  # video varianty 3 nejde poslat: varianta se vyřadí
    bot.send_next()
    body = _set_msg(api)
    assert _buttons(body) == [f"pick:{ids[0]}", f"pick:{ids[1]}", "doneset:9"]
    assert body["text"].endswith("\n\nVarianta 2: video na šířku vynecháno: poměr stran")
    assert "Varianta 3: video" not in body["text"]
    # vybraná varianta 2 v nové zprávě sady (Poslat tlačítka znovu) tlačítko nemá: ani řádek o šířce
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=_set_msg_id(conn, ids[0])))
    _fronta_resend(bot, api)
    body = _set_msg(api)
    assert _buttons(body) == [f"pick:{ids[0]}", "doneset:9"] and "vynecháno" not in body["text"]


@pg
def test_nectitelna_varovani_bez_radku(bot, conn, api, media_dir):
    from hlidac_reels import queue
    from hlidac_reels.messages import REASON_LIMIT, landscape_warnings_lines
    for bad in (None, "x", [1], {}, {"x": ["a"]}, {"²": ["a"]}, {"2": "a"}, {"2": []}, {"2": None}):
        assert landscape_warnings_lines(bad) == [], bad
    # vadné položky se vynechají, platné zůstanou seřazené podle varianty
    assert landscape_warnings_lines({"3": ["a", "b"], "x": ["c"], "1": ["e" * 400]}) == [
        "Varianta 1: video na šířku vynecháno: " + "e" * REASON_LIMIT,
        "Varianta 3: video na šířku vynecháno: a; b"]
    # nečitelný klíč v reel_state: zpráva sady odejde bez řádků varování
    for n, raw in enumerate(("{", '["a"]', '{"2": "a"}'), start=1):
        set_id = 20 + n
        _add_set(conn, media_dir, set_id, n=2, source="manual")
        queue.set_state(conn, f"{queue.SET_WARNINGS_KEY}{set_id}", raw)
        bot.send_next()
        body = _set_msg(api)
        assert body["text"].startswith(f"Sada #{set_id}") and "vynecháno" not in body["text"]


def test_texty_sady_s_varovanim():
    from datetime import datetime, timezone
    from hlidac_reels.messages import TEXT_LIMIT, set_text
    from hlidac_reels.queue import Reel
    now = datetime.now(timezone.utc)
    items = [Reel(id=11 + v, source="manual", ct=221, format="v2", video_path="x", video_sha256=str(v),
                  caption="x" * 5000, status="pending", telegram_video_msg_id=None, telegram_msg_id=None,
                  ig_container_id=None, ig_media_id=None, ig_permalink=None, fb_video_id=None,
                  fb_permalink=None, public_token=None, error=None, attempts=0, created_at=now,
                  sent_at=None, decided_at=None, published_at=None, threads_container_id=None,
                  threads_media_id=None, threads_permalink=None, video_landscape_path=None,
                  video_landscape_sha256=None, telegram_landscape_msg_id=None,
                  telegram_landscape_sha256=None, set_id=5, variant=v, template="template_v2") for v in (1, 2)]
    warnings = {"1": ["w" * 400], "2": ["kontrola videa na šířku selhala"]}
    skipped = [{"n": 3, "format": "zmena", "errors": ["e" * 400]}]
    # dlouhé popisky se zkrátí, varování i nevzniklá varianta zůstanou celé na konci
    text = set_text(items, skipped=skipped, warnings=warnings)
    assert len(text) <= TEXT_LIMIT
    assert text.endswith("\n\nVarianta 1: video na šířku vynecháno: " + "w" * 300
                         + "\nVarianta 2: video na šířku vynecháno: kontrola videa na šířku selhala"
                         + "\n\nVarianta 3 (zmena) nevznikla: " + "e" * 300)
    assert set_text(items, warnings={}) == set_text(items) == set_text(items, warnings={"2": []})
    # varianta, která ve zprávě není (vyřazená, vybraná), řádek nemá
    assert set_text(items, warnings={**warnings, "3": ["x"], "7": ["y"]}) == set_text(items, warnings=warnings)
    assert set_text(items[:1], warnings=warnings).endswith("\n\nVarianta 1: video na šířku vynecháno: " + "w" * 300)
    # zbývá varianta ani připomínka varování neukazují
    assert "vynecháno" not in set_text(items, remaining=True, warnings=warnings)
    assert "vynecháno" not in set_text(items, reminder=True, warnings=warnings)


# --- F5: živost bota (bot_seen_at) ---------------------------------------------

@pg
def test_bot_zapisuje_bot_seen_at(bot, conn, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from hlidac_reels import bot as botmod, queue
    assert (botmod.BOT_SEEN_KEY, botmod.ALIVE_INTERVAL) == ("bot_seen_at", 60)
    t = [1000.0]
    bot.clock = lambda: t[0]
    now = [datetime(2026, 11, 25, 8, 0, tzinfo=timezone.utc)]
    bot.now = lambda: now[0]
    bot.maybe_alive()
    assert queue.get_state(conn, "bot_seen_at") == "2026-11-25T08:00:00+00:00"
    # za 30 s se nic nepřepíše
    t[0] += 30
    now[0] += timedelta(seconds=30)
    bot.maybe_alive()
    assert queue.get_state(conn, "bot_seen_at") == "2026-11-25T08:00:00+00:00"
    # po 60 s od zápisu nový čas
    t[0] += 30
    now[0] += timedelta(seconds=30)
    bot.maybe_alive()
    assert queue.get_state(conn, "bot_seen_at") == "2026-11-25T08:01:00+00:00"

    # chyba zápisu smyčku nezastaví (_guard); čas se posune, aby zápis, kdyby proběhl, dal jinou hodnotu
    def boom(*a, **kw):
        raise RuntimeError("zápis selhal")
    monkeypatch.setattr(queue, "set_state", boom)
    t[0] += 60
    now[0] += timedelta(seconds=60)
    bot.maybe_alive()
    assert queue.get_state(conn, "bot_seen_at") == "2026-11-25T08:01:00+00:00"


# kroky průchodu smyčky v pořadí volání (Bot.loop)
LOOP_STEPS = ("maybe_send_next", "maybe_ingest", "maybe_autopublish", "maybe_events", "maybe_fresh",
              "maybe_refresh_threads_token", "maybe_watch", "poll_once", "maybe_alive")


@pg
def test_loop_zapise_zivost_az_po_pruchodu(conn, api, meta, media_dir, monkeypatch):
    # známka života až na konci průchodu (po poll_once): průchod, který spadne, ji nezapíše
    bot = _make_bot(conn, api, meta, media_dir)
    order = []

    class Stop(Exception):
        pass

    def stop():
        order.append("maybe_alive")
        raise Stop
    monkeypatch.setattr(bot, "start", lambda: order.append("start"))
    for name in LOOP_STEPS[:-1]:
        monkeypatch.setattr(bot, name, lambda n=name: order.append(n))
    monkeypatch.setattr(bot, "maybe_alive", stop)
    monkeypatch.setattr(bot, "_db_lost", lambda e: isinstance(e, Stop))
    with pytest.raises(SystemExit):
        bot.loop(sleep=lambda s: None)
    assert order == ["start", *LOOP_STEPS]


@pg
def test_loop_zivost_jen_po_pruchodu_bez_chyby(conn, api, meta, media_dir, monkeypatch):
    from datetime import datetime, timezone
    from hlidac_reels import queue
    bot = _make_bot(conn, api, meta, media_dir)
    t = [1000.0]
    bot.clock = lambda: t[0]
    bot.now = lambda: datetime(2026, 11, 25, 8, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(bot, "start", lambda: None)
    for name in LOOP_STEPS[:-2]:
        monkeypatch.setattr(bot, name, lambda: None)

    class Stop(Exception):
        pass
    polls = []

    def poll():
        # 1. a 2. průchod: getUpdates selže; 3. projde; 4. ukončí smyčku
        polls.append(queue.get_state(conn, "bot_seen_at"))
        if len(polls) <= 2:
            raise RuntimeError("getUpdates selhal")
        if len(polls) == 4:
            raise Stop
    monkeypatch.setattr(bot, "poll_once", poll)
    monkeypatch.setattr(bot, "_db_lost", lambda e: isinstance(e, Stop))

    def sleep(s):
        t[0] += 120  # pauza po chybě je delší než ALIVE_INTERVAL: omezení zápisu nic nezakryje
    with pytest.raises(SystemExit):
        bot.loop(sleep=sleep)
    assert polls == [None, None, None, "2026-11-25T08:00:00+00:00"]


# --- brána atribuce před zveřejněním (docs/reels-citace-bezpecne.md, U3) ---------------------------

@pg
def test_autopilot_vadny_popisek_nezverejni(conn, api, meta, media_dir):
    from hlidac_reels import queue
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 61, n=2)
    queue.set_fields(conn, ids[0], caption="Novák řekl: „Tohle je podvod na voliče.“\n\nHodnotíme postup.")
    bot.maybe_autopublish()
    assert meta.calls["ig_create"] == 0 and meta.calls["fb_upload_reel"] == 0
    rows = [_get(conn, i) for i in ids]
    assert [(r.status, r.autopilot) for r in rows] == [("queued", False)] * 2
    alert = api.texts()[-1]
    assert "autopilot nezveřejnil" in alert and "R1" in alert and "Sada #61" in alert


@pg
def test_autopilot_cisty_popisek_zverejni(conn, api, meta, media_dir):
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 62, n=1)
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "published"


@pg
def test_autopilot_karta_z_prevzeti_hlida_dalsi_navrhovatele(conn, api, meta, media_dir):
    from hlidac_reels import inbox, queue
    bot, t = _autopilot_bot(conn, api, meta, media_dir)
    ids = _autopilot_set(conn, media_dir, 63, n=1)
    queue.set_fields(conn, ids[0], caption="PN 2376 podal Jan Novák (ANO).")
    card = {"pn_autor": [{"cislo": 2376, "jmeno": "Jan Novák", "klub": "ANO", "spolu": 2}]}
    queue.set_state(conn, f"{inbox.CARD_KEY}{ids[0]}", json.dumps(card))
    bot.maybe_autopublish()
    assert _get(conn, ids[0]).status == "queued"
    assert "a 2 další poslanci" in api.texts()[-1]


@pg
def test_rucne_schvaleny_vadny_popisek_zpet_ke_schvaleni(bot, conn, api, meta, media_dir):
    from hlidac_reels import queue
    rid = _add(conn, media_dir, 64, caption="Ministryně tvrdí, že lhůta stačí.")
    assert queue.transition(conn, rid, "queued", "pending")
    bot.handle(_cb(f"ok:{rid}"))
    assert _get(conn, rid).status == "pending" and meta.calls["ig_create"] == 0
    last = api.sent()[-1]
    assert "nezveřejněno" in last["text"] and f"ok:{rid}" in _buttons(last)


@pg
def test_audit_atribuce_fronty(conn, media_dir):
    from hlidac_reels import audit_atribuce, queue
    bad = _add(conn, media_dir, 71, caption="Opozice tvrdí, že daň zaplatí jedna firma.")
    _add(conn, media_dir, 72)
    done = _add(conn, media_dir, 73, caption="Podle Schillerové jde o úsporu.")
    assert queue.transition(conn, done, "queued", "published")
    assert [r[0] for r in audit_atribuce.audit(conn)] == [bad]
    assert [r[0] for r in audit_atribuce.audit(conn, audit_atribuce.WAITING + ("published",))] == [bad, done]


@pg
def test_rucne_schvaleny_kontroluje_dalsi_navrhovatele(bot, conn, api, meta, media_dir):
    from hlidac_reels import inbox, queue
    rid = _add(conn, media_dir, 65, caption="PN 2376 podal Jan Novák (ANO).")
    queue.set_state(conn, f"{inbox.CARD_KEY}{rid}",
                    json.dumps({"pn_autor": [{"cislo": 2376, "jmeno": "Jan Novák", "klub": "ANO", "spolu": 2}]}))
    assert queue.transition(conn, rid, "queued", "pending")
    bot.handle(_cb(f"ok:{rid}"))
    assert _get(conn, rid).status == "pending" and meta.calls["ig_create"] == 0
    assert "a 2 další poslanci" in api.sent()[-1]["text"]


def test_bot_prepocet(bot, api, monkeypatch):
    from hlidac_reels import predkladatele
    seen = []

    def fake(conn, meta, threads, *, nanecisto=False, limit=None):
        seen.append(nanecisto)
        return predkladatele.Souhrn(zkontrolovano=2)
    monkeypatch.setattr(predkladatele, "recheck", fake)
    bot.handle(_msg("/prepocet"))
    bot.handle(_msg("/prepocet nanecisto"))
    assert seen == [False, True]
    assert api.texts()[-3].startswith("Zkontrolováno 2 videí.")
    assert api.texts()[-1].startswith("Nanečisto")


# --- Přesto schválit u zamítnutých, vypršelých a stažených videí ----------------


def _restore_msg(api) -> dict:
    """Poslední zpráva s tlačítky restore:."""
    return [b for b in api.sent() if any(d.startswith("restore:") for d in _buttons(b))][-1]


@pg
def test_hotovo_nabidne_presto_schvalit(bot, conn, api, meta, media_dir):
    ids = _add_set(conn, media_dir, 7)
    bot.send_next()
    set_msg = _set_msg_id(conn, ids[0])
    bot.handle(_cb(f"pick:{ids[0]}", msg_id=set_msg))
    bot.handle(_cb("doneset:7", msg_id=set_msg))
    body = _restore_msg(api)
    # zpráva říká, co přesně bylo zamítnuto, a nabízí jen zamítnuté varianty
    assert body["text"].splitlines()[0] == "Sada #7: zbylé varianty zamítnuty."
    assert "Varianta 2 (v2): Varianta 2 řádek 1" in body["text"]
    assert "Varianta 3 (v3 vysledek): Varianta 3 řádek 1" in body["text"]
    assert _buttons(body) == [f"restore:{ids[1]}", f"restore:{ids[2]}"]
    api.calls.clear()
    bot.handle(_cb(f"restore:{ids[1]}", msg_id=900, markup=body["reply_markup"]))
    # znovu přijde video a pod ním náhled se Schválit; samo se nic nezveřejní
    assert "varianta 2" in api.sent("sendVideo")[0]["_multipart"]
    assert api.methods().index("sendVideo") < api.methods().index("sendMessage")
    assert [_buttons(b)[0] for b in _previews(api)] == [f"ok:{ids[1]}"]
    assert _edits(api) == [(900, [f"restore:{ids[2]}"])]
    r = _get(conn, ids[1])
    assert r.status == "pending" and r.decided_at is None and r.picked_at is not None
    assert sum(meta.calls.values()) == 0
    # druhý stisk téhož tlačítka nic nepošle
    api.calls.clear()
    bot.handle(_cb(f"restore:{ids[1]}", msg_id=900))
    assert api.sent() == [] and api.sent("sendVideo") == []
    bot.handle(_cb(f"ok:{ids[1]}"))
    assert _get(conn, ids[1]).status == "published"
    assert _get(conn, ids[2]).status == "rejected"


@pg
def test_zamitnute_samostatne_video_jde_vratit(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    bot.handle(_cb(f"no:{rid}"))
    body = _restore_msg(api)
    assert body["text"].splitlines()[0] == f"#{rid} zamítnuto."
    assert _buttons(body) == [f"restore:{rid}"]
    bot.handle(_cb(f"restore:{rid}", msg_id=900, markup=body["reply_markup"]))
    assert _get(conn, rid).status == "pending"
    assert (900, []) in _edits(api)


@pg
@pytest.mark.parametrize("status", ["expired", "withdrawn"])
def test_automaticky_zamitnuta_sada_nabidne_presto_schvalit(bot, conn, api, media_dir, monkeypatch, status):
    from hlidac_reels import fresh
    ids = _add_set(conn, media_dir, 1)
    bot.send_next()

    def retire(c, now):
        if status != "withdrawn":
            return []
        for i in ids:
            _to(c, i, "withdrawn")
        return [(1, "withdrawn")]
    monkeypatch.setattr(fresh, "detect", lambda c, now: [])
    monkeypatch.setattr(fresh, "retire", retire)
    _later(bot, days=8 if status == "expired" else 0)
    bot.maybe_fresh()
    assert {_get(conn, i).status for i in ids} == {status}
    body = _restore_msg(api)
    assert _buttons(body) == [f"restore:{i}" for i in ids]
    bot.handle(_cb(f"restore:{ids[2]}", msg_id=900, markup=body["reply_markup"]))
    assert _get(conn, ids[2]).status == "pending"
    # vrácenou variantu další hodinový průchod znovu nezamítne
    monkeypatch.setattr(fresh, "retire", lambda c, now: [])
    bot._next_fresh = float("-inf")
    bot.maybe_fresh()
    assert _get(conn, ids[2]).status == "pending"


@pg
def test_presto_schvalit_vypadek_telegramu_nic_nezmeni(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    bot.handle(_cb(f"no:{rid}"))
    api.calls.clear()
    api.fail["sendVideo"] = httpx.Response(502, json={"ok": False, "error_code": 502, "description": "Bad Gateway"})
    bot.handle(_cb(f"restore:{rid}", msg_id=900))
    assert _get(conn, rid).status == "rejected"
    assert _edits(api) == [] and _previews(api) == []
    assert any("nepodařilo" in t for t in api.texts())


@pg
def test_presto_schvalit_nejde_u_zverejneneho(bot, conn, api, media_dir):
    rid = _add(conn, media_dir)
    bot.send_next()
    bot.handle(_cb(f"ok:{rid}"))
    api.calls.clear()
    bot.handle(_cb(f"restore:{rid}", msg_id=900))
    assert _get(conn, rid).status == "published"
    assert api.sent() == [] and api.sent("sendVideo") == []


@pg
def test_neodeslatelne_video_tlacitko_nema(bot, conn, media_dir):
    from hlidac_reels import queue
    rid = _add(conn, media_dir)
    queue.transition(conn, rid, "queued", "rejected", error="nelze poslat do Telegramu: chybí soubor")
    assert bot._restorable([rid]) == []


# --- které video to je a o čem; stisky během zveřejňování --------------------------


def _card_state(conn, rid, nazev, title):
    from hlidac_reels import inbox, queue
    queue.set_state(conn, f"{inbox.CARD_KEY}{rid}", json.dumps({"nazev": nazev, "title": title}))


@pg
def test_zpravy_rikaji_o_cem_video_je(bot, conn, api, media_dir):
    from hlidac_reels import queue
    ids = _add_set(conn, media_dir, 7, ct=213)
    for n, i in enumerate(ids, 1):
        _card_state(conn, i, "Opatření k Ukrajině", f"Titulek videa {n}")
        # s kartou chce brána atribuce v popisku zmínku o AI
        queue.set_fields(conn, i, caption=f"Varianta {n}.\n\nShrnutí AI.")
    bot.send_next()
    videos = api.sent("sendVideo")
    for n, v in enumerate(videos, 1):
        assert f"varianta {n}" in v["_multipart"]
        assert f"Tisk 213 · Opatření k Ukrajině\nTitulek videa {n}" in v["_multipart"].replace("\r\n", "\n")
    assert "Sada #7 · tisk 213 · Opatření k Ukrajině" in _set_msg(api)["text"]
    video_msg = _get(conn, ids[1]).telegram_video_msg_id
    bot.handle(_cb(f"pick:{ids[1]}", msg_id=_set_msg_id(conn, ids[0])))
    preview = _previews(api)[-1]
    assert preview["text"].startswith(f"Ke schválení #{ids[1]} (sada #7, varianta 2, v2)\n"
                                      "Tisk 213 · Opatření k Ukrajině\nTitulek videa 2\n\nNáhled #")
    assert preview["reply_markup"]["inline_keyboard"][0][0]["text"] == "Schválit variantu 2"
    assert preview["reply_parameters"]["message_id"] == video_msg
    bot.handle(_cb(f"ok:{ids[1]}"))
    assert any(t.startswith(f"Zveřejňuji #{ids[1]} (sada #7, varianta 2, v2)…") and "Titulek videa 2" in t
               for t in api.texts())


@pg
def test_dlouhy_nahled_se_vejde_do_zpravy(bot, conn, api, media_dir):
    rid = _add(conn, media_dir, caption="z" * 4050)
    _card_state(conn, rid, "N" * 900, "T" * 900)
    bot.send_next()
    assert _previews(api) and all(len(t) <= 4096 for t in api.texts())


@pg
def test_stisk_behem_zverejnovani_se_hned_potvrdi(bot, conn, api, meta, media_dir):
    """Během publikace se stisk potvrdí hned, zpracuje se až po ní a právě jednou, offset se neposune."""
    import time
    from hlidac_reels import queue
    a, b = _add(conn, media_dir, 1), _add(conn, media_dir, 2)
    bot.send_next(force=True)
    bot.send_next(force=True)
    assert {_get(conn, a).status, _get(conn, b).status} == {"pending"}
    bot.busy_poll = 0.01
    first, second, foreign = _cb(f"ok:{a}"), _cb(f"no:{b}"), _cb(f"no:{b}", chat=OTHER_CHAT)
    waiting, offsets, answered, publishing = [first], [], [], [False]
    cb = second["callback_query"]["id"]
    real_answer = bot.tg.answer_callback

    def get_updates(offset, timeout=50):
        offsets.append((offset, timeout))
        return [u for u in waiting if u["update_id"] >= offset]

    def answer(cb_id, text=""):
        answered.append((cb_id, text, publishing[0]))
        real_answer(cb_id, text)

    def slow_wait(container_id, timeout=600, interval=10):
        publishing[0] = True
        waiting.extend([second, foreign])
        end = time.monotonic() + 5
        while cb not in {c for c, _, _ in answered} and time.monotonic() < end:
            time.sleep(0.01)
        time.sleep(0.05)
        publishing[0] = False

    bot.tg.get_updates, bot.tg.answer_callback, meta.ig_wait = get_updates, answer, slow_wait
    bot.poll_once()
    assert _get(conn, a).status == "published" and _get(conn, b).status == "pending"
    during = [x for x in answered if x[0] == cb]
    assert len(during) == 1 and during[0][2] is True and f"Zveřejňuji #{a}" in during[0][1]
    assert foreign["callback_query"]["id"] not in {c for c, _, _ in answered}
    assert {o for o, t in offsets if t == 0} == {first["update_id"] + 1}
    assert queue.get_state(conn, "tg_offset") == str(first["update_id"] + 1)
    bot.poll_once()
    assert _get(conn, b).status == "rejected"
    assert len([x for x in answered if x[0] == cb]) == 1 and "Zamítnuto" in api.texts()
