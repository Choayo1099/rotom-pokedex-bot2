import os
import random
import re
from datetime import datetime, timezone
import requests

MISSKEY_URL = "https://torikago-suki.net"
TOKEN = os.environ["MISSKEY_TOKEN"]
POKEAPI_BASE = "https://pokeapi.co"
MAX_POKEMON_ID = 1025
POST_INTERVAL_MINUTES = 45
REPLY_TIME_LIMIT_MINUTES = 25  # 25分以上前の古い通知には返信しない

HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
}

TYPE_MAP = {
    "normal": "ノーマル", "fire": "ほのお", "water": "みず", "electric": "でんき",
    "grass": "くさ", "ice": "こおり", "fighting": "かくとう", "poison": "どく",
    "ground": "じめん", "flying": "ひこう", "psychic": "エスパー", "bug": "むし",
    "rock": "いわ", "ghost": "ゴースト", "dragon": "ドラゴン", "dark": "あく",
    "steel": "はがね", "fairy": "フェアリー"
}

def misskey_post(endpoint, payload):
    payload["i"] = TOKEN
    url = f"{MISSKEY_URL}/api/{endpoint}"
    res = requests.post(url, json=payload, headers=HEADERS, timeout=15)
    if not res.ok:
        print(f"APIエラー [{res.status_code}] {url}: {res.text}")
        res.raise_for_status()
    return res.json() if res.text else {}

def should_post_now(my_id):
    notes = misskey_post("users/notes", {
        "userId": my_id,
        "limit": 1,
        "includeReplies": False,
        "includeMyRenotes": False
    })

    if not notes:
        return True

    last_created_str = notes[0]["createdAt"]
    last_created = datetime.fromisoformat(last_created_str.replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)

    elapsed_minutes = (now - last_created).total_seconds() / 60
    print(f"前回投稿からの経過時間: {elapsed_minutes:.1f}分")
    return elapsed_minutes >= POST_INTERVAL_MINUTES

def get_japanese_name(url):
    res = requests.get(url, timeout=10).json()
    for name_entry in res.get("names", []):
        if name_entry["language"]["name"] in ("ja-Hrkt", "ja"):
            return name_entry["name"]
    return "不明"

def get_pokemon_data(poke_id):
    p_data = requests.get(f"{POKEAPI_BASE}/api/v2/pokemon/{poke_id}", timeout=10).json()
    s_data = requests.get(f"{POKEAPI_BASE}/api/v2/pokemon-species/{poke_id}", timeout=10).json()

    ja_name = next(
        (n["name"] for n in s_data["names"] if n["language"]["name"] in ("ja-Hrkt", "ja")),
        p_data["name"]
    )
    genus = next(
        (g["genus"] for g in s_data["genera"] if g["language"]["name"] in ("ja-Hrkt", "ja")),
        "なぞのポケモン"
    )
    types = [TYPE_MAP.get(t["type"]["name"], t["type"]["name"]) for t in p_data["types"]]

    normal_abilities = []
    hidden_ability = "なし"
    for ab in p_data["abilities"]:
        ab_name = get_japanese_name(ab["ability"]["url"])
        if ab["is_hidden"]:
            hidden_ability = ab_name
        else:
            normal_abilities.append(ab_name)

    stats = {s["stat"]["name"]: s["base_stat"] for s in p_data["stats"]}
    hp = stats["hp"]
    atk = stats["attack"]
    defn = stats["defense"]
    spa = stats["special-attack"]
    spd = stats["special-defense"]
    spe = stats["speed"]
    total = hp + atk + defn + spa + spd + spe

    flavors = [
        f["flavor_text"].replace("\n", "").replace("\u3000", " ")
        for f in s_data["flavor_text_entries"]
        if f["language"]["name"] in ("ja-Hrkt", "ja")
    ]
    flavor_text = random.choice(flavors) if flavors else "データが見つからないロト〜！"

    return {
        "id": poke_id,
        "name": ja_name,
        "genus": genus,
        "types": " / ".join(types),
        "abilities": " / ".join(normal_abilities),
        "hidden_ability": hidden_ability,
        "stats": (hp, atk, defn, spa, spd, spe, total),
        "flavor": flavor_text
    }

