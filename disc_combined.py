# -*- coding: utf-8 -*-
#
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
#
# 本ファイルは Himawaria (https://github.com/ruesei-koseki/Himawaria)
# の disc.py を改変し、bot.py（しりとりbot）と統合したものです。
# Himawaria由来の部分は Mozilla Public License 2.0 の条件に従い提供されます。
# 他人に配布するときは、Himawariaの LICENSE（MPL 2.0全文）を同梱してください。

"""
bot.py（しりとりbot）と Himawaria を、
同じDiscordクライアントで動かす統合ランナー。

元にしたのは最新の upstream disc.py
（Himawaria("main") / next_speak() / learn_sentence() / speak_freely()
 / direct_learning=True のAPI）です。

使い方:
    ./venv/bin/python disc_combined.py

    ※ upstream の disc.py は Himawaria("main") と相対パスを渡しますが、
      この統合版では既存の記憶ディレクトリ Himawaria/mybot を絶対パスで
      渡します（serviceから起動しても場所に左右されないようにするため）。
      引数を付けたときだけ、BASE_DIR の下のサブディレクトリとして解釈します。

前提ディレクトリ構成:
    /discord_bot/
    ├── bot.py
    ├── disc_combined.py
    ├── .env
    └── Himawaria/
        └── himawaria.py

.env:
    DISCORD_TOKEN=DiscordのBotトークン
    SHIRITORI_CHANNEL_IDS=しりとりチャンネルID,しりとりチャンネルID
    HIMAWARIA_CHANNEL_ID=Himawaria専用チャンネルID

Himawaria/mybot/settings.json の discToken は使用しません
（トークンは bot.py と共通の .env の DISCORD_TOKEN を使います）。
"""

import asyncio
import datetime
import logging
import os
import random
import re
import sys
import time

import discord
from discord.ext import tasks


logger = logging.getLogger(__name__)


# =========================================================
# メンションのサニタイズ
# =========================================================

ZWSP = "\u200b"  # ゼロ幅スペース

USER_ROLE_MENTION_PATTERN = re.compile(r"<@(!|&)?(\d+)>")
EVERYONE_HERE_PATTERN = re.compile(r"@(everyone|here)", re.IGNORECASE)

# 送信時に使う「誰にもメンションしない」設定
NO_MENTIONS = discord.AllowedMentions.none()


def sanitize_mentions(text, guild=None):
    """
    メンションが発動しないように文字列を無害化する。
      <@123> / <@!123> → @\u200b表示名
      <@&123>          → @\u200bロール名
      @everyone/@here  → @\u200beveryone / @\u200bhere
    """
    if not text:
        return text

    def replace(match):
        kind = match.group(1)
        target_id = int(match.group(2))

        if kind == "&":
            role = guild.get_role(target_id) if guild else None
            name = role.name if role else "不明なロール"
        else:
            user = guild.get_member(target_id) if guild else None
            if user is None:
                user = client.get_user(target_id)
            name = user.display_name if user else "不明なユーザー"

        return "@" + ZWSP + name

    text = USER_ROLE_MENTION_PATTERN.sub(replace, text)

    # 表示名やロール名に含まれていた分も含めて無害化する
    text = EVERYONE_HERE_PATTERN.sub("@" + ZWSP + r"\1", text)

    # 置換で拾えなかった <@ を壊しておく（念のため）
    text = text.replace("<@", "<@" + ZWSP)

    return text


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HIMAWARIA_DIR = os.path.join(BASE_DIR, "Himawaria")
MYBOT_DIR = os.path.join(HIMAWARIA_DIR, "mybot")

if HIMAWARIA_DIR not in sys.path:
    sys.path.insert(0, HIMAWARIA_DIR)

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

# bot.py の import 時に .env も読み込まれる。
# bot.py は直接実行時以外には client.run() しない。
import bot as shiritori  # noqa: E402
import himawaria  # noqa: E402


# =========================================================
# 環境変数
# =========================================================

HIMAWARIA_CHANNEL_ID_RAW = os.getenv(
    "HIMAWARIA_CHANNEL_ID",
    "",
).strip()

if not HIMAWARIA_CHANNEL_ID_RAW:
    raise RuntimeError(
        ".envにHIMAWARIA_CHANNEL_IDを設定してください。\n"
        "（Himawariaを働かせるチャンネルIDを1つ指定します）"
    )

