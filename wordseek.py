import asyncio
import re
import json
import os
from telethon import TelegramClient, events

# ---------------- CONFIG ----------------
api_id = 20138139
api_hash = "ff813495ed17a07723000a9751f4c3ee"

GAME_BOT_USERNAME = "WordSeekBot"

GUESS_DELAY = 1.0
AUTO_LOOP = True

WORD_FILES = {
    4: "common-four.json",
    5: "commonWords.json",
    6: "common-six.json"
}

START_WORDS = {
    4: "game",
    5: "stone",
    6: "planet"
}
# ---------------------------------------

client = TelegramClient("userbot_solver", api_id, api_hash)

# key = (chat_id, topic_id_or_none)
games = {}


# ---------------- FILE HELPERS ----------------
def load_words_by_length(length):
    file_name = WORD_FILES[length]

    if not os.path.exists(file_name):
        return []

    try:
        with open(file_name, "r", encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, list):
            return sorted(set(
                str(w).lower().strip()
                for w in data
                if isinstance(w, str)
                and len(str(w).strip()) == length
                and str(w).strip().isalpha()
            ))

        return []

    except Exception as e:
        print(f"[LOAD ERROR] {file_name}: {e}")
        return []


def save_words_by_length(length, words):
    file_name = WORD_FILES[length]

    clean_words = sorted(set(
        w.lower().strip()
        for w in words
        if isinstance(w, str)
        and len(w.strip()) == length
        and w.strip().isalpha()
    ))

    try:
        with open(file_name, "w", encoding="utf-8") as f:
            json.dump(clean_words, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[SAVE ERROR] {file_name}: {e}")


def add_word_to_wordlist(word):
    word = word.lower().strip()

    if not word.isalpha():
        return False

    length = len(word)
    if length not in WORD_FILES:
        return False

    words = load_words_by_length(length)
    if word in words:
        print(f"[WORD EXISTS] {word}")
        return False

    words.append(word)
    save_words_by_length(length, words)

    print(f"[ADDED WORD] {word} -> {WORD_FILES[length]}")
    return True


# ---------------- GAME STATE ----------------
def game_key(chat_id, topic_id):
    return (chat_id, topic_id)


def new_game_state():
    return {
        "possible": [],
        "used_words": set(),
        "last_guess": None,
        "greens": {},
        "yellows": {},
        "grays": set(),
        "game_active": False,
        "waiting_for_end_word": False,
        "restart_lock": False,
        "word_length": None,
        "enabled": False,  # start only after YOU send /newX
    }


def get_game(chat_id, topic_id):
    key = game_key(chat_id, topic_id)

    if key not in games:
        games[key] = new_game_state()

    return games[key]


def reset_solver_state(game, clear_used=True):
    game["game_active"] = False
    game["last_guess"] = None
    game["possible"].clear()
    game["greens"].clear()
    game["yellows"].clear()
    game["grays"].clear()

    if clear_used:
        game["used_words"].clear()


# ---------------- HELPERS ----------------
def get_topic_id(event):
    try:
        if event.message.reply_to:
            top_id = getattr(event.message.reply_to, "reply_to_top_id", None)
            if top_id:
                return top_id
    except Exception:
        pass
    return None


def detect_length_from_text(text):
    text = (text or "").lower()

    patterns = [
        r"guess the\s*(4|5|6)-letter word",
        r"\b(4|5|6)-letter mode\b",
    ]

    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            return int(m.group(1))

    m = re.search(r"correct word:\s*([a-zA-Z]+)", text, re.I)
    if m:
        n = len(m.group(1).strip())
        if n in (4, 5, 6):
            return n

    return None


def extract_last_hint(raw_text, expected_length):
    if expected_length not in (4, 5, 6):
        return None

    pattern = re.compile(rf"((?:[🟩🟨🟥]\s*){{{expected_length}}})")
    matches = pattern.findall(raw_text or "")

    if not matches:
        return None

    hint = "".join(re.findall(r"[🟩🟨🟥]", matches[-1]))
    if len(hint) == expected_length:
        return hint

    return None


def extract_guessed_word_from_hint(raw_text, expected_length):
    """
    Bot usually hint ke saath guess word bhejta hai.
    Us word ko nikalne ki koshish karo jo length match kare.
    """
    if not raw_text:
        return None

    words = re.findall(r"[A-Za-z]+", raw_text)
    candidates = [w.lower() for w in words if len(w) == expected_length]

    if not candidates:
        return None

    ignore = {"word", "guess", "guessed", "letter", "mode", "correct"}
    candidates = [w for w in candidates if w not in ignore]

    if not candidates:
        return None

    return candidates[0]


# ---------------- SEND MESSAGE ----------------
async def send_guess(chat_id, topic_id, text):
    try:
        kwargs = {}
        if topic_id is not None:
            kwargs["reply_to"] = topic_id

        await client.send_message(chat_id, text, **kwargs)
        return True

    except Exception as e:
        print("Send error:", e)
        return False


async def restart_game(chat_id, topic_id, length=None, delay=4):
    game = get_game(chat_id, topic_id)

    if not AUTO_LOOP or not game["enabled"]:
        return

    if game["restart_lock"]:
        return

    game["restart_lock"] = True

    try:
        await asyncio.sleep(delay)

        target_length = length or game["word_length"]
        if target_length not in (4, 5, 6):
            return

        ok = await send_guess(chat_id, topic_id, f"/new{target_length}@WordSeekBot")
        if ok:
            print(f"[RESTART] chat={chat_id} topic={topic_id} /new{target_length}")

    finally:
        await asyncio.sleep(1)
        game["restart_lock"] = False


# ---------------- SOLVER ----------------
def update_constraints(game, word, hint):
    local_present = set()
    local_greens = {}

    for i, sym in enumerate(hint):
        l = word[i]

        if sym == "🟩":
            local_greens[i] = l
            local_present.add(l)

        elif sym == "🟨":
            game["yellows"].setdefault(l, set()).add(i)
            local_present.add(l)

    for i, l in local_greens.items():
        game["greens"][i] = l

    for i, sym in enumerate(hint):
        l = word[i]

        if sym == "🟥" and l not in local_present:
            game["grays"].add(l)


def valid(game, word):
    for i, l in game["greens"].items():
        if word[i] != l:
            return False

    for l, bad_pos in game["yellows"].items():
        if l not in word:
            return False

        if any(word[i] == l for i in bad_pos):
            return False

    for l in game["grays"]:
        if l in word and l not in game["yellows"] and l not in game["greens"].values():
            return False

    return True


def best_guess(words):
    if not words:
        return None
    return max(words, key=lambda w: len(set(w)))


async def send_next_guess(chat_id, topic_id):
    game = get_game(chat_id, topic_id)

    candidates = [w for w in game["possible"] if w not in game["used_words"]]
    guess = best_guess(candidates)

    if not guess:
        print(f"[STOP] no possible words | chat={chat_id} topic={topic_id}")
        reset_solver_state(game, clear_used=True)
        return None

    game["used_words"].add(guess)
    game["last_guess"] = guess

    await asyncio.sleep(GUESS_DELAY)
    await send_guess(chat_id, topic_id, guess)

    print(f"[GUESS] chat={chat_id} topic={topic_id} -> {guess}")
    return guess


# ---------------- OUTGOING TRACKER ----------------
@client.on(events.NewMessage(outgoing=True))
async def outgoing_handler(event):
    text = (event.raw_text or "").lower().strip()

    if not text.startswith("/new"):
        return

    chat_id = event.chat_id
    topic_id = get_topic_id(event)

    length = None
    if text.startswith("/new4"):
        length = 4
    elif text.startswith("/new5"):
        length = 5
    elif text.startswith("/new6"):
        length = 6

    if length not in (4, 5, 6):
        return

    game = get_game(chat_id, topic_id)
    game["word_length"] = length
    game["enabled"] = True
    game["game_active"] = False
    game["waiting_for_end_word"] = False

    print(f"[MODE] chat={chat_id} topic={topic_id} length={length}")


# ---------------- GAME LISTENER ----------------
@client.on(events.NewMessage(incoming=True))
async def game_listener(event):
    sender = await event.get_sender()
    if not sender or sender.username != GAME_BOT_USERNAME:
        return

    raw = event.raw_text or ""
    text = raw.lower()

    chat_id = event.chat_id
    topic_id = get_topic_id(event)
    msg_length = detect_length_from_text(raw)

    game = get_game(chat_id, topic_id)

    print(
        f"[BOT] chat={chat_id} topic={topic_id} | {raw}"
    )

    # Ignore everything until YOU start with /newX
    if not game["enabled"]:
        return

    # Ignore other lengths completely
    if msg_length in (4, 5, 6) and game["word_length"] in (4, 5, 6):
        if msg_length != game["word_length"]:
            print(
                f"[IGNORE LENGTH] enabled={game['word_length']} msg={msg_length} "
                f"| chat={chat_id} topic={topic_id}"
            )
            return

    # ---------------- CORRECT WORD CAPTURE ----------------
    correct_match = re.search(r"correct word:\s*([a-zA-Z]+)", raw, re.IGNORECASE)
    if correct_match:
        correct_word = correct_match.group(1).lower().strip()
        correct_length = len(correct_word)

        if game["word_length"] != correct_length:
            return

        add_word_to_wordlist(correct_word)

        game["waiting_for_end_word"] = False
        reset_solver_state(game, clear_used=True)
        game["word_length"] = correct_length
        game["enabled"] = True

        if AUTO_LOOP:
            asyncio.create_task(
                restart_game(chat_id, topic_id, length=correct_length, delay=4)
            )
        return

    # ---------------- GAME START ----------------
    if "game started" in text:
        if msg_length not in (4, 5, 6):
            print("[START IGNORE] length not detected")
            return

        if game["word_length"] != msg_length:
            print(f"[START IGNORE] started={msg_length} enabled={game['word_length']}")
            return

        game["waiting_for_end_word"] = False
        game["game_active"] = True
        game["used_words"].clear()
        game["greens"].clear()
        game["yellows"].clear()
        game["grays"].clear()

        word_length = game["word_length"]
        start_word = START_WORDS[word_length]
        game["possible"] = load_words_by_length(word_length)

        await asyncio.sleep(GUESS_DELAY)
        await send_guess(chat_id, topic_id, start_word)

        game["last_guess"] = start_word
        game["used_words"].add(start_word)

        print(f"[START] chat={chat_id} topic={topic_id} length={word_length} -> {start_word}")
        return

    # ---------------- ALREADY RUNNING ----------------
    if "there is already a game in progress" in text:
        print(f"[INFO] game already running | chat={chat_id} topic={topic_id}")
        return

    # ---------------- END VOTE IN PROGRESS ----------------
    if "a vote to end the game is already in progress" in text:
        print(f"[INFO] end vote already in progress | chat={chat_id} topic={topic_id}")
        game["waiting_for_end_word"] = True
        return

    # ---------------- DUPLICATE GUESS ----------------
    if "someone has already guessed your word" in text:
        print(f"[DUPLICATE GUESS] chat={chat_id} topic={topic_id}")

        if game["last_guess"]:
            game["used_words"].add(game["last_guess"])

        if game["game_active"]:
            await send_next_guess(chat_id, topic_id)
        return

    # ---------------- WIN ----------------
    if (
        "congrats" in text
        or "guessed it correctly" in text
        or "start with /new" in text
    ):
        print(f"[WIN] detected | chat={chat_id} topic={topic_id}")

        length = game["word_length"]
        reset_solver_state(game, clear_used=False)
        game["waiting_for_end_word"] = False
        game["word_length"] = length
        game["enabled"] = True

        if AUTO_LOOP and length in (4, 5, 6):
            asyncio.create_task(
                restart_game(chat_id, topic_id, length=length, delay=4)
            )
        return

    # ---------------- INVALID WORD ----------------
    if any(x in text for x in [
        "not in dictionary",
        "word not found",
        "invalid word",
        "not a valid word"
    ]):
        print(f"[DICT ERROR] chat={chat_id} topic={topic_id}")

        if game["last_guess"]:
            game["used_words"].add(game["last_guess"])

        if game["game_active"]:
            await send_next_guess(chat_id, topic_id)
        else:
            length = game["word_length"]
            reset_solver_state(game, clear_used=True)
            game["waiting_for_end_word"] = False
            game["word_length"] = length
            game["enabled"] = True

            if AUTO_LOOP and length in (4, 5, 6):
                asyncio.create_task(
                    restart_game(chat_id, topic_id, length=length, delay=3)
                )
        return

    # ---------------- HINT PROCESSING ----------------
    if game["game_active"]:
        word_length = game["word_length"]

        if word_length not in (4, 5, 6) or not game["last_guess"]:
            return

        hint = extract_last_hint(raw, word_length)
        if not hint:
            return

        # Filter out hints from other players' guesses
        hint_word = extract_guessed_word_from_hint(raw, word_length)

        if hint_word and hint_word != game["last_guess"]:
            print(
                f"[IGNORE HINT] other player's guess='{hint_word}' "
                f"our last='{game['last_guess']}' | chat={chat_id} topic={topic_id}"
            )
            return

        update_constraints(game, game["last_guess"], hint)

        if hint == "🟩" * word_length:
            print(f"[WIN] solved | chat={chat_id} topic={topic_id}")

            length = game["word_length"]
            reset_solver_state(game, clear_used=False)
            game["waiting_for_end_word"] = False
            game["word_length"] = length
            game["enabled"] = True

            if AUTO_LOOP and length in (4, 5, 6):
                asyncio.create_task(
                    restart_game(chat_id, topic_id, length=length, delay=4)
                )
            return

        game["possible"] = [
            w for w in game["possible"]
            if valid(game, w) and w not in game["used_words"]
        ]

        guess = best_guess(game["possible"])

        if not guess:
            # Constraints ke hisaab se kuch nahi mila. /end mat bhejo.
            print(
                f"[STOP] no possible words (not sending /end) | "
                f"chat={chat_id} topic={topic_id}"
            )

            length = game["word_length"]
            last = game["last_guess"]
            reset_solver_state(game, clear_used=True)
            if last:
                game["used_words"].add(last)
            game["waiting_for_end_word"] = True
            game["word_length"] = length
            game["enabled"] = True
            game["game_active"] = False
            return

        game["used_words"].add(guess)
        game["last_guess"] = guess

        await asyncio.sleep(GUESS_DELAY)
        await send_guess(chat_id, topic_id, guess)

        print(f"[GUESS] chat={chat_id} topic={topic_id} -> {guess}")


# ---------------- START ----------------
async def main():
    await client.start()
    print("WordSeek Solver Running")
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())