def post_random_pokemon():
    poke_id = random.randint(1, MAX_POKEMON_ID)
    data = get_pokemon_data(poke_id)

    text = (
        f"ザザッ！今日のポケモンデータを受信したロト！\n\n"
        f"No.{data['id']:04d} **{data['name']}**（{data['genus']}）\n"
        f"タイプ：{data['types']}\n\n"
        f"もっと詳しく知りたいときは、この投稿に\n"
        f"「種族値を教えて！」または「図鑑説明が欲しい！」と返信するロト〜！"
    )

    misskey_post("notes/create", {
        "text": text,
        "visibility": "home"
    })
    print(f"投稿完了: No.{data['id']:04d} {data['name']}")

def check_and_reply_mentions(my_id):
    # 直近100件の自分の投稿から返信済みの相手ノートIDをすべて取得
    my_recent_notes = misskey_post("users/notes", {
        "userId": my_id,
        "limit": 100,
        "includeReplies": True,
        "includeMyRenotes": False
    })
    replied_note_ids = {n["replyId"] for n in my_recent_notes if n.get("replyId")}

    notifications = misskey_post("i/notifications", {
        "limit": 20,
        "includeTypes": ["reply", "mention"]
    })

    if not notifications:
        return

    now = datetime.now(timezone.utc)

    for notif in notifications:
        note = notif.get("note")
        if not note:
            continue

        note_id = note["id"]
        # 1. すでに返信済みならスキップ
        if note_id in replied_note_ids:
            continue

        # 2. 自分自身の投稿は無視
        if note.get("userId") == my_id:
            continue

        # 3. 25分以上前の古い通知には返信しない（連投・過去遡り防止）
        created_str = note.get("createdAt")
        if created_str:
            created_at = datetime.fromisoformat(created_str.replace("Z", "+00:00"))
            age_minutes = (now - created_at).total_seconds() / 60
            if age_minutes > REPLY_TIME_LIMIT_MINUTES:
                continue

        reply_to = note.get("reply")
        # 自分の紹介投稿への返信以外は無視
        if not reply_to or reply_to.get("userId") != my_id:
            continue

        match = re.search(r"No\.(\d{4})", reply_to.get("text", ""))
        if not match:
            continue

        poke_id = int(match.group(1))
        user_text = note.get("text", "")
        data = get_pokemon_data(poke_id)

        reply_text = None

        if "種族値を教えて" in user_text:
            hp, atk, defn, spa, spd, spe, total = data["stats"]
            reply_text = (
                f"ガガッ！**{data['name']}**のバトルデータだロト！\n\n"
                f"【タイプ】{data['types']}\n"
                f"【特性】{data['abilities']}\n"
                f"【夢特性】{data['hidden_ability']}\n\n"
                f"【種族値】\n"
                f"HP：{hp} / 攻撃：{atk} / 防御：{defn}\n"
                f"特攻：{spa} / 特防：{spd} / 素早さ：{spe}\n"
                f"合計：{total}\n\n"
                f"バトルの参考にするロト〜！"
            )

        elif "図鑑説明が欲しい" in user_text:
            reply_text = (
                f"ピピッ！**{data['name']}**の図鑑説明を読み上げるロト！\n\n"
                f"『{data['flavor']}』\n\n"
                f"なかなか興味深い生態だロト〜！"
            )

        if reply_text:
            misskey_post("notes/create", {
                "text": reply_text,
                "replyId": note_id,
                "visibility": "home"
            })
            # 同じ実行内で重複しないよう即座に既読リストへ登録
            replied_note_ids.add(note_id)
            print(f"返信完了 ({note_id}): {data['name']}")

if __name__ == "__main__":
    me = misskey_post("i", {})
    my_id = me["id"]

    if should_post_now(my_id):
        post_random_pokemon()

    check_and_reply_mentions(my_id)