try:
    HIMAWARIA_CHANNEL_ID = int(HIMAWARIA_CHANNEL_ID_RAW)
except ValueError as error:
    raise RuntimeError(
        f"不正なチャンネルIDです: {HIMAWARIA_CHANNEL_ID_RAW}"
    ) from error


# =========================================================
# himawari_instance の初期化処理
# =========================================================

# Himawariaの引数は「プロファイル名」ではなく記憶ディレクトリのパス。
# upstream の "main" は相対パスなので、serviceから起動すると
# カレントディレクトリ直下に空のフォルダが作られてしまい
# settings.json が読めず KeyError: 'myname' になる。
# そこで既存の mybot ディレクトリを絶対パスで渡す。
if len(sys.argv) > 1 and sys.argv[1]:
    himawaria_dir = os.path.join(BASE_DIR, sys.argv[1])
else:
    himawaria_dir = MYBOT_DIR

himawaria_instance = himawaria.Himawaria(himawaria_dir)
himawaria.setup_logging()

# myname / mynames / defaultMode はこのファイルが直接参照する必須キー。
settings_check = himawaria_instance.get_settings()
missing_keys = [
    key
    for key in ("myname", "mynames", "defaultMode")
    if key not in settings_check
]

if missing_keys:
    raise RuntimeError(
        "{} に設定が足りません: {}\n"
        "settings.json に例えば次のキーを追加してください:\n"
        '{{"myname": "ひまわり", "mynames": "ひまわり|ヒマワリ", '
        '"defaultMode": 2}}'.format(
            os.path.join(himawaria_dir, "settings.json"),
            ", ".join(missing_keys),
        )
    )

time.sleep(1)

# bot.py と同じトークン・クライアントを使用する。
TOKEN = shiritori.TOKEN
client = shiritori.client


# =========================================================
# グローバル変数の初期化（upstreamと同じ）
# =========================================================

people = [[himawaria_instance.get_settings()["myname"], 0]]
channel = None
lastMessage = None
lastUsername = "誰か"
messages = []
pin = False
yukou = False
ii = 0
i = 0
is_active_learning = True
kaisu = 0
dt = datetime.datetime.now()
hold_message = [None, None]


helpMessage = """==Himawaria ヘルプ==
このbotはユーザーのメッセージに自分の意思で返信するAIです。
話している人数に応じて返信頻度を下げます。
この統合版では、設定された専用チャンネルでのみ動作します。

=学習方法=
チャットのメッセージからも学習しますが、コマンドでの学習のほうが便利です。
ぬんへっへ！===下品だよ！

=強化学習=
「!bad」とメッセージを送ると、「このメッセージは悪い」と教えることができます。
「!good」とメッセージを送ると、「このメッセージは良い」と教えることができます。

=配慮コマンドについて=
botに「通常モード」というと「通常モード」になり、メッセージにbotの名前が含まれてなくても人数に応じて頻度を変えて返信します。また、沈黙が続いたときにメッセージを送信します。
botに「寡黙モード」というと「寡黙モード」になり、沈黙が続いたときにメッセージを送信しなくなります。
botに「沈黙モード」というと「沈黙モード」になり、呼ばれたときにしかメッセージを送信しなくなります。
botに「ピン」というと、チャンネルを動かなくなります。
botに「アンピン」というと、チャンネルを動けるようになります。
これらのコマンドのタイミングも学習します。

=保存=
botの名前と一緒に「セーブして」と話しかけてください。

※この統合版ではチャンネル移動は無効です。
"""


mode = himawaria_instance.get_settings()["defaultMode"]

print("mode: {}".format(mode))
print(
    "sentences: {}".format(
        len(himawaria_instance.get_memory()["sentence"])
    )
)


def setMode(x):
    global mode
    mode = x
    print("mode: {}".format(mode))


# =========================================================
# Himawaria の発言処理
# =========================================================

async def speak(result):
    global channel, people, mode, pin, lastMessage, messages
    global kaisu, dt, is_active_learning, i, yukou, hold_message

    try:
        print(
            "{}: {}".format(
                himawaria_instance.get_settings()["myname"],
                result,
            )
        )
        print("users: {}".format(people))

        pattern = re.compile(r"^!command")
        results = result.split("\n")
        output_lines = []

        for line in results:
            if not pattern.search(line):
                output_lines.append(line)
                continue

            if is_active_learning:
                himawaria_instance.record()

            himawaria_instance.next_speak()

            com = line.split()

            if len(com) < 2:
                logger.warning(
                    "不正なHimawariaコマンドを無視しました: %r",
                    line,
                )
                continue

            command = com[1]

            if command == "discMove":
                # 専用チャンネル固定のため移動は無効。
                print(
                    "チャンネル移動は無効化されています"
                    "（HIMAWARIA_CHANNEL_ID に固定）"
                )

                error_message = (
                    "エラー: チャンネルの移動は無効化されています。"
                )

                himawaria_instance.receive(
                    error_message,
                    "!system",
                    is_active_learning=False,
                    reply=False,
                )
                messages.append([error_message, "!system"])

            elif command == "ignore":
                pass

            elif command == "setMode":
                if len(com) < 3:
                    logger.warning(
                        "モード指定のないコマンドを無視しました: %r",
                        line,
                    )
                    continue

                try:
                    new_mode = int(com[2])
                except ValueError:
                    logger.warning(
                        "不正なモードを無視しました: %r",
                        line,
                    )
                    continue

                if new_mode not in (0, 1, 2, 3):
                    logger.warning(
                        "範囲外のモードを無視しました: %r",
                        line,
                    )
                    continue

                setMode(new_mode)

            elif command == "saveMyData":
                himawaria_instance.saveData()

            elif command == "pin":
                pin = True

            elif command == "unpin":
                pin = False

        output_message = "\n".join(output_lines)

        if not output_message:
            return

        if channel is None:
            logger.error(
                "送信先チャンネルが未初期化です"
                "（HIMAWARIA_CHANNEL_ID=%s）。"
                "チャンネルIDとBotの閲覧権限を確認してください。",
                HIMAWARIA_CHANNEL_ID,
            )
            return

        async with channel.typing():
            yukou = True

            # mode=0（沈黙モード）の場合でもゼロ除算しないようにする。
            delay_mode = max(mode, 1)
            delay = max(
                1,
                min(5, len(output_message) / 6 / delay_mode),
            )

            await asyncio.sleep(delay)

            # 待機中に新しい投稿を受けた場合は送信しない。
            if not yukou:
                return

            safe_message = sanitize_mentions(
                output_message,
                getattr(channel, "guild", None),
            )

            await channel.send(
                safe_message,
                allowed_mentions=NO_MENTIONS,
            )

            if is_active_learning:
                himawaria_instance.record()
            else:
                hold_message = [output_message, "!"]

            nxt = himawaria_instance.next_speak()

            if nxt:
                print("続きを返信します")
                await speak(nxt)

    except discord.Forbidden:
        logger.exception(
            "Discordへの送信が拒否されました"
            "（チャンネルID=%s）。"
            "Botのチャンネル閲覧・メッセージ送信権限を"
            "確認してください。",
            getattr(channel, "id", HIMAWARIA_CHANNEL_ID),
        )

    except discord.HTTPException:
        logger.exception(
            "Discordとの通信中にエラーが発生しました"
            "（チャンネルID=%s）。",
            getattr(channel, "id", HIMAWARIA_CHANNEL_ID),
        )

    except Exception:
        # 不具合を一律に権限エラーと表示したり、
        # 送信失敗を会話として学習させたりしない。
        logger.exception(
            "Himawariaの発言処理中にエラーが発生しました。"
        )


# =========================================================
# Himawaria 側の起動処理
# =========================================================

async def himawaria_on_ready():
    global lastMessage, messages, channel

    print("ログインしました")

    # ユーザーの投稿を待たずに送信先を初期化する。
    ch = client.get_channel(HIMAWARIA_CHANNEL_ID)

    if ch is None:
        try:
            ch = await client.fetch_channel(
                HIMAWARIA_CHANNEL_ID
            )
        except discord.HTTPException:
            logger.exception(
                "Himawaria専用チャンネルを取得できませんでした"
                "（チャンネルID=%s）。",
                HIMAWARIA_CHANNEL_ID,
            )
            ch = None

    if isinstance(ch, (discord.TextChannel, discord.Thread)):
        channel = ch
        print(
            f"起動チャンネルを初期化: "
            f"#{getattr(ch, 'name', HIMAWARIA_CHANNEL_ID)}"
        )
    else:
        channel = None
        logger.error(
            "Himawaria専用チャンネルが見つからないか、"
            "対応していない種類です"
            "（チャンネルID=%s）。",
            HIMAWARIA_CHANNEL_ID,
        )

    # 再接続時の二重起動を防ぐ。
    if not cron.is_running():
        cron.start()

    himawaria_instance.receive(
        "通知: 貴方は目を覚ましました。",
        "!system",
        is_active_learning=is_active_learning,
        reply=True,
    )

    lastMessage = ["通知: 貴方は目を覚ましました。", "!system"]
    messages.append(["通知: 貴方は目を覚ましました。", "!system"])

    dt_now = datetime.datetime.now()

    himawaria_instance.receive(
        dt_now.strftime("%Y / %m / %d %H : %M : %S"),
        "!systemClock",
    )

    lastMessage = [
        dt_now.strftime("%Y / %m / %d %H : %M : %S"),
        "!systemClock",
    ]
    messages.append(
        [dt_now.strftime("%Y / %m / %d %H : %M : %S"), "!systemClock"]
    )


# =========================================================
# Himawaria 側のメッセージ受信処理
# =========================================================

async def himawaria_on_message(message):
    global pin, channel, people, lastMessage, messages
    global lastUsername, ii, mode, i, is_active_learning
    global dt, yukou, hold_message

    # 指定チャンネル以外では反応・学習しない。
    if message.channel.id != HIMAWARIA_CHANNEL_ID:
        return

    # 自分自身の投稿は処理しない。
    if message.author == client.user:
        return

    # Message自体は書き換えず、無害化した文字列を以降で使う。
    text = sanitize_mentions(message.content or "", message.guild)

    if (
        re.search(
            r"休んで(良い|いい)(わ|よ|わよ)|終了して|exit bot",
            text,
        )
        and "モジホコリ、" in text
    ):
        # 統合Bot全体が終了する点は改造元と同じ。
        await client.close()
        return

    settings = himawaria_instance.get_settings()
    mynames = settings["mynames"]

    if not (
        message.channel == channel
        or re.search(mynames, text)
        or isinstance(message.channel, discord.DMChannel)
    ):
        return

    username = message.author.display_name.split("#")[0]

    if message.channel != channel:
        # 専用チャンネルへの復帰・初期化。
        # 他チャンネルは冒頭で除外される。
        print(
            "チャンネルを初期化しました: {}".format(
                getattr(
                    message.channel,
                    "name",
                    HIMAWARIA_CHANNEL_ID,
                )
            )
        )

        channel = message.channel
        people = [[settings["myname"], 0]]

    # -----------------------------------------------------
    # 「入力===出力」などによる直接学習
    # -----------------------------------------------------

    ff = False
    parts = text.split("\n")
    taisho = ""

    if re.search(r"(.*?)--", parts[0]):
        taisho = parts[0].split("--")[0]
        ff = True

    for part in parts:
        if re.search(r"(.*?)===(.*?)", part):
            if taisho == "" or taisho in mynames:
                learning_parts = part.split("===")
                input_text = learning_parts[0]
                output_text = learning_parts[1]

                if input_text == "":
                    if lastMessage is None:
                        logger.warning(
                            "直前のメッセージがないため、"
                            "省略形式の直接学習をスキップしました。"
                        )
                        ff = True
                        continue

                    input_text = lastMessage[0]

                himawaria_instance.learn_sentence(
                    input_text,
                    "!input",
                    direct_learning=True,
                )

                himawaria_instance.learn_sentence(
                    output_text,
                    "!output",
                    direct_learning=True,
                )

            ff = True

    if re.search(r"(.*?)\n==>\n(.*?)", text):
        if taisho == "" or taisho in mynames:
            learning_parts = text.split("\n==>\n")

            himawaria_instance.learn_sentence(
                learning_parts[0],
                "!input",
                direct_learning=True,
            )

            himawaria_instance.learn_sentence(
                learning_parts[1],
                "!output",
                direct_learning=True,
            )

        ff = True

    if ff:
        himawaria_instance.learn_sentence(
            "!good",
            "!system",
            direct_learning=True,
        )
        return

    # -----------------------------------------------------
    # 「話者:- 内容」による直接学習
    # -----------------------------------------------------

    ff = False

    for line in text.split("\n"):
        if re.search(r"(.+):- (.+)", line):
            learning_parts = line.split(":- ")

            himawaria_instance.learn_sentence(
                learning_parts[1],
                learning_parts[0],
                direct_learning=True,
            )

            ff = True

    if ff:
        himawaria_instance.learn_sentence(
            "!good",
            "!system",
            direct_learning=True,
        )
        return

    # -----------------------------------------------------
    # 参加者・添付ファイル
    # -----------------------------------------------------

    usernames = [person[0] for person in people]

    if username not in usernames:
        people.append([username, 0])

    if text == "" and not message.attachments:
        return

    # サニタイズ済みの文字列を処理用に使う。
    content = text

    for attachment in message.attachments:
        content += "\n" + attachment.url
        print(attachment.url)

    called = bool(
        re.search(mynames + "|モジホコリ、", content)
    )

    # -----------------------------------------------------
    # モード変更・コマンド
    # -----------------------------------------------------

    if re.search(r"沈黙モード|黙って|だまって", content) and called:
        himawaria_instance.receive(
            "!command setMode 0",
            username,
        )
        setMode(0)
        return

    if re.search(r"寡黙モード|静かに|しずかに", content) and called:
        himawaria_instance.receive(
            "!command setMode 1",
            username,
        )
        setMode(1)
        return

    if (
        re.search(
            r"通常モード|喋って|話して|しゃべって|はなして",
            content,
        )
        and called
    ):
        himawaria_instance.receive(
            "!command setMode 2",
            username,
        )
        setMode(2)
        return

    if re.search(r"饒舌モード", content) and called:
        himawaria_instance.receive(
            "!command setMode 3",
            username,
        )
        setMode(3)
        return

    # 「アンピン」に「ピン」が含まれるため、先に判定する。
    if re.search(r"アンピン|動いていい", content) and called:
        pin = False
        return

    if re.search(r"ピン|じっとしてて", content) and called:
        pin = True
        return

    if (
        re.search(
            r"ヘルプを表示|ヘルプ表示|show help",
            content,
        )
        and called
    ):
        await message.channel.send(
            helpMessage,
            allowed_mentions=NO_MENTIONS,
        )
        return

    if re.search(r"セーブして", content) and called:
        himawaria_instance.receive(
            "!command saveMyData",
            username,
        )

        print("セーブします")
        himawaria_instance.saveData()
        print("完了")
        return

    # -----------------------------------------------------
    # 通常の受信処理
    # -----------------------------------------------------

    if hold_message[0]:
        himawaria_instance.receive(
            "!command ignore",
            "!system",
            is_active_learning=True,
        )

        himawaria_instance.receive(
            hold_message[0],
            hold_message[1],
            force=True,
        )

        hold_message = [None, None]

    print("受信: {}, from {}".format(content, username))

    yukou = False

    himawaria_instance.receive(
        content,
        username,
        force=True,
    )

    lastMessage = [content, username]
    lastUsername = username

    i = 0
    is_active_learning = True

    messages.append([content, username])
    dt = datetime.datetime.now()


# =========================================================
# 両方の処理を1つのBotにまとめて登録
# =========================================================

@client.event
async def on_ready():
    await shiritori.handle_ready()
    await himawaria_on_ready()

    print(
        f"HimawariaはチャンネルID "
        f"{HIMAWARIA_CHANNEL_ID} でのみ動作します。"
    )


@client.event
async def on_message(message):
    await shiritori.handle_message(message)
    await himawaria_on_message(message)


# =========================================================
# 定期処理
# =========================================================

done_zhihou = False
zhihou_span = 0


@tasks.loop(seconds=4)
async def cron():
    global people, lastMessage, messages, mode, channel
    global i, is_active_learning, dt, done_zhihou, zhihou_span

    try:
        dt_now = datetime.datetime.now()

        # 時刻通知の判定はupstreamと同じ。
        if not done_zhihou and zhihou_span <= 0:
            pattern = re.compile(
                r"(0|3)0 : [0-9][0-9]$"
            )

            if pattern.search(
                dt_now.strftime("%Y/%m/%d %H:%M:%S")
            ):
                himawaria_instance.receive(
                    dt_now.strftime("%Y/%m/%d %H:%M:%S"),
                    "!systemClock",
                )

            done_zhihou = True
            zhihou_span = 90

        if zhihou_span > 0:
            zhihou_span -= 1

        # 約10分経過した参加者を一覧から除外する。
        people = [
            [person[0], person[1] + 1]
            for person in people
            if person[1] < (60 * 10) / 4
        ]

        settings = himawaria_instance.get_settings()
        myname = settings["myname"]
        mynames = settings["mynames"]

        usernames = [person[0] for person in people]

        if myname not in usernames:
            people.append([myname, 0])

        # -------------------------------------------------
        # 寡黙モード
        # -------------------------------------------------

        if mode == 1:
            if messages:
                if himawaria_instance.get_current_voice() is not None:
                    if (
                        (
                            lastMessage is not None
                            and re.search(
                                mynames,
                                lastMessage[0],
                            )
                        )
                        or isinstance(channel, discord.DMChannel)
                    ):
                        result = himawaria_instance.speak_freely(
                            is_active_learning=is_active_learning,
                        )

                        if result is not None:
                            await speak(result)

                    messages = []

            if (
                random.randint(0, 60 * 25) == 0
                and himawaria_instance.get_current_voice() is not None
            ):
                result = himawaria_instance.speak_freely(
                    is_active_learning=is_active_learning,
                )

                if result is not None:
                    await speak(result)

        # -------------------------------------------------
        # 通常モード・饒舌モード
        # -------------------------------------------------

        elif mode in (2, 3):
            if messages and lastMessage is not None:
                # 表示名中の記号を正規表現として解釈させない。
                participant_pattern = "|".join(
                    re.escape(person[0])
                    for person in people
                    if person[0] != myname
                )

                if mode == 2:
                    denominator = max(0, len(people) - 1)
                else:
                    denominator = max(0, len(people) - 2)

                called = bool(
                    re.search(mynames, lastMessage[0])
                )

                is_dm = isinstance(
                    channel,
                    discord.DMChannel,
                )

                mentions_participant = bool(
                    participant_pattern
                    and re.search(
                        participant_pattern,
                        lastMessage[0],
                    )
                )

                if (
                    called
                    or is_dm
                    or (
                        not mentions_participant
                        and random.randint(0, denominator) == 0
                        and (
                            himawaria_instance.get_current_voice()
                            is not None
                        )
                    )
                ):
                    result = himawaria_instance.speak_freely(
                        is_active_learning=is_active_learning,
                    )

                    if result is not None:
                        await speak(result)

                messages = []

        # -------------------------------------------------
        # 沈黙検知
        # -------------------------------------------------

        if dt_now - dt >= datetime.timedelta(seconds=20):
            if i > -2:
                i -= 1

            is_active_learning = i > -2
            dt = datetime.datetime.now()

            himawaria_instance.receive(
                "!command ignore",
                "!system",
                is_active_learning=is_active_learning,
            )

            pattern = re.compile(
                r"(0|3)0 : [0-9][0-9]$"
            )

            if pattern.search(
                dt_now.strftime("%Y/%m/%d %H:%M:%S")
            ):
                himawaria_instance.receive(
                    dt_now.strftime("%Y/%m/%d %H:%M:%S"),
                    "!systemClock",
                    is_active_learning=is_active_learning,
                )

            print("沈黙を検知")

            if (
                (mode == 2 and random.randint(0, 14) == 0)
                or (mode == 3 and random.randint(0, 11) == 0)
                or (mode == 1 and random.randint(0, 180) == 0)
            ):
                result = himawaria_instance.speak_freely(
                    is_active_learning=is_active_learning,
                )

                if result is not None:
                    await speak(result)

    except Exception:
        logger.exception(
            "Himawariaの定期処理中にエラーが発生しました。"
        )


# =========================================================
# Bot起動
# =========================================================

if __name__ == "__main__":
    client.run(TOKEN)
